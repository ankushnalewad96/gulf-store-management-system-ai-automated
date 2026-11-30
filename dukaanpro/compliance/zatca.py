"""Saudi Arabia ZATCA (Fatoora) e-invoicing.

Phase 1 (generation) - fully implemented here:
  * Simplified tax invoices with a Base64 TLV QR code (seller name, VAT no.,
    timestamp, total incl. VAT, VAT total).

Phase 2 (integration) - building blocks implemented here:
  * UBL 2.1 XML for simplified invoices (subtype 0200000)
  * invoice hash (SHA-256, Base64) and the previous-invoice-hash (PIH) chain
  * invoice counter value (ICV) = invoice id

Still required before going live with Phase 2 (cannot be done offline):
  * onboarding with ZATCA to get a Compliance CSID and Production CSID
    (CSR generation with your EGS unit details + OTP from the Fatoora portal)
  * XAdES signing of the XML with the CSID private key, adding tags 6-9 to the QR
  * reporting each simplified invoice to the Fatoora API within 24 hours
See FatooraClient below and docs/ZATCA.md.
"""

import base64
import hashlib
import re
from datetime import datetime
from xml.sax.saxutils import escape

from ..money import from_minor

# PIH of the very first invoice: base64(sha256("0") hex digest), as defined by ZATCA.
FIRST_PIH = base64.b64encode(hashlib.sha256(b"0").hexdigest().encode()).decode()

VAT_RE = re.compile(r"^3\d{13}3$")


def valid_vat_number(vat: str) -> bool:
    """Saudi VAT registration numbers are 15 digits, starting and ending with 3."""
    return bool(VAT_RE.match((vat or "").strip()))


def _tlv(tag: int, value: str) -> bytes:
    data = value.encode("utf-8")
    if len(data) > 255:
        raise ValueError(f"TLV value for tag {tag} is too long")
    return bytes([tag, len(data)]) + data


def qr_payload(seller_name: str, vat_number: str, timestamp: datetime,
               total_with_vat: int, vat_total: int) -> str:
    """Phase 1 QR code content (Base64 TLV). Amounts in minor units."""
    ts = timestamp.strftime("%Y-%m-%dT%H:%M:%S")
    raw = (
        _tlv(1, seller_name)
        + _tlv(2, vat_number)
        + _tlv(3, ts)
        + _tlv(4, f"{from_minor(total_with_vat):.2f}")
        + _tlv(5, f"{from_minor(vat_total):.2f}")
    )
    return base64.b64encode(raw).decode()


def decode_qr(payload: str) -> dict:
    raw = base64.b64decode(payload)
    out, i = {}, 0
    while i < len(raw):
        tag, length = raw[i], raw[i + 1]
        out[tag] = raw[i + 2 : i + 2 + length].decode("utf-8")
        i += 2 + length
    return out


def invoice_hash(xml: str) -> str:
    """Base64 SHA-256 of the invoice XML (before signing)."""
    return base64.b64encode(hashlib.sha256(xml.encode("utf-8")).digest()).decode()


def _amt(minor: int) -> str:
    return f"{from_minor(minor):.2f}"


def build_ubl_xml(*, invoice: dict, items: list[dict], seller: dict, icv: int, pih: str) -> str:
    """Minimal UBL 2.1 simplified tax invoice for ZATCA Phase 2.

    invoice: number, uuid, created_at (datetime), subtotal, tax_total, grand_total, discount
    items:   name, qty, unit_price, taxable, tax_rate_bp, tax, total
    seller:  name, vat, address, city, postal_code, crn (commercial registration)
    """
    issued: datetime = invoice["created_at"]
    lines = []
    for n, it in enumerate(items, start=1):
        rate = f"{it['tax_rate_bp'] / 100:.2f}"
        qty = it["qty"]
        price_ex = it["taxable"] / qty if qty else 0
        lines.append(f"""
  <cac:InvoiceLine>
    <cbc:ID>{n}</cbc:ID>
    <cbc:InvoicedQuantity unitCode="PCE">{qty:g}</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="SAR">{_amt(it['taxable'])}</cbc:LineExtensionAmount>
    <cac:TaxTotal>
      <cbc:TaxAmount currencyID="SAR">{_amt(it['tax'])}</cbc:TaxAmount>
      <cbc:RoundingAmount currencyID="SAR">{_amt(it['total'])}</cbc:RoundingAmount>
    </cac:TaxTotal>
    <cac:Item>
      <cbc:Name>{escape(it['name'])}</cbc:Name>
      <cac:ClassifiedTaxCategory>
        <cbc:ID>{'S' if it['tax_rate_bp'] else 'Z'}</cbc:ID>
        <cbc:Percent>{rate}</cbc:Percent>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:ClassifiedTaxCategory>
    </cac:Item>
    <cac:Price><cbc:PriceAmount currencyID="SAR">{price_ex / 100:.2f}</cbc:PriceAmount></cac:Price>
  </cac:InvoiceLine>""")

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
         xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ProfileID>reporting:1.0</cbc:ProfileID>
  <cbc:ID>{escape(invoice['number'])}</cbc:ID>
  <cbc:UUID>{invoice['uuid']}</cbc:UUID>
  <cbc:IssueDate>{issued:%Y-%m-%d}</cbc:IssueDate>
  <cbc:IssueTime>{issued:%H:%M:%S}</cbc:IssueTime>
  <cbc:InvoiceTypeCode name="0200000">388</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>SAR</cbc:DocumentCurrencyCode>
  <cbc:TaxCurrencyCode>SAR</cbc:TaxCurrencyCode>
  <cac:AdditionalDocumentReference>
    <cbc:ID>ICV</cbc:ID>
    <cbc:UUID>{icv}</cbc:UUID>
  </cac:AdditionalDocumentReference>
  <cac:AdditionalDocumentReference>
    <cbc:ID>PIH</cbc:ID>
    <cac:Attachment>
      <cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{pih}</cbc:EmbeddedDocumentBinaryObject>
    </cac:Attachment>
  </cac:AdditionalDocumentReference>
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyIdentification><cbc:ID schemeID="CRN">{escape(seller.get('crn', ''))}</cbc:ID></cac:PartyIdentification>
      <cac:PostalAddress>
        <cbc:StreetName>{escape(seller.get('address', ''))}</cbc:StreetName>
        <cbc:CityName>{escape(seller.get('city', ''))}</cbc:CityName>
        <cbc:PostalZone>{escape(seller.get('postal_code', ''))}</cbc:PostalZone>
        <cac:Country><cbc:IdentificationCode>SA</cbc:IdentificationCode></cac:Country>
      </cac:PostalAddress>
      <cac:PartyTaxScheme>
        <cbc:CompanyID>{escape(seller.get('vat', ''))}</cbc:CompanyID>
        <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>
      </cac:PartyTaxScheme>
      <cac:PartyLegalEntity><cbc:RegistrationName>{escape(seller.get('name', ''))}</cbc:RegistrationName></cac:PartyLegalEntity>
    </cac:Party>
  </cac:AccountingSupplierParty>
  <cac:AllowanceCharge>
    <cbc:ChargeIndicator>false</cbc:ChargeIndicator>
    <cbc:Amount currencyID="SAR">{_amt(invoice.get('discount', 0))}</cbc:Amount>
  </cac:AllowanceCharge>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="SAR">{_amt(invoice['tax_total'])}</cbc:TaxAmount>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="SAR">{_amt(invoice['subtotal'])}</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount currencyID="SAR">{_amt(invoice['subtotal'])}</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount currencyID="SAR">{_amt(invoice['grand_total'])}</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="SAR">{_amt(invoice['grand_total'])}</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>{''.join(lines)}
</Invoice>
"""


class FatooraClient:
    """Placeholder for the ZATCA Fatoora API (Phase 2).

    Endpoints (sandbox -> simulation -> production):
      POST /compliance                 get Compliance CSID (needs CSR + OTP)
      POST /compliance/invoices        submit sample invoices for checks
      POST /production/csids           get Production CSID
      POST /invoices/reporting/single  report a simplified (B2C) invoice
      POST /invoices/clearance/single  clear a standard (B2B) invoice

    Implementing this needs: your EGS unit onboarding details, an OTP from the
    Fatoora portal, XAdES-BES signing, and network access. It is intentionally
    not faked here - an invoice is only Phase 2 compliant once ZATCA accepts it.
    """

    def __init__(self, base_url: str, csid: str = "", secret: str = ""):
        self.base_url, self.csid, self.secret = base_url, csid, secret

    def report(self, signed_xml: str, invoice_hash_b64: str, uuid: str) -> dict:
        raise NotImplementedError(
            "ZATCA Phase 2 reporting needs onboarding (CSID) first - see docs/ZATCA.md"
        )
