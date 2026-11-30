"""Suppliers and purchase entries (stock in)."""

from . import ServiceError
from .audit import log
from .auth import User, require
from .products import _move, get as get_product


def add_supplier(conn, name: str, phone: str = "", tax_id: str = "", address: str = "",
                 *, actor: User | None = None) -> int:
    require(actor, "purchases")
    if not name.strip():
        raise ServiceError("Supplier name is required.")
    cur = conn.execute(
        "INSERT INTO suppliers(name, phone, tax_id, address) VALUES(?,?,?,?)",
        (name.strip(), phone, tax_id, address),
    )
    conn.commit()
    return cur.lastrowid


def suppliers(conn):
    return conn.execute("SELECT * FROM suppliers ORDER BY name").fetchall()


def record_purchase(conn, items: list[dict], supplier_id: int | None = None, bill_no: str = "",
                    *, actor: User | None = None, update_cost: bool = True) -> int:
    """items: [{"product_id": 1, "qty": 10, "cost": 4500}, ...] (cost per unit, minor units)."""
    require(actor, "purchases")
    if not items:
        raise ServiceError("Add at least one item.")
    with conn:
        total = 0
        cur = conn.execute(
            "INSERT INTO purchases(supplier_id, bill_no, user_id) VALUES(?,?,?)",
            (supplier_id, bill_no, actor.id if actor else None),
        )
        pid = cur.lastrowid
        for it in items:
            qty, cost = float(it["qty"]), int(it["cost"])
            if qty <= 0 or cost < 0:
                raise ServiceError("Quantity must be positive and cost cannot be negative.")
            get_product(conn, it["product_id"])
            conn.execute(
                "INSERT INTO purchase_items(purchase_id, product_id, qty, cost) VALUES(?,?,?,?)",
                (pid, it["product_id"], qty, cost),
            )
            _move(conn, it["product_id"], qty, "purchase", pid, actor)
            if update_cost:
                conn.execute("UPDATE products SET cost = ? WHERE id = ?", (cost, it["product_id"]))
            if supplier_id:
                conn.execute(
                    "UPDATE products SET supplier_id = COALESCE(supplier_id, ?) WHERE id = ?",
                    (supplier_id, it["product_id"]),
                )
            total += round(qty * cost)
        conn.execute("UPDATE purchases SET total = ? WHERE id = ?", (total, pid))
        log(conn, actor.id if actor else None, "purchase", f"#{pid} {bill_no} total={total}")
    return pid
