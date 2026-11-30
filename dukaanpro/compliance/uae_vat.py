"""UAE VAT helpers.

Standard VAT is 5%. A tax invoice must show the supplier's TRN (15 digits).
UAE mandatory e-invoicing (Peppol via an Accredited Service Provider) starts in
phases from 2027 and covers B2B/B2G; B2C retail receipts are out of scope for now.
DukaanPro can export structured invoice data (see zatca.build_ubl_xml for a UBL
starting point) for your ASP to transmit.
"""

import re

STANDARD_RATE_BP = 500
TRN_RE = re.compile(r"^\d{15}$")


def valid_trn(trn: str) -> bool:
    return bool(TRN_RE.match((trn or "").strip()))
