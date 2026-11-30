import pytest

from dukaanpro import db
from dukaanpro.services import auth, products


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def owner(conn):
    uid = auth.create_user(conn, "owner", "secret1", "owner", "Shop Owner")
    return auth.User(uid, "owner", "Shop Owner", "owner")


@pytest.fixture
def cashier(conn, owner):
    uid = auth.create_user(conn, "ravi", "pass1234", "cashier", actor=owner)
    return auth.User(uid, "ravi", "", "cashier")


@pytest.fixture
def stocked(conn, owner):
    """A few products: prices in paise, GST inclusive."""
    ids = {
        "sugar": products.add_product(conn, "Sugar 1kg", 4800, actor=owner, stock=50, cost=4200,
                                      tax_rate_bp=500, hsn="1701", barcode="890100000001",
                                      reorder_level=10),
        "butter": products.add_product(conn, "Amul Butter 100g", 6200, actor=owner, stock=20,
                                       cost=5600, tax_rate_bp=500, hsn="0405", barcode="890100000002"),
        "soap": products.add_product(conn, "Lux Soap", 4000, actor=owner, stock=5, cost=3000,
                                     tax_rate_bp=1800, hsn="3401", reorder_level=8),
    }
    return ids
