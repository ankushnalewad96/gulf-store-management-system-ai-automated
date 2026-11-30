"""Fuzzy product-name matching shared by voice billing and bill scanning."""

import difflib
import re


def _norm(s: str) -> str:
    return re.sub(r"[^\w\s]", " ", (s or "").lower()).strip()


def best_match(conn, text: str, cutoff: float = 0.45):
    """Return (product_row, score) for the product whose name best matches `text`."""
    q = _norm(text)
    if not q:
        return None, 0.0
    best, score = None, 0.0
    for p in conn.execute("SELECT * FROM products WHERE active = 1"):
        for name in (p["name"], p["name_local"]):
            n = _norm(name)
            if not n:
                continue
            s = difflib.SequenceMatcher(None, q, n).ratio()
            # Boost when every spoken word appears in the product name ("sugar" -> "Sugar 1kg").
            words = q.split()
            if words and all(w in n for w in words):
                s = max(s, 0.75 + 0.25 * len(q) / max(len(n), 1))
            if s > score:
                best, score = p, s
    return (best, score) if score >= cutoff else (None, score)
