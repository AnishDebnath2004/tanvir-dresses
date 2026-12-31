"""Authentication, password hashing, and guest-to-user session helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from typing import Any

SESSION_COOKIE = "tanvir_session"
GUEST_COOKIE = "tanvir_guest"
CART_COOKIE = "tanvir_cart"
PBKDF2_ITERATIONS = 120_000
GUEST_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_SIGNING_SECRET = (
    os.environ.get("TANVIR_SECRET")
    or os.environ.get("VERCEL_PROJECT_ID")
    or "tanvir-dresses-signing-secret-2026"
).encode("utf-8")
_REVOKED_TOKENS: set[str] = set()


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
    keys = set(row.keys())
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "role": row["role"],
        "shop_name": row["shop_name"] or "",
        "shop_city": row["shop_city"] or "Surat, Gujarat",
        "upi_id": (row["upi_id"] if "upi_id" in keys else "") or "",
        "shop_rating": float(row["shop_rating"] or 4.4),
        "shop_followers": int(row["shop_followers"] or 0),
        "low_stock_threshold": int(row["low_stock_threshold"] if "low_stock_threshold" in keys and row["low_stock_threshold"] is not None else 10),
        "created_at": row["created_at"],
    }


def _sign_blob(raw_b64: str) -> str:
    return hmac.new(_SIGNING_SECRET, raw_b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]


def sign_payload(data: dict[str, Any]) -> str:
    """Serialize and HMAC-sign a compact JSON object into a URL-safe token."""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{b64}.{_sign_blob(b64)}"


def verify_signed_payload(token: str) -> dict[str, Any] | None:
    """Verify and decode a token produced by sign_payload()."""
    if not token or "." not in token:
        return None
    b64, _, sig = token.rpartition(".")
    if not b64 or not sig or not hmac.compare_digest(sig, _sign_blob(b64)):
        return None
    try:
        padded = b64 + ("=" * ((4 - len(b64) % 4) % 4))
        parsed = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def encode_cart_cookie(owner_key: str, items: list[dict[str, Any]]) -> str:
    """Encode owner-bound cart items into a signed cookie payload."""
    compact = [
        {
            "id": int(it["id"]),
            "p": int(it["product_id"]),
            "s": str(it.get("size") or "Free Size")[:40],
            "c": str(it.get("color") or "")[:40],
            "r": "defect_only" if it.get("return_type") == "defect_only" else "all",
            "q": max(1, min(10, int(it.get("quantity") or 1))),
            "m": max(0, int(it.get("resell_margin") or 0)),
        }
        for it in items
    ]
    return sign_payload({"o": owner_key, "items": compact})


def decode_cart_cookie(token: str, expected_owner_key: str) -> list[dict[str, Any]] | None:
    """Decode signed cart cookie when signature is valid and owner_key matches."""
    data = verify_signed_payload(token)
    if not data or data.get("o") != expected_owner_key:
        return None
    raw_items = data.get("items")
    if not isinstance(raw_items, list):
        return None
    cleaned: list[dict[str, Any]] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        try:
            pid = int(it["p"])
            qty = max(1, min(10, int(it["q"])))
        except (KeyError, TypeError, ValueError):
            continue
        if pid < 1:
            continue
        cleaned.append(
            {
                "id": int(it.get("id") or 0),
                "product_id": pid,
                "size": str(it.get("s") or "Free Size")[:40],
                "color": str(it.get("c") or "")[:40],
                "return_type": "defect_only" if it.get("r") == "defect_only" else "all",
                "quantity": qty,
                "resell_margin": max(0, int(it.get("m") or 0)),
            }
        )
    return cleaned


def create_session(
    conn: sqlite3.Connection,
    user_id: int,
    days: int = 14,
    *,
    store: Any = None,
) -> str:
    """Persist a new authenticated session token and return it."""
    now = utc_now()
    expires = now + timedelta(days=days)
    exp_ts = int(expires.timestamp())
    user_row = (
        store.users_orders.get_user_by_id(user_id)
        if store is not None
        else conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    )
    claims = {
        "u": int(user_id),
        "exp": exp_ts,
        "j": secrets.token_urlsafe(10),
    }
    if user_row:
        claims.update(
            {
                "n": user_row["name"],
                "e": user_row["email"],
                "p": user_row["phone"],
                "r": user_row["role"],
                "sn": user_row["shop_name"] or "",
                "sc": user_row["shop_city"] or "Surat, Gujarat",
                "up": (user_row["upi_id"] if "upi_id" in user_row.keys() else "") or "",
            }
        )
    token = f"v2.{sign_payload(claims)}"
    if store is not None:
        store.set_session(token, int(user_id), utc_iso(now), utc_iso(expires))
    else:
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user_id, utc_iso(now), utc_iso(expires)),
        )
    return token


def delete_session(conn: sqlite3.Connection, token: str, *, store: Any = None) -> None:
    """Revoke an active session token."""
    if token:
        _REVOKED_TOKENS.add(token)
        if store is not None:
            store.delete_session(token)
        else:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def get_user_from_token(conn: sqlite3.Connection, token: str, *, store: Any = None) -> dict[str, Any] | None:
    """Lookup active user by session token, cleaning up expired tokens."""
    if not token or token in _REVOKED_TOKENS:
        return None
    if store is not None:
        sess = store.get_session(token)
        if sess:
            try:
                expires_at = datetime.fromisoformat(sess["expires_at"])
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
            except ValueError:
                delete_session(conn, token, store=store)
                return None
            if expires_at <= utc_now():
                delete_session(conn, token, store=store)
                return None
            user_row = store.users_orders.get_user_by_id(int(sess["user_id"]))
            return serialize_user(user_row) if user_row else None

        # Only allow stateless SQLite fallback when Redis is NOT configured
        # (and never bypass explicit logout in Redis or Supabase DB sessions).
        if (
            os.environ.get("VERCEL")
            and token.startswith("v2.")
            and store.state.backend_name != "redis"
            and store.users_orders.backend_name == "sqlite"
        ):
            pass  # fall through to existing SQLite cross-container recovery below
        else:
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
        # Cross-container fallback for Vercel ephemeral SQLite: verify signed session token.
        if os.environ.get("VERCEL") and token.startswith("v2."):
            claims = verify_signed_payload(token[3:])
            if not claims:
                return None
            try:
                uid = int(claims["u"])
                exp_ts = int(claims["exp"])
            except (KeyError, TypeError, ValueError):
                return None
            if exp_ts <= int(utc_now().timestamp()):
                return None
            user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            if not user_row and claims.get("n"):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users (
                        id, name, email, phone, password_hash, role, shop_name, shop_city, upi_id, created_at
                    ) VALUES (?, ?, ?, ?, '!serverless-session', ?, ?, ?, ?, ?)
                    """,
                    (
                        uid,
                        str(claims["n"]),
                        claims.get("e"),
                        claims.get("p"),
                        str(claims.get("r") or "buyer"),
                        str(claims.get("sn") or ""),
                        str(claims.get("sc") or "Surat, Gujarat"),
                        str(claims.get("up") or ""),
                        utc_iso(),
                    ),
                )
                user_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            if user_row:
                exp_iso = utc_iso(datetime.fromtimestamp(exp_ts, tz=timezone.utc))
                conn.execute(
                    "INSERT OR IGNORE INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                    (token, uid, utc_iso(), exp_iso),
                )
                return serialize_user(user_row)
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
    *,
    store: Any = None,
) -> tuple[dict[str, Any] | None, str, str | None]:
    """Resolve authenticated user or guest owner_key from request cookies.

    Returns (user_or_none, owner_key, new_guest_token_if_created).
    """
    cookies = parse_cookies(cookie_header)
    session_token = cookies.get(SESSION_COOKIE, "")
    user = get_user_from_token(conn, session_token, store=store)
    if user:
        return user, f"user:{user['id']}", None

    guest_token = cookies.get(GUEST_COOKIE, "")
    if guest_token and GUEST_TOKEN_RE.match(guest_token):
        return None, f"guest:{guest_token}", None

    fresh_guest = secrets.token_urlsafe(16)
    return None, f"guest:{fresh_guest}", fresh_guest


def merge_guest_data(
    conn: sqlite3.Connection,
    guest_owner_key: str,
    user_id: int,
    *,
    store: Any = None,
) -> None:
    """Merge guest cart, wishlist, addresses, and seller follows into user account."""
    if not guest_owner_key or not guest_owner_key.startswith("guest:"):
        return
    user_owner_key = f"user:{user_id}"
    if store is not None:
        store.state.merge_guest_cart(
            guest_owner_key,
            user_owner_key,
            lambda pid: int((store.catalog.get_product(pid) or {}).get("stock") or 1),
        )
        store.users_orders.merge_owner_relations(guest_owner_key, user_owner_key, int(user_id))
        return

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
