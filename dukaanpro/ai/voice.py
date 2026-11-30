"""Voice billing: "2 kg sugar, 1 amul butter, teen sabun" -> cart lines.

Speech-to-text uses the optional `SpeechRecognition` package (Google's free web
recogniser, supports hi-IN, en-IN, ar-SA). The parsing below works on any text,
so it can also be used with a phone keyboard's voice typing.
"""

import re

from .matching import best_match

NUMBER_WORDS = {
    # English
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "half": 0.5, "dozen": 12,
    # Hindi (romanised + Devanagari)
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
    "saat": 7, "aath": 8, "nau": 9, "das": 10, "aadha": 0.5, "dedh": 1.5, "dhai": 2.5,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "आधा": 0.5, "डेढ़": 1.5,
    # Arabic
    "واحد": 1, "اثنين": 2, "ثلاثة": 3, "اربعة": 4, "أربعة": 4, "خمسة": 5, "ستة": 6,
    "سبعة": 7, "ثمانية": 8, "تسعة": 9, "عشرة": 10, "نص": 0.5,
}
UNITS = {"kg", "kilo", "kilos", "g", "gm", "gram", "grams", "l", "litre", "liter", "ltr", "ml",
         "pcs", "pc", "piece", "pieces", "packet", "packets", "pack", "box", "dozen",
         "किलो", "ग्राम", "लीटर", "पैकेट", "كيلو", "لتر", "حبة"}
SPLIT_RE = re.compile(r"\s*(?:,|;|\band\b|\baur\b|\bor\b|और|و\s)\s*", re.IGNORECASE)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩०१२३४५६७८९", "01234567890123456789")


def parse_items(text: str) -> list[tuple[float, str]]:
    """Split spoken text into (qty, item words)."""
    out = []
    for chunk in SPLIT_RE.split(text.translate(_ARABIC_DIGITS)):
        words = chunk.strip().split()
        if not words:
            continue
        qty, rest = 1.0, []
        found = False
        for w in words:
            lw = w.lower()
            if not found and re.fullmatch(r"\d+(?:\.\d+)?", lw):
                qty, found = float(lw), True
            elif not found and lw in NUMBER_WORDS:
                qty, found = float(NUMBER_WORDS[lw]), True
            elif lw in UNITS:
                if lw == "dozen":
                    qty *= 12
            else:
                rest.append(w)
        if rest:
            out.append((qty, " ".join(rest)))
    return out


def to_cart_lines(conn, text: str) -> tuple[list[tuple], list[str]]:
    """Returns ([(product_row, qty), ...], [phrases not understood])."""
    found, missing = [], []
    for qty, phrase in parse_items(text):
        product, _ = best_match(conn, phrase)
        if product is None:
            missing.append(phrase)
        else:
            found.append((product, qty))
    return found, missing


LANG_CODES = {"en": "en-IN", "hi": "hi-IN", "ar": "ar-SA", "mr": "mr-IN", "ml": "ml-IN"}


def listen(lang: str = "en", timeout: int = 6) -> str:
    """Record from the microphone and return text. Needs SpeechRecognition + PyAudio."""
    import speech_recognition as sr  # optional dependency

    r = sr.Recognizer()
    with sr.Microphone() as source:
        r.adjust_for_ambient_noise(source, duration=0.5)
        audio = r.listen(source, timeout=timeout, phrase_time_limit=12)
    return r.recognize_google(audio, language=LANG_CODES.get(lang, "en-IN"))
