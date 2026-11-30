"""License keys and free trial.

Keys are signed with an Ed25519 private key that only YOU (the seller) keep
(see tools/license_admin.py). The app ships with the public key only, so
nobody can generate valid keys by reading the code.

Key format:  DKP1.<base64url(payload json)>.<base64url(signature)>
Payload:     {"n": customer name, "m": machine id or "*", "e": "YYYY-MM-DD" or "",
              "p": plan, "f": [features]}
"""

import base64
import hashlib
import json
import platform
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

TRIAL_DAYS = 7

# Replace with YOUR public key from `python tools/license_admin.py init`.
PUBLIC_KEY_B64 = "REPLACE_WITH_YOUR_PUBLIC_KEY"


@dataclass
class LicenseStatus:
    valid: bool
    mode: str              # "licensed", "trial", "expired", "invalid"
    message: str
    customer: str = ""
    plan: str = ""
    expires: str = ""
    days_left: int = 0
    features: tuple = ()


def machine_id() -> str:
    """Stable-ish hardware fingerprint shown to the customer when they buy."""
    raw = f"{uuid.getnode()}|{platform.node()}|{platform.machine()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16].upper()


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def sign_key(private_key_b64: str, payload: dict) -> str:
    """Seller side: create a license key."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    sk = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return f"DKP1.{_b64e(body)}.{_b64e(sk.sign(body))}"


def verify_key(key: str, public_key_b64: str | None = None, today: date | None = None,
               this_machine: str | None = None) -> LicenseStatus:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    today = today or date.today()
    try:
        prefix, body_b64, sig_b64 = key.strip().split(".")
        if prefix != "DKP1":
            raise ValueError
        body, sig = _b64d(body_b64), _b64d(sig_b64)
        pk = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64 or PUBLIC_KEY_B64))
        pk.verify(sig, body)
        data = json.loads(body)
    except (ValueError, InvalidSignature, json.JSONDecodeError):
        return LicenseStatus(False, "invalid", "This license key is not valid.")

    m = data.get("m", "*")
    if m != "*" and m != (this_machine or machine_id()):
        return LicenseStatus(False, "invalid", "This key is for a different computer.")
    exp = data.get("e", "")
    days_left = 99999
    if exp:
        days_left = (date.fromisoformat(exp) - today).days
        if days_left < 0:
            return LicenseStatus(False, "expired", f"License expired on {exp}. Please renew.",
                                 data.get("n", ""), data.get("p", ""), exp)
    return LicenseStatus(True, "licensed", f"Licensed to {data.get('n', '')}", data.get("n", ""),
                         data.get("p", ""), exp, days_left, tuple(data.get("f", [])))


def check(settings, today: date | None = None) -> LicenseStatus:
    """Licence key if present, else the free trial (starts on first run)."""
    key = settings.get("license_key", "")
    if key:
        st = verify_key(key, today=today)
        if st.valid or st.mode == "expired":
            return st
    today = today or date.today()
    first = settings.get("first_run", "")
    if not first:
        first = today.isoformat()
        settings.set("first_run", first)
    # Guard against the clock being turned back.
    last_seen = settings.get("last_seen", first)
    if today.isoformat() < last_seen:
        return LicenseStatus(False, "invalid", "System date looks wrong. Please fix the clock.")
    settings.set("last_seen", today.isoformat())
    end = date.fromisoformat(first) + timedelta(days=TRIAL_DAYS)
    left = (end - today).days
    if left >= 0:
        return LicenseStatus(True, "trial", f"Free trial: {left} day(s) left", days_left=left)
    return LicenseStatus(False, "expired", "Your free trial has ended. Please buy a license.")


def generate_keypair() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    sk = Ed25519PrivateKey.generate()
    priv = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    pub = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
