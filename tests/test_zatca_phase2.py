import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import NameOID
from lxml import etree

from dukaanpro import db
from dukaanpro.compliance import fatoora, zatca, zatca_csr
from dukaanpro.services import ServiceError, billing, products, zatca_service
from dukaanpro.settings import Settings


def _test_creds():
    """Self-signed secp256k1 certificate standing in for a ZATCA CSID."""
    key_pem = zatca_csr.new_private_key()
    key = serialization.load_pem_private_key(key_pem.encode(), None)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TSZEINVOICE-SubCA-1"),
                      x509.NameAttribute(NameOID.DOMAIN_COMPONENT, "extgazt")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1234567).not_valid_before(now).not_valid_after(now + timedelta(days=30))
            .sign(key, hashes.SHA256()))
    return zatca.Credentials(base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode(), key_pem)


SELLER = zatca.Seller("Al Noor Baqala", "310122393500003", "1010010000", "Prince Sultan St", "2322",
                      "Al Murabba", "Riyadh", "23333")


def _doc(type_code="388", ref=""):
    return zatca_service._sample_doc(1, type_code, zatca.FIRST_PIH, ref)


def test_sign_and_verify():
    creds = _test_creds()
    doc = _doc()
    signed = zatca.sign(doc, SELLER, creds)
    _doc_same_uuid = lambda _s: doc  # noqa: E731
    assert zatca.verify(signed.xml, creds.certificate_b64)
    root = etree.fromstring(signed.xml.encode())  # well-formed
    assert root.tag.endswith("Invoice")
    # Hash ignores signature/QR, so it equals the unsigned document's hash.
    assert signed.invoice_hash == zatca.invoice_hash(zatca.build_xml(_doc_same_uuid(signed), SELLER))
    qr = zatca.decode_qr(signed.qr)
    assert qr[6] == signed.invoice_hash and qr[7] == signed.signature
    assert isinstance(qr[8], bytes) and isinstance(qr[9], bytes)
    tampered = signed.xml.replace("<cbc:PayableAmount currencyID=\"SAR\">23.00", "<cbc:PayableAmount currencyID=\"SAR\">2.00")
    assert tampered != signed.xml and not zatca.verify(tampered, creds.certificate_b64)


def test_hash_excludes_signature_parts():
    d = _doc()
    plain = zatca.build_xml(d, SELLER)
    with_qr = zatca.build_xml(d, SELLER, qr="QUJD", ubl_extensions="<ext:UBLExtensions/>")
    assert zatca.invoice_hash(plain) == zatca.invoice_hash(with_qr)


def test_credit_note_xml():
    xml = zatca.build_xml(_doc("381", "INV-1"), SELLER)
    assert "<cbc:InvoiceTypeCode name=\"0200000\">381</cbc:InvoiceTypeCode>" in xml
    assert "<cac:BillingReference>" in xml and "<cbc:InstructionNote>" in xml


def test_seller_validation():
    assert SELLER.problems() == []
    assert len(zatca.Seller("x", "123", "", "", "1", "", "", "1").problems()) >= 5


def test_csr_has_zatca_fields():
    egs = zatca_csr.EGSUnit("310122393500003", "Al Noor", "Main", "DukaanPro-1", "1-D|2-1|3-abc", "2322 Riyadh")
    csr_b64 = zatca_csr.build_csr(egs, zatca_csr.new_private_key(), "sandbox")
    csr = x509.load_pem_x509_csr(base64.b64decode(csr_b64))
    assert csr.is_signature_valid
    tmpl = csr.extensions.get_extension_for_oid(zatca_csr.TEMPLATE_OID).value.value
    assert tmpl.endswith(b"TSTZATCA-Code-Signing")
    san = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    d = san.get_values_for_type(x509.DirectoryName)[0]
    assert d.get_attributes_for_oid(NameOID.USER_ID)[0].value == "310122393500003"


def _setup_shop(conn, creds=None):
    s = Settings(conn)
    s.apply_country("SA")
    for k, v in (("shop_name", SELLER.name), ("shop_tax_id", SELLER.vat), ("shop_crn", SELLER.crn),
                 ("shop_street", SELLER.street), ("shop_building_no", SELLER.building_no),
                 ("shop_district", SELLER.district), ("shop_city", SELLER.city),
                 ("shop_postal_code", SELLER.postal_code)):
        s.set(k, v)
    if creds:
        s.set("zatca_phase", 2)
        s.set("zatca_cert", creds.certificate_b64)
        s.set("zatca_private_key", creds.private_key_pem)
    return s


class FakeAPI:
    def __init__(self, *a, **k):
        self.reported = []

    def report(self, xml, h, uuid):
        assert zatca.invoice_hash(xml) == h
        self.reported.append(uuid)
        return {"reportingStatus": "REPORTED", "validationResults": {"warningMessages": []}}


def test_phase2_checkout_void_and_report(conn, owner):
    creds = _test_creds()
    s = _setup_shop(conn, creds)
    pid = products.add_product(conn, "Milk 1L", 650, tax_rate_bp=1500, stock=10, actor=owner)
    cart = billing.Cart()
    cart.add(products.get(conn, pid), 2)
    inv = billing.checkout(conn, cart, paid=1300, actor=owner)
    assert inv["zatca_status"] == "pending" and zatca.verify(inv["xml"], creds.certificate_b64)
    billing.void_invoice(conn, inv["id"], "Customer returned", actor=owner)
    cn = conn.execute("SELECT * FROM invoices WHERE doc_type='381'").fetchone()
    assert cn["ref_invoice_id"] == inv["id"] and cn["prev_hash"] == inv["invoice_hash"]
    assert cn["status"] == "issued" and "<cbc:InstructionNote>Customer returned" in cn["signed_xml"]
    api = FakeAPI()
    assert zatca_service.report_pending(conn, s, api) == {"sent": 2, "failed": 0, "message": ""}
    assert zatca_service.pending_count(conn) == 0
    with pytest.raises(ServiceError):
        billing.void_invoice(conn, cn["id"], "x", actor=owner)


def test_report_offline_keeps_pending(conn, owner):
    s = _setup_shop(conn, _test_creds())
    pid = products.add_product(conn, "Bread", 250, tax_rate_bp=1500, actor=owner)
    cart = billing.Cart()
    cart.add(products.get(conn, pid))
    billing.checkout(conn, cart, paid=250, actor=owner)

    class Offline:
        def report(self, *a):
            raise fatoora.FatooraError("Cannot reach ZATCA")
    assert zatca_service.report_pending(conn, s, Offline())["sent"] == 0
    assert zatca_service.pending_count(conn) == 1


def test_onboarding_flow(conn):
    s = _setup_shop(conn)
    creds = _test_creds()
    token = base64.b64encode(creds.certificate_b64.encode()).decode()
    calls = []

    class API:
        def __init__(self, env, tok="", sec=""):
            self.tok = tok

        def compliance_csid(self, csr, otp):
            calls.append(("csid", otp))
            return {"binarySecurityToken": token, "secret": "s", "requestID": 99}

        def compliance_check(self, xml, h, uuid):
            calls.append(("check", h))
            return {"reportingStatus": "REPORTED", "validationResults": {}}

        def production_csid(self, rid):
            calls.append(("prod", rid))
            return {"binarySecurityToken": token, "secret": "ps"}

    # The onboarding generates its own key; swap in our test key so the fake cert matches.
    import dukaanpro.services.zatca_service as zs
    orig = zs.zatca_csr.new_private_key
    zs.zatca_csr.new_private_key = lambda: creds.private_key_pem
    try:
        zatca_service.onboard(s, "123345", "sandbox", api_factory=API, log=lambda m: None)
    finally:
        zs.zatca_csr.new_private_key = orig
    assert [c[0] for c in calls] == ["csid", "check", "check", "check", "prod"]
    assert zatca_service.phase2_active(s) and s.get("zatca_secret") == "ps"


def test_onboarding_needs_address(conn):
    s = Settings(conn)
    s.apply_country("SA")
    with pytest.raises(ServiceError):
        zatca_service.onboard(s, "123345", api_factory=None, log=lambda m: None)


def test_status_helpers():
    assert fatoora.status_of({"reportingStatus": "REPORTED", "validationResults": {}}) == "reported"
    assert fatoora.status_of({"validationResults": {"errorMessages": [{"code": "x"}]}}) == "rejected"
    r = {"validationResults": {"warningMessages": [{"code": "BR-KSA-08", "message": "m"}]},
         "reportingStatus": "REPORTED"}
    assert fatoora.status_of(r) == "warning" and "BR-KSA-08" in fatoora.summarize(r)


def test_migration_from_v1(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    v1 = db.SCHEMA.replace("CHECK (status IN ('final', 'void', 'issued'))", "CHECK (status IN ('final', 'void'))")
    for col in ("doc_type", "ref_invoice_id", "signed_xml", "zatca_status", "zatca_response"):
        v1 = "\n".join(l for l in v1.splitlines() if not l.strip().startswith(col))
    old.executescript(v1)
    old.execute("INSERT INTO invoices(number, uuid, subtotal, tax_total, grand_total) VALUES('A','u',1,0,1)")
    old.execute("INSERT INTO invoice_items(invoice_id, name, qty, unit_price, taxable, tax_rate_bp, tax, total)"
                " VALUES(1,'x',1,1,1,0,0,1)")
    old.execute("PRAGMA user_version = 1")
    old.commit()
    old.close()
    conn = db.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert conn.execute("SELECT doc_type FROM invoices").fetchone()[0] == "388"
    conn.execute("UPDATE invoices SET status='issued'")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
