"""Business insights: dead stock, pricing problems, and the daily WhatsApp report."""

from datetime import date, timedelta

from ..money import fmt, split_tax
from ..services import customers, reports
from ..settings import Settings
from . import forecast


def dead_stock(conn, days: int = 30, today: date | None = None):
    """Products with stock on the shelf but no sale in `days` days (money stuck)."""
    since = f"{(today or date.today()) - timedelta(days=days)} 00:00:00"
    return conn.execute(
        "SELECT p.*, p.stock * p.cost AS stuck_value FROM products p WHERE p.active = 1 "
        "AND p.stock > 0 AND NOT EXISTS (SELECT 1 FROM invoice_items ii JOIN invoices i "
        "ON i.id = ii.invoice_id WHERE ii.product_id = p.id AND i.status = 'final' "
        "AND i.created_at >= ?) ORDER BY stuck_value DESC", (since,)
    ).fetchall()


def price_warnings(conn, min_margin_pct: float = 5.0) -> list[dict]:
    """Items sold at a loss or with a very thin margin (after removing tax)."""
    inclusive = bool(Settings(conn).get("prices_include_tax"))
    out = []
    for p in conn.execute("SELECT * FROM products WHERE active = 1 AND cost > 0"):
        net, _ = split_tax(p["price"], p["tax_rate_bp"], inclusive)
        margin = (net - p["cost"]) / p["cost"] * 100
        if margin < min_margin_pct:
            out.append({"product_id": p["id"], "name": p["name"], "price": p["price"],
                        "cost": p["cost"], "margin_pct": round(margin, 1),
                        "loss": net < p["cost"]})
    return sorted(out, key=lambda r: r["margin_pct"])


def daily_report(conn, day: date | None = None) -> str:
    """Short summary for the owner, ready to send on WhatsApp."""
    day = day or date.today()
    s = Settings(conn).all()
    cur = s["currency"]
    summ = reports.sales_summary(conn, day)
    prev = reports.sales_summary(conn, day - timedelta(days=7))
    lines = [f"📊 *{s['shop_name']}* - {day:%d %b %Y}",
             f"Sales: {fmt(summ['sales'], cur)} ({summ['bills']} bills)"]
    if prev["sales"]:
        change = (summ["sales"] - prev["sales"]) / prev["sales"] * 100
        lines.append(f"vs last {day:%A}: {change:+.0f}%")
    lines.append(f"Profit (approx): {fmt(summ['profit'], cur)}")
    if summ["on_credit"]:
        lines.append(f"Given on udhaar today: {fmt(summ['on_credit'], cur)}")
    for mode, amt in summ["by_mode"].items():
        if amt:
            lines.append(f"  {mode.upper()}: {fmt(amt, cur)}")
    top = reports.top_products(conn, day, limit=3)
    if top:
        lines.append("Top items: " + ", ".join(r["name"] for r in top))
    debt = customers.debtors(conn)
    if debt:
        total = sum(d["balance"] for d in debt)
        lines.append(f"Total udhaar outstanding: {fmt(total, cur)} ({len(debt)} customers)")
    urgent = [r for r in forecast.reorder_suggestions(conn, today=day) if r["urgent"]][:5]
    if urgent:
        lines.append("⚠️ Order soon: " + ", ".join(f"{r['name']} ({r['order_qty']})" for r in urgent))
    dead = dead_stock(conn, today=day)[:3]
    if dead:
        lines.append("💤 Not selling: " + ", ".join(r["name"] for r in dead))
    return "\n".join(lines)


def all_insights(conn) -> list[str]:
    """Plain-language tips for the AI Insights screen."""
    s = Settings(conn).all()
    cur = s["currency"]
    tips = [forecast.explain(r) for r in forecast.reorder_suggestions(conn)[:10]]
    for w in price_warnings(conn)[:10]:
        what = "selling at a LOSS" if w["loss"] else f"margin only {w['margin_pct']}%"
        tips.append(f"{w['name']} is {what} (price {fmt(w['price'], cur)}, cost {fmt(w['cost'], cur)}). "
                    f"Consider raising the price.")
    dead = dead_stock(conn)
    if dead:
        stuck = sum(r["stuck_value"] for r in dead)
        tips.append(f"{len(dead)} items haven't sold in 30 days - {fmt(round(stuck), cur)} is stuck "
                    f"in them. Try a discount or combo offer: "
                    + ", ".join(r["name"] for r in dead[:5]))
    debt = customers.debtors(conn)
    if debt:
        tips.append(f"{len(debt)} customers owe you {fmt(sum(d['balance'] for d in debt), cur)}. "
                    f"Send WhatsApp reminders from the Customers screen.")
    return tips or ["All good! Make some sales and insights will appear here."]
