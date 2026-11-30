"""Optional cloud AI (Anthropic Claude API) using only the standard library.

Activated when the owner enters an API key in Settings. Without a key, all AI
features fall back to offline logic.
"""

import base64
import json
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"


class LLMError(Exception):
    pass


def available(settings) -> bool:
    return bool(settings.get("ai_api_key"))


def ask(settings, prompt: str, system: str = "", image_bytes: bytes | None = None,
        media_type: str = "image/jpeg", max_tokens: int = 1024) -> str:
    key = settings.get("ai_api_key")
    if not key:
        raise LLMError("No AI API key set (Settings > AI).")
    content = []
    if image_bytes:
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": media_type,
            "data": base64.b64encode(image_bytes).decode()}})
    content.append({"type": "text", "text": prompt})
    body = {"model": settings.get("ai_model") or "claude-haiku-4-5", "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}]}
    if system:
        body["system"] = system
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LLMError(f"AI service error {e.code}: {e.read()[:300]!r}") from None
    except urllib.error.URLError as e:
        raise LLMError(f"No internet connection ({e.reason}).") from None
    return "".join(b.get("text", "") for b in data.get("content", []))


def extract_json(text: str):
    """Pull the first JSON object/array out of a model reply."""
    start = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
    if start == -1:
        raise LLMError("AI reply had no data.")
    end = max(text.rfind("}"), text.rfind("]"))
    return json.loads(text[start : end + 1])
