"""Smart reorder: predict daily demand per product and when it will run out.

Uses exponentially weighted daily sales (recent days count more), so it adapts
to trends without needing lots of history. Works fully offline.
"""

import math
from datetime import date, timedelta


def daily_sales(conn, product_id: int, days: int = 28, today: date | None = None) -> list[float]:
    today = today or date.today()
    start = today - timedelta(days=days - 1)
    rows = {r["d"]: r["q"] for r in conn.execute(
        "SELECT substr(i.created_at,1,10) AS d, SUM(ii.qty) AS q FROM invoice_items ii "
        "JOIN invoices i ON i.id = ii.invoice_id WHERE ii.product_id = ? AND i.status='final' "
        "AND i.created_at >= ? GROUP BY d", (product_id, f"{start} 00:00:00"))}
    return [float(rows.get((start + timedelta(days=i)).isoformat(), 0)) for i in range(days)]


def ewma_rate(series: list[float], half_life: float = 7.0) -> float:
    """Exponentially weighted average units/day (latest day has the most weight)."""
    if not series:
        return 0.0
    alpha = 1 - 0.5 ** (1 / half_life)
    weights = [(1 - alpha) ** (len(series) - 1 - i) for i in range(len(series))]
    return sum(w * x for w, x in zip(weights, series)) / sum(weights)


def first_sale_date(conn, product_id: int):
    row = conn.execute(
        "SELECT MIN(i.created_at) FROM invoice_items ii JOIN invoices i ON i.id = ii.invoice_id "
        "WHERE ii.product_id = ?", (product_id,)).fetchone()
    return date.fromisoformat(row[0][:10]) if row and row[0] else None


def reorder_suggestions(conn, lead_days: int = 2, cover_days: int = 7, history_days: int = 28,
                        today: date | None = None, only_urgent: bool = True) -> list[dict]:
    """For each product: daily rate, days until stock-out, suggested order qty.

    lead_days: how long the supplier takes. cover_days: how many days of stock to buy.
    """
    today = today or date.today()
    out = []
    for p in conn.execute("SELECT * FROM products WHERE active = 1"):
        series = daily_sales(conn, p["id"], history_days, today)
        first = first_sale_date(conn, p["id"])
        if first is None:
            continue
        # Ignore days before the product was first sold (new products).
        known = max(1, min(history_days, (today - first).days + 1))
        rate = ewma_rate(series[-known:])
        if rate <= 0:
            continue
        stock = max(p["stock"], 0)
        days_left = stock / rate
        need = rate * (lead_days + cover_days) - stock
        qty = math.ceil(need) if need > 0 else 0
        urgent = days_left <= lead_days + 1
        if only_urgent and not (urgent or qty > 0 and days_left <= lead_days + cover_days / 2):
            continue
        out.append({
            "product_id": p["id"], "name": p["name"], "stock": p["stock"], "unit": p["unit"],
            "per_day": round(rate, 2), "days_left": round(days_left, 1), "order_qty": qty,
            "urgent": urgent, "supplier_id": p["supplier_id"],
        })
    return sorted(out, key=lambda r: r["days_left"])


def explain(s: dict) -> str:
    when = "today" if s["days_left"] < 1 else f"in about {s['days_left']:g} days"
    return (f"{s['name']}: selling ~{s['per_day']:g} {s['unit']}/day, will run out {when}. "
            f"Order {s['order_qty']} {s['unit']}.")
