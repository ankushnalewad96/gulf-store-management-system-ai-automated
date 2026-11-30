"""ZATCA workflow: prepare each document at checkout, onboard the device, report invoices."""

import json
import uuid as uuidlib
from datetime import datetime

from ..compliance import fatoora, zatca, zatca_csr
from ..settings import Settings
from . import ServiceError


# --------------------------------------------------------------------------- config
def seller(settings: Settings) -> zatca.Seller:
    return zatca.Seller(
        name=settings.get("shop_name"), vat=settings.get("shop_tax_id"), crn=settings.get("shop_crn", ""),
        street=settings.get("shop_street", "") or settings.get("shop_address", ""),
        building_no=settings.get("shop_building_no", ""), district=settings.get("shop_district", ""),
        city=settings.get("shop_city", ""), postal_code=settings.get("shop_postal_code", ""))


def production_credentials(settings: Settings) -> zatca.Credentials | None:
    cert, key = settings.get("zatca_cert", ""), settings.get("zatca_private_key", "")
    return zatca.Credentials(cert, key) if cert and key else None


def phase2_active(settings: Settings) -> bool:
    return int(settings.get("zatca_phase", 1)) == 2 and production_credentials(settings) is not None


def status_text(settings: Settings) -> str:
    if phase2_active(settings):
        return f"Phase 2 active ({settings.get('zatca_env', 'sandbox')}) - invoices are signed and reported"
    return "Phase 1 (QR code only). Onboard to enable Phase 2."


# --------------------------------------------------------------------------- documents
def doc_from_invoice(inv: dict, icv: int, pih: str, *, type_code: str = "388", ref_number: str = "",
                     reason: str = "", buyer_name: str = "", buyer_vat: str = "") -> zatca.Doc:
    issued = inv["created_at"]
    if isinstance(issued, str):
        issued = datetime.fromisoformat(issued)
    return zatca.Doc(
        number=inv["number"], uuid=inv["uuid"], issued=issued, icv=icv, pih=pih, items=inv["items"],
        subtotal=inv["subtotal"], tax_total=inv["tax_total"], grand_total=inv["grand_total"],
        type_code=type_code, payment_mode=inv.get("payment_mode", "cash"), buyer_name=buyer_name,
        buyer_vat=buyer_vat, ref_number=ref_number, reason=reason)


def _previous_hash(conn, doc_id: int) -> str:
    prev = conn.execute(
        "SELECT invoice_hash FROM invoices WHERE id < ? AND invoice_hash != '' ORDER BY id DESC LIMIT 1",
        (doc_id,)).fetchone()
    return prev["invoice_hash"] if prev else zatca.FIRST_PIH


def finalize(conn, settings: Settings, inv: dict, *, type_code: str = "388", ref_number: str = "",
             reason: str = "") -> None:
    """Called inside the checkout transaction: hash-chain, QR and (Phase 2) signature."""
    pih = _previous_hash(conn, inv["id"])
    buyer = {}
    if inv.get("customer_id"):
        c = conn.execute("SELECT name, tax_id FROM customers WHERE id = ?", (inv["customer_id"],)).fetchone()
        if c:
            buyer = {"buyer_name": c["name"], "buyer_vat": c["tax_id"]}
    doc = doc_from_invoice(inv, inv["id"], pih, type_code=type_code, ref_number=ref_number,
                           reason=reason, **buyer)
    sel = seller(settings)
    creds = production_credentials(settings) if phase2_active(settings) else None
    if creds:
        signed = zatca.sign(doc, sel, creds)
        xml, h, qr, status = signed.xml, signed.invoice_hash, signed.qr, "pending"
    else:
        xml = zatca.build_xml(doc, sel)
        h = zatca.invoice_hash(xml)
        qr = zatca.qr_payload(sel.name, sel.vat, doc.issued, doc.grand_total, doc.tax_total)
        status = ""
    conn.execute(
        "UPDATE invoices SET invoice_hash=?, prev_hash=?, qr_payload=?, signed_xml=?, zatca_status=? "
        "WHERE id=?", (h, pih, qr, xml if creds else "", status, inv["id"]))
    inv.update(invoice_hash=h, prev_hash=pih, qr_payload=qr, xml=xml, zatca_status=status)


def create_credit_note(conn, settings: Settings, original_id: int, reason: str, user_id) -> dict:
    """KSA: a reported invoice can't be deleted - a credit note (381) cancels it.
    Runs inside the caller's transaction."""
    orig = conn.execute("SELECT * FROM invoices WHERE id = ?", (original_id,)).fetchone()
    items = [dict(r) for r in conn.execute("SELECT * FROM invoice_items WHERE invoice_id = ?", (original_id,))]
    number = "CN-" + orig["number"]
    now = datetime.now().replace(microsecond=0)
    cur = conn.execute(
        "INSERT INTO invoices(number, uuid, customer_id, subtotal, tax_total, discount, grand_total, paid, "
        "payment_mode, status, doc_type, ref_invoice_id, void_reason, user_id, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (number, str(uuidlib.uuid4()), orig["customer_id"], orig["subtotal"], orig["tax_total"],
         orig["discount"], orig["grand_total"], orig["paid"], orig["payment_mode"], "issued", "381",
         original_id, reason, user_id, now.strftime("%Y-%m-%d %H:%M:%S")))
    cn_id = cur.lastrowid
    for it in items:
        conn.execute(
            "INSERT INTO invoice_items(invoice_id, product_id, name, hsn, qty, unit_price, taxable, "
            "tax_rate_bp, tax, total, cost) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (cn_id, it["product_id"], it["name"], it["hsn"], it["qty"], it["unit_price"], it["taxable"],
             it["tax_rate_bp"], it["tax"], it["total"], it["cost"]))
    doc = {"id": cn_id, "number": number, "uuid": conn.execute(
        "SELECT uuid FROM invoices WHERE id=?", (cn_id,)).fetchone()[0], "created_at": now,
        "items": items, "subtotal": orig["subtotal"], "tax_total": orig["tax_total"],
        "grand_total": orig["grand_total"], "payment_mode": orig["payment_mode"],
        "customer_id": orig["customer_id"]}
    finalize(conn, settings, doc, type_code="381", ref_number=orig["number"], reason=reason)
    return doc


# --------------------------------------------------------------------------- reporting
def report_pending(conn, settings: Settings, api: fatoora.FatooraAPI | None = None, limit: int = 50) -> dict:
    """Send signed documents that haven't been reported yet. Safe to call repeatedly."""
    if not phase2_active(settings):
        return {"sent": 0, "failed": 0, "message": "Phase 2 not active"}
    api = api or fatoora.FatooraAPI(settings.get("zatca_env", "sandbox"), settings.get("zatca_token"),
                                    settings.get("zatca_secret"))
    sent = failed = 0
    last_error = ""
    rows = conn.execute(
        "SELECT id, uuid, invoice_hash, signed_xml FROM invoices WHERE zatca_status IN ('pending', 'error') "
        "ORDER BY id LIMIT ?", (limit,)).fetchall()
    for r in rows:
        try:
            resp = api.report(r["signed_xml"], r["invoice_hash"], r["uuid"])
            status = fatoora.status_of(resp)
        except fatoora.FatooraError as e:
            resp = e.body or {"message": str(e)}
            status = fatoora.status_of(resp) if e.body else "error"
            last_error = str(e)
            if not e.status:          # no internet: stop and retry later
                conn.execute("UPDATE invoices SET zatca_response=? WHERE id=?", (str(e), r["id"]))
                conn.commit()
                break
        conn.execute("UPDATE invoices SET zatca_status=?, zatca_response=? WHERE id=?",
                     (status, json.dumps(resp)[:4000], r["id"]))
        conn.commit()
        if status in ("reported", "warning"):
            sent += 1
        else:
            failed += 1
    return {"sent": sent, "failed": failed, "message": last_error}


def pending_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM invoices WHERE zatca_status IN ('pending','error')").fetchone()[0]


def rejected(conn):
    return conn.execute(
        "SELECT id, number, created_at, zatca_response FROM invoices WHERE zatca_status='rejected' "
        "ORDER BY id DESC").fetchall()


# --------------------------------------------------------------------------- onboarding
def _sample_doc(n: int, type_code: str, pih: str, ref: str = "") -> zatca.Doc:
    item = {"name": "Compliance test item", "qty": 2, "taxable": 2000, "tax_rate_bp": 1500, "tax": 300,
            "total": 2300}
    return zatca.Doc(number=f"TEST-{type_code}-{n}", uuid=str(uuidlib.uuid4()),
                     issued=datetime.now().replace(microsecond=0), icv=n, pih=pih, items=[item],
                     subtotal=2000, tax_total=300, grand_total=2300, type_code=type_code,
                     ref_number=ref, reason="Compliance check" if ref else "")


def run_compliance_checks(api: fatoora.FatooraAPI, sel: zatca.Seller, creds: zatca.Credentials,
                          log=print) -> bool:
    """Sign and submit a simplified invoice, credit note and debit note (required by ZATCA)."""
    pih, ok = zatca.FIRST_PIH, True
    for n, code in enumerate(("388", "381", "383"), start=1):
        doc = _sample_doc(n, code, pih, ref="TEST-388-1" if code != "388" else "")
        signed = zatca.sign(doc, sel, creds)
        try:
            resp = api.compliance_check(signed.xml, signed.invoice_hash, doc.uuid)
        except fatoora.FatooraError as e:
            resp = e.body or {"message": str(e)}
        status = fatoora.status_of(resp)
        log(f"{zatca.DOC_TYPES[code]}: {status.upper()}\n{fatoora.summarize(resp)}".strip())
        ok = ok and status in ("reported", "warning")
        pih = signed.invoice_hash
    return ok


def onboard(settings: Settings, otp: str, environment: str = "sandbox", branch: str = "Main Branch",
            industry: str = "Retail", api_factory=fatoora.FatooraAPI, log=print) -> None:
    """Full onboarding: key + CSR -> compliance CSID -> compliance checks -> production CSID."""
    sel = seller(settings)
    problems = sel.problems()
    if problems:
        raise ServiceError("Fix shop details first:\n- " + "\n- ".join(problems))
    serial = settings.get("zatca_egs_serial") or f"1-DukaanPro|2-1.0|3-{uuidlib.uuid4()}"
    egs = zatca_csr.EGSUnit(vat_number=sel.vat, organization=sel.name, branch=branch,
                            common_name=f"DukaanPro-{sel.vat[-5:]}", serial=serial,
                            address=f"{sel.building_no} {sel.street}, {sel.city}"[:60], industry=industry)
    key = zatca_csr.new_private_key()
    csr = zatca_csr.build_csr(egs, key, environment)
    log("Requesting compliance certificate from ZATCA...")
    api = api_factory(environment)
    resp = api.compliance_csid(csr, otp)
    ccsid = zatca.Credentials(fatoora.certificate_from_token(resp["binarySecurityToken"]), key)
    capi = api_factory(environment, resp["binarySecurityToken"], resp["secret"])
    log("Running compliance checks...")
    if not run_compliance_checks(capi, sel, ccsid, log):
        raise ServiceError("ZATCA compliance checks failed - see the messages above.")
    log("Requesting production certificate...")
    prod = capi.production_csid(resp["requestID"])
    settings.set("zatca_env", environment)
    settings.set("zatca_egs_serial", serial)
    settings.set("zatca_private_key", key)
    settings.set("zatca_token", prod["binarySecurityToken"])
    settings.set("zatca_secret", prod["secret"])
    settings.set("zatca_cert", fatoora.certificate_from_token(prod["binarySecurityToken"]))
    settings.set("zatca_phase", 2)
    log("Done. Phase 2 is active: new bills are signed and reported automatically.")
