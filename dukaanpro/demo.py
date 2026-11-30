"""Fill the database with a demo Gulf grocery (baqala) and 30 days of sales.

    python -m dukaanpro --demo     (users: owner / owner123, cashier / cash123)
"""

import random
from datetime import datetime, timedelta

from . import db
from .services import auth, billing, customers, products, purchases
from .settings import Settings

ITEMS = [  # name, arabic, price (fils/halalas), cost, barcode, per-day demand
    ("Al Ain Water 1.5L", "مياه العين", 200, 120, "6291001000011", 18),
    ("Almarai Milk 1L", "حليب المراعي", 650, 520, "6281007000012", 14),
    ("Arabic Bread", "خبز عربي", 250, 170, "6291001000028", 22),
    ("Basmati Rice 5kg", "أرز بسمتي", 3900, 3300, "6291001000035", 3),
    ("Sunflower Oil 1.8L", "زيت دوار الشمس", 1650, 1380, "6291001000042", 2),
    ("Lipton Tea 100 bags", "شاي ليبتون", 1450, 1150, "6291001000059", 2),
    ("Eggs 30 pcs", "بيض", 1850, 1550, "6291001000066", 4),
    ("Indomie Noodles 5pk", "إندومي", 550, 420, "6291001000073", 6),
    ("Pepsi 330ml", "بيبسي", 150, 95, "6291001000080", 20),
    ("Tide Powder 2.5kg", "تايد", 2700, 2550, "6291001000097", 1),
    ("Dates 1kg", "تمر", 2500, 1600, "6291001000103", 0),
]


def seed(path=None, country: str = "AE", days: int = 30) -> None:
    conn = db.connect(path)
    s = Settings(conn)
    if not auth.has_users(conn):
        auth.create_user(conn, "owner", "owner123", "owner", "Owner")
        auth.create_user(conn, "cashier", "cash123", "cashier", "Cashier")
    s.apply_country(country)
    s.set("shop_name", "Al Noor Baqala")
    s.set("shop_name_local", "بقالة النور")
    s.set("shop_tax_id", "100123456700003" if country == "AE" else "310122393500003")
    tax = 500 if country == "AE" else 1500
    rnd = random.Random(7)
    ids = []
    for name, ar, price, cost, code, demand in ITEMS:
        pid = products.add_product(conn, name, price, name_local=ar, cost=cost, barcode=code,
                                   tax_rate_bp=tax, stock=demand * 12 + 15, reorder_level=demand * 2)
        ids.append((pid, demand))
    sup = purchases.add_supplier(conn, "Gulf Foods Trading", "0501234567")
    custs = [customers.add_customer(conn, n, ph, credit_limit=50000)
             for n, ph in (("Rashid", "0501112233"), ("Anil Kumar", "0559876543"), ("Fatima", "0524445566"))]
    start = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    for d in range(days):
        day = start + timedelta(days=d)
        for _ in range(rnd.randint(25, 40)):
            cart = billing.Cart()
            for pid, demand in rnd.sample(ids, rnd.randint(1, 4)):
                if demand and rnd.random() < 0.8:
                    cart.add(products.get(conn, pid), rnd.randint(1, 2))
            if not cart.lines:
                continue
            when = day + timedelta(minutes=rnd.randint(0, 13 * 60))
            on_credit = rnd.random() < 0.06
            if on_credit:
                cart.customer_id = rnd.choice(custs)
            total = billing.compute(cart, True)["grand_total"]
            if on_credit and customers.balance(conn, cart.customer_id) + total > 50000:
                customers.record_payment(conn, cart.customer_id, customers.balance(conn, cart.customer_id))
            billing.checkout(conn, cart, paid=0 if on_credit else total,
                             payment_mode=rnd.choice(["cash", "cash", "card"]), now=when)
        if d % 7 == 6:
            purchases.record_purchase(conn, [{"product_id": pid, "qty": demand * 6, "cost":
                                              products.get(conn, pid)["cost"]} for pid, demand in ids if demand],
                                      sup, f"GF-{d}")
    conn.close()
