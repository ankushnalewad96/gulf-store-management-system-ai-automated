from datetime import date, datetime
from xml.dom import minidom

from dukaanpro import backup, invoice_render, licensing, whatsapp
from dukaanpro.compliance import gst, uae_vat, zatca
from dukaanpro.services import billing, customers, products
from dukaanpro.settings import Settings


def test_gstin_validation():
    assert gst.valid_gstin("27AAPFU0939F1ZV")
    assert not gst.valid_gstin("27AAPFU0939F1ZX")
    assert gst.is_inter_state("27", "29AAPFU0939F1Z" + gst.gstin_checksum("29AAPFU0939F1Z"))
    assert not gst.is_inter_state("27", "")
    assert gst.split(901, False) == {"igst": 0, "cgst": 450, "sgst": 451}


def test_zatca_qr_roundtrip():
    payload = zatca.qr_payload("Bobs Records", "310122393500003", datetime(2022, 4, 25, 15, 30),
                               100000, 15000)
    assert zatca.decode_qr(payload) == {1: "Bobs Records", 2: "310122393500003",
                                        3: "2022-04-25T15:30:00", 4: "1000.00", 5: "150.00"}
    assert zatca.valid_vat_number("310122393500003")
    assert uae_vat.valid_trn("100123456700003")


def test_saudi_invoice_hash_chain(conn, owner):
    s = Settings(conn)
    s.apply_country("SA")
    s.set("shop_name", "بقالة النور")
    s.set("shop_tax_id", "310122393500003")
    pid = products.add_product(conn, "Milk 1L", 650, tax_rate_bp=1500, stock=10, actor=owner)
    cart = billing.Cart()
    cart.add(products.get(conn, pid), 2)
    a = billing.checkout(conn, cart, paid=1300, actor=owner)
    b = billing.checkout(conn, cart, paid=1300, actor=owner)
    assert a["prev_hash"] == zatca.FIRST_PIH
    assert b["prev_hash"] == a["invoice_hash"]
    minidom.parseString(a["xml"].encode())  # well-formed XML
    qr = zatca.decode_qr(a["qr_payload"])
    assert qr[1] == "بقالة النور" and qr[4] == "13.00" and qr[5] == "1.70"


def test_receipt_and_pdf(conn, owner, tmp_path):
    s = Settings(conn)
    s.set("shop_name", "Sharma Kirana")
    s.set("shop_tax_id", "27AAPFU0939F1ZV")
    s.set("shop_state_code", "27")
    s.set("upi_id", "sharma@upi")
    pid = products.add_product(conn, "Toor Dal 1kg", 15750, tax_rate_bp=500, hsn="0713", actor=owner)
    cid = customers.add_customer(conn, "Anil", "98765 43210", actor=owner)
    cart = billing.Cart(customer_id=cid)
    cart.add(products.get(conn, pid), 2)
    inv = billing.checkout(conn, cart, paid=10000, actor=owner)
    full = billing.load_invoice(conn, inv["id"])
    text = invoice_render.text_receipt(conn, full)
    assert "CGST 2.5%" in text and "SGST 2.5%" in text and "Balance (udhaar)" in text
    out = invoice_render.pdf(conn, full, tmp_path / "inv.pdf")
    assert out.read_bytes().startswith(b"%PDF")
    assert invoice_render._qr_content(full, s.all()).startswith("upi://pay?pa=sharma%40upi")
    msg = whatsapp.bill_message(conn, full)
    assert "Toor Dal" in msg
    assert whatsapp.link("098765 43210", "hi").startswith("https://wa.me/919876543210?text=hi")


def test_backup_and_prune(conn, owner, tmp_path):
    for _ in range(3):
        backup.backup_now(conn, tmp_path, keep=2)
    import time
    time.sleep(1.1)
    backup.backup_now(conn, tmp_path, keep=2)
    assert len(backup.list_backups(tmp_path)) == 2
    assert backup.due(None) and not backup.due(datetime.now().isoformat())


def test_license_keys():
    priv, pub = licensing.generate_keypair()
    key = licensing.sign_key(priv, {"n": "Sharma Kirana", "m": "ABC", "e": "2027-12-31", "p": "yearly"})
    ok = licensing.verify_key(key, pub, today=date(2027, 1, 1), this_machine="ABC")
    assert ok.valid and ok.customer == "Sharma Kirana"
    assert not licensing.verify_key(key, pub, today=date(2027, 1, 1), this_machine="XYZ").valid
    assert licensing.verify_key(key, pub, today=date(2028, 1, 1), this_machine="ABC").mode == "expired"
    tampered = key[:-3] + ("AAA" if key[-3:] != "AAA" else "BBB")
    assert not licensing.verify_key(tampered, pub, this_machine="ABC").valid


def test_trial(conn):
    s = Settings(conn)
    assert licensing.check(s, today=date(2026, 1, 1)).mode == "trial"
    assert licensing.check(s, today=date(2026, 1, 8)).days_left == 0
    assert licensing.check(s, today=date(2026, 1, 9)).mode == "expired"


def test_restore_backup(tmp_path, owner):
    from dukaanpro import db
    from dukaanpro.services import products as P
    live = tmp_path / "live.db"
    c = db.connect(live)
    P.add_product(c, "Kept", 100)
    snap = backup.backup_now(c, tmp_path / "bk")
    P.add_product(c, "Added later", 100)
    c.close()
    backup.restore(snap, live)
    c = db.connect(live)
    assert [p["name"] for p in P.all_active(c)] == ["Kept"]


def test_pdf_with_arabic(conn, owner, tmp_path):
    s = Settings(conn)
    s.apply_country("SA")
    s.set("shop_name_local", "بقالة النور")
    pid = products.add_product(conn, "حليب Milk", 650, tax_rate_bp=1500, actor=owner)
    cart = billing.Cart()
    cart.add(products.get(conn, pid))
    inv = billing.checkout(conn, cart, paid=650, actor=owner)
    out = invoice_render.pdf(conn, billing.load_invoice(conn, inv["id"]), tmp_path / "a.pdf", "thermal80")
    assert out.read_bytes().startswith(b"%PDF")
