"""Authentication, password hashing, and guest-to-user session helpers."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from typing import Any

SESSION_COOKIE = "tanvir_session"
GUEST_COOKIE = "tanvir_guest"
PBKDF2_ITERATIONS = 120_000
GUEST_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def utc_now() -> datetime:
    """Return timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    """Format a UTC datetime as ISO-8601 string."""
    return (dt or utc_now()).isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-SHA256 hash."""
    try:
        scheme, iter_str, salt_hex, digest_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(actual, expected)


def serialize_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Return public-safe user dictionary without password_hash."""
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "role": row["role"],
        "shop_name": row["shop_name"] or "",
        "shop_city": row["shop_city"] or "Surat, Gujarat",
        "shop_rating": float(row["shop_rating"] or 4.4),
        "shop_followers": int(row["shop_followers"] or 0),
        "created_at": row["created_at"],
    }


def create_session(conn: sqlite3.Connection, user_id: int, days: int = 14) -> str:
    """Persist a new authenticated session token and return it."""
    token = secrets.token_urlsafe(32)
    now = utc_now()
    expires = now + timedelta(days=days)
    conn.execute(
        "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token, user_id, utc_iso(now), utc_iso(expires)),
    )
    return token


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    """Revoke an active session token."""
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def get_user_from_token(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    """Lookup active user by session token, cleaning up expired tokens."""
    if not token:
        return None
    row = conn.execute(
        """
        SELECT u.*, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ?
        """,
        (token,),
    ).fetchone()
    if not row:
        return None
    try:
        expires_at = datetime.fromisoformat(row["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
    except ValueError:
        delete_session(conn, token)
        return None

    if expires_at <= utc_now():
        delete_session(conn, token)
        return None
    return serialize_user(row)


def parse_cookies(cookie_header: str | None) -> dict[str, str]:
    """Parse HTTP Cookie header safely into a dictionary."""
    if not cookie_header:
        return {}
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return {}
    return {name: morsel.value for name, morsel in jar.items()}


def resolve_identity(
    conn: sqlite3.Connection,
    cookie_header: str | None,
) -> tuple[dict[str, Any] | None, str, str | None]:
    """Resolve authenticated user or guest owner_key from request cookies.

    Returns (user_or_none, owner_key, new_guest_token_if_created).
    """
    cookies = parse_cookies(cookie_header)
    session_token = cookies.get(SESSION_COOKIE, "")
    user = get_user_from_token(conn, session_token)
    if user:
        return user, f"user:{user['id']}", None

    guest_token = cookies.get(GUEST_COOKIE, "")
    if guest_token and GUEST_TOKEN_RE.match(guest_token):
        return None, f"guest:{guest_token}", None

    fresh_guest = secrets.token_urlsafe(16)
    return None, f"guest:{fresh_guest}", fresh_guest


def merge_guest_data(conn: sqlite3.Connection, guest_owner_key: str, user_id: int) -> None:
    """Merge guest cart, wishlist, addresses, and seller follows into user account."""
    if not guest_owner_key or not guest_owner_key.startswith("guest:"):
        return
    user_owner_key = f"user:{user_id}"

    # 1. Merge cart items respecting stock and unique tuple constraint
    guest_cart = conn.execute(
        """
        SELECT c.*, p.stock
        FROM cart_items c
        JOIN products p ON p.id = c.product_id
        WHERE c.owner_key = ?
        """,
        (guest_owner_key,),
    ).fetchall()

    for item in guest_cart:
        existing = conn.execute(
            """
            SELECT id, quantity, resell_margin
            FROM cart_items
            WHERE owner_key = ? AND product_id = ? AND size = ? AND color = ? AND return_type = ?
            """,
            (user_owner_key, item["product_id"], item["size"], item["color"], item["return_type"]),
        ).fetchone()
        max_qty = max(1, min(10, int(item["stock"] or 1)))
        if existing:
            merged_qty = min(max_qty, int(existing["quantity"]) + int(item["quantity"]))
            margin = max(int(existing["resell_margin"]), int(item["resell_margin"]))
            conn.execute(
                "UPDATE cart_items SET quantity = ?, resell_margin = ? WHERE id = ?",
                (merged_qty, margin, existing["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO cart_items
                    (owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_owner_key,
                    item["product_id"],
                    item["size"],
                    item["color"],
                    item["return_type"],
                    min(max_qty, int(item["quantity"])),
                    int(item["resell_margin"]),
                    item["created_at"],
                ),
            )
    conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (guest_owner_key,))

    # 2. Merge wishlist items
    guest_wishlist = conn.execute(
        "SELECT product_id, created_at FROM wishlist_items WHERE owner_key = ?",
        (guest_owner_key,),
    ).fetchall()
    for row in guest_wishlist:
        conn.execute(
            "INSERT OR IGNORE INTO wishlist_items (owner_key, product_id, created_at) VALUES (?, ?, ?)",
            (user_owner_key, row["product_id"], row["created_at"]),
        )
    conn.execute("DELETE FROM wishlist_items WHERE owner_key = ?", (guest_owner_key,))

    # 3. Merge addresses
    has_default = conn.execute(
        "SELECT 1 FROM addresses WHERE owner_key = ? AND is_default = 1",
        (user_owner_key,),
    ).fetchone()
    if has_default:
        conn.execute(
            "UPDATE addresses SET owner_key = ?, is_default = 0 WHERE owner_key = ?",
            (user_owner_key, guest_owner_key),
        )
    else:
        conn.execute(
            "UPDATE addresses SET owner_key = ? WHERE owner_key = ?",
            (user_owner_key, guest_owner_key),
        )

    # 4. Merge seller follows
    follows = conn.execute(
        "SELECT seller_id FROM seller_follows WHERE owner_key = ?",
        (guest_owner_key,),
    ).fetchall()
    for row in follows:
        conn.execute(
            "INSERT OR IGNORE INTO seller_follows (owner_key, seller_id) VALUES (?, ?)",
            (user_owner_key, row["seller_id"]),
        )
    conn.execute("DELETE FROM seller_follows WHERE owner_key = ?", (guest_owner_key,))
