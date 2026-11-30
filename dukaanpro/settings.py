"""Shop settings stored in the `settings` table."""

import json
import sqlite3

# Country presets: currency, default tax and invoice behaviour.
COUNTRY_PRESETS = {
    "IN": {"currency": "INR", "default_tax_bp": 0, "prices_include_tax": True, "tax_name": "GST"},
    "SA": {"currency": "SAR", "default_tax_bp": 1500, "prices_include_tax": True, "tax_name": "VAT"},
    "AE": {"currency": "AED", "default_tax_bp": 500, "prices_include_tax": True, "tax_name": "VAT"},
}

DEFAULTS = {
    "shop_name": "My Shop",
    "shop_name_local": "",
    "shop_address": "",
    "shop_phone": "",
    "shop_tax_id": "",            # GSTIN / VAT registration number
    "shop_state_code": "",        # India: 2-digit GST state code, e.g. "27" Maharashtra
    "country": "IN",
    "currency": "INR",
    "prices_include_tax": True,
    "tax_name": "GST",
    "language": "en",
    "invoice_prefix": "INV",
    "next_invoice_no": 1,
    "print_format": "thermal80",  # thermal58, thermal80, a4
    "backup_dir": "",
    "backup_keep": 30,
    "whatsapp_country_code": "91",
    "ai_api_key": "",             # optional: Anthropic API key for advanced AI features
    "ai_model": "claude-haiku-4-5",
    "zatca_phase": 1,             # 1 = QR only, 2 = integration (needs onboarding)
}


class Settings:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def get(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return DEFAULTS.get(key, default)
        return json.loads(row["value"])

    def set(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
        self.conn.commit()

    def all(self) -> dict:
        data = dict(DEFAULTS)
        for row in self.conn.execute("SELECT key, value FROM settings"):
            data[row["key"]] = json.loads(row["value"])
        return data

    def apply_country(self, country: str) -> None:
        preset = COUNTRY_PRESETS[country]
        self.set("country", country)
        for k in ("currency", "prices_include_tax", "tax_name"):
            self.set(k, preset[k])
        self.set("whatsapp_country_code", {"IN": "91", "SA": "966", "AE": "971"}[country])

    def next_invoice_number(self) -> str:
        """Atomically reserve the next invoice number (call inside a transaction)."""
        n = int(self.get("next_invoice_no", 1))
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES('next_invoice_no', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(n + 1),),
        )
        return f"{self.get('invoice_prefix', 'INV')}-{n:06d}"
