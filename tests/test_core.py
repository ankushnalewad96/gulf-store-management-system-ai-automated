import pytest

from dukaanpro.money import fmt, split_tax, to_minor
from dukaanpro.services import ServiceError, auth, billing, customers, products, purchases, reports
from dukaanpro.settings import Settings


def test_money_helpers():
    assert to_minor("12.50") == 1250
    assert to_minor(0.1 + 0.2) == 30
    assert fmt(123456, "INR") == "₹1,234.56"
    assert split_tax(11800, 1800, inclusive=True) == (10000, 1800)
    assert split_tax(10000, 1800, inclusive=False) == (10000, 1800)
    assert split_tax(500, 0, inclusive=True) == (500, 0)


def test_login_and_permissions(conn, owner, cashier):
    assert auth.login(conn, "OWNER", "secret1").role == "owner"
    with pytest.raises(ServiceError):
        auth.login(conn, "owner", "wrong")
    assert cashier.can("bill") and not cashier.can("void_invoice")
    with pytest.raises(ServiceError):
        products.add_product(conn, "X", 100, actor=cashier)


def test_checkout_reduces_stock_and_computes_tax(conn, owner, stocked):
    cart = billing.Cart()
    cart.add(products.get(conn, stocked["sugar"]), 2)
    cart.add(products.get(conn, stocked["soap"]), 1)
    inv = billing.checkout(conn, cart, paid=20000, actor=owner)
    assert inv["grand_total"] == 2 * 4800 + 4000
    assert inv["change"] == 20000 - 13600
    assert inv["subtotal"] + inv["tax_total"] == inv["grand_total"]
    assert products.get(conn, stocked["sugar"])["stock"] == 48
    assert inv["number"] == "INV-000001"
    assert billing.checkout(conn, cart, paid=13600, actor=owner)["number"] == "INV-000002"


def test_discount_shared_across_lines(conn, owner, stocked):
    cart = billing.Cart(discount=1000)
    cart.add(products.get(conn, stocked["sugar"]), 1)
    cart.add(products.get(conn, stocked["soap"]), 1)
    calc = billing.compute(cart, prices_include_tax=True)
    assert calc["grand_total"] == 4800 + 4000 - 1000
    assert sum(i["total"] for i in calc["items"]) == calc["grand_total"]


def test_udhaar_credit_flow_and_void(conn, owner, cashier, stocked):
    cid = customers.add_customer(conn, "Sunita", "9876543210", actor=cashier)
    cart = billing.Cart(customer_id=cid)
    cart.add(products.get(conn, stocked["butter"]), 2)
    inv = billing.checkout(conn, cart, paid=4000, actor=cashier)
    assert inv["due"] == 12400 - 4000
    assert customers.balance(conn, cid) == 8400
    customers.record_payment(conn, cid, 3000, actor=cashier)
    assert customers.balance(conn, cid) == 5400
    assert [d["name"] for d in customers.debtors(conn)] == ["Sunita"]

    with pytest.raises(ServiceError):
        billing.void_invoice(conn, inv["id"], "mistake", actor=cashier)
    billing.void_invoice(conn, inv["id"], "mistake", actor=owner)
    assert customers.balance(conn, cid) == -3000  # payment stays as advance
    assert products.get(conn, stocked["butter"])["stock"] == 20


def test_credit_needs_customer_and_respects_limit(conn, owner, stocked):
    cart = billing.Cart()
    cart.add(products.get(conn, stocked["sugar"]), 1)
    with pytest.raises(ServiceError):
        billing.checkout(conn, cart, paid=0, actor=owner)
    cid = customers.add_customer(conn, "Raju", credit_limit=1000, actor=owner)
    cart.customer_id = cid
    with pytest.raises(ServiceError):
        billing.checkout(conn, cart, paid=0, actor=owner)
    assert products.get(conn, stocked["sugar"])["stock"] == 50  # rolled back


def test_negative_stock_block(conn, owner, stocked):
    Settings(conn).set("allow_negative_stock", False)
    cart = billing.Cart()
    cart.add(products.get(conn, stocked["soap"]), 6)
    with pytest.raises(ServiceError):
        billing.checkout(conn, cart, paid=99999, actor=owner)


def test_purchase_adds_stock_and_low_stock(conn, owner, stocked):
    assert [p["name"] for p in products.low_stock(conn)] == ["Lux Soap"]
    sid = purchases.add_supplier(conn, "HUL Distributor", actor=owner)
    purchases.record_purchase(conn, [{"product_id": stocked["soap"], "qty": 20, "cost": 3100}],
                              sid, "B-11", actor=owner)
    p = products.get(conn, stocked["soap"])
    assert p["stock"] == 25 and p["cost"] == 3100 and p["supplier_id"] == sid
    assert products.low_stock(conn) == []


def test_reports(conn, owner, stocked):
    from datetime import date
    cart = billing.Cart()
    cart.add(products.get(conn, stocked["sugar"]), 3)
    billing.checkout(conn, cart, paid=14400, payment_mode="upi", actor=owner)
    s = reports.sales_summary(conn, date.today())
    assert s["bills"] == 1 and s["sales"] == 14400 and s["by_mode"] == {"upi": 14400}
    assert s["profit"] == s["sales"] - s["tax"] - 3 * 4200
    assert reports.top_products(conn, date.today())[0]["name"] == "Sugar 1kg"
    assert reports.sales_by_day(conn, 7)[-1]["sales"] == 14400


def test_duplicate_barcode(conn, owner, stocked):
    with pytest.raises(ServiceError):
        products.add_product(conn, "Dup", 100, barcode="890100000001", actor=owner)
    assert products.by_barcode(conn, "890100000002")["name"] == "Amul Butter 100g"
