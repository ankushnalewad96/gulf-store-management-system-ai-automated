"""Tiny translation helper. Strings live in dukaanpro/locales/<lang>.json.

Missing keys fall back to English, then to the key itself, so the app never
crashes on an untranslated string.
"""

import json
from functools import lru_cache
from pathlib import Path

LOCALE_DIR = Path(__file__).parent / "locales"
LANGUAGES = {"en": "English", "hi": "हिन्दी", "ar": "العربية"}
RTL = {"ar"}

_current = "en"


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    f = LOCALE_DIR / f"{lang}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def set_language(lang: str) -> None:
    global _current
    _current = lang if lang in LANGUAGES else "en"


def language() -> str:
    return _current


def is_rtl() -> bool:
    return _current in RTL


def t(key: str, **kwargs) -> str:
    text = _load(_current).get(key) or _load("en").get(key) or key
    return text.format(**kwargs) if kwargs else text
