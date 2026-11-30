"""Render invoices as plain-text thermal receipts and PDF (A4 / 80mm).

PDF needs `reportlab`; QR images need `qrcode`. Arabic text in PDFs needs
`arabic-reshaper` + `python-bidi` and an Arabic TTF font (see README).
"""

import io
from pathlib import Path
from urllib.parse import urlencode

from .compliance import gst
from .money import fmt
from .settings import Settings

WIDTHS = {"thermal58": 32, "thermal80": 48}


def _qr_content(inv: dict, s: dict) -> str:
    if inv.get("qr_payload"):
        return inv["qr_payload"]                      # ZATCA TLV
    due = inv["grand_total"] - inv["paid"]
    if s["country"] == "IN" and s.get("upi_id") and due > 0:
        # UPI QR so the customer can pay the balance by scanning.
        q = urlencode({"pa": s["upi_id"], "pn": s["shop_name"], "am": f"{due / 100:.2f}",
                       "cu": "INR", "tn": inv["number"]})
        return f"upi://pay?{q}"
    return ""


def text_receipt(conn, inv: dict, width: int | None = None) -> str:
    s = Settings(conn).all()
    w = width or WIDTHS.get(s["print_format"], 48)
    cur = s["currency"]
    out = []

    def center(t):
        out.append(t[:w].center(w))

    def lr(left, right):
        space = max(w - len(right) - 1, 1)
        out.append(f"{left[:space]:<{space}} {right}")

    center(s["shop_name"])
    if s.get("shop_name_local"):
        center(s["shop_name_local"])
    for line in str(s.get("shop_address", "")).splitlines():
        center(line)
    if s.get("shop_phone"):
        center(f"Ph: {s['shop_phone']}")
    if s.get("shop_tax_id"):
        center(f"{'GSTIN' if s['country'] == 'IN' else 'VAT No'}: {s['shop_tax_id']}")
    title = "TAX INVOICE" if s.get("shop_tax_id") else "BILL"
    if s["country"] == "SA":
        title = "Simplified Tax Invoice / فاتورة ضريبية مبسطة"
    center(title)
    out.append("-" * w)
    lr(f"No: {inv['number']}", str(inv["created_at"])[:16])
    if inv.get("customer_name"):
        out.append(f"Customer: {inv['customer_name']} {inv.get('customer_phone') or ''}".strip())
        if inv.get("customer_tax_id"):
            out.append(f"Cust. Tax ID: {inv['customer_tax_id']}")
    out.append("-" * w)
    for it in inv["items"]:
        out.append(it["name"][:w])
        lr(f"  {it['qty']:g} x {fmt(it['unit_price'], cur)}", fmt(it["total"], cur))
    out.append("-" * w)
    lr("Taxable value", fmt(inv["subtotal"], cur))
    if s["country"] == "IN" and inv["tax_total"]:
        inter = gst.is_inter_state(s.get("shop_state_code", ""), inv.get("customer_tax_id") or "")
        for row in gst.hsn_summary(inv["items"], inter):
            r = row["rate_bp"] / 100
            if inter:
                lr(f"IGST {r:g}% (HSN {row['hsn']})", fmt(row["igst"], cur))
            else:
                lr(f"CGST {r / 2:g}% (HSN {row['hsn']})", fmt(row["cgst"], cur))
                lr(f"SGST {r / 2:g}%", fmt(row["sgst"], cur))
    elif inv["tax_total"]:
        lr(f"{s['tax_name']}", fmt(inv["tax_total"], cur))
    if inv.get("discount"):
        lr("Discount", "-" + fmt(inv["discount"], cur))
    lr("TOTAL", fmt(inv["grand_total"], cur))
    lr(f"Paid ({inv['payment_mode']})", fmt(inv["paid"], cur))
    due = inv["grand_total"] - inv["paid"]
    if due > 0:
        lr("Balance (udhaar)", fmt(due, cur))
    if inv.get("status") == "void":
        center("*** CANCELLED ***")
    out.append("-" * w)
    center(s.get("receipt_footer", "Thank you! Visit again"))
    return "\n".join(out)


def qr_png(data: str) -> bytes | None:
    try:
        import qrcode
    except ImportError:
        return None
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def pdf(conn, inv: dict, path: str | Path, page: str = "a4") -> Path:
    """Write a PDF invoice. page = 'a4' or 'thermal80'."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    text = text_receipt(conn, inv, width=48 if page != "a4" else 80)
    lines = text.splitlines()
    s = Settings(conn).all()
    qr_data = _qr_content(inv, s)
    qr = qr_png(qr_data) if qr_data else None

    if page == "a4":
        size, font_size, left, line_h = A4, 9, 15 * mm, 11
    else:
        height = (len(lines) * 10 + (220 if qr else 40))
        size, font_size, left, line_h = (80 * mm, max(height, 200)), 7, 3 * mm, 9.5
    path = Path(path)
    c = canvas.Canvas(str(path), pagesize=size)
    c.setTitle(f"Invoice {inv['number']}")
    y = size[1] - 15 * mm if page == "a4" else size[1] - 10
    c.setFont("Courier", font_size)
    for line in lines:
        # Courier lacks Arabic glyphs; keep the Latin part only in the built-in font.
        c.drawString(left, y, line.encode("latin-1", "replace").decode("latin-1")
                     if not _has_unicode_font(c) else line)
        y -= line_h
        if y < 15 * mm and page == "a4":
            c.showPage()
            c.setFont("Courier", font_size)
            y = size[1] - 15 * mm
    if qr:
        side = 35 * mm if page == "a4" else 30 * mm
        x = left if page == "a4" else (size[0] - side) / 2
        c.drawImage(ImageReader(io.BytesIO(qr)), x, y - side, side, side)
    c.save()
    return path


def _has_unicode_font(c) -> bool:
    return False  # register a TTF (e.g. NotoSans) via reportlab.pdfbase to enable Hindi/Arabic


def print_text(text: str) -> None:
    """Send a receipt to the default Windows printer (raw text). Needs pywin32."""
    import win32print  # type: ignore

    printer = win32print.GetDefaultPrinter()
    h = win32print.OpenPrinter(printer)
    try:
        win32print.StartDocPrinter(h, 1, ("DukaanPro receipt", None, "RAW"))
        win32print.StartPagePrinter(h)
        win32print.WritePrinter(h, (text + "\n\n\n\x1dV\x00").encode("cp437", "replace"))  # + cut
        win32print.EndPagePrinter(h)
        win32print.EndDocPrinter(h)
    finally:
        win32print.ClosePrinter(h)
