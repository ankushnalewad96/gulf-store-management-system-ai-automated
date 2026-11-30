"""ZATCA Fatoora API client (standard library only)."""

import base64
import json
import urllib.error
import urllib.request

BASE_URLS = {
    "sandbox": "https://gw-fatoora.zatca.gov.sa/e-invoicing/developer-portal",
    "simulation": "https://gw-fatoora.zatca.gov.sa/e-invoicing/simulation",
    "production": "https://gw-fatoora.zatca.gov.sa/e-invoicing/core",
}


class FatooraError(Exception):
    def __init__(self, message: str, status: int = 0, body: dict | None = None):
        super().__init__(message)
        self.status, self.body = status, body or {}


class FatooraAPI:
    def __init__(self, environment: str = "sandbox", token: str = "", secret: str = "", timeout: int = 30):
        self.base = BASE_URLS[environment]
        self.token, self.secret, self.timeout = token, secret, timeout

    def _post(self, path: str, body: dict, extra_headers: dict | None = None, auth: bool = True) -> dict:
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "Accept-Version": "V2", "Accept-Language": "en"}
        if auth:
            cred = base64.b64encode(f"{self.token}:{self.secret}".encode()).decode()
            headers["Authorization"] = f"Basic {cred}"
        headers.update(extra_headers or {})
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers=headers,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                text = r.read().decode() or "{}"
                return {"_status": r.status, **json.loads(text)}
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                data = {"raw": raw}
            # 202 = accepted with warnings is not an HTTPError; 400 = rejected
            raise FatooraError(f"ZATCA returned {e.code}: {summarize(data) or raw[:300]}", e.code, data) from None
        except urllib.error.URLError as e:
            raise FatooraError(f"Cannot reach ZATCA ({e.reason}). Check the internet connection.") from None

    # ---- onboarding
    def compliance_csid(self, csr_b64: str, otp: str) -> dict:
        return self._post("/compliance", {"csr": csr_b64}, {"OTP": otp}, auth=False)

    def compliance_check(self, signed_xml: str, invoice_hash: str, uuid: str) -> dict:
        return self._post("/compliance/invoices", _payload(signed_xml, invoice_hash, uuid))

    def production_csid(self, compliance_request_id: str) -> dict:
        return self._post("/production/csids", {"compliance_request_id": str(compliance_request_id)})

    # ---- daily use
    def report(self, signed_xml: str, invoice_hash: str, uuid: str) -> dict:
        """Report a simplified (B2C) document. Must happen within 24 hours of issuing."""
        return self._post("/invoices/reporting/single", _payload(signed_xml, invoice_hash, uuid),
                          {"Clearance-Status": "0"})


def _payload(xml: str, invoice_hash: str, uuid: str) -> dict:
    return {"invoiceHash": invoice_hash, "uuid": uuid,
            "invoice": base64.b64encode(xml.encode("utf-8")).decode()}


def certificate_from_token(binary_security_token: str) -> str:
    """The token is base64 of the base64 certificate body. Returns the base64 DER body."""
    return base64.b64decode(binary_security_token).decode()


def summarize(resp: dict) -> str:
    """Human summary of ZATCA validation results (errors first)."""
    vr = resp.get("validationResults") or {}
    parts = []
    for kind in ("errorMessages", "warningMessages"):
        for m in vr.get(kind) or []:
            parts.append(f"{'ERROR' if kind.startswith('error') else 'WARNING'} {m.get('code', '')}: "
                         f"{m.get('message', '')}")
    if not parts:
        for k in ("message", "dispositionMessage", "errors"):
            if resp.get(k):
                parts.append(str(resp[k]))
    return "\n".join(parts)


def status_of(resp: dict) -> str:
    s = (resp.get("reportingStatus") or resp.get("clearanceStatus") or "").upper()
    vr = resp.get("validationResults") or {}
    if vr.get("errorMessages"):
        return "rejected"
    if s in ("REPORTED", "CLEARED"):
        return "warning" if vr.get("warningMessages") else "reported"
    return "error"
