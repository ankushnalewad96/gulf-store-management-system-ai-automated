"""Products, stock movements and low-stock alerts."""

import sqlite3

from . import ServiceError
from .audit import log
from .auth import User, require

EDITABLE = ("name", "name_local", "barcode", "sku", "hsn", "unit", "price", "cost",
            "tax_rate_bp", "reorder_level", "supplier_id", "active")


def add_product(conn, name: str, price: int, *, actor: User | None = None, stock: float = 0,
                **fields) -> int:
    require(actor, "edit_products")
    if not name.strip():
        raise ServiceError("Product name is required.")
    if price < 0:
        raise ServiceError("Price cannot be negative.")
    data = {k: v for k, v in fields.items() if k in EDITABLE}
    if data.get("barcode") == "":
        data["barcode"] = None
    cols = ["name", "price", *data.keys()]
    vals = [name.strip(), price, *data.values()]
    try:
        cur = conn.execute(
            f"INSERT INTO products({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", vals
        )
    except sqlite3.IntegrityError:
        raise ServiceError("Another product already has this barcode.") from None
    pid = cur.lastrowid
    if stock:
        _move(conn, pid, stock, "opening", None, actor)
    log(conn, actor.id if actor else None, "product_add", name)
    conn.commit()
    return pid


def update_product(conn, product_id: int, *, actor: User | None = None, **fields) -> None:
    require(actor, "edit_products")
    data = {k: v for k, v in fields.items() if k in EDITABLE}
    if not data:
        return
    if data.get("barcode") == "":
        data["barcode"] = None
    sets = ", ".join(f"{k} = ?" for k in data)
    try:
        conn.execute(f"UPDATE products SET {sets} WHERE id = ?", (*data.values(), product_id))
    except sqlite3.IntegrityError:
        raise ServiceError("Another product already has this barcode.") from None
    log(conn, actor.id if actor else None, "product_edit", f"{product_id}: {sorted(data)}")
    conn.commit()


def get(conn, product_id: int):
    row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if row is None:
        raise ServiceError("Product not found.")
    return row


def by_barcode(conn, barcode: str):
    return conn.execute(
        "SELECT * FROM products WHERE barcode = ? AND active = 1", (barcode.strip(),)
    ).fetchone()


def search(conn, text: str = "", limit: int = 50):
    like = f"%{text.strip()}%"
    return conn.execute(
        "SELECT * FROM products WHERE active = 1 AND "
        "(name LIKE ? OR name_local LIKE ? OR barcode = ? OR sku = ?) "
        "ORDER BY name LIMIT ?",
        (like, like, text.strip(), text.strip(), limit),
    ).fetchall()


def all_active(conn):
    return conn.execute("SELECT * FROM products WHERE active = 1 ORDER BY name").fetchall()


def low_stock(conn):
    return conn.execute(
        "SELECT * FROM products WHERE active = 1 AND reorder_level > 0 AND stock <= reorder_level "
        "ORDER BY stock - reorder_level"
    ).fetchall()


def adjust_stock(conn, product_id: int, qty: float, note: str = "", *, actor: User | None = None):
    """Manual correction (damage, count mismatch). qty may be negative."""
    require(actor, "adjust_stock")
    get(conn, product_id)
    _move(conn, product_id, qty, "adjust", None, actor)
    log(conn, actor.id if actor else None, "stock_adjust", f"{product_id}: {qty:+g} {note}")
    conn.commit()


def _move(conn, product_id: int, qty: float, reason: str, ref_id, actor: User | None):
    """Record a stock movement. Does NOT commit (callers run inside a transaction)."""
    conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (qty, product_id))
    conn.execute(
        "INSERT INTO stock_moves(product_id, qty, reason, ref_id, user_id) VALUES(?,?,?,?,?)",
        (product_id, qty, reason, ref_id, actor.id if actor else None),
    )
