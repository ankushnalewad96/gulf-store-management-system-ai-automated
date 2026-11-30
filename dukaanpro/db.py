"""SQLite database: connection, schema and simple versioned migrations."""

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name     TEXT NOT NULL DEFAULT '',
    role          TEXT NOT NULL CHECK (role IN ('owner', 'manager', 'cashier')),
    password_hash TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS products (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    name_local     TEXT NOT NULL DEFAULT '',
    barcode        TEXT UNIQUE,
    sku            TEXT,
    hsn            TEXT NOT NULL DEFAULT '',
    unit           TEXT NOT NULL DEFAULT 'pcs',
    price          INTEGER NOT NULL DEFAULT 0,      -- selling price, minor units
    cost           INTEGER NOT NULL DEFAULT 0,      -- purchase cost, minor units
    tax_rate_bp    INTEGER NOT NULL DEFAULT 0,      -- 1800 = 18%
    stock          REAL    NOT NULL DEFAULT 0,
    reorder_level  REAL    NOT NULL DEFAULT 0,
    supplier_id    INTEGER REFERENCES suppliers(id),
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_products_name ON products(name);

CREATE TABLE IF NOT EXISTS stock_moves (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id),
    qty         REAL NOT NULL,                       -- + in, - out
    reason      TEXT NOT NULL,                       -- sale, purchase, adjust, return
    ref_id      INTEGER,
    user_id     INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_moves_product ON stock_moves(product_id, created_at);

CREATE TABLE IF NOT EXISTS customers (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    phone       TEXT NOT NULL DEFAULT '',
    tax_id      TEXT NOT NULL DEFAULT '',            -- GSTIN / VAT number
    address     TEXT NOT NULL DEFAULT '',
    credit_limit INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- Udhaar / credit ledger. + = customer owes more, - = customer paid.
CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    amount      INTEGER NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('credit_sale', 'payment', 'adjust')),
    invoice_id  INTEGER REFERENCES invoices(id),
    note        TEXT NOT NULL DEFAULT '',
    user_id     INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_ledger_customer ON ledger(customer_id);

CREATE TABLE IF NOT EXISTS suppliers (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    phone     TEXT NOT NULL DEFAULT '',
    tax_id    TEXT NOT NULL DEFAULT '',
    address   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS purchases (
    id          INTEGER PRIMARY KEY,
    supplier_id INTEGER REFERENCES suppliers(id),
    bill_no     TEXT NOT NULL DEFAULT '',
    total       INTEGER NOT NULL DEFAULT 0,
    user_id     INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS purchase_items (
    id          INTEGER PRIMARY KEY,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id),
    product_id  INTEGER NOT NULL REFERENCES products(id),
    qty         REAL NOT NULL,
    cost        INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    id             INTEGER PRIMARY KEY,
    number         TEXT NOT NULL UNIQUE,
    uuid           TEXT NOT NULL UNIQUE,
    customer_id    INTEGER REFERENCES customers(id),
    subtotal       INTEGER NOT NULL,                 -- taxable value
    tax_total      INTEGER NOT NULL,
    discount       INTEGER NOT NULL DEFAULT 0,
    grand_total    INTEGER NOT NULL,
    paid           INTEGER NOT NULL DEFAULT 0,
    payment_mode   TEXT NOT NULL DEFAULT 'cash',     -- cash, card, upi, credit, mixed
    -- final = sale, void = cancelled sale, issued = credit/debit note
    status         TEXT NOT NULL DEFAULT 'final' CHECK (status IN ('final', 'void', 'issued')),
    void_reason    TEXT NOT NULL DEFAULT '',
    doc_type       TEXT NOT NULL DEFAULT '388',      -- 388 invoice, 381 credit note, 383 debit note
    ref_invoice_id INTEGER REFERENCES invoices(id),
    invoice_hash   TEXT NOT NULL DEFAULT '',         -- ZATCA hash chain
    prev_hash      TEXT NOT NULL DEFAULT '',
    qr_payload     TEXT NOT NULL DEFAULT '',
    signed_xml     TEXT NOT NULL DEFAULT '',         -- ZATCA Phase 2
    zatca_status   TEXT NOT NULL DEFAULT '',         -- '', pending, reported, warning, rejected, error
    zatca_response TEXT NOT NULL DEFAULT '',
    user_id        INTEGER REFERENCES users(id),
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(created_at);

CREATE TABLE IF NOT EXISTS invoice_items (
    id           INTEGER PRIMARY KEY,
    invoice_id   INTEGER NOT NULL REFERENCES invoices(id),
    product_id   INTEGER REFERENCES products(id),
    name         TEXT NOT NULL,
    hsn          TEXT NOT NULL DEFAULT '',
    qty          REAL NOT NULL,
    unit_price   INTEGER NOT NULL,
    taxable      INTEGER NOT NULL,
    tax_rate_bp  INTEGER NOT NULL,
    tax          INTEGER NOT NULL,
    total        INTEGER NOT NULL,
    cost         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_items_invoice ON invoice_items(invoice_id);
CREATE INDEX IF NOT EXISTS idx_items_product ON invoice_items(product_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER REFERENCES users(id),
    action     TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
"""


def default_data_dir() -> Path:
    base = os.environ.get("DUKAANPRO_HOME")
    if base:
        return Path(base)
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home())) / "DukaanPro"
    return Path.home() / ".dukaanpro"


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    """Open (and create/migrate) the database. Use ':memory:' for tests."""
    if path is None:
        data_dir = default_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        path = data_dir / "dukaanpro.db"
    conn = sqlite3.connect(str(path), detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current < 1:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return
    if current < 2:
        _migrate_v2(conn)


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """v1 -> v2: credit/debit notes and ZATCA Phase 2 columns (rebuilds `invoices`)."""
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        # SQLite's recommended way to change a CHECK constraint: new table, copy, swap.
        old_cols = [r[1] for r in conn.execute("PRAGMA table_info(invoices)")]
        start = SCHEMA.index("CREATE TABLE IF NOT EXISTS invoices (")
        end = SCHEMA.index(");", start) + 2
        create = SCHEMA[start:end].replace("CREATE TABLE IF NOT EXISTS invoices (",
                                           "CREATE TABLE invoices_new (", 1)
        conn.execute("BEGIN")
        conn.execute(create)
        cols = ", ".join(old_cols)
        conn.execute(f"INSERT INTO invoices_new({cols}) SELECT {cols} FROM invoices")
        conn.execute("DROP TABLE invoices")
        conn.execute("ALTER TABLE invoices_new RENAME TO invoices")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(created_at)")
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
