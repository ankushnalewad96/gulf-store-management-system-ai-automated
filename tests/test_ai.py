from datetime import date, datetime, timedelta

from dukaanpro.ai import assistant, bill_scan, forecast, insights, voice
from dukaanpro.services import billing, customers, products


def _sell(conn, owner, pid, qty, when):
    cart = billing.Cart()
    cart.add(products.get(conn, pid), qty)
    inv = billing.checkout(conn, cart, paid=10**9, actor=owner, now=when)
    return inv


def test_reorder_forecast(conn, owner, stocked):
    today = date(2026, 11, 30)
    for d in range(14):
        _sell(conn, owner, stocked["sugar"], 3, datetime.combine(today - timedelta(days=d),
                                                                  datetime.min.time()).replace(hour=10))
    # 50 - 42 = 8 left, selling 3/day -> ~2.7 days -> urgent
    sugg = forecast.reorder_suggestions(conn, today=today)
    s = next(x for x in sugg if x["name"] == "Sugar 1kg")
    assert abs(s["per_day"] - 3) < 0.01 and s["urgent"]
    assert s["order_qty"] == 3 * 9 - 8
    assert "Order 19" in forecast.explain(s)


def test_dead_stock_and_price_warnings(conn, owner, stocked):
    products.update_product(conn, stocked["soap"], price=3200, actor=owner)  # 32 incl 18% < cost 30? net 27.12
    warns = insights.price_warnings(conn)
    assert warns[0]["name"] == "Lux Soap" and warns[0]["loss"]
    assert {r["name"] for r in insights.dead_stock(conn)} == {"Sugar 1kg", "Amul Butter 100g", "Lux Soap"}
    assert insights.all_insights(conn)


def test_daily_report(conn, owner, stocked):
    _sell(conn, owner, stocked["butter"], 2, datetime.now())
    text = insights.daily_report(conn)
    assert "Sales: ₹124.00 (1 bills)" in text and "Amul Butter" in text


def test_voice_parsing(conn, owner, stocked):
    assert voice.parse_items("2 kg sugar, do amul butter aur teen sabun") == [
        (2.0, "sugar"), (2.0, "amul butter"), (3.0, "sabun")]
    found, missing = voice.to_cart_lines(conn, "2 kg sugar, 1 amul butter, lux soap, xyz123 thing")
    assert [(p["name"], q) for p, q in found] == [("Sugar 1kg", 2.0), ("Amul Butter 100g", 1.0),
                                                 ("Lux Soap", 1.0)]
    assert missing == ["xyz123 thing"]
    assert voice.parse_items("١ dozen eggs") == [(12.0, "eggs")]


def test_assistant_offline(conn, owner, stocked):
    cid = customers.add_customer(conn, "Imran", actor=owner)
    cart = billing.Cart(customer_id=cid)
    cart.add(products.get(conn, stocked["sugar"]), 1)
    billing.checkout(conn, cart, paid=0, actor=owner)
    assert "Sales today: ₹48.00" in assistant.answer(conn, "aaj kitna becha?")
    assert "Imran" in assistant.answer(conn, "kaun udhaar baaki hai")
    assert "Sugar" in assistant.answer(conn, "top items this week")
    assert "Add an AI key" in assistant.answer(conn, "what's the weather?")


def test_bill_scan_parsing(conn, owner, stocked):
    items = bill_scan.parse_ocr_text("Sugar 1kg  25  41.50\nAmul Butter 100g 10 pcs 55\nTotal 1590")
    assert items[0] == {"name": "Sugar 1kg", "qty": 25.0, "unit_cost": 41.5}
    draft = bill_scan.match_items(conn, {"items": items})
    assert draft["items"][0]["product_name"] == "Sugar 1kg" and draft["items"][0]["cost"] == 4150
