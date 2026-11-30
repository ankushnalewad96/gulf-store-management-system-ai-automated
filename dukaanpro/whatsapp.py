"""WhatsApp messages via click-to-chat links (wa.me).

This opens WhatsApp / WhatsApp Web with the message ready; the shop owner presses
Send. No unofficial automation (which gets numbers banned). For fully automatic
sending, plug in the official WhatsApp Business Cloud API in `send_via_cloud_api`.
"""

import json
import re
import urllib.request
import webbrowser
from urllib.parse import quote

from .money import fmt
from .settings import Settings


def normalize_phone(phone: str, default_cc: str = "91") -> str:
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return ""
    if digits.startswith("00"):
        return digits[2:]
    if digits.startswith("0"):
        digits = digits.lstrip("0")
    if len(digits) <= 10:
        return default_cc + digits
    return digits


def link(phone: str, message: str, default_cc: str = "91") -> str:
    num = normalize_phone(phone, default_cc)
    return f"https://wa.me/{num}?text={quote(message)}"


def bill_message(conn, inv: dict) -> str:
    s = Settings(conn).all()
    cur = s["currency"]
    lines = [f"*{s['shop_name']}*", f"Bill {inv['number']} - {str(inv['created_at'])[:16]}", ""]
    for it in inv["items"]:
        lines.append(f"{it['name']} x{it['qty']:g} = {fmt(it['total'], cur)}")
    lines += ["", f"*Total: {fmt(inv['grand_total'], cur)}*", f"Paid: {fmt(inv['paid'], cur)}"]
    due = inv["grand_total"] - inv["paid"]
    if due > 0:
        lines.append(f"Balance: {fmt(due, cur)}")
    lines += ["", "Thank you for shopping with us! 🙏"]
    return "\n".join(lines)


def reminder_message(conn, name: str, balance: int, lang: str = "en") -> str:
    s = Settings(conn).all()
    amount = fmt(balance, s["currency"])
    shop = s["shop_name"]
    templates = {
        "en": f"Namaste {name} ji, this is a friendly reminder from {shop}. "
              f"Your pending balance is {amount}. Please pay at your convenience. Thank you!",
        "hi": f"नमस्ते {name} जी, {shop} की ओर से याद दिलाना है कि आपका बकाया {amount} है। "
              f"कृपया सुविधानुसार भुगतान करें। धन्यवाद!",
        "ar": f"مرحباً {name}، تذكير ودي من {shop}. المبلغ المستحق عليكم {amount}. "
              f"نرجو السداد في أقرب وقت. شكراً لكم!",
    }
    return templates.get(lang, templates["en"])


def open_chat(phone: str, message: str, default_cc: str = "91") -> str:
    url = link(phone, message, default_cc)
    webbrowser.open(url)
    return url


def send_via_cloud_api(token: str, phone_number_id: str, to: str, text: str) -> dict:
    """Official WhatsApp Business Cloud API (needs a Meta business account).

    Note: messages outside a 24h customer-service window must use approved templates.
    """
    req = urllib.request.Request(
        f"https://graph.facebook.com/v21.0/{phone_number_id}/messages",
        data=json.dumps({"messaging_product": "whatsapp", "to": to, "type": "text",
                         "text": {"body": text}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())
