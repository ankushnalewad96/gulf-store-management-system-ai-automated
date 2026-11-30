"""Users, password hashing and role-based permissions."""

import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass

from . import ServiceError
from .audit import log

ITERATIONS = 240_000

# What each role may do. Cashiers can bill but cannot void bills, edit prices,
# see profit, or change settings - the #1 thing shop owners ask for.
PERMISSIONS = {
    "owner": {"*"},
    "manager": {
        "bill", "void_invoice", "edit_products", "adjust_stock", "purchases",
        "customers", "collect_payment", "reports", "view_profit", "ai",
    },
    "cashier": {"bill", "customers", "collect_payment"},
}


@dataclass
class User:
    id: int
    username: str
    full_name: str
    role: str

    def can(self, permission: str) -> bool:
        perms = PERMISSIONS.get(self.role, set())
        return "*" in perms or permission in perms


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
    return hmac.compare_digest(digest.hex(), digest_hex)


def has_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def create_user(conn, username: str, password: str, role: str, full_name: str = "",
                actor: User | None = None) -> int:
    if actor is not None and not actor.can("manage_users"):
        raise ServiceError("Only the owner can add users.")
    if role not in PERMISSIONS:
        raise ServiceError(f"Unknown role: {role}")
    if len(password) < 4:
        raise ServiceError("Password must be at least 4 characters.")
    if not username.strip():
        raise ServiceError("Username is required.")
    try:
        cur = conn.execute(
            "INSERT INTO users(username, full_name, role, password_hash) VALUES(?,?,?,?)",
            (username.strip(), full_name, role, hash_password(password)),
        )
    except sqlite3.IntegrityError:
        raise ServiceError("That username already exists.") from None
    log(conn, actor.id if actor else None, "user_create", f"{username} ({role})")
    conn.commit()
    return cur.lastrowid


def login(conn, username: str, password: str) -> User:
    row = conn.execute(
        "SELECT * FROM users WHERE username = ? AND active = 1", (username.strip(),)
    ).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        log(conn, None, "login_failed", username)
        conn.commit()
        raise ServiceError("Wrong username or password.")
    log(conn, row["id"], "login", "")
    conn.commit()
    return User(row["id"], row["username"], row["full_name"], row["role"])


def change_password(conn, user: User, old: str, new: str) -> None:
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user.id,)).fetchone()
    if not verify_password(old, row["password_hash"]):
        raise ServiceError("Current password is wrong.")
    if len(new) < 4:
        raise ServiceError("Password must be at least 4 characters.")
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new), user.id))
    log(conn, user.id, "password_change", "")
    conn.commit()


def list_users(conn):
    return conn.execute("SELECT id, username, full_name, role, active FROM users ORDER BY id").fetchall()


def set_active(conn, actor: User, user_id: int, active: bool) -> None:
    require(actor, "manage_users")
    if user_id == actor.id and not active:
        raise ServiceError("You cannot disable your own account.")
    conn.execute("UPDATE users SET active = ? WHERE id = ?", (int(active), user_id))
    log(conn, actor.id, "user_active", f"{user_id}={active}")
    conn.commit()


def require(user: User | None, permission: str) -> None:
    if user is not None and not user.can(permission):
        raise ServiceError("You don't have permission to do this. Ask the shop owner.")
