"""Ask questions in plain language: "aaj kitna becha?", "who owes me money?".

Offline: keyword intents in English / Hinglish / Hindi / Arabic.
With an AI key: unknown questions are answered by Claude using a read-only
summary of the shop's numbers (no database access is given to the model).
"""

import json
import re
from datetime import date, timedelta

from ..money import fmt
from ..services import customers, products, reports
from ..settings import Settings
from . import forecast, insights, llm

KEYWORDS = {
    "today": ["today", "aaj", "आज", "اليوم"],
    "yesterday": ["yesterday", "kal", "कल", "أمس", "امس"],
    "week": ["week", "hafta", "हफ्ते", "हफ़्ते", "سبوع"],
    "month": ["month", "mahina", "mahine", "महीने", "شهر"],
    "sales": ["sale", "sales", "sold", "becha", "bikri", "बिक्री", "बेचा", "مبيعات", "بعت"],
    "profit": ["profit", "munafa", "fayda", "मुनाफा", "मुनाफ़ा", "ربح", "أرباح"],
    "udhaar": ["owe", "udhaar", "udhar", "credit", "baki", "baaki", "उधार", "बाकी", "دين", "ديون", "آجل"],
    "low": ["low stock", "running out", "khatam", "order", "reorder", "खत्म", "ينفد", "نفد"],
    "top": ["top", "best", "most", "sabse zyada", "सबसे", "الأكثر"],
    "dead": ["not sell", "not sold", "didn't sell", "nahi bik", "slow", "dead", "नहीं बिक", "راكد"],
    "stock": ["stock value", "inventory value", "maal kitna", "स्टॉक"],
}


def _has(q: str, key: str) -> bool:
    return any(k in q for k in KEYWORDS[key])


def _period(q: str, today: date) -> tuple[date, date, str]:
    if _has(q, "yesterday"):
        d = today - timedelta(days=1)
        return d, d, "yesterday"
    if _has(q, "week"):
        return today - timedelta(days=6), today, "the last 7 days"
    if _has(q, "month"):
        return today.replace(day=1), today, "this month"
    return today, today, "today"


def answer_offline(conn, question: str, today: date | None = None) -> str | None:
    today = today or date.today()
    q = question.lower()
    cur = Settings(conn).get("currency")
    start, end, label = _period(q, today)

    if _has(q, "udhaar"):
        debt = customers.debtors(conn)
        if not debt:
            return "Nobody owes you money right now. 🎉"
        lines = [f"{len(debt)} customers owe {fmt(sum(d['balance'] for d in debt), cur)}:"]
        lines += [f"• {d['name']}: {fmt(d['balance'], cur)}" for d in debt[:10]]
        return "\n".join(lines)
    if _has(q, "dead"):
        dead = insights.dead_stock(conn, today=today)
        if not dead:
            return "Every item with stock sold at least once in the last 30 days."
        return "Not sold in 30 days:\n" + "\n".join(
            f"• {r['name']} (stock {r['stock']:g})" for r in dead[:15])
    if _has(q, "low"):
        sugg = forecast.reorder_suggestions(conn, today=today)
        low = products.low_stock(conn)
        if not sugg and not low:
            return "Nothing is about to run out."
        lines = [forecast.explain(s) for s in sugg[:10]]
        named = {s["product_id"] for s in sugg}
        lines += [f"{p['name']}: only {p['stock']:g} left (reorder level {p['reorder_level']:g})"
                  for p in low if p["id"] not in named]
        return "\n".join(lines)
    if _has(q, "top"):
        top = reports.top_products(conn, start, end, limit=5)
        if not top:
            return f"No sales {label}."
        return f"Best sellers {label}:\n" + "\n".join(
            f"{i}. {r['name']} - {r['qty']:g} sold, {fmt(r['revenue'], cur)}" for i, r in enumerate(top, 1))
    if _has(q, "stock"):
        v = reports.stock_value(conn)
        return (f"You have {v['items']} items in stock worth {fmt(v['at_cost'], cur)} at cost "
                f"({fmt(v['at_price'], cur)} at selling price).")
    if _has(q, "profit"):
        s = reports.sales_summary(conn, start, end)
        return f"Approx. profit {label}: {fmt(s['profit'], cur)} on sales of {fmt(s['sales'], cur)}."
    if _has(q, "sales") or re.search(r"kitna|how much|kitne|كم", q):
        s = reports.sales_summary(conn, start, end)
        return (f"Sales {label}: {fmt(s['sales'], cur)} from {s['bills']} bills. "
                f"Collected {fmt(s['collected'], cur)}, on udhaar {fmt(s['on_credit'], cur)}.")
    return None


def _context(conn, today: date) -> str:
    cur = Settings(conn).get("currency")
    data = {
        "currency": cur,
        "today": today.isoformat(),
        "sales_today": dict(reports.sales_summary(conn, today)),
        "sales_last_30_days": reports.sales_by_day(conn, 30, today),
        "top_products_30d": [dict(r) for r in reports.top_products(conn, today - timedelta(days=29), today, 15)],
        "reorder": forecast.reorder_suggestions(conn, today=today)[:15],
        "dead_stock": [r["name"] for r in insights.dead_stock(conn, today=today)[:15]],
        "price_warnings": insights.price_warnings(conn)[:10],
        "debtors": [{"name": d["name"], "balance": d["balance"]} for d in customers.debtors(conn)[:15]],
        "stock_value": reports.stock_value(conn),
        "note": "All money values are integers in minor units (divide by 100).",
    }
    return json.dumps(data, default=str)


def answer(conn, question: str, today: date | None = None) -> str:
    today = today or date.today()
    offline = answer_offline(conn, question, today)
    if offline is not None:
        return offline
    settings = Settings(conn)
    if not llm.available(settings):
        return ("I can answer: sales/profit today, yesterday, this week or month; top items; "
                "who owes money; what's running out; what isn't selling; stock value. "
                "Add an AI key in Settings for any other question.")
    system = ("You are DukaanPro's assistant for a small shop owner. Answer briefly and "
              "practically in the same language as the question, using only the shop data given. "
              "If the data doesn't contain the answer, say so.")
    try:
        return llm.ask(settings, f"Shop data:\n{_context(conn, today)}\n\nQuestion: {question}",
                       system=system, max_tokens=600)
    except llm.LLMError as e:
        return str(e)
