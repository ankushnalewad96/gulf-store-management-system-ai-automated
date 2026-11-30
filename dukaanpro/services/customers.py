"""Customers and the udhaar (credit) ledger."""

from . import ServiceError
from .audit import log
from .auth import User, require


def add_customer(conn, name: str, phone: str = "", *, actor: User | None = None,
                 tax_id: str = "", address: str = "", credit_limit: int = 0) -> int:
    require(actor, "customers")
    if not name.strip():
        raise ServiceError("Customer name is required.")
    cur = conn.execute(
        "INSERT INTO customers(name, phone, tax_id, address, credit_limit) VALUES(?,?,?,?,?)",
        (name.strip(), phone.strip(), tax_id.strip(), address.strip(), credit_limit),
    )
    log(conn, actor.id if actor else None, "customer_add", name)
    conn.commit()
    return cur.lastrowid


def get(conn, customer_id: int):
    row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if row is None:
        raise ServiceError("Customer not found.")
    return row


def search(conn, text: str = "", limit: int = 50):
    like = f"%{text.strip()}%"
    return conn.execute(
        "SELECT c.*, COALESCE((SELECT SUM(amount) FROM ledger l WHERE l.customer_id = c.id), 0) "
        "AS balance FROM customers c WHERE c.name LIKE ? OR c.phone LIKE ? ORDER BY c.name LIMIT ?",
        (like, like, limit),
    ).fetchall()


def balance(conn, customer_id: int) -> int:
    """Amount the customer owes the shop (minor units). Negative = advance paid."""
    return conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE customer_id = ?", (customer_id,)
    ).fetchone()[0]


def statement(conn, customer_id: int):
    return conn.execute(
        "SELECT l.created_at, l.kind, l.amount, l.note, i.number AS invoice_no FROM ledger l "
        "LEFT JOIN invoices i ON i.id = l.invoice_id WHERE l.customer_id = ? ORDER BY l.id",
        (customer_id,),
    ).fetchall()


def record_payment(conn, customer_id: int, amount: int, note: str = "", *,
                   actor: User | None = None) -> None:
    require(actor, "collect_payment")
    if amount <= 0:
        raise ServiceError("Payment amount must be more than zero.")
    get(conn, customer_id)
    conn.execute(
        "INSERT INTO ledger(customer_id, amount, kind, note, user_id) VALUES(?,?,?,?,?)",
        (customer_id, -amount, "payment", note, actor.id if actor else None),
    )
    log(conn, actor.id if actor else None, "payment", f"customer {customer_id}: {amount}")
    conn.commit()


def debtors(conn, min_balance: int = 1):
    """Customers who owe money, biggest first - used for WhatsApp reminders."""
    return conn.execute(
        "SELECT c.*, SUM(l.amount) AS balance, MAX(l.created_at) AS last_activity "
        "FROM customers c JOIN ledger l ON l.customer_id = c.id "
        "GROUP BY c.id HAVING balance >= ? ORDER BY balance DESC",
        (min_balance,),
    ).fetchall()


def _add_credit_sale(conn, customer_id: int, amount: int, invoice_id: int, actor: User | None):
    """Called by billing inside its transaction. Enforces the credit limit."""
    cust = get(conn, customer_id)
    if cust["credit_limit"] > 0 and balance(conn, customer_id) + amount > cust["credit_limit"]:
        raise ServiceError(f"{cust['name']} would go over their credit limit.")
    conn.execute(
        "INSERT INTO ledger(customer_id, amount, kind, invoice_id, user_id) VALUES(?,?,?,?,?)",
        (customer_id, amount, "credit_sale", invoice_id, actor.id if actor else None),
    )
