"""India GST helpers: GSTIN validation, CGST/SGST vs IGST split, HSN summary."""

import re
from collections import defaultdict

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

GST_SLABS_BP = (0, 500, 1800, 4000)  # GST 2.0 slabs: 0%, 5%, 18%, 40% (keep 1200/2800 for old data)


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        v = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _CHARS[(36 - total % 36) % 36]


def valid_gstin(gstin: str) -> bool:
    g = (gstin or "").strip().upper()
    return bool(GSTIN_RE.match(g)) and gstin_checksum(g[:14]) == g[14]


def is_inter_state(shop_state_code: str, customer_gstin: str = "", place_of_supply: str = "") -> bool:
    """IGST applies when the place of supply is a different state from the shop."""
    pos = place_of_supply or (customer_gstin[:2] if valid_gstin(customer_gstin) else "")
    return bool(pos and shop_state_code and pos != shop_state_code)


def split(tax: int, inter_state: bool) -> dict:
    """Split a tax amount into CGST/SGST (half each) or IGST."""
    if inter_state:
        return {"igst": tax, "cgst": 0, "sgst": 0}
    cgst = tax // 2
    return {"igst": 0, "cgst": cgst, "sgst": tax - cgst}


def hsn_summary(items, inter_state: bool) -> list[dict]:
    """Group invoice lines by HSN + rate, as required on GST tax invoices."""
    groups = defaultdict(lambda: {"taxable": 0, "tax": 0})
    for it in items:
        key = (it["hsn"] or "-", it["tax_rate_bp"])
        groups[key]["taxable"] += it["taxable"]
        groups[key]["tax"] += it["tax"]
    out = []
    for (hsn, rate), g in sorted(groups.items()):
        out.append({"hsn": hsn, "rate_bp": rate, "taxable": g["taxable"], **split(g["tax"], inter_state)})
    return out
