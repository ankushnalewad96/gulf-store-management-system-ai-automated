"""Cart, tax calculation and invoice creation."""

import uuid as uuidlib
from dataclasses import dataclass, field
from datetime import datetime

from ..compliance import zatca
from ..money import round_div, split_tax
from ..settings import Settings
from . import ServiceError
from .audit import log
from .auth import User, require
from .customers import _add_credit_sale
from .products import _move, get as get_product

PAYMENT_MODES = ("cash", "card", "upi", "credit", "mixed")


@dataclass
class CartLine:
    product_id: int
    name: str
    qty: float
    unit_price: int          # minor units, as entered (incl. or excl. tax per settings)
    tax_rate_bp: int
    hsn: str = ""
    cost: int = 0


@dataclass
class Cart:
    lines: list[CartLine] = field(default_factory=list)
    discount: int = 0
    customer_id: int | None = None

    def add(self, product, qty: float = 1, unit_price: int | None = None) -> CartLine:
        """Add a product row (sqlite Row or dict). Merges with an existing line."""
        if qty <= 0:
            raise ServiceError("Quantity must be more than zero.")
        price = product["price"] if unit_price is None else unit_price
        for line in self.lines:
            if line.product_id == product["id"] and line.unit_price == price:
                line.qty += qty
                return line
        line = CartLine(product["id"], product["name"], qty, price, product["tax_rate_bp"],
                        product["hsn"], product["cost"])
        self.lines.append(line)
        return line

    def set_qty(self, index: int, qty: float) -> None:
        if qty <= 0:
            self.lines.pop(index)
        else:
            self.lines[index].qty = qty

    def remove(self, index: int) -> None:
        self.lines.pop(index)

    def clear(self) -> None:
        self.lines.clear()
        self.discount = 0
        self.customer_id = None


def compute(cart: Cart, prices_include_tax: bool) -> dict:
    """Work out per-line taxable value, tax and totals.

    The invoice-level discount is shared across lines in proportion to their value
    (so tax is charged on the discounted price, as GST/VAT rules require).
    """
    gross = [round(l.qty * l.unit_price) for l in cart.lines]
    total_gross = sum(gross)
    discount = min(max(cart.discount, 0), total_gross)
    shares, given = [], 0
    for i, g in enumerate(gross):
        if i == len(gross) - 1:
            share = discount - given
        else:
            share = round_div(discount * g, total_gross) if total_gross else 0
        shares.append(share)
        given += share

    items, subtotal, tax_total, grand = [], 0, 0, 0
    for line, g, d in zip(cart.lines, gross, shares):
        taxable, tax = split_tax(g - d, line.tax_rate_bp, prices_include_tax)
        total = taxable + tax
        items.append({
            "product_id": line.product_id, "name": line.name, "hsn": line.hsn,
            "qty": line.qty, "unit_price": line.unit_price, "taxable": taxable,
            "tax_rate_bp": line.tax_rate_bp, "tax": tax, "total": total,
            "cost": round(line.cost * line.qty),
        })
        subtotal += taxable
        tax_total += tax
        grand += total
    return {"items": items, "subtotal": subtotal, "tax_total": tax_total,
            "discount": discount, "grand_total": grand}


def checkout(conn, cart: Cart, *, paid: int, payment_mode: str = "cash",
             actor: User | None = None, now: datetime | None = None) -> dict:
    """Save the invoice, reduce stock, record credit. Returns the invoice dict.

    paid: amount received now. If less than the total, the rest goes on the
    customer's udhaar (credit) account - a customer must be selected for that.
    """
    require(actor, "bill")
    if not cart.lines:
        raise ServiceError("The bill is empty.")
    if payment_mode not in PAYMENT_MODES:
        raise ServiceError(f"Unknown payment mode: {payment_mode}")
    settings = Settings(conn)
    calc = compute(cart, bool(settings.get("prices_include_tax")))
    grand = calc["grand_total"]
    if paid < 0:
        raise ServiceError("Paid amount cannot be negative.")
    applied = min(paid, grand)
    due = grand - applied
    if due > 0 and not cart.customer_id:
        raise ServiceError("Select a customer to put the balance on credit (udhaar).")
    change = max(paid - grand, 0)
    now = now or datetime.now().replace(microsecond=0)
    allow_negative = bool(settings.get("allow_negative_stock", True))

    with conn:
        for it in calc["items"]:
            p = get_product(conn, it["product_id"])
            if not allow_negative and p["stock"] < it["qty"]:
                raise ServiceError(f"Not enough stock for {p['name']} (have {p['stock']:g}).")
        number = settings.next_invoice_number()
        inv_uuid = str(uuidlib.uuid4())
        mode = "credit" if applied == 0 and due > 0 else ("mixed" if due > 0 else payment_mode)
        cur = conn.execute(
            "INSERT INTO invoices(number, uuid, customer_id, subtotal, tax_total, discount, "
            "grand_total, paid, payment_mode, user_id, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (number, inv_uuid, cart.customer_id, calc["subtotal"], calc["tax_total"],
             calc["discount"], grand, applied, mode, actor.id if actor else None,
             now.strftime("%Y-%m-%d %H:%M:%S")),
        )
        inv_id = cur.lastrowid
        for it in calc["items"]:
            conn.execute(
                "INSERT INTO invoice_items(invoice_id, product_id, name, hsn, qty, unit_price, "
                "taxable, tax_rate_bp, tax, total, cost) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (inv_id, it["product_id"], it["name"], it["hsn"], it["qty"], it["unit_price"],
                 it["taxable"], it["tax_rate_bp"], it["tax"], it["total"], it["cost"]),
            )
            _move(conn, it["product_id"], -it["qty"], "sale", inv_id, actor)
        if due > 0:
            _add_credit_sale(conn, cart.customer_id, due, inv_id, actor)

        invoice = {"id": inv_id, "number": number, "uuid": inv_uuid, "created_at": now,
                   "customer_id": cart.customer_id, "paid": applied, "due": due,
                   "change": change, "payment_mode": mode, **calc}
        if settings.get("country") == "SA":
            _apply_zatca(conn, settings, invoice)
        log(conn, actor.id if actor else None, "invoice", f"{number} total={grand}")
    return invoice


def _apply_zatca(conn, settings: Settings, invoice: dict) -> None:
    prev = conn.execute(
        "SELECT invoice_hash FROM invoices WHERE id < ? AND invoice_hash != '' "
        "ORDER BY id DESC LIMIT 1", (invoice["id"],)
    ).fetchone()
    pih = prev["invoice_hash"] if prev else zatca.FIRST_PIH
    seller = {"name": settings.get("shop_name"), "vat": settings.get("shop_tax_id"),
              "address": settings.get("shop_address"), "city": settings.get("shop_city", ""),
              "postal_code": settings.get("shop_postal_code", ""), "crn": settings.get("shop_crn", "")}
    xml = zatca.build_ubl_xml(invoice=invoice, items=invoice["items"], seller=seller,
                              icv=invoice["id"], pih=pih)
    h = zatca.invoice_hash(xml)
    qr = zatca.qr_payload(seller["name"], seller["vat"], invoice["created_at"],
                          invoice["grand_total"], invoice["tax_total"])
    conn.execute("UPDATE invoices SET invoice_hash = ?, prev_hash = ?, qr_payload = ? WHERE id = ?",
                 (h, pih, qr, invoice["id"]))
    invoice.update(invoice_hash=h, prev_hash=pih, qr_payload=qr, xml=xml)


def void_invoice(conn, invoice_id: int, reason: str, *, actor: User | None = None) -> None:
    """Cancel a bill: puts stock back and reverses any credit. Cashiers cannot do this."""
    require(actor, "void_invoice")
    if not reason.strip():
        raise ServiceError("Give a reason for cancelling the bill.")
    with conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if inv is None:
            raise ServiceError("Bill not found.")
        if inv["status"] == "void":
            raise ServiceError("This bill is already cancelled.")
        for it in conn.execute("SELECT * FROM invoice_items WHERE invoice_id = ?", (invoice_id,)):
            if it["product_id"]:
                _move(conn, it["product_id"], it["qty"], "void", invoice_id, actor)
        credit = conn.execute(
            "SELECT COALESCE(SUM(amount),0) FROM ledger WHERE invoice_id = ? AND kind='credit_sale'",
            (invoice_id,),
        ).fetchone()[0]
        if credit and inv["customer_id"]:
            conn.execute(
                "INSERT INTO ledger(customer_id, amount, kind, invoice_id, note, user_id) "
                "VALUES(?,?,?,?,?,?)",
                (inv["customer_id"], -credit, "adjust", invoice_id, f"Bill cancelled: {reason}",
                 actor.id if actor else None),
            )
        conn.execute("UPDATE invoices SET status='void', void_reason=? WHERE id=?", (reason, invoice_id))
        log(conn, actor.id if actor else None, "invoice_void", f"{inv['number']}: {reason}")


def load_invoice(conn, invoice_id: int) -> dict:
    inv = conn.execute(
        "SELECT i.*, c.name AS customer_name, c.phone AS customer_phone, c.tax_id AS customer_tax_id "
        "FROM invoices i LEFT JOIN customers c ON c.id = i.customer_id WHERE i.id = ?",
        (invoice_id,),
    ).fetchone()
    if inv is None:
        raise ServiceError("Bill not found.")
    data = dict(inv)
    data["items"] = [dict(r) for r in conn.execute(
        "SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id", (invoice_id,))]
    data["due"] = data["grand_total"] - data["paid"]
    return data


def recent_invoices(conn, limit: int = 100, text: str = ""):
    like = f"%{text}%"
    return conn.execute(
        "SELECT i.id, i.number, i.created_at, i.grand_total, i.payment_mode, i.status, "
        "COALESCE(c.name, '') AS customer FROM invoices i LEFT JOIN customers c "
        "ON c.id = i.customer_id WHERE i.number LIKE ? OR COALESCE(c.name,'') LIKE ? "
        "ORDER BY i.id DESC LIMIT ?",
        (like, like, limit),
    ).fetchall()
