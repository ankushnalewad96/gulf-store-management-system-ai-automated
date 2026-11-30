"""Sales, profit, tax and stock reports."""

from datetime import date, timedelta


def _range(start: date, end: date) -> tuple[str, str]:
    return f"{start:%Y-%m-%d} 00:00:00", f"{end:%Y-%m-%d} 23:59:59"


def sales_summary(conn, start: date, end: date | None = None) -> dict:
    a, b = _range(start, end or start)
    row = conn.execute(
        "SELECT COUNT(*) AS bills, COALESCE(SUM(grand_total),0) AS sales, "
        "COALESCE(SUM(tax_total),0) AS tax, COALESCE(SUM(discount),0) AS discount, "
        "COALESCE(SUM(paid),0) AS collected, COALESCE(SUM(grand_total - paid),0) AS on_credit "
        "FROM invoices WHERE status='final' AND created_at BETWEEN ? AND ?", (a, b)
    ).fetchone()
    profit = conn.execute(
        "SELECT COALESCE(SUM(ii.taxable - ii.cost),0) FROM invoice_items ii "
        "JOIN invoices i ON i.id = ii.invoice_id "
        "WHERE i.status='final' AND i.created_at BETWEEN ? AND ?", (a, b)
    ).fetchone()[0]
    by_mode = {r["payment_mode"]: r["total"] for r in conn.execute(
        "SELECT payment_mode, SUM(paid) AS total FROM invoices WHERE status='final' "
        "AND created_at BETWEEN ? AND ? GROUP BY payment_mode", (a, b))}
    return {**dict(row), "profit": profit, "by_mode": by_mode}


def top_products(conn, start: date, end: date | None = None, limit: int = 10, worst: bool = False):
    a, b = _range(start, end or start)
    order = "ASC" if worst else "DESC"
    return conn.execute(
        "SELECT ii.product_id, ii.name, SUM(ii.qty) AS qty, SUM(ii.total) AS revenue, "
        "SUM(ii.taxable - ii.cost) AS profit FROM invoice_items ii JOIN invoices i "
        "ON i.id = ii.invoice_id WHERE i.status='final' AND i.created_at BETWEEN ? AND ? "
        f"GROUP BY ii.product_id ORDER BY revenue {order} LIMIT ?", (a, b, limit)
    ).fetchall()


def sales_by_day(conn, days: int = 30, today: date | None = None):
    today = today or date.today()
    start = today - timedelta(days=days - 1)
    a, b = _range(start, today)
    rows = {r["d"]: r for r in conn.execute(
        "SELECT substr(created_at,1,10) AS d, COUNT(*) AS bills, SUM(grand_total) AS sales "
        "FROM invoices WHERE status='final' AND created_at BETWEEN ? AND ? GROUP BY d", (a, b))}
    out = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        r = rows.get(d)
        out.append({"date": d, "bills": r["bills"] if r else 0, "sales": r["sales"] if r else 0})
    return out


def tax_summary(conn, start: date, end: date):
    """Tax collected per rate - the base for GSTR-1 / VAT returns."""
    a, b = _range(start, end)
    return conn.execute(
        "SELECT ii.tax_rate_bp, SUM(ii.taxable) AS taxable, SUM(ii.tax) AS tax FROM invoice_items ii "
        "JOIN invoices i ON i.id = ii.invoice_id WHERE i.status='final' AND "
        "i.created_at BETWEEN ? AND ? GROUP BY ii.tax_rate_bp ORDER BY ii.tax_rate_bp", (a, b)
    ).fetchall()


def stock_value(conn) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS items, COALESCE(SUM(stock * cost),0) AS at_cost, "
        "COALESCE(SUM(stock * price),0) AS at_price FROM products WHERE active=1 AND stock > 0"
    ).fetchone()
    return {"items": row["items"], "at_cost": round(row["at_cost"]), "at_price": round(row["at_price"])}
