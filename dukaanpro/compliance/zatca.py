"""Saudi Arabia ZATCA (Fatoora) e-invoicing - Phase 1 and Phase 2.

Phase 1 (generation): Base64 TLV QR with tags 1-5 on every simplified invoice.

Phase 2 (integration):
  * UBL 2.1 XML for simplified invoices (388), credit notes (381), debit notes (383)
  * invoice hash = SHA-256 over the C14N canonical XML without UBLExtensions,
    cac:Signature and the QR reference; PIH chain + ICV counter
  * ECDSA (secp256k1) signature, XAdES signed properties, embedded certificate
  * QR tags 6-9 (hash, signature, public key, certificate signature)
  * onboarding (CSR -> compliance CSID -> compliance checks -> production CSID) and
    reporting to the Fatoora API: see zatca_csr.py, fatoora.py, services/zatca_service.py

Always run `python tools/zatca.py check` against the ZATCA sandbox after changing this
file: ZATCA's validator is the final judge of the XML and signature.
"""

import base64
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

# PIH of the very first invoice: base64 of the hex SHA-256 of "0", as defined by ZATCA.
FIRST_PIH = base64.b64encode(hashlib.sha256(b"0").hexdigest().encode()).decode()

VAT_RE = re.compile(r"^3\d{13}3$")

NS = {
    "inv": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
}

DOC_TYPES = {"388": "invoice", "381": "credit_note", "383": "debit_note"}
# ZATCA payment means codes
PAYMENT_CODES = {"cash": "10", "card": "48", "upi": "42", "credit": "30", "mixed": "1"}
# Reason codes for 0% lines (BR-KSA-69). Default: medicines / medical equipment.
DEFAULT_ZERO_RATE = ("Z", "VATEX-SA-35", "Medicines and medical equipment")


def valid_vat_number(vat: str) -> bool:
    """Saudi VAT registration numbers are 15 digits, starting and ending with 3."""
    return bool(VAT_RE.match((vat or "").strip()))


# --------------------------------------------------------------------------- QR (TLV)
def _tlv(tag: int, value) -> bytes:
    data = value if isinstance(value, bytes) else str(value).encode("utf-8")
    if len(data) > 255:
        raise ValueError(f"TLV value for tag {tag} is too long ({len(data)} bytes)")
    return bytes([tag, len(data)]) + data


def _money(minor: int) -> str:
    return str((Decimal(int(minor)) / 100).quantize(Decimal("0.01")))


def qr_payload(seller_name: str, vat_number: str, timestamp: datetime, total_with_vat: int,
               vat_total: int, invoice_hash: str = "", signature: str = "",
               public_key: bytes = b"", cert_signature: bytes = b"") -> str:
    """QR content (Base64 TLV). Tags 1-5 = Phase 1; pass the rest for Phase 2."""
    raw = (_tlv(1, seller_name) + _tlv(2, vat_number)
           + _tlv(3, timestamp.strftime("%Y-%m-%dT%H:%M:%S"))
           + _tlv(4, _money(total_with_vat)) + _tlv(5, _money(vat_total)))
    if invoice_hash:
        raw += _tlv(6, invoice_hash) + _tlv(7, signature) + _tlv(8, public_key)
        if cert_signature:
            raw += _tlv(9, cert_signature)
    return base64.b64encode(raw).decode()


def decode_qr(payload: str) -> dict:
    raw = base64.b64decode(payload)
    out, i = {}, 0
    while i < len(raw):
        tag, length = raw[i], raw[i + 1]
        value = raw[i + 2 : i + 2 + length]
        out[tag] = value if tag in (8, 9) else value.decode("utf-8")
        i += 2 + length
    return out


# --------------------------------------------------------------------------- XML
@dataclass
class Seller:
    name: str
    vat: str
    crn: str = ""                 # commercial registration number (schemeID CRN)
    street: str = ""
    building_no: str = ""         # 4 digits
    district: str = ""            # CitySubdivisionName
    city: str = ""
    postal_code: str = ""         # 5 digits

    def problems(self) -> list[str]:
        p = []
        if not valid_vat_number(self.vat):
            p.append("VAT number must be 15 digits starting and ending with 3")
        if not re.fullmatch(r"\d{4}", self.building_no or ""):
            p.append("Building number must be 4 digits")
        if not re.fullmatch(r"\d{5}", self.postal_code or ""):
            p.append("Postal code must be 5 digits")
        for label, v in (("Shop name", self.name), ("Street", self.street), ("District", self.district),
                         ("City", self.city), ("Commercial registration (CRN)", self.crn)):
            if not (v or "").strip():
                p.append(f"{label} is required")
        return p


@dataclass
class Doc:
    """One e-invoicing document. Amounts in minor units (halalas)."""
    number: str
    uuid: str
    issued: datetime
    icv: int
    pih: str
    items: list[dict]             # name, qty, taxable, tax_rate_bp, tax, total
    subtotal: int
    tax_total: int
    grand_total: int
    type_code: str = "388"
    payment_mode: str = "cash"
    buyer_name: str = ""
    buyer_vat: str = ""
    ref_number: str = ""          # original invoice for credit/debit notes
    reason: str = ""              # required for credit/debit notes
    extra: dict = field(default_factory=dict)


def _a(minor: int) -> str:
    return _money(minor)


def _pct(bp: int) -> str:
    return f"{bp / 100:.2f}"


def _category(rate_bp: int) -> tuple[str, str, str]:
    return ("S", "", "") if rate_bp > 0 else DEFAULT_ZERO_RATE


def _tax_category(rate_bp: int, element: str = "cac:TaxCategory") -> str:
    cat, code, reason = _category(rate_bp)
    exempt = (f"<cbc:TaxExemptionReasonCode>{code}</cbc:TaxExemptionReasonCode>"
              f"<cbc:TaxExemptionReason>{escape(reason)}</cbc:TaxExemptionReason>") if code else ""
    return (f'<{element}><cbc:ID schemeID="UN/ECE 5305" schemeAgencyID="6">{cat}</cbc:ID>'
            f"<cbc:Percent>{_pct(rate_bp)}</cbc:Percent>{exempt}"
            f'<cac:TaxScheme><cbc:ID schemeID="UN/ECE 5153" schemeAgencyID="6">VAT</cbc:ID>'
            f"</cac:TaxScheme></{element}>")


def build_xml(doc: Doc, seller: Seller, qr: str = "", ubl_extensions: str = "") -> str:
    """UBL 2.1 simplified invoice / note. Compact (no whitespace between tags) on purpose:
    it makes the hash independent of formatting."""
    lines = []
    for n, it in enumerate(doc.items, start=1):
        qty = Decimal(str(it["qty"]))
        price = (Decimal(it["taxable"]) / 100 / qty).quantize(Decimal("0.000001"), ROUND_HALF_UP) \
            if qty else Decimal(0)
        cat, _, _ = _category(it["tax_rate_bp"])
        lines.append(
            f"<cac:InvoiceLine><cbc:ID>{n}</cbc:ID>"
            f'<cbc:InvoicedQuantity unitCode="PCE">{qty:f}</cbc:InvoicedQuantity>'
            f'<cbc:LineExtensionAmount currencyID="SAR">{_a(it["taxable"])}</cbc:LineExtensionAmount>'
            f'<cac:TaxTotal><cbc:TaxAmount currencyID="SAR">{_a(it["tax"])}</cbc:TaxAmount>'
            f'<cbc:RoundingAmount currencyID="SAR">{_a(it["taxable"] + it["tax"])}</cbc:RoundingAmount>'
            f"</cac:TaxTotal><cac:Item><cbc:Name>{escape(it['name'])}</cbc:Name>"
            f"<cac:ClassifiedTaxCategory><cbc:ID>{cat}</cbc:ID><cbc:Percent>{_pct(it['tax_rate_bp'])}"
            f"</cbc:Percent><cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory>"
            f'</cac:Item><cac:Price><cbc:PriceAmount currencyID="SAR">{price:f}</cbc:PriceAmount>'
            f"</cac:Price></cac:InvoiceLine>")

    # VAT breakdown per rate
    groups: dict[int, list[int]] = {}
    for it in doc.items:
        g = groups.setdefault(it["tax_rate_bp"], [0, 0])
        g[0] += it["taxable"]
        g[1] += it["tax"]
    subtotals = "".join(
        f'<cac:TaxSubtotal><cbc:TaxableAmount currencyID="SAR">{_a(t)}</cbc:TaxableAmount>'
        f'<cbc:TaxAmount currencyID="SAR">{_a(v)}</cbc:TaxAmount>{_tax_category(r)}</cac:TaxSubtotal>'
        for r, (t, v) in sorted(groups.items()))

    billing_ref = ""
    instruction = ""
    if doc.type_code in ("381", "383"):
        billing_ref = (f"<cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>"
                       f"{escape(doc.ref_number)}</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>")
        instruction = f"<cbc:InstructionNote>{escape(doc.reason or 'Cancellation')}</cbc:InstructionNote>"
    qr_ref = (f"<cac:AdditionalDocumentReference><cbc:ID>QR</cbc:ID><cac:Attachment>"
              f'<cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{qr}</cbc:EmbeddedDocumentBinaryObject>'
              f"</cac:Attachment></cac:AdditionalDocumentReference>") if qr else ""
    signature = ("<cac:Signature><cbc:ID>urn:oasis:names:specification:ubl:signature:Invoice</cbc:ID>"
                 "<cbc:SignatureMethod>urn:oasis:names:specification:ubl:dsig:enveloped:xades"
                 "</cbc:SignatureMethod></cac:Signature>") if ubl_extensions else ""
    buyer = ""
    if doc.buyer_name:
        buyer += (f"<cac:PartyLegalEntity><cbc:RegistrationName>{escape(doc.buyer_name)}"
                  f"</cbc:RegistrationName></cac:PartyLegalEntity>")
    if doc.buyer_vat:
        buyer = (f"<cac:PartyTaxScheme><cbc:CompanyID>{escape(doc.buyer_vat)}</cbc:CompanyID>"
                 f"<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>") + buyer
    s = seller
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Invoice xmlns="{NS["inv"]}" xmlns:cac="{NS["cac"]}" xmlns:cbc="{NS["cbc"]}" xmlns:ext="{NS["ext"]}">'
        f"{ubl_extensions}"
        "<cbc:ProfileID>reporting:1.0</cbc:ProfileID>"
        f"<cbc:ID>{escape(doc.number)}</cbc:ID><cbc:UUID>{doc.uuid}</cbc:UUID>"
        f"<cbc:IssueDate>{doc.issued:%Y-%m-%d}</cbc:IssueDate><cbc:IssueTime>{doc.issued:%H:%M:%S}</cbc:IssueTime>"
        f'<cbc:InvoiceTypeCode name="0200000">{doc.type_code}</cbc:InvoiceTypeCode>'
        "<cbc:DocumentCurrencyCode>SAR</cbc:DocumentCurrencyCode><cbc:TaxCurrencyCode>SAR</cbc:TaxCurrencyCode>"
        f"{billing_ref}"
        f"<cac:AdditionalDocumentReference><cbc:ID>ICV</cbc:ID><cbc:UUID>{doc.icv}</cbc:UUID>"
        "</cac:AdditionalDocumentReference>"
        "<cac:AdditionalDocumentReference><cbc:ID>PIH</cbc:ID><cac:Attachment>"
        f'<cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{doc.pih}</cbc:EmbeddedDocumentBinaryObject>'
        "</cac:Attachment></cac:AdditionalDocumentReference>"
        f"{qr_ref}{signature}"
        "<cac:AccountingSupplierParty><cac:Party>"
        f'<cac:PartyIdentification><cbc:ID schemeID="CRN">{escape(s.crn)}</cbc:ID></cac:PartyIdentification>'
        f"<cac:PostalAddress><cbc:StreetName>{escape(s.street)}</cbc:StreetName>"
        f"<cbc:BuildingNumber>{escape(s.building_no)}</cbc:BuildingNumber>"
        f"<cbc:CitySubdivisionName>{escape(s.district)}</cbc:CitySubdivisionName>"
        f"<cbc:CityName>{escape(s.city)}</cbc:CityName><cbc:PostalZone>{escape(s.postal_code)}</cbc:PostalZone>"
        "<cac:Country><cbc:IdentificationCode>SA</cbc:IdentificationCode></cac:Country></cac:PostalAddress>"
        f"<cac:PartyTaxScheme><cbc:CompanyID>{escape(s.vat)}</cbc:CompanyID>"
        "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>"
        f"<cac:PartyLegalEntity><cbc:RegistrationName>{escape(s.name)}</cbc:RegistrationName>"
        "</cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>"
        f"<cac:AccountingCustomerParty><cac:Party>{buyer}</cac:Party></cac:AccountingCustomerParty>"
        f"<cac:PaymentMeans><cbc:PaymentMeansCode>{PAYMENT_CODES.get(doc.payment_mode, '1')}"
        f"</cbc:PaymentMeansCode>{instruction}</cac:PaymentMeans>"
        f'<cac:TaxTotal><cbc:TaxAmount currencyID="SAR">{_a(doc.tax_total)}</cbc:TaxAmount></cac:TaxTotal>'
        f'<cac:TaxTotal><cbc:TaxAmount currencyID="SAR">{_a(doc.tax_total)}</cbc:TaxAmount>{subtotals}</cac:TaxTotal>'
        "<cac:LegalMonetaryTotal>"
        f'<cbc:LineExtensionAmount currencyID="SAR">{_a(doc.subtotal)}</cbc:LineExtensionAmount>'
        f'<cbc:TaxExclusiveAmount currencyID="SAR">{_a(doc.subtotal)}</cbc:TaxExclusiveAmount>'
        f'<cbc:TaxInclusiveAmount currencyID="SAR">{_a(doc.grand_total)}</cbc:TaxInclusiveAmount>'
        '<cbc:AllowanceTotalAmount currencyID="SAR">0.00</cbc:AllowanceTotalAmount>'
        '<cbc:PrepaidAmount currencyID="SAR">0.00</cbc:PrepaidAmount>'
        f'<cbc:PayableAmount currencyID="SAR">{_a(doc.grand_total)}</cbc:PayableAmount>'
        "</cac:LegalMonetaryTotal>"
        + "".join(lines) + "</Invoice>"
    )


# Backwards-compatible name used by billing for Phase 1 (unsigned) documents.
def build_unsigned(doc: Doc, seller: Seller) -> str:
    return build_xml(doc, seller)


# --------------------------------------------------------------------------- hashing
def canonical_for_hash(xml: str) -> bytes:
    """Remove UBLExtensions, cac:Signature and the QR reference, then C14N."""
    from lxml import etree

    root = etree.fromstring(xml.encode("utf-8"))
    for path in ("ext:UBLExtensions", "cac:Signature",
                 "cac:AdditionalDocumentReference[cbc:ID='QR']"):
        for el in root.xpath(f"/inv:Invoice/{path}", namespaces=NS):
            el.getparent().remove(el)
    return etree.tostring(root, method="c14n", exclusive=False, with_comments=False)


def invoice_hash(xml: str) -> str:
    """Base64 SHA-256 of the canonical invoice (this is also the PIH of the next invoice)."""
    return base64.b64encode(hashlib.sha256(canonical_for_hash(xml)).digest()).decode()


# --------------------------------------------------------------------------- signing
@dataclass
class Credentials:
    certificate_b64: str          # base64 DER body (binarySecurityToken decoded)
    private_key_pem: str


def _load(creds: Credentials):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    cert = x509.load_der_x509_certificate(base64.b64decode(creds.certificate_b64))
    key = serialization.load_pem_private_key(creds.private_key_pem.encode(), password=None)
    return cert, key


def _sha256_hex_b64(data: str | bytes) -> str:
    data = data.encode("utf-8") if isinstance(data, str) else data
    return base64.b64encode(hashlib.sha256(data).hexdigest().encode()).decode()


def signed_properties_xml(signing_time: str, cert_hash: str, issuer: str, serial: int) -> str:
    ds = 'xmlns:ds="http://www.w3.org/2000/09/xmldsig#"'
    return (
        '<xades:SignedProperties xmlns:xades="http://uri.etsi.org/01903/v1.3.2#" Id="xadesSignedProperties">'
        "<xades:SignedSignatureProperties>"
        f"<xades:SigningTime>{signing_time}</xades:SigningTime>"
        "<xades:SigningCertificate><xades:Cert><xades:CertDigest>"
        f'<ds:DigestMethod {ds} Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue {ds}>{cert_hash}</ds:DigestValue>"
        "</xades:CertDigest><xades:IssuerSerial>"
        f"<ds:X509IssuerName {ds}>{escape(issuer)}</ds:X509IssuerName>"
        f"<ds:X509SerialNumber {ds}>{serial}</ds:X509SerialNumber>"
        "</xades:IssuerSerial></xades:Cert></xades:SigningCertificate>"
        "</xades:SignedSignatureProperties></xades:SignedProperties>"
    )


def ubl_extensions_xml(inv_hash: str, signature_b64: str, cert_b64: str, signed_props: str,
                       signed_props_hash: str) -> str:
    # Inside QualifyingProperties the xades namespace is already declared by the parent.
    inner_props = signed_props.replace(' xmlns:xades="http://uri.etsi.org/01903/v1.3.2#"', "", 1)
    return (
        "<ext:UBLExtensions><ext:UBLExtension>"
        "<ext:ExtensionURI>urn:oasis:names:specification:ubl:dsig:enveloped:xades</ext:ExtensionURI>"
        "<ext:ExtensionContent>"
        '<sig:UBLDocumentSignatures xmlns:sig="urn:oasis:names:specification:ubl:schema:xsd:CommonSignatureComponents-2"'
        ' xmlns:sac="urn:oasis:names:specification:ubl:schema:xsd:SignatureAggregateComponents-2"'
        ' xmlns:sbc="urn:oasis:names:specification:ubl:schema:xsd:SignatureBasicComponents-2">'
        "<sac:SignatureInformation><cbc:ID>urn:oasis:names:specification:ubl:signature:1</cbc:ID>"
        "<sbc:ReferencedSignatureID>urn:oasis:names:specification:ubl:signature:Invoice</sbc:ReferencedSignatureID>"
        '<ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#" Id="signature">'
        "<ds:SignedInfo>"
        '<ds:CanonicalizationMethod Algorithm="http://www.w3.org/2006/12/xml-c14n11"/>'
        '<ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256"/>'
        '<ds:Reference Id="invoiceSignedData" URI=""><ds:Transforms>'
        '<ds:Transform Algorithm="http://www.w3.org/TR/1999/REC-xpath-19991116">'
        "<ds:XPath>not(//ancestor-or-self::ext:UBLExtensions)</ds:XPath></ds:Transform>"
        '<ds:Transform Algorithm="http://www.w3.org/TR/1999/REC-xpath-19991116">'
        "<ds:XPath>not(//ancestor-or-self::cac:Signature)</ds:XPath></ds:Transform>"
        '<ds:Transform Algorithm="http://www.w3.org/TR/1999/REC-xpath-19991116">'
        "<ds:XPath>not(//ancestor-or-self::cac:AdditionalDocumentReference[cbc:ID='QR'])</ds:XPath></ds:Transform>"
        '<ds:Transform Algorithm="http://www.w3.org/2006/12/xml-c14n11"/>'
        "</ds:Transforms>"
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue>{inv_hash}</ds:DigestValue></ds:Reference>"
        '<ds:Reference Type="http://www.w3.org/2000/09/xmldsig#SignatureProperties" URI="#xadesSignedProperties">'
        '<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>'
        f"<ds:DigestValue>{signed_props_hash}</ds:DigestValue></ds:Reference>"
        "</ds:SignedInfo>"
        f"<ds:SignatureValue>{signature_b64}</ds:SignatureValue>"
        f"<ds:KeyInfo><ds:X509Data><ds:X509Certificate>{cert_b64}</ds:X509Certificate></ds:X509Data></ds:KeyInfo>"
        '<ds:Object><xades:QualifyingProperties xmlns:xades="http://uri.etsi.org/01903/v1.3.2#" Target="signature">'
        f"{inner_props}"
        "</xades:QualifyingProperties></ds:Object>"
        "</ds:Signature></sac:SignatureInformation></sig:UBLDocumentSignatures>"
        "</ext:ExtensionContent></ext:UBLExtension></ext:UBLExtensions>"
    )


@dataclass
class SignedDoc:
    xml: str
    invoice_hash: str
    signature: str
    qr: str


def sign(doc: Doc, seller: Seller, creds: Credentials, signing_time: datetime | None = None) -> SignedDoc:
    """Produce the signed Phase 2 XML (hash, ECDSA signature, XAdES, QR tags 1-9)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    cert, key = _load(creds)
    inv_hash = invoice_hash(build_xml(doc, seller))
    signature = base64.b64encode(
        key.sign(base64.b64decode(inv_hash), ec.ECDSA(hashes.SHA256()))).decode()

    issuer = ", ".join(attr.rfc4514_string() for attr in reversed(cert.issuer.rdns))
    signing_time = (signing_time or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S")
    props = signed_properties_xml(signing_time, _sha256_hex_b64(creds.certificate_b64), issuer,
                                  cert.serial_number)
    props_hash = _sha256_hex_b64(props)
    pub_der = cert.public_key().public_bytes(serialization.Encoding.DER,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)
    qr = qr_payload(seller.name, seller.vat, doc.issued, doc.grand_total, doc.tax_total,
                    inv_hash, signature, pub_der, cert.signature)
    ext = ubl_extensions_xml(inv_hash, signature, creds.certificate_b64, props, props_hash)
    xml = build_xml(doc, seller, qr=qr, ubl_extensions=ext)
    return SignedDoc(xml, inv_hash, signature, qr)


def verify(signed_xml: str, certificate_b64: str) -> bool:
    """Self-check: hash matches the document and the ECDSA signature verifies."""
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from lxml import etree

    root = etree.fromstring(signed_xml.encode())
    dsns = {"ds": "http://www.w3.org/2000/09/xmldsig#"}
    digest = root.xpath("//ds:Reference[@Id='invoiceSignedData']/ds:DigestValue/text()", namespaces=dsns)[0]
    sig = root.xpath("//ds:SignatureValue/text()", namespaces=dsns)[0]
    if digest != invoice_hash(signed_xml):
        return False
    cert = x509.load_der_x509_certificate(base64.b64decode(certificate_b64))
    try:
        cert.public_key().verify(base64.b64decode(sig), base64.b64decode(digest), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True


class FatooraClient:  # kept for backwards compatibility; see fatoora.py
    def __init__(self, *a, **k):
        from .fatoora import FatooraAPI

        self._api = FatooraAPI(*a, **k)

    def __getattr__(self, name):
        return getattr(self._api, name)
