"""Scan a supplier bill photo and turn it into a purchase entry draft.

With an AI key: Claude reads the photo (handles handwriting, Hindi/Arabic).
Without: optional Tesseract OCR (`pytesseract`) + a simple line parser.
The owner always reviews the draft before stock is updated.
"""

import re
from pathlib import Path

from ..money import to_minor
from ..settings import Settings
from . import llm
from .matching import best_match

PROMPT = """This is a photo of a supplier's purchase bill for a small shop.
Extract every product line. Reply with ONLY JSON in this form:
{"supplier": "...", "bill_no": "...", "items": [{"name": "...", "qty": 10, "unit_cost": 45.50}]}
unit_cost is the price per single unit BEFORE tax if shown, otherwise the rate shown.
Use numbers, not strings, for qty and unit_cost."""

# "<name> <qty> [unit] <rate> [amount]" - name may contain digits like "1kg".
LINE_RE = re.compile(r"^(?P<name>.*?[A-Za-zऀ-ॿ؀-ۿ].*?)\s+"
                     r"(?P<qty>\d+(?:\.\d+)?)\s+(?:[A-Za-z]+\.?\s+)?(?P<rate>\d+(?:\.\d{1,2})?)"
                     r"(?:\s+\d+(?:\.\d{1,2})?)?\s*$")
SKIP_RE = re.compile(r"^(sub\s*total|total|gst|vat|tax|cgst|sgst|igst|round|net|grand)\b", re.I)


def parse_ocr_text(text: str) -> list[dict]:
    items = []
    for line in text.splitlines():
        line = line.strip()
        if SKIP_RE.match(line):
            continue
        m = LINE_RE.match(line)
        if m:
            items.append({"name": m["name"].strip(), "qty": float(m["qty"]),
                          "unit_cost": float(m["rate"])})
    return items


def read_bill(conn, image_path: str | Path) -> dict:
    settings = Settings(conn)
    path = Path(image_path)
    if llm.available(settings):
        media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        reply = llm.ask(settings, PROMPT, image_bytes=path.read_bytes(), media_type=media)
        data = llm.extract_json(reply)
    else:
        try:
            import pytesseract
            from PIL import Image
        except ImportError:
            raise llm.LLMError("Add an AI key in Settings, or install Tesseract OCR, "
                               "to scan bills.") from None
        text = pytesseract.image_to_string(Image.open(path), lang="eng")
        data = {"supplier": "", "bill_no": "", "items": parse_ocr_text(text)}
    return match_items(conn, data)


def match_items(conn, data: dict) -> dict:
    rows = []
    for it in data.get("items", []):
        product, score = best_match(conn, str(it.get("name", "")))
        rows.append({
            "bill_name": it.get("name", ""),
            "qty": float(it.get("qty") or 0),
            "cost": to_minor(it.get("unit_cost") or 0),
            "product_id": product["id"] if product else None,
            "product_name": product["name"] if product else "",
            "confidence": round(score, 2),
        })
    return {"supplier": data.get("supplier", ""), "bill_no": data.get("bill_no", ""), "items": rows}
