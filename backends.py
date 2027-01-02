"""Storage, session, cart, and search backend adapters for TANVIR DRESSES.

Maps each marketplace domain onto its configured cloud store while preserving
automatic SQLite fallback when a service's environment variables are absent
or `TANVIR_FORCE_SQLITE=1` is set:

1. Supabase (PostgREST) -> Users, Orders, Payments, Reviews, Addresses, Wishlist, Follows
2. MongoDB              -> Product Catalogue, Categories, Uploaded Media
3. Redis (Upstash/TCP)  -> Shopping Cart & Sessions (with TTLs)
4. Elasticsearch        -> Product Search Engine (with MongoDB/SQLite hydration)
"""

from __future__ import annotations

import base64
import gzip
import http.client
import json
import sqlite3
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from env_loader import (
    get_elasticsearch_config,
    get_mongodb_config,
    get_redis_config,
    get_supabase_config,
)
from seed_data import SEED_CATEGORIES

SESSION_TTL_SECONDS = 14 * 24 * 60 * 60
CART_TTL_SECONDS = 30 * 24 * 60 * 60

_CLIENT_CACHE: dict[tuple[str, str], Any] = {}
_INIT_FLAGS: set[str] = set()
_HTTP_POOL_LOCK = threading.Lock()
_HTTP_POOL: dict[tuple[str, str, int], list[tuple[http.client.HTTPConnection, float]]] = {}
_HTTP_SSL_CONTEXT = ssl.create_default_context()
_HTTP_IDLE_TTL = 25.0
_HTTP_MAX_PER_HOST = 8
_UPLOAD_CACHE_LOCK = threading.Lock()
_UPLOAD_IMAGE_CACHE: OrderedDict[tuple[str, str, str], tuple[bytes, str]] = OrderedDict()
_UPLOAD_CACHE_MAX = 48
_META_CACHE_LOCK = threading.Lock()
_USER_CACHE: dict[tuple[str, int], tuple[dict[str, Any], float]] = {}
_MONGO_CATS_CACHE: dict[str, tuple[list[dict[str, Any]], float]] = {}
_MONGO_COUNTS_CACHE: dict[str, tuple[dict[str, int], float]] = {}
_META_CACHE_TTL = 25.0


class BackendError(Exception):
    """Domain/storage error carrying an HTTP status code and safe message."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)


def _log_warn(msg: str) -> None:
    print(f"[tanvir-dresses] {msg}", file=sys.stderr)


def _utc_iso(days_offset: int = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days_offset)
    return dt.replace(microsecond=0).isoformat()


def _parse_json_list(raw: Any, default: list[Any] | None = None) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
            if isinstance(val, list):
                return val
        except ValueError:
            pass
    return list(default or [])


def _normalize_user_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["email"] = str(d.get("email") or "")
    d["phone"] = str(d.get("phone") or "")
    d["role"] = str(d.get("role") or "buyer")
    d["shop_name"] = str(d.get("shop_name") or "")
    d["shop_city"] = str(d.get("shop_city") or "Surat, Gujarat")
    d["upi_id"] = str(d.get("upi_id") or "")
    d["shop_rating"] = float(d.get("shop_rating") if d.get("shop_rating") is not None else 4.4)
    d["shop_followers"] = int(d.get("shop_followers") if d.get("shop_followers") is not None else 150)
    d["low_stock_threshold"] = int(d["low_stock_threshold"]) if d.get("low_stock_threshold") is not None else 10
    d["created_at"] = str(d.get("created_at") or "")
    return d


def _normalize_category_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d.pop("_id", None)
    d["id"] = int(d.get("id") or 0)
    d["slug"] = str(d.get("slug") or "")
    d["name"] = str(d.get("name") or "")
    d["tagline"] = str(d.get("tagline") or "")
    if "subcategories" in d and isinstance(d["subcategories"], list):
        subs = d["subcategories"]
    else:
        subs = _parse_json_list(d.get("subcategories_json"), [])
    d["subcategories_json"] = json.dumps(subs)
    d["image"] = str(d.get("image") or "/api/placeholder/women-ethnic.svg")
    d["sort_order"] = int(d.get("sort_order") or 0)
    return d


def _normalize_product_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d.pop("_id", None)
    d["id"] = int(d["id"])
    d["seller_id"] = int(d["seller_id"])
    d["code"] = str(d.get("code") or f"TD-{d['id']:05d}")
    mrp = max(1, int(d.get("mrp") or 1))
    price = max(1, int(d.get("price") or 1))
    d["mrp"] = mrp
    d["price"] = price
    d["discount_pct"] = max(0, round((mrp - price) * 100 / mrp)) if mrp > price else 0
    d["wrong_defect_discount"] = int(d.get("wrong_defect_discount") if d.get("wrong_defect_discount") is not None else 20)
    d["rating"] = float(d.get("rating") if d.get("rating") is not None else 4.2)
    d["rating_count"] = int(d.get("rating_count") or 0)
    d["review_count"] = int(d.get("review_count") or 0)
    d["stock"] = int(d.get("stock") if d.get("stock") is not None else 0)
    d["fabric"] = str(d.get("fabric") or "")
    d["brand"] = str(d.get("brand") or "")
    d["free_delivery"] = 1 if int(bool(d.get("free_delivery", 1))) else 0
    d["cod_available"] = 1 if int(bool(d.get("cod_available", 1))) else 0
    d["m_trusted"] = 1 if int(bool(d.get("m_trusted", 1))) else 0
    d["dispatch_days"] = int(d.get("dispatch_days") if d.get("dispatch_days") is not None else 2)
    d["country_of_origin"] = str(d.get("country_of_origin") or "India")
    d["is_active"] = 1 if int(bool(d.get("is_active", 1))) else 0
    d["created_at"] = str(d.get("created_at") or "")

    for json_col, list_col, fallback in (
        ("images_json", "images", ["/api/placeholder/product-default.svg"]),
        ("sizes_json", "sizes", ["Free Size"]),
        ("colors_json", "colors", ["Default"]),
    ):
        if json_col in d and d.get(json_col) not in (None, ""):
            parsed = _parse_json_list(d.get(json_col), fallback)
        elif list_col in d and isinstance(d[list_col], list):
            parsed = d[list_col]
        else:
            parsed = _parse_json_list(d.get(json_col), fallback)
        d[json_col] = json.dumps(parsed)
    return d


def _normalize_order_row(row: Any, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["user_id"] = int(d["user_id"]) if d.get("user_id") is not None else None
    d["subtotal"] = int(d.get("subtotal") or 0)
    d["product_discount"] = int(d.get("product_discount") or 0)
    d["return_type_discount"] = int(d.get("return_type_discount") or 0)
    d["coupon_discount"] = int(d.get("coupon_discount") or 0)
    d["upi_discount"] = int(d.get("upi_discount") or 0)
    d["delivery_fee"] = int(d.get("delivery_fee") or 0)
    d["packaging_fee"] = round(float(d.get("packaging_fee") or 0), 2)
    d["is_resell"] = 1 if int(bool(d.get("is_resell", 0))) else 0
    d["resell_margin_total"] = int(d.get("resell_margin_total") or 0)
    d["total_payable"] = round(float(d.get("total_payable") or 0), 2)
    if items is not None:
        d["items"] = items
    return d


def _normalize_order_item_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["order_id"] = int(d["order_id"])
    d["product_id"] = int(d["product_id"])
    d["seller_id"] = int(d["seller_id"])
    d["quantity"] = int(d["quantity"])
    d["unit_price"] = int(d["unit_price"])
    d["unit_mrp"] = int(d.get("unit_mrp") or d["unit_price"])
    d["unit_effective_price"] = int(d.get("unit_effective_price") or d["unit_price"])
    d["unit_resell_margin"] = int(d.get("unit_resell_margin") or 0)
    d["line_total"] = int(d["line_total"])
    d["item_status"] = str(d.get("item_status") or "Placed")
    return d


def _normalize_address_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["landmark"] = str(d.get("landmark") or "")
    d["address_type"] = str(d.get("address_type") or "Home")
    d["is_default"] = 1 if int(bool(d.get("is_default"))) else 0
    return d


def _normalize_review_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["product_id"] = int(d["product_id"])
    d["user_id"] = int(d["user_id"]) if d.get("user_id") is not None else None
    d["rating"] = int(d["rating"])
    d["verified_purchase"] = 1 if int(bool(d.get("verified_purchase"))) else 0
    d["helpful_count"] = int(d.get("helpful_count") or 0)
    return d


def _normalize_email_log_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["seller_id"] = int(d["seller_id"])
    d["order_id"] = int(d["order_id"]) if d.get("order_id") is not None else None
    d["order_number"] = str(d.get("order_number") or "")
    d["recipient_email"] = str(d.get("recipient_email") or "")
    d["event_type"] = str(d.get("event_type") or "placed")
    d["subject"] = str(d.get("subject") or "")
    d["provider"] = str(d.get("provider") or "unconfigured")
    d["status"] = str(d.get("status") or "")
    d["error_message"] = str(d.get("error_message") or "")
    d["created_at"] = str(d.get("created_at") or "")
    return d


def _normalize_order_request_row(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["id"] = int(d["id"])
    d["order_id"] = int(d["order_id"])
    d["order_item_id"] = int(d["order_item_id"]) if d.get("order_item_id") is not None else None
    d["seller_id"] = int(d["seller_id"])
    d["owner_key"] = str(d.get("owner_key") or "")
    d["request_type"] = str(d.get("request_type") or "")
    d["status"] = str(d.get("status") or "Requested")
    d["reason"] = str(d.get("reason") or "")
    d["notes"] = str(d.get("notes") or "")
    d["exchange_size"] = str(d.get("exchange_size") or "")
    d["exchange_color"] = str(d.get("exchange_color") or "")
    d["refund_amount"] = round(float(d.get("refund_amount") or 0), 2)
    d["refund_upi_id"] = str(d.get("refund_upi_id") or "")
    d["refund_reference"] = str(d.get("refund_reference") or "")
    d["refund_status"] = str(d.get("refund_status") or "None")
    d["created_at"] = str(d.get("created_at") or "")
    d["updated_at"] = str(d.get("updated_at") or d["created_at"])
    return d


def _acquire_http_conn(scheme: str, host: str, port: int, timeout: float) -> tuple[http.client.HTTPConnection, bool]:
    key = (scheme, host, port)
    now = time.monotonic()
    with _HTTP_POOL_LOCK:
        bucket = _HTTP_POOL.get(key)
        while bucket:
            conn, ts = bucket.pop()
            if (now - ts) <= _HTTP_IDLE_TTL and conn.sock is not None:
                try:
                    conn.timeout = timeout
                    conn.sock.settimeout(timeout)
                    return conn, True
                except OSError:
                    pass
            try:
                conn.close()
            except Exception:
                pass
    if scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            host,
            port,
            timeout=timeout,
            context=_HTTP_SSL_CONTEXT,
        )
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    return conn, False


def _release_http_conn(scheme: str, host: str, port: int, conn: http.client.HTTPConnection) -> None:
    key = (scheme, host, port)
    now = time.monotonic()
    with _HTTP_POOL_LOCK:
        bucket = _HTTP_POOL.setdefault(key, [])
        if len(bucket) < _HTTP_MAX_PER_HOST:
            bucket.append((conn, now))
            return
    try:
        conn.close()
    except Exception:
        pass


def _default_http_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body_bytes: bytes | None,
    timeout: float,
) -> tuple[int, bytes]:
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.hostname or ""
    if scheme not in {"http", "https"} or not host:
        req = urllib.request.Request(url, data=body_bytes, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return int(resp.status), resp.read()
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read()

    port = parsed.port or (443 if scheme == "https" else 80)
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"

    req_headers = dict(headers)
    if parsed.port is not None and not any(k.lower() == "host" for k in req_headers):
        req_headers["Host"] = f"{host}:{port}"
    if not any(k.lower() == "accept-encoding" for k in req_headers):
        req_headers["Accept-Encoding"] = "gzip, identity"
    if not any(k.lower() == "connection" for k in req_headers):
        req_headers["Connection"] = "keep-alive"

    for attempt in range(2):
        conn, reused = _acquire_http_conn(scheme, host, port, timeout)
        try:
            conn.request(method, target, body=body_bytes, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            encoding = str(resp.getheader("Content-Encoding") or "").lower()
            if "gzip" in encoding and raw:
                raw = gzip.decompress(raw)
            status = int(resp.status)
            conn_hdr = str(resp.getheader("Connection") or "").lower()
            if resp.will_close or conn_hdr == "close":
                conn.close()
            else:
                _release_http_conn(scheme, host, port, conn)
            return status, raw
        except (http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionResetError, BrokenPipeError) as exc:
            try:
                conn.close()
            except Exception:
                pass
            if reused and attempt == 0:
                continue
            raise urllib.error.URLError(exc) from exc
        except http.client.HTTPException as exc:
            try:
                conn.close()
            except Exception:
                pass
            raise urllib.error.URLError(exc) from exc
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise
    raise urllib.error.URLError("HTTP keep-alive retry exhausted")


# ---------------------------------------------------------------------------
# 1. Supabase (PostgREST) Store — Users, Orders, Payments, Reviews, Addresses
# ---------------------------------------------------------------------------


class SupabaseUserOrderStore:
    """Supabase PostgREST adapter for users, addresses, reviews, orders & payments."""

    backend_name = "supabase"

    def __init__(
        self,
        url: str,
        key: str,
        *,
        transport: Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]] | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.key = key
        self._transport = transport or _default_http_transport

    def _headers(self, *, prefer: str | None = None, has_body: bool = False) -> dict[str, str]:
        headers = {
            "apikey": self.key,
            "Accept": "application/json",
            # Non-browser User-Agent is required so sb_secret_ keys are never flagged.
            "User-Agent": "TanvirDressesServer/1.0",
        }
        # Modern Supabase `sb_secret_...` / `sb_publishable_...` keys are API keys,
        # not JWTs; sending `Authorization: Bearer sb_secret_...` triggers 401.
        if not self.key.startswith(("sb_secret_", "sb_publishable_")):
            headers["Authorization"] = f"Bearer {self.key}"
        if has_body:
            headers["Content-Type"] = "application/json"
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _request(
        self,
        method: str,
        table: str,
        query: str = "",
        *,
        payload: Any = None,
        prefer: str | None = None,
        conflict_msg: str | None = None,
    ) -> Any:
        endpoint = f"{self.url}/rest/v1/{table}"
        if query:
            endpoint = f"{endpoint}?{query}"
        body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = self._headers(prefer=prefer, has_body=body_bytes is not None)
        try:
            status, raw = self._transport(method, endpoint, headers, body_bytes, 12.0)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BackendError(502, f"Unable to reach Supabase service: {exc}") from exc

        text = raw.decode("utf-8", errors="replace").strip()
        if status >= 400:
            lower = text.lower()
            if status == 409 or "duplicate key" in lower or "23505" in lower:
                raise BackendError(409, conflict_msg or "An account with this email or phone already exists.")
            if (
                "pgrst205" in lower
                or "pgrst204" in lower
                or "42p01" in lower
                or "invalid input syntax for type integer" in lower
                or "could not find the table" in lower
                or "does not exist" in lower
            ):
                raise BackendError(
                    503,
                    "Supabase schema is missing required tables or columns. Run the latest supabase_schema.sql in Supabase SQL Editor.",
                )
            msg = text
            try:
                err_obj = json.loads(text)
                msg = str(err_obj.get("message") or err_obj.get("hint") or err_obj.get("error") or text)
            except ValueError:
                pass
            if status in {401, 403}:
                raise BackendError(502, f"Supabase authentication failed ({status}): {msg}")
            raise BackendError(502, f"Supabase error ({status}): {msg}")

        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError:
            return text

    @staticmethod
    def _q_eq(col: str, val: Any) -> str:
        return f"{col}=eq.{urllib.parse.quote(str(val), safe='')}"

    @staticmethod
    def _q_in(col: str, vals: list[Any]) -> str:
        joined = ",".join(urllib.parse.quote(str(v), safe="") for v in vals)
        return f"{col}=in.({joined})"

    # -- Users --

    def _user_cache_scope(self) -> str:
        return self.url if self._transport is _default_http_transport else f"mock:{id(self._transport)}"

    def _get_cached_user(self, user_id: int) -> dict[str, Any] | None:
        key = (self._user_cache_scope(), int(user_id))
        now = time.monotonic()
        with _META_CACHE_LOCK:
            entry = _USER_CACHE.get(key)
            if entry and (now - entry[1]) <= _META_CACHE_TTL:
                return dict(entry[0])
            if entry:
                _USER_CACHE.pop(key, None)
        return None

    def _put_cached_user(self, user: dict[str, Any]) -> None:
        key = (self._user_cache_scope(), int(user["id"]))
        now = time.monotonic()
        with _META_CACHE_LOCK:
            _USER_CACHE[key] = (dict(user), now)

    def _invalidate_cached_user(self, user_id: int) -> None:
        key = (self._user_cache_scope(), int(user_id))
        with _META_CACHE_LOCK:
            _USER_CACHE.pop(key, None)

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        cached = self._get_cached_user(user_id)
        if cached is not None:
            return cached
        rows = self._request("GET", "users", f"select=*&{self._q_eq('id', int(user_id))}&limit=1")
        if not rows:
            return None
        norm = _normalize_user_row(rows[0])
        self._put_cached_user(norm)
        return norm

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        rows = self._request("GET", "users", f"select=*&{self._q_eq('email', norm)}&limit=1")
        return _normalize_user_row(rows[0]) if rows else None

    def get_user_by_phone(self, phone: str) -> dict[str, Any] | None:
        norm = phone.strip()
        if not norm:
            return None
        rows = self._request("GET", "users", f"select=*&{self._q_eq('phone', norm)}&limit=1")
        return _normalize_user_row(rows[0]) if rows else None

    def get_user_by_identifier(self, ident: str) -> dict[str, Any] | None:
        clean = ident.strip()
        if not clean:
            return None
        if "@" in clean:
            return self.get_user_by_email(clean.lower())
        return self.get_user_by_phone(clean) or self.get_user_by_email(clean.lower())

    def get_users_by_ids(self, user_ids: list[int]) -> dict[int, dict[str, Any]]:
        unique = sorted({int(uid) for uid in user_ids if uid is not None})
        if not unique:
            return {}
        out: dict[int, dict[str, Any]] = {}
        missing: list[int] = []
        for uid in unique:
            cached = self._get_cached_user(uid)
            if cached is not None:
                out[uid] = cached
            else:
                missing.append(uid)
        if missing:
            rows = self._request("GET", "users", f"select=*&{self._q_in('id', missing)}")
            for r in rows or []:
                norm = _normalize_user_row(r)
                self._put_cached_user(norm)
                out[int(norm["id"])] = norm
        return out

    def create_user(self, data: dict[str, Any]) -> dict[str, Any]:
        email_val = str(data.get("email") or "").strip().lower() or None
        phone_val = str(data.get("phone") or "").strip() or None
        payload = {
            "name": data["name"],
            "email": email_val,
            "phone": phone_val,
            "password_hash": data["password_hash"],
            "role": str(data.get("role") or "buyer"),
            "shop_name": str(data.get("shop_name") or ""),
            "shop_city": str(data.get("shop_city") or "Surat, Gujarat"),
            "upi_id": str(data.get("upi_id") or ""),
            "shop_rating": float(data.get("shop_rating") if data.get("shop_rating") is not None else 4.4),
            "shop_followers": int(data.get("shop_followers") if data.get("shop_followers") is not None else 150),
            "created_at": str(data.get("created_at") or _utc_iso()),
        }
        rows = self._request(
            "POST",
            "users",
            payload=payload,
            prefer="return=representation",
            conflict_msg="An account with this email or phone number already exists.",
        )
        if not rows:
            raise BackendError(500, "Failed to create user in Supabase.")
        norm = _normalize_user_row(rows[0])
        self._put_cached_user(norm)
        return norm

    def update_user(self, user_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        if not fields:
            return self.get_user_by_id(user_id)
        rows = self._request(
            "PATCH",
            "users",
            self._q_eq("id", int(user_id)),
            payload=fields,
            prefer="return=representation",
        )
        if not rows:
            self._invalidate_cached_user(user_id)
            return None
        norm = _normalize_user_row(rows[0])
        self._put_cached_user(norm)
        return norm

    # -- Fallback Sessions --

    def create_db_session(self, token: str, user_id: int, created_at: str, expires_at: str) -> None:
        self._request(
            "POST",
            "sessions",
            payload={"token": token, "user_id": int(user_id), "created_at": created_at, "expires_at": expires_at},
            prefer="resolution=merge-duplicates",
        )

    def get_db_session(self, token: str) -> dict[str, Any] | None:
        rows = self._request("GET", "sessions", f"select=*&{self._q_eq('token', token)}&limit=1")
        if not rows:
            return None
        row = rows[0]
        return {
            "token": row["token"],
            "user_id": int(row["user_id"]),
            "created_at": str(row.get("created_at") or ""),
            "expires_at": str(row.get("expires_at") or ""),
        }

    def delete_db_session(self, token: str) -> None:
        self._request("DELETE", "sessions", self._q_eq("token", token))

    # -- Wishlist & Follows --

    def list_wishlist_ids(self, owner_key: str) -> list[int]:
        rows = self._request(
            "GET",
            "wishlist_items",
            f"select=product_id&{self._q_eq('owner_key', owner_key)}&order=id.desc",
        )
        return [int(r["product_id"]) for r in (rows or [])]

    def toggle_wishlist(self, owner_key: str, product_id: int) -> tuple[bool, list[int]]:
        pid = int(product_id)
        existing = self._request(
            "GET",
            "wishlist_items",
            f"select=id&{self._q_eq('owner_key', owner_key)}&{self._q_eq('product_id', pid)}&limit=1",
        )
        if existing:
            self._request("DELETE", "wishlist_items", self._q_eq("id", int(existing[0]["id"])))
            wishlisted = False
        else:
            self._request(
                "POST",
                "wishlist_items",
                payload={"owner_key": owner_key, "product_id": pid, "created_at": _utc_iso()},
                prefer="return=minimal",
            )
            wishlisted = True
        return wishlisted, self.list_wishlist_ids(owner_key)

    def list_followed_seller_ids(self, owner_key: str) -> set[int]:
        rows = self._request(
            "GET",
            "seller_follows",
            f"select=seller_id&{self._q_eq('owner_key', owner_key)}",
        )
        return {int(r["seller_id"]) for r in (rows or [])}

    def toggle_follow_seller(self, owner_key: str, seller_id: int) -> tuple[bool, int]:
        sid = int(seller_id)
        seller = self.get_user_by_id(sid)
        if not seller:
            raise BackendError(404, "Seller not found.")
        existing = self._request(
            "GET",
            "seller_follows",
            f"select=id&{self._q_eq('owner_key', owner_key)}&{self._q_eq('seller_id', sid)}&limit=1",
        )
        if existing:
            self._request("DELETE", "seller_follows", self._q_eq("id", int(existing[0]["id"])))
            new_followers = max(0, seller["shop_followers"] - 1)
            following = False
        else:
            self._request(
                "POST",
                "seller_follows",
                payload={"owner_key": owner_key, "seller_id": sid},
                prefer="return=minimal",
            )
            new_followers = seller["shop_followers"] + 1
            following = True
        updated = self.update_user(sid, {"shop_followers": new_followers})
        return following, int((updated or {}).get("shop_followers", new_followers))

    def merge_owner_relations(self, guest_key: str, user_key: str, user_id: int) -> None:
        if guest_key == user_key:
            return
        guest_wish = self._request(
            "GET", "wishlist_items", f"select=id,product_id&{self._q_eq('owner_key', guest_key)}"
        ) or []
        if guest_wish:
            user_pids = set(self.list_wishlist_ids(user_key))
            for item in guest_wish:
                if int(item["product_id"]) in user_pids:
                    self._request("DELETE", "wishlist_items", self._q_eq("id", int(item["id"])))
                else:
                    self._request(
                        "PATCH",
                        "wishlist_items",
                        self._q_eq("id", int(item["id"])),
                        payload={"owner_key": user_key},
                    )

        guest_follows = self._request(
            "GET", "seller_follows", f"select=id,seller_id&{self._q_eq('owner_key', guest_key)}"
        ) or []
        if guest_follows:
            user_sids = self.list_followed_seller_ids(user_key)
            for row in guest_follows:
                sid = int(row["seller_id"])
                if sid in user_sids:
                    self._request("DELETE", "seller_follows", self._q_eq("id", int(row["id"])))
                    seller = self.get_user_by_id(sid)
                    if seller:
                        self.update_user(sid, {"shop_followers": max(0, seller["shop_followers"] - 1)})
                else:
                    self._request(
                        "PATCH",
                        "seller_follows",
                        self._q_eq("id", int(row["id"])),
                        payload={"owner_key": user_key},
                    )

        user_addrs = self.list_addresses(user_key)
        has_default = any(bool(a["is_default"]) for a in user_addrs)
        if has_default:
            self._request(
                "PATCH",
                "addresses",
                self._q_eq("owner_key", guest_key),
                payload={"owner_key": user_key, "is_default": 0},
            )
        else:
            self._request(
                "PATCH",
                "addresses",
                self._q_eq("owner_key", guest_key),
                payload={"owner_key": user_key},
            )

        self._request(
            "PATCH",
            "orders",
            self._q_eq("owner_key", guest_key),
            payload={"owner_key": user_key, "user_id": int(user_id)},
        )
        try:
            self._request(
                "PATCH",
                "order_requests",
                self._q_eq("owner_key", guest_key),
                payload={"owner_key": user_key},
            )
        except BackendError as exc:
            if exc.status != 503:
                raise

    # -- Addresses --

    def list_addresses(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "addresses",
            f"select=*&{self._q_eq('owner_key', owner_key)}&order=is_default.desc,id.desc",
        )
        return [_normalize_address_row(r) for r in (rows or [])]

    def get_address(self, owner_key: str, addr_id: int) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "addresses",
            f"select=*&{self._q_eq('id', int(addr_id))}&{self._q_eq('owner_key', owner_key)}&limit=1",
        )
        return _normalize_address_row(rows[0]) if rows else None

    def create_address(self, owner_key: str, data: dict[str, Any]) -> dict[str, Any]:
        existing = self.list_addresses(owner_key)
        is_default = 1 if (data.get("is_default") or not existing) else 0
        if is_default and existing:
            self._request(
                "PATCH",
                "addresses",
                self._q_eq("owner_key", owner_key),
                payload={"is_default": 0},
            )
        payload = {
            "owner_key": owner_key,
            "full_name": data["full_name"],
            "phone": data["phone"],
            "house": data["house"],
            "street": data["street"],
            "landmark": str(data.get("landmark") or ""),
            "pincode": data["pincode"],
            "city": data["city"],
            "state": data["state"],
            "address_type": str(data.get("address_type") or "Home"),
            "is_default": is_default,
            "created_at": str(data.get("created_at") or _utc_iso()),
        }
        rows = self._request("POST", "addresses", payload=payload, prefer="return=representation")
        if not rows:
            raise BackendError(500, "Failed to save address.")
        return _normalize_address_row(rows[0])

    def update_address(self, owner_key: str, addr_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_address(owner_key, addr_id)
        if not existing:
            return None
        if fields.get("is_default"):
            self._request("PATCH", "addresses", self._q_eq("owner_key", owner_key), payload={"is_default": 0})
        rows = self._request(
            "PATCH",
            "addresses",
            f"{self._q_eq('id', int(addr_id))}&{self._q_eq('owner_key', owner_key)}",
            payload=fields,
            prefer="return=representation",
        )
        return _normalize_address_row(rows[0]) if rows else existing

    def delete_address(self, owner_key: str, addr_id: int) -> bool:
        existing = self.get_address(owner_key, addr_id)
        if not existing:
            return False
        self._request(
            "DELETE",
            "addresses",
            f"{self._q_eq('id', int(addr_id))}&{self._q_eq('owner_key', owner_key)}",
        )
        if existing["is_default"]:
            remaining = self.list_addresses(owner_key)
            if remaining:
                self._request(
                    "PATCH",
                    "addresses",
                    self._q_eq("id", remaining[0]["id"]),
                    payload={"is_default": 1},
                )
        return True

    # -- Reviews --

    def list_reviews(self, product_id: int) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "reviews",
            f"select=*&{self._q_eq('product_id', int(product_id))}&order=id.desc",
        )
        return [_normalize_review_row(r) for r in (rows or [])]

    def has_user_purchased_product(self, owner_key: str, product_id: int) -> bool:
        orders = self._request(
            "GET",
            "orders",
            f"select=id&{self._q_eq('owner_key', owner_key)}&status=neq.Cancelled",
        ) or []
        if not orders:
            return False
        order_ids = [int(o["id"]) for o in orders]
        items = self._request(
            "GET",
            "order_items",
            f"select=id&{self._q_in('order_id', order_ids)}&{self._q_eq('product_id', int(product_id))}&limit=1",
        )
        return bool(items)

    def create_review(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "product_id": int(data["product_id"]),
            "user_id": int(data["user_id"]) if data.get("user_id") is not None else None,
            "reviewer_name": data["reviewer_name"],
            "rating": int(data["rating"]),
            "title": str(data.get("title") or ""),
            "comment": data["comment"],
            "verified_purchase": 1 if data.get("verified_purchase") else 0,
            "helpful_count": 0,
            "created_at": str(data.get("created_at") or _utc_iso()),
        }
        rows = self._request("POST", "reviews", payload=payload, prefer="return=representation")
        if not rows:
            raise BackendError(500, "Failed to save review.")
        return _normalize_review_row(rows[0])

    def increment_review_helpful(self, review_id: int) -> int | None:
        rows = self._request("GET", "reviews", f"select=*&{self._q_eq('id', int(review_id))}&limit=1")
        if not rows:
            return None
        next_count = int(rows[0].get("helpful_count") or 0) + 1
        updated = self._request(
            "PATCH",
            "reviews",
            self._q_eq("id", int(review_id)),
            payload={"helpful_count": next_count},
            prefer="return=representation",
        )
        return int(updated[0]["helpful_count"]) if updated else next_count

    # -- Orders & Payments --

    def create_order(self, order_data: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
        order_payload = {
            "order_number": order_data["order_number"],
            "owner_key": order_data["owner_key"],
            "user_id": int(order_data["user_id"]) if order_data.get("user_id") is not None else None,
            "customer_name": order_data["customer_name"],
            "customer_phone": order_data["customer_phone"],
            "shipping_address_json": order_data["shipping_address_json"],
            "payment_method": order_data["payment_method"],
            "payment_status": order_data["payment_status"],
            "coupon_code": str(order_data.get("coupon_code") or ""),
            "subtotal": int(order_data["subtotal"]),
            "product_discount": int(order_data.get("product_discount") or 0),
            "return_type_discount": int(order_data.get("return_type_discount") or 0),
            "coupon_discount": int(order_data.get("coupon_discount") or 0),
            "upi_discount": int(order_data.get("upi_discount") or 0),
            "delivery_fee": int(order_data.get("delivery_fee") or 0),
            "packaging_fee": round(float(order_data.get("packaging_fee") or 0), 2),
            "is_resell": 1 if order_data.get("is_resell") else 0,
            "resell_margin_total": int(order_data.get("resell_margin_total") or 0),
            "total_payable": round(float(order_data["total_payable"]), 2),
            "status": str(order_data.get("status") or "Placed"),
            "tracking_steps_json": order_data["tracking_steps_json"],
            "estimated_delivery": order_data["estimated_delivery"],
            "created_at": str(order_data.get("created_at") or _utc_iso()),
        }
        order_rows = self._request("POST", "orders", payload=order_payload, prefer="return=representation")
        if not order_rows:
            raise BackendError(500, "Failed to create order in Supabase.")
        created_order = _normalize_order_row(order_rows[0])
        oid = created_order["id"]

        item_payloads = [
            {
                "order_id": oid,
                "product_id": int(it["product_id"]),
                "seller_id": int(it["seller_id"]),
                "product_title": it["product_title"],
                "product_code": it["product_code"],
                "product_image": it["product_image"],
                "size": it["size"],
                "color": it["color"],
                "return_type": it["return_type"],
                "quantity": int(it["quantity"]),
                "unit_price": int(it["unit_price"]),
                "unit_mrp": int(it["unit_mrp"]),
                "unit_effective_price": int(it["unit_effective_price"]),
                "unit_resell_margin": int(it.get("unit_resell_margin") or 0),
                "line_total": int(it["line_total"]),
                "item_status": str(it.get("item_status") or "Placed"),
            }
            for it in items
        ]
        self._request("POST", "order_items", payload=item_payloads, prefer="return=representation")
        return self._hydrate_order_items([created_order])[0]

    def _hydrate_order_items(self, orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not orders:
            return []
        order_ids = [int(o["id"]) for o in orders]
        rows = self._request(
            "GET",
            "order_items",
            f"select=*&{self._q_in('order_id', order_ids)}&order=id.asc",
        ) or []
        seller_ids = [int(r["seller_id"]) for r in rows]
        sellers = self.get_users_by_ids(seller_ids)
        by_order: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            it = _normalize_order_item_row(row)
            seller = sellers.get(it["seller_id"], {})
            it["seller_upi_id"] = str(seller.get("upi_id") or "")
            it["seller_shop_name"] = str(seller.get("shop_name") or seller.get("name") or "")
            by_order.setdefault(it["order_id"], []).append(it)
        for o in orders:
            o["items"] = by_order.get(int(o["id"]), [])
        return orders

    def list_orders_for_owner(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self._request(
            "GET",
            "orders",
            f"select=*&{self._q_eq('owner_key', owner_key)}&order=id.desc",
        ) or []
        return self._hydrate_order_items([_normalize_order_row(r) for r in rows])

    def get_order(self, ident: str | int, *, owner_key: str | None = None) -> dict[str, Any] | None:
        ident_str = str(ident).strip()
        q = self._q_eq("id", int(ident_str)) if ident_str.isdigit() else self._q_eq("order_number", ident_str.upper())
        if owner_key is not None:
            q = f"{q}&{self._q_eq('owner_key', owner_key)}"
        rows = self._request("GET", "orders", f"select=*&{q}&limit=1")
        if not rows:
            return None
        return self._hydrate_order_items([_normalize_order_row(rows[0])])[0]

    def update_order(
        self,
        order_id: int,
        fields: dict[str, Any],
        *,
        sync_item_status: str | None = None,
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "orders",
            self._q_eq("id", int(order_id)),
            payload=fields,
            prefer="return=representation",
        )
        if not rows:
            return None
        if sync_item_status is not None:
            self._request(
                "PATCH",
                "order_items",
                self._q_eq("order_id", int(order_id)),
                payload={"item_status": sync_item_status},
            )
        return self._hydrate_order_items([_normalize_order_row(rows[0])])[0]

    def has_orders_for_product(self, product_id: int) -> bool:
        rows = self._request(
            "GET",
            "order_items",
            f"select=id&{self._q_eq('product_id', int(product_id))}&limit=1",
        )
        return bool(rows)

    def list_supplier_order_rows(self, seller_id: int) -> list[dict[str, Any]]:
        item_rows = self._request(
            "GET",
            "order_items",
            f"select=*&{self._q_eq('seller_id', int(seller_id))}&order=id.desc",
        ) or []
        if not item_rows:
            return []
        order_ids = sorted({int(r["order_id"]) for r in item_rows}, reverse=True)
        order_rows = self._request("GET", "orders", f"select=*&{self._q_in('id', order_ids)}") or []
        orders_by_id = {int(o["id"]): o for o in order_rows}
        out: list[dict[str, Any]] = []
        for it in item_rows:
            parent = orders_by_id.get(int(it["order_id"]))
            if not parent:
                continue
            merged = _normalize_order_item_row(it)
            merged["order_id"] = int(parent["id"])
            merged["order_number"] = parent["order_number"]
            merged["order_status"] = parent["status"]
            merged["customer_name"] = parent["customer_name"]
            merged["customer_phone"] = parent["customer_phone"]
            merged["payment_method"] = parent["payment_method"]
            merged["payment_status"] = parent["payment_status"]
            merged["shipping_address_json"] = parent["shipping_address_json"]
            merged["estimated_delivery"] = parent.get("estimated_delivery", "")
            merged["delivery_fee"] = int(parent.get("delivery_fee") or 0)
            merged["packaging_fee"] = round(float(parent.get("packaging_fee") or 0), 2)
            merged["total_payable"] = round(float(parent.get("total_payable") or 0), 2)
            merged["tracking_steps_json"] = parent.get("tracking_steps_json", "[]")
            merged["created_at"] = parent["created_at"]
            out.append(merged)
        return out

    def get_order_item_for_seller(self, item_id: int, seller_id: int) -> dict[str, Any] | None:
        item_rows = self._request(
            "GET",
            "order_items",
            f"select=*&{self._q_eq('id', int(item_id))}&{self._q_eq('seller_id', int(seller_id))}&limit=1",
        )
        if not item_rows:
            return None
        it = _normalize_order_item_row(item_rows[0])
        parent = self._request(
            "GET",
            "orders",
            f"select=status,order_number,payment_method,payment_status,total_payable,tracking_steps_json&{self._q_eq('id', it['order_id'])}&limit=1",
        )
        if not parent:
            return None
        it["order_status"] = parent[0]["status"]
        it["order_number"] = parent[0].get("order_number", "")
        it["payment_method"] = parent[0].get("payment_method", "")
        it["payment_status"] = parent[0].get("payment_status", "")
        it["total_payable"] = round(float(parent[0].get("total_payable") or 0), 2)
        it["tracking_steps_json"] = parent[0]["tracking_steps_json"]
        return it

    def update_order_item_and_parent(
        self,
        item_id: int,
        order_id: int,
        item_status: str,
        order_fields: dict[str, Any],
        *,
        item_fields: dict[str, Any] | None = None,
    ) -> None:
        item_payload = {"item_status": item_status}
        if item_fields:
            item_payload.update(item_fields)
        self._request(
            "PATCH",
            "order_items",
            self._q_eq("id", int(item_id)),
            payload=item_payload,
        )
        if order_fields:
            self._request(
                "PATCH",
                "orders",
                self._q_eq("id", int(order_id)),
                payload=order_fields,
            )

    # -- Email Delivery Logs --

    def create_email_log(self, data: dict[str, Any]) -> dict[str, Any] | None:
        payload = {
            "seller_id": int(data["seller_id"]),
            "order_id": int(data["order_id"]) if data.get("order_id") is not None else None,
            "order_number": str(data.get("order_number") or ""),
            "recipient_email": str(data.get("recipient_email") or ""),
            "event_type": str(data.get("event_type") or "placed"),
            "subject": str(data.get("subject") or ""),
            "provider": str(data.get("provider") or "unconfigured"),
            "status": str(data.get("status") or ""),
            "error_message": str(data.get("error_message") or "")[:500],
            "created_at": str(data.get("created_at") or _utc_iso()),
        }
        try:
            rows = self._request("POST", "email_logs", payload=payload, prefer="return=representation")
            return _normalize_email_log_row(rows[0]) if rows else None
        except BackendError as exc:
            if exc.status == 503:
                _log_warn("Supabase email_logs table missing; run latest supabase_schema.sql to persist email logs.")
                return None
            raise

    def list_email_logs(self, seller_id: int, limit: int = 30) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit)))
        try:
            rows = self._request(
                "GET",
                "email_logs",
                f"select=*&{self._q_eq('seller_id', int(seller_id))}&order=id.desc&limit={lim}",
            ) or []
            return [_normalize_email_log_row(r) for r in rows]
        except BackendError as exc:
            if exc.status == 503:
                return []
            raise

    # -- Order Requests (Cancel / Return / Exchange / Refund) --

    def create_order_request(self, data: dict[str, Any]) -> dict[str, Any] | None:
        now = str(data.get("created_at") or _utc_iso())
        payload = {
            "order_id": int(data["order_id"]),
            "order_item_id": int(data["order_item_id"]) if data.get("order_item_id") is not None else None,
            "seller_id": int(data["seller_id"]),
            "owner_key": str(data["owner_key"]),
            "request_type": str(data["request_type"]),
            "status": str(data.get("status") or "Requested"),
            "reason": str(data.get("reason") or "")[:200],
            "notes": str(data.get("notes") or "")[:500],
            "exchange_size": str(data.get("exchange_size") or ""),
            "exchange_color": str(data.get("exchange_color") or ""),
            "refund_amount": round(float(data.get("refund_amount") or 0), 2),
            "refund_upi_id": str(data.get("refund_upi_id") or ""),
            "refund_reference": str(data.get("refund_reference") or ""),
            "refund_status": str(data.get("refund_status") or "None"),
            "created_at": now,
            "updated_at": str(data.get("updated_at") or now),
        }
        try:
            rows = self._request("POST", "order_requests", payload=payload, prefer="return=representation")
            return _normalize_order_request_row(rows[0]) if rows else None
        except BackendError as exc:
            if exc.status == 503:
                _log_warn("Supabase order_requests table missing; run latest supabase_schema.sql.")
                return None
            raise

    def list_order_requests_for_owner(self, owner_key: str) -> list[dict[str, Any]]:
        try:
            rows = self._request(
                "GET",
                "order_requests",
                f"select=*&{self._q_eq('owner_key', owner_key)}&order=id.desc",
            ) or []
            return [_normalize_order_request_row(r) for r in rows]
        except BackendError as exc:
            if exc.status == 503:
                return []
            raise

    def list_order_requests_for_seller(self, seller_id: int) -> list[dict[str, Any]]:
        try:
            rows = self._request(
                "GET",
                "order_requests",
                f"select=*&{self._q_eq('seller_id', int(seller_id))}&order=id.desc",
            ) or []
            return [_normalize_order_request_row(r) for r in rows]
        except BackendError as exc:
            if exc.status == 503:
                return []
            raise

    def get_order_request_for_seller(self, req_id: int, seller_id: int) -> dict[str, Any] | None:
        try:
            rows = self._request(
                "GET",
                "order_requests",
                f"select=*&{self._q_eq('id', int(req_id))}&{self._q_eq('seller_id', int(seller_id))}&limit=1",
            )
            return _normalize_order_request_row(rows[0]) if rows else None
        except BackendError as exc:
            if exc.status == 503:
                return None
            raise

    def update_order_request(self, req_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        payload = {**fields, "updated_at": _utc_iso()}
        try:
            rows = self._request(
                "PATCH",
                "order_requests",
                self._q_eq("id", int(req_id)),
                payload=payload,
                prefer="return=representation",
            )
            return _normalize_order_request_row(rows[0]) if rows else None
        except BackendError as exc:
            if exc.status == 503:
                return None
            raise


class SqliteUserOrderStore:
    """SQLite implementation matching `SupabaseUserOrderStore`."""

    backend_name = "sqlite"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def get_user_by_id(self, user_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
        return _normalize_user_row(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        return _normalize_user_row(row) if row else None

    def get_user_by_phone(self, phone: str) -> dict[str, Any] | None:
        clean = phone.strip()
        if not clean:
            return None
        row = self.conn.execute("SELECT * FROM users WHERE phone = ?", (clean,)).fetchone()
        return _normalize_user_row(row) if row else None

    def get_user_by_identifier(self, ident: str) -> dict[str, Any] | None:
        clean = ident.strip()
        if not clean:
            return None
        row = self.conn.execute(
            "SELECT * FROM users WHERE email = ? OR phone = ?",
            (clean.lower(), clean),
        ).fetchone()
        return _normalize_user_row(row) if row else None

    def get_users_by_ids(self, user_ids: list[int]) -> dict[int, dict[str, Any]]:
        unique = sorted({int(uid) for uid in user_ids if uid is not None})
        if not unique:
            return {}
        ph = ",".join("?" for _ in unique)
        rows = self.conn.execute(f"SELECT * FROM users WHERE id IN ({ph})", unique).fetchall()
        return {int(r["id"]): _normalize_user_row(r) for r in rows}

    def create_user(self, data: dict[str, Any]) -> dict[str, Any]:
        email_val = str(data.get("email") or "").strip().lower() or None
        phone_val = str(data.get("phone") or "").strip() or None
        if email_val and self.conn.execute("SELECT 1 FROM users WHERE email = ?", (email_val,)).fetchone():
            raise BackendError(409, "An account with this email already exists.")
        if phone_val and self.conn.execute("SELECT 1 FROM users WHERE phone = ?", (phone_val,)).fetchone():
            raise BackendError(409, "An account with this phone number already exists.")
        cur = self.conn.execute(
            """
            INSERT INTO users (name, email, phone, password_hash, role, shop_name, shop_city, upi_id, shop_rating, shop_followers, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                email_val,
                phone_val,
                data["password_hash"],
                str(data.get("role") or "buyer"),
                str(data.get("shop_name") or ""),
                str(data.get("shop_city") or "Surat, Gujarat"),
                str(data.get("upi_id") or ""),
                float(data.get("shop_rating") if data.get("shop_rating") is not None else 4.4),
                int(data.get("shop_followers") if data.get("shop_followers") is not None else 150),
                str(data.get("created_at") or _utc_iso()),
            ),
        )
        return self.get_user_by_id(int(cur.lastrowid))  # type: ignore[return-value]

    def update_user(self, user_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(f"UPDATE users SET {cols} WHERE id = ?", [*fields.values(), int(user_id)])
        return self.get_user_by_id(int(user_id))

    def create_db_session(self, token: str, user_id: int, created_at: str, expires_at: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, int(user_id), created_at, expires_at),
        )

    def get_db_session(self, token: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
        return dict(row) if row else None

    def delete_db_session(self, token: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def list_wishlist_ids(self, owner_key: str) -> list[int]:
        rows = self.conn.execute(
            "SELECT product_id FROM wishlist_items WHERE owner_key = ? ORDER BY id DESC",
            (owner_key,),
        ).fetchall()
        return [int(r["product_id"]) for r in rows]

    def toggle_wishlist(self, owner_key: str, product_id: int) -> tuple[bool, list[int]]:
        pid = int(product_id)
        existing = self.conn.execute(
            "SELECT id FROM wishlist_items WHERE owner_key = ? AND product_id = ?",
            (owner_key, pid),
        ).fetchone()
        if existing:
            self.conn.execute("DELETE FROM wishlist_items WHERE id = ?", (existing["id"],))
            wishlisted = False
        else:
            self.conn.execute(
                "INSERT INTO wishlist_items (owner_key, product_id, created_at) VALUES (?, ?, ?)",
                (owner_key, pid, _utc_iso()),
            )
            wishlisted = True
        return wishlisted, self.list_wishlist_ids(owner_key)

    def list_followed_seller_ids(self, owner_key: str) -> set[int]:
        rows = self.conn.execute(
            "SELECT seller_id FROM seller_follows WHERE owner_key = ?",
            (owner_key,),
        ).fetchall()
        return {int(r["seller_id"]) for r in rows}

    def toggle_follow_seller(self, owner_key: str, seller_id: int) -> tuple[bool, int]:
        sid = int(seller_id)
        seller = self.conn.execute("SELECT id, shop_followers FROM users WHERE id = ?", (sid,)).fetchone()
        if not seller:
            raise BackendError(404, "Seller not found.")
        existing = self.conn.execute(
            "SELECT 1 FROM seller_follows WHERE owner_key = ? AND seller_id = ?",
            (owner_key, sid),
        ).fetchone()
        if existing:
            self.conn.execute("DELETE FROM seller_follows WHERE owner_key = ? AND seller_id = ?", (owner_key, sid))
            self.conn.execute("UPDATE users SET shop_followers = MAX(0, shop_followers - 1) WHERE id = ?", (sid,))
            following = False
        else:
            self.conn.execute("INSERT INTO seller_follows (owner_key, seller_id) VALUES (?, ?)", (owner_key, sid))
            self.conn.execute("UPDATE users SET shop_followers = shop_followers + 1 WHERE id = ?", (sid,))
            following = True
        cnt = self.conn.execute("SELECT shop_followers FROM users WHERE id = ?", (sid,)).fetchone()[0]
        return following, int(cnt)

    def merge_owner_relations(self, guest_key: str, user_key: str, user_id: int) -> None:
        if guest_key == user_key:
            return
        self.conn.execute(
            "INSERT OR IGNORE INTO wishlist_items (owner_key, product_id, created_at) "
            "SELECT ?, product_id, created_at FROM wishlist_items WHERE owner_key = ?",
            (user_key, guest_key),
        )
        self.conn.execute("DELETE FROM wishlist_items WHERE owner_key = ?", (guest_key,))

        guest_follows = self.conn.execute(
            "SELECT seller_id FROM seller_follows WHERE owner_key = ?",
            (guest_key,),
        ).fetchall()
        for f in guest_follows:
            exists = self.conn.execute(
                "SELECT 1 FROM seller_follows WHERE owner_key = ? AND seller_id = ?",
                (user_key, f["seller_id"]),
            ).fetchone()
            if not exists:
                self.conn.execute(
                    "INSERT INTO seller_follows (owner_key, seller_id) VALUES (?, ?)",
                    (user_key, f["seller_id"]),
                )
            else:
                self.conn.execute(
                    "UPDATE users SET shop_followers = MAX(0, shop_followers - 1) WHERE id = ?",
                    (f["seller_id"],),
                )
        self.conn.execute("DELETE FROM seller_follows WHERE owner_key = ?", (guest_key,))

        has_default = self.conn.execute(
            "SELECT 1 FROM addresses WHERE owner_key = ? AND is_default = 1",
            (user_key,),
        ).fetchone()
        if has_default:
            self.conn.execute("UPDATE addresses SET is_default = 0 WHERE owner_key = ?", (guest_key,))
        self.conn.execute("UPDATE addresses SET owner_key = ? WHERE owner_key = ?", (user_key, guest_key))
        self.conn.execute(
            "UPDATE orders SET owner_key = ?, user_id = ? WHERE owner_key = ?",
            (user_key, int(user_id), guest_key),
        )
        self.conn.execute(
            "UPDATE order_requests SET owner_key = ? WHERE owner_key = ?",
            (user_key, guest_key),
        )

    def list_addresses(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM addresses WHERE owner_key = ? ORDER BY is_default DESC, id DESC",
            (owner_key,),
        ).fetchall()
        return [_normalize_address_row(r) for r in rows]

    def get_address(self, owner_key: str, addr_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM addresses WHERE id = ? AND owner_key = ?",
            (int(addr_id), owner_key),
        ).fetchone()
        return _normalize_address_row(row) if row else None

    def create_address(self, owner_key: str, data: dict[str, Any]) -> dict[str, Any]:
        existing = self.conn.execute("SELECT COUNT(*) FROM addresses WHERE owner_key = ?", (owner_key,)).fetchone()[0]
        is_default = 1 if (data.get("is_default") or existing == 0) else 0
        if is_default:
            self.conn.execute("UPDATE addresses SET is_default = 0 WHERE owner_key = ?", (owner_key,))
        cur = self.conn.execute(
            """
            INSERT INTO addresses (
                owner_key, full_name, phone, house, street, landmark, pincode, city, state, address_type, is_default, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                owner_key,
                data["full_name"],
                data["phone"],
                data["house"],
                data["street"],
                str(data.get("landmark") or ""),
                data["pincode"],
                data["city"],
                data["state"],
                str(data.get("address_type") or "Home"),
                is_default,
                str(data.get("created_at") or _utc_iso()),
            ),
        )
        return self.get_address(owner_key, int(cur.lastrowid))  # type: ignore[return-value]

    def update_address(self, owner_key: str, addr_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_address(owner_key, addr_id)
        if not existing:
            return None
        if fields.get("is_default"):
            self.conn.execute("UPDATE addresses SET is_default = 0 WHERE owner_key = ?", (owner_key,))
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(
                f"UPDATE addresses SET {cols} WHERE id = ? AND owner_key = ?",
                [*fields.values(), int(addr_id), owner_key],
            )
        return self.get_address(owner_key, addr_id)

    def delete_address(self, owner_key: str, addr_id: int) -> bool:
        existing = self.get_address(owner_key, addr_id)
        if not existing:
            return False
        self.conn.execute("DELETE FROM addresses WHERE id = ? AND owner_key = ?", (int(addr_id), owner_key))
        if existing["is_default"]:
            next_row = self.conn.execute(
                "SELECT id FROM addresses WHERE owner_key = ? ORDER BY id DESC LIMIT 1",
                (owner_key,),
            ).fetchone()
            if next_row:
                self.conn.execute("UPDATE addresses SET is_default = 1 WHERE id = ?", (next_row["id"],))
        return True

    def list_reviews(self, product_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM reviews WHERE product_id = ? ORDER BY id DESC",
            (int(product_id),),
        ).fetchall()
        return [_normalize_review_row(r) for r in rows]

    def has_user_purchased_product(self, owner_key: str, product_id: int) -> bool:
        row = self.conn.execute(
            """
            SELECT 1 FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE o.owner_key = ? AND oi.product_id = ? AND o.status != 'Cancelled'
            LIMIT 1
            """,
            (owner_key, int(product_id)),
        ).fetchone()
        return bool(row)

    def create_review(self, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.conn.execute(
            """
            INSERT INTO reviews (product_id, user_id, reviewer_name, rating, title, comment, verified_purchase, helpful_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                int(data["product_id"]),
                int(data["user_id"]) if data.get("user_id") is not None else None,
                data["reviewer_name"],
                int(data["rating"]),
                str(data.get("title") or ""),
                data["comment"],
                1 if data.get("verified_purchase") else 0,
                str(data.get("created_at") or _utc_iso()),
            ),
        )
        row = self.conn.execute("SELECT * FROM reviews WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _normalize_review_row(row)

    def increment_review_helpful(self, review_id: int) -> int | None:
        row = self.conn.execute("SELECT id FROM reviews WHERE id = ?", (int(review_id),)).fetchone()
        if not row:
            return None
        self.conn.execute("UPDATE reviews SET helpful_count = helpful_count + 1 WHERE id = ?", (int(review_id),))
        cnt = self.conn.execute("SELECT helpful_count FROM reviews WHERE id = ?", (int(review_id),)).fetchone()[0]
        return int(cnt)

    def create_order(self, order_data: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
        cur = self.conn.execute(
            """
            INSERT INTO orders (
                order_number, owner_key, user_id, customer_name, customer_phone, shipping_address_json,
                payment_method, payment_status, coupon_code, subtotal, product_discount,
                return_type_discount, coupon_discount, upi_discount, delivery_fee, packaging_fee,
                is_resell, resell_margin_total, total_payable, status, tracking_steps_json, estimated_delivery, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_data["order_number"],
                order_data["owner_key"],
                int(order_data["user_id"]) if order_data.get("user_id") is not None else None,
                order_data["customer_name"],
                order_data["customer_phone"],
                order_data["shipping_address_json"],
                order_data["payment_method"],
                order_data["payment_status"],
                str(order_data.get("coupon_code") or ""),
                int(order_data["subtotal"]),
                int(order_data.get("product_discount") or 0),
                int(order_data.get("return_type_discount") or 0),
                int(order_data.get("coupon_discount") or 0),
                int(order_data.get("upi_discount") or 0),
                int(order_data.get("delivery_fee") or 0),
                round(float(order_data.get("packaging_fee") or 0), 2),
                1 if order_data.get("is_resell") else 0,
                int(order_data.get("resell_margin_total") or 0),
                round(float(order_data["total_payable"]), 2),
                str(order_data.get("status") or "Placed"),
                order_data["tracking_steps_json"],
                order_data["estimated_delivery"],
                str(order_data.get("created_at") or _utc_iso()),
            ),
        )
        oid = int(cur.lastrowid)
        for it in items:
            self.conn.execute(
                """
                INSERT INTO order_items (
                    order_id, product_id, seller_id, product_title, product_code, product_image,
                    size, color, return_type, quantity, unit_price, unit_mrp, unit_effective_price,
                    unit_resell_margin, line_total, item_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    int(it["product_id"]),
                    int(it["seller_id"]),
                    it["product_title"],
                    it["product_code"],
                    it["product_image"],
                    it["size"],
                    it["color"],
                    it["return_type"],
                    int(it["quantity"]),
                    int(it["unit_price"]),
                    int(it["unit_mrp"]),
                    int(it["unit_effective_price"]),
                    int(it.get("unit_resell_margin") or 0),
                    int(it["line_total"]),
                    str(it.get("item_status") or "Placed"),
                ),
            )
        return self.get_order(oid)  # type: ignore[return-value]

    def _hydrate_order(self, row: sqlite3.Row) -> dict[str, Any]:
        item_rows = self.conn.execute(
            """
            SELECT oi.*, u.upi_id AS seller_upi_id, u.shop_name AS seller_shop_name
            FROM order_items oi
            LEFT JOIN users u ON u.id = oi.seller_id
            WHERE oi.order_id = ?
            ORDER BY oi.id
            """,
            (row["id"],),
        ).fetchall()
        items: list[dict[str, Any]] = []
        for ir in item_rows:
            d = _normalize_order_item_row(ir)
            d["seller_upi_id"] = str(ir["seller_upi_id"] or "")
            d["seller_shop_name"] = str(ir["seller_shop_name"] or "")
            items.append(d)
        return _normalize_order_row(row, items)

    def list_orders_for_owner(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM orders WHERE owner_key = ? ORDER BY id DESC",
            (owner_key,),
        ).fetchall()
        return [self._hydrate_order(r) for r in rows]

    def get_order(self, ident: str | int, *, owner_key: str | None = None) -> dict[str, Any] | None:
        ident_str = str(ident).strip()
        cond = "id = ?" if ident_str.isdigit() else "order_number = ?"
        arg: Any = int(ident_str) if ident_str.isdigit() else ident_str.upper()
        if owner_key is not None:
            row = self.conn.execute(
                f"SELECT * FROM orders WHERE {cond} AND owner_key = ?",
                (arg, owner_key),
            ).fetchone()
        else:
            row = self.conn.execute(f"SELECT * FROM orders WHERE {cond}", (arg,)).fetchone()
        return self._hydrate_order(row) if row else None

    def update_order(
        self,
        order_id: int,
        fields: dict[str, Any],
        *,
        sync_item_status: str | None = None,
    ) -> dict[str, Any] | None:
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(
                f"UPDATE orders SET {cols} WHERE id = ?",
                [*fields.values(), int(order_id)],
            )
        if sync_item_status is not None:
            self.conn.execute(
                "UPDATE order_items SET item_status = ? WHERE order_id = ?",
                (sync_item_status, int(order_id)),
            )
        return self.get_order(int(order_id))

    def has_orders_for_product(self, product_id: int) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM order_items WHERE product_id = ? LIMIT 1", (int(product_id),)).fetchone()
            is not None
        )

    def list_supplier_order_rows(self, seller_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT oi.*, o.order_number, o.status AS order_status, o.customer_name, o.customer_phone,
                   o.payment_method, o.payment_status, o.shipping_address_json,
                   o.estimated_delivery, o.delivery_fee, o.packaging_fee, o.total_payable,
                   o.tracking_steps_json, o.created_at
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE oi.seller_id = ?
            ORDER BY oi.id DESC
            """,
            (int(seller_id),),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_order_item_for_seller(self, item_id: int, seller_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT oi.*, o.status AS order_status, o.order_number, o.payment_method,
                   o.payment_status, o.total_payable, o.tracking_steps_json
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE oi.id = ? AND oi.seller_id = ?
            """,
            (int(item_id), int(seller_id)),
        ).fetchone()
        return dict(row) if row else None

    def update_order_item_and_parent(
        self,
        item_id: int,
        order_id: int,
        item_status: str,
        order_fields: dict[str, Any],
        *,
        item_fields: dict[str, Any] | None = None,
    ) -> None:
        item_payload = {"item_status": item_status}
        if item_fields:
            item_payload.update(item_fields)
        item_cols = ", ".join(f"{k} = ?" for k in item_payload)
        self.conn.execute(
            f"UPDATE order_items SET {item_cols} WHERE id = ?",
            [*item_payload.values(), int(item_id)],
        )
        if order_fields:
            cols = ", ".join(f"{k} = ?" for k in order_fields)
            self.conn.execute(
                f"UPDATE orders SET {cols} WHERE id = ?",
                [*order_fields.values(), int(order_id)],
            )

    def create_email_log(self, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.conn.execute(
            """
            INSERT INTO email_logs (
                seller_id, order_id, order_number, recipient_email,
                event_type, subject, provider, status, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(data["seller_id"]),
                int(data["order_id"]) if data.get("order_id") is not None else None,
                str(data.get("order_number") or ""),
                str(data.get("recipient_email") or ""),
                str(data.get("event_type") or "placed"),
                str(data.get("subject") or ""),
                str(data.get("provider") or "unconfigured"),
                str(data.get("status") or ""),
                str(data.get("error_message") or "")[:500],
                str(data.get("created_at") or _utc_iso()),
            ),
        )
        row = self.conn.execute("SELECT * FROM email_logs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _normalize_email_log_row(row)

    def list_email_logs(self, seller_id: int, limit: int = 30) -> list[dict[str, Any]]:
        lim = max(1, min(100, int(limit)))
        rows = self.conn.execute(
            "SELECT * FROM email_logs WHERE seller_id = ? ORDER BY id DESC LIMIT ?",
            (int(seller_id), lim),
        ).fetchall()
        return [_normalize_email_log_row(r) for r in rows]

    def create_order_request(self, data: dict[str, Any]) -> dict[str, Any]:
        now = str(data.get("created_at") or _utc_iso())
        cur = self.conn.execute(
            """
            INSERT INTO order_requests (
                order_id, order_item_id, seller_id, owner_key, request_type, status,
                reason, notes, exchange_size, exchange_color,
                refund_amount, refund_upi_id, refund_reference, refund_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(data["order_id"]),
                int(data["order_item_id"]) if data.get("order_item_id") is not None else None,
                int(data["seller_id"]),
                str(data["owner_key"]),
                str(data["request_type"]),
                str(data.get("status") or "Requested"),
                str(data.get("reason") or "")[:200],
                str(data.get("notes") or "")[:500],
                str(data.get("exchange_size") or ""),
                str(data.get("exchange_color") or ""),
                round(float(data.get("refund_amount") or 0), 2),
                str(data.get("refund_upi_id") or ""),
                str(data.get("refund_reference") or ""),
                str(data.get("refund_status") or "None"),
                now,
                str(data.get("updated_at") or now),
            ),
        )
        row = self.conn.execute("SELECT * FROM order_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _normalize_order_request_row(row)

    def list_order_requests_for_owner(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM order_requests WHERE owner_key = ? ORDER BY id DESC",
            (owner_key,),
        ).fetchall()
        return [_normalize_order_request_row(r) for r in rows]

    def list_order_requests_for_seller(self, seller_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM order_requests WHERE seller_id = ? ORDER BY id DESC",
            (int(seller_id),),
        ).fetchall()
        return [_normalize_order_request_row(r) for r in rows]

    def get_order_request_for_seller(self, req_id: int, seller_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM order_requests WHERE id = ? AND seller_id = ?",
            (int(req_id), int(seller_id)),
        ).fetchone()
        return _normalize_order_request_row(row) if row else None

    def update_order_request(self, req_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        payload = {**fields, "updated_at": _utc_iso()}
        cols = ", ".join(f"{k} = ?" for k in payload)
        self.conn.execute(
            f"UPDATE order_requests SET {cols} WHERE id = ?",
            [*payload.values(), int(req_id)],
        )
        row = self.conn.execute("SELECT * FROM order_requests WHERE id = ?", (int(req_id),)).fetchone()
        return _normalize_order_request_row(row) if row else None


# ---------------------------------------------------------------------------
# 2. MongoDB Store — Product Catalogue, Categories, Uploaded Media
# ---------------------------------------------------------------------------


def _matches_product_filters(prod: dict[str, Any], filters: dict[str, Any]) -> bool:
    if not filters.get("include_inactive") and not prod.get("is_active", 1):
        return False
    if filters.get("category") and prod.get("category_slug") != filters["category"]:
        return False
    if filters.get("subcategory"):
        sub = filters["subcategory"].lower()
        if sub not in str(prod.get("subcategory") or "").lower():
            return False
    if filters.get("seller_id") is not None and int(prod["seller_id"]) != int(filters["seller_id"]):
        return False
    if filters.get("min_price") is not None and int(prod["price"]) < int(filters["min_price"]):
        return False
    if filters.get("max_price") is not None and int(prod["price"]) > int(filters["max_price"]):
        return False
    if filters.get("min_rating") is not None and float(prod["rating"]) < float(filters["min_rating"]):
        return False
    if filters.get("min_discount") is not None and int(prod["discount_pct"]) < int(filters["min_discount"]):
        return False
    if filters.get("m_trusted") and not int(prod.get("m_trusted") or 0):
        return False
    if filters.get("free_delivery") and not int(prod.get("free_delivery") or 0):
        return False
    if filters.get("cod") and not int(prod.get("cod_available") or 0):
        return False
    q = str(filters.get("q") or "").strip().lower()
    if q:
        haystack = " ".join(
            [
                str(prod.get("title") or ""),
                str(prod.get("description") or ""),
                str(prod.get("subcategory") or ""),
                str(prod.get("brand") or ""),
                str(prod.get("fabric") or ""),
                str(prod.get("code") or ""),
                str(prod.get("id") or ""),
            ]
        ).lower()
        if q not in haystack:
            return False
    return True


def _sort_products(items: list[dict[str, Any]], sort_mode: str) -> list[dict[str, Any]]:
    key_fns = {
        "popular": lambda p: (-int(p.get("rating_count") or 0), -float(p.get("rating") or 0), -int(p["id"])),
        "rating": lambda p: (-float(p.get("rating") or 0), -int(p.get("rating_count") or 0)),
        "discount": lambda p: (-int(p.get("discount_pct") or 0), int(p["price"])),
        "price_asc": lambda p: (int(p["price"]), -float(p.get("rating") or 0)),
        "price_desc": lambda p: (-int(p["price"]), -float(p.get("rating") or 0)),
        "newest": lambda p: (-int(p["id"]),),
    }
    fn = key_fns.get(
        sort_mode,
        lambda p: (-int(p.get("m_trusted") or 0), -float(p.get("rating") or 0), -int(p.get("rating_count") or 0), -int(p["id"])),
    )
    return sorted(items, key=fn)


class MongoCatalogStore:
    """MongoDB adapter for categories, products, counters, and uploaded images."""

    backend_name = "mongodb"

    def __init__(self, uri: str, db_name: str, *, database: Any = None) -> None:
        self.uri = uri
        self.db_name = db_name
        self._injected_db = database
        self._init_token = f"mongo:{db_name}"

    def _db(self, *, ensure_ready: bool = True) -> Any:
        if self._injected_db is not None:
            if ensure_ready:
                self._ensure_ready(self._injected_db)
            return self._injected_db

        cache_key = ("mongodb", f"{self.uri}|{self.db_name}")
        db = _CLIENT_CACHE.get(cache_key)
        if db is None:
            try:
                from pymongo import MongoClient  # type: ignore[import-not-found]
            except ImportError as exc:
                raise BackendError(500, "pymongo is not installed. Run pip install pymongo dnspython.") from exc
            client = MongoClient(
                self.uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=10000,
                maxPoolSize=16,
                minPoolSize=1,
                retryWrites=True,
            )
            db = client[self.db_name]
            _CLIENT_CACHE[cache_key] = db
        if ensure_ready:
            self._ensure_ready(db)
        return db

    def _ensure_ready(self, db: Any) -> None:
        token = f"mongo_ready:{id(db)}" if self._injected_db is not None else self._init_token
        if token in _INIT_FLAGS:
            return
        try:
            cats = db["categories"]
            existing_slugs = {
                str(r.get("slug") or "")
                for r in cats.find({}, {"slug": 1})
                if r.get("slug")
            }
            for idx, cat in enumerate(SEED_CATEGORIES, start=1):
                if cat["slug"] in existing_slugs:
                    continue
                cats.update_one(
                    {"slug": cat["slug"]},
                    {
                        "$setOnInsert": {
                            "id": idx,
                            "slug": cat["slug"],
                            "name": cat["name"],
                            "tagline": cat["tagline"],
                            "subcategories_json": json.dumps(cat["subcategories"]),
                            "image": cat["image"],
                            "sort_order": cat["sort_order"],
                        }
                    },
                    upsert=True,
                )

            prods = db["products"]
            imgs = db["product_images"]
            for coll, specs in (
                (cats, [("slug", {}), ("sort_order", {})]),
                (prods, [("id", {}), ("code", {}), ("seller_id", {}), ([("is_active", 1), ("category_slug", 1)], {})]),
                (imgs, [("filename", {})]),
            ):
                if hasattr(coll, "create_index"):
                    for keys, opts in specs:
                        try:
                            coll.create_index(keys, **opts)
                        except Exception:
                            pass
            _INIT_FLAGS.add(token)
        except Exception as exc:
            raise BackendError(502, f"MongoDB initialization failed: {exc}") from exc

    def _next_product_id(self, db: Any) -> int:
        counters = db["counters"]
        try:
            from pymongo import ReturnDocument  # type: ignore[import-not-found]

            doc = counters.find_one_and_update(
                {"_id": "product_id"},
                {"$inc": {"seq": 1}},
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            if doc and "seq" in doc:
                return int(doc["seq"])
        except ImportError:
            pass
        counters.update_one({"_id": "product_id"}, {"$inc": {"seq": 1}}, upsert=True)
        doc = counters.find_one({"_id": "product_id"})
        return int(doc["seq"])

    def _meta_scope(self) -> str:
        return f"mock:{id(self._injected_db)}" if self._injected_db is not None else f"{self.uri}|{self.db_name}"

    def _invalidate_counts_cache(self) -> None:
        scope = self._meta_scope()
        with _META_CACHE_LOCK:
            _MONGO_COUNTS_CACHE.pop(scope, None)

    def list_categories(self) -> list[dict[str, Any]]:
        scope = self._meta_scope()
        now = time.monotonic()
        with _META_CACHE_LOCK:
            cached = _MONGO_CATS_CACHE.get(scope)
            if cached and (now - cached[1]) <= _META_CACHE_TTL:
                return [dict(r) for r in cached[0]]
        db = self._db()
        rows = [_normalize_category_row(r) for r in db["categories"].find({})]
        rows.sort(key=lambda r: (int(r.get("sort_order") or 0), int(r.get("id") or 0)))
        with _META_CACHE_LOCK:
            _MONGO_CATS_CACHE[scope] = ([dict(r) for r in rows], now)
        return rows

    def category_exists(self, slug: str) -> bool:
        return any(r["slug"] == slug for r in self.list_categories())

    def count_active_products(self) -> int:
        db = self._db()
        return sum(1 for _ in db["products"].find({"is_active": 1}, {"id": 1}))

    def count_products_by_category(self) -> dict[str, int]:
        scope = self._meta_scope()
        now = time.monotonic()
        with _META_CACHE_LOCK:
            cached = _MONGO_COUNTS_CACHE.get(scope)
            if cached and (now - cached[1]) <= _META_CACHE_TTL:
                return dict(cached[0])
        db = self._db()
        counts: dict[str, int] = {}
        for doc in db["products"].find({"is_active": 1}, {"category_slug": 1}):
            slug = str(doc.get("category_slug") or "")
            if slug:
                counts[slug] = counts.get(slug, 0) + 1
        with _META_CACHE_LOCK:
            _MONGO_COUNTS_CACHE[scope] = (dict(counts), now)
        return counts

    def product_code_exists(self, code: str) -> bool:
        db = self._db()
        return db["products"].find_one({"code": code}) is not None

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        db = self._db()
        doc = db["products"].find_one({"id": int(product_id)})
        return _normalize_product_row(doc) if doc else None

    def get_products_by_ids(self, product_ids: list[int]) -> dict[int, dict[str, Any]]:
        unique = sorted({int(pid) for pid in product_ids if pid is not None})
        if not unique:
            return {}
        db = self._db()
        rows = list(db["products"].find({"id": {"$in": unique}}))
        return {int(r["id"]): _normalize_product_row(r) for r in rows}

    def list_products(self, filters: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        db = self._db()
        mongo_query: dict[str, Any] = {}
        if not filters.get("include_inactive"):
            mongo_query["is_active"] = 1
        if filters.get("category"):
            mongo_query["category_slug"] = filters["category"]
        if filters.get("seller_id") is not None:
            mongo_query["seller_id"] = int(filters["seller_id"])
        rows = [_normalize_product_row(r) for r in db["products"].find(mongo_query)]
        matched = [p for p in rows if _matches_product_filters(p, filters)]
        ordered = _sort_products(matched, str(filters.get("sort") or "relevance"))
        total = len(ordered)
        page = max(1, int(filters.get("page") or 1))
        limit = max(1, min(48, int(filters.get("limit") or 24)))
        offset = (page - 1) * limit
        return ordered[offset : offset + limit], total

    def list_seller_products(self, seller_id: int) -> list[dict[str, Any]]:
        db = self._db()
        rows = [_normalize_product_row(r) for r in db["products"].find({"seller_id": int(seller_id)})]
        rows.sort(key=lambda p: -int(p["id"]))
        return rows

    def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        db = self._db()
        pid = self._next_product_id(db)
        doc = _normalize_product_row({**data, "id": pid, "code": data.get("code") or f"TD-{pid:05d}"})
        db["products"].insert_one(dict(doc))
        self._invalidate_counts_cache()
        return doc

    def update_product(self, product_id: int, seller_id: int | None, fields: dict[str, Any]) -> dict[str, Any] | None:
        db = self._db()
        query: dict[str, Any] = {"id": int(product_id)}
        if seller_id is not None:
            query["seller_id"] = int(seller_id)
        existing = db["products"].find_one(query)
        if not existing:
            return None
        if fields:
            db["products"].update_one(query, {"$set": dict(fields)})
        self._invalidate_counts_cache()
        updated = db["products"].find_one(query)
        return _normalize_product_row(updated) if updated else None

    def delete_product(self, product_id: int, seller_id: int) -> bool:
        db = self._db()
        res = db["products"].delete_one({"id": int(product_id), "seller_id": int(seller_id)})
        deleted = int(getattr(res, "deleted_count", 0)) > 0
        if deleted:
            self._invalidate_counts_cache()
        return deleted

    def update_product_review_stats(
        self, product_id: int, rating: float, rating_count: int, review_count: int
    ) -> dict[str, Any] | None:
        return self.update_product(
            product_id,
            None,
            {"rating": float(rating), "rating_count": int(rating_count), "review_count": int(review_count)},
        )

    def adjust_product_stock(self, product_id: int, stock_delta: int) -> bool:
        db = self._db()
        query: dict[str, Any] = {"id": int(product_id)}
        if stock_delta < 0:
            query["stock"] = {"$gte": -int(stock_delta)}
        res = db["products"].update_one(query, {"$inc": {"stock": int(stock_delta)}})
        return int(getattr(res, "matched_count", 0)) > 0

    def save_uploaded_image(self, filename: str, content_type: str, raw_bytes: bytes) -> None:
        db = self._db()
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        db["product_images"].update_one(
            {"filename": filename},
            {
                "$set": {
                    "filename": filename,
                    "content_type": content_type,
                    "data_b64": encoded,
                    "size_bytes": len(raw_bytes),
                    "created_at": _utc_iso(),
                }
            },
            upsert=True,
        )
        if self._injected_db is None:
            cache_key = (self.uri, self.db_name, filename)
            with _UPLOAD_CACHE_LOCK:
                _UPLOAD_IMAGE_CACHE[cache_key] = (raw_bytes, content_type)
                _UPLOAD_IMAGE_CACHE.move_to_end(cache_key)
                while len(_UPLOAD_IMAGE_CACHE) > _UPLOAD_CACHE_MAX:
                    _UPLOAD_IMAGE_CACHE.popitem(last=False)

    def get_uploaded_image(self, filename: str) -> tuple[bytes, str] | None:
        cache_key = (self.uri, self.db_name, filename)
        if self._injected_db is None:
            with _UPLOAD_CACHE_LOCK:
                cached = _UPLOAD_IMAGE_CACHE.get(cache_key)
                if cached is not None:
                    _UPLOAD_IMAGE_CACHE.move_to_end(cache_key)
                    return cached

        db = self._db(ensure_ready=False)
        doc = db["product_images"].find_one({"filename": filename})
        if not doc or not doc.get("data_b64"):
            return None
        try:
            raw = base64.b64decode(doc["data_b64"])
        except ValueError:
            return None
        ctype = str(doc.get("content_type") or "application/octet-stream")
        result = (raw, ctype)
        if self._injected_db is None:
            with _UPLOAD_CACHE_LOCK:
                _UPLOAD_IMAGE_CACHE[cache_key] = result
                _UPLOAD_IMAGE_CACHE.move_to_end(cache_key)
                while len(_UPLOAD_IMAGE_CACHE) > _UPLOAD_CACHE_MAX:
                    _UPLOAD_IMAGE_CACHE.popitem(last=False)
        return result


class SqliteCatalogStore:
    """SQLite implementation matching `MongoCatalogStore`."""

    backend_name = "sqlite"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def list_categories(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM categories ORDER BY sort_order, id").fetchall()
        return [_normalize_category_row(r) for r in rows]

    def category_exists(self, slug: str) -> bool:
        return self.conn.execute("SELECT 1 FROM categories WHERE slug = ?", (slug,)).fetchone() is not None

    def count_active_products(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM products WHERE is_active = 1").fetchone()[0])

    def count_products_by_category(self) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT category_slug, COUNT(*) AS cnt FROM products WHERE is_active = 1 GROUP BY category_slug"
        ).fetchall()
        return {str(r["category_slug"]): int(r["cnt"]) for r in rows}

    def product_code_exists(self, code: str) -> bool:
        return self.conn.execute("SELECT 1 FROM products WHERE code = ?", (code,)).fetchone() is not None

    def get_product(self, product_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM products WHERE id = ?", (int(product_id),)).fetchone()
        return _normalize_product_row(row) if row else None

    def get_products_by_ids(self, product_ids: list[int]) -> dict[int, dict[str, Any]]:
        unique = sorted({int(pid) for pid in product_ids if pid is not None})
        if not unique:
            return {}
        ph = ",".join("?" for _ in unique)
        rows = self.conn.execute(f"SELECT * FROM products WHERE id IN ({ph})", unique).fetchall()
        return {int(r["id"]): _normalize_product_row(r) for r in rows}

    def list_products(self, filters: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = ["1=1"]
        params: list[Any] = []
        if not filters.get("include_inactive"):
            where.append("is_active = 1")
        if filters.get("category"):
            where.append("category_slug = ?")
            params.append(filters["category"])
        if filters.get("subcategory"):
            where.append("LOWER(subcategory) LIKE ?")
            params.append(f"%{str(filters['subcategory']).lower()}%")
        if filters.get("seller_id") is not None:
            where.append("seller_id = ?")
            params.append(int(filters["seller_id"]))
        if filters.get("min_price") is not None:
            where.append("price >= ?")
            params.append(int(filters["min_price"]))
        if filters.get("max_price") is not None:
            where.append("price <= ?")
            params.append(int(filters["max_price"]))
        if filters.get("min_rating") is not None:
            where.append("rating >= ?")
            params.append(float(filters["min_rating"]))
        if filters.get("min_discount") is not None:
            where.append("((mrp - price) * 100.0 / MAX(1, mrp)) >= ?")
            params.append(int(filters["min_discount"]))
        if filters.get("m_trusted"):
            where.append("m_trusted = 1")
        if filters.get("free_delivery"):
            where.append("free_delivery = 1")
        if filters.get("cod"):
            where.append("cod_available = 1")
        q = str(filters.get("q") or "").strip().lower()
        if q:
            like = f"%{q}%"
            where.append(
                "(LOWER(title) LIKE ? OR LOWER(description) LIKE ? OR LOWER(subcategory) LIKE ? "
                "OR LOWER(brand) LIKE ? OR LOWER(fabric) LIKE ? OR LOWER(code) = ? OR CAST(id AS TEXT) = ?)"
            )
            params.extend([like, like, like, like, like, q, q])

        sort_map = {
            "relevance": "m_trusted DESC, rating DESC, rating_count DESC, id DESC",
            "popular": "rating_count DESC, rating DESC, id DESC",
            "rating": "rating DESC, rating_count DESC",
            "discount": "((mrp - price) * 100.0 / MAX(1, mrp)) DESC, price ASC",
            "price_asc": "price ASC, rating DESC",
            "price_desc": "price DESC, rating DESC",
            "newest": "id DESC",
        }
        order_sql = sort_map.get(str(filters.get("sort") or "relevance"), sort_map["relevance"])
        where_sql = " AND ".join(where)
        total = int(self.conn.execute(f"SELECT COUNT(*) FROM products WHERE {where_sql}", params).fetchone()[0])
        page = max(1, int(filters.get("page") or 1))
        limit = max(1, min(48, int(filters.get("limit") or 24)))
        offset = (page - 1) * limit
        rows = self.conn.execute(
            f"SELECT * FROM products WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        return [_normalize_product_row(r) for r in rows], total

    def list_seller_products(self, seller_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM products WHERE seller_id = ? ORDER BY id DESC",
            (int(seller_id),),
        ).fetchall()
        return [_normalize_product_row(r) for r in rows]

    def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.conn.execute(
            """
            INSERT INTO products (
                code, seller_id, title, category_slug, subcategory, description,
                price, mrp, wrong_defect_discount, rating, rating_count, review_count, stock,
                sizes_json, colors_json, fabric, brand, images_json,
                free_delivery, cod_available, m_trusted, dispatch_days, country_of_origin, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(data.get("code") or f"TD-{int(data['seller_id'])}-{int(datetime.now(timezone.utc).timestamp() * 1000)}"),
                int(data["seller_id"]),
                data["title"],
                data["category_slug"],
                str(data.get("subcategory") or "Kurtis"),
                str(data.get("description") or ""),
                int(data["price"]),
                int(data["mrp"]),
                int(data.get("wrong_defect_discount") if data.get("wrong_defect_discount") is not None else 20),
                float(data.get("rating") if data.get("rating") is not None else 4.2),
                int(data.get("rating_count") or 0),
                int(data.get("review_count") or 0),
                int(data.get("stock") if data.get("stock") is not None else 50),
                str(data.get("sizes_json") or '["Free Size"]'),
                str(data.get("colors_json") or '["Default"]'),
                str(data.get("fabric") or ""),
                str(data.get("brand") or ""),
                str(data.get("images_json") or '["/api/placeholder/product-default.svg"]'),
                1 if data.get("free_delivery", 1) else 0,
                1 if data.get("cod_available", 1) else 0,
                1 if data.get("m_trusted", 1) else 0,
                int(data.get("dispatch_days") if data.get("dispatch_days") is not None else 2),
                str(data.get("country_of_origin") or "India"),
                1 if data.get("is_active", 1) else 0,
                str(data.get("created_at") or _utc_iso()),
            ),
        )
        return self.get_product(int(cur.lastrowid))  # type: ignore[return-value]

    def update_product(self, product_id: int, seller_id: int | None, fields: dict[str, Any]) -> dict[str, Any] | None:
        if seller_id is not None:
            existing = self.conn.execute(
                "SELECT id FROM products WHERE id = ? AND seller_id = ?",
                (int(product_id), int(seller_id)),
            ).fetchone()
        else:
            existing = self.conn.execute("SELECT id FROM products WHERE id = ?", (int(product_id),)).fetchone()
        if not existing:
            return None
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(f"UPDATE products SET {cols} WHERE id = ?", [*fields.values(), int(product_id)])
        return self.get_product(int(product_id))

    def delete_product(self, product_id: int, seller_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM products WHERE id = ? AND seller_id = ?",
            (int(product_id), int(seller_id)),
        )
        return cur.rowcount > 0

    def update_product_review_stats(
        self, product_id: int, rating: float, rating_count: int, review_count: int
    ) -> dict[str, Any] | None:
        return self.update_product(
            product_id,
            None,
            {"rating": float(rating), "rating_count": int(rating_count), "review_count": int(review_count)},
        )

    def adjust_product_stock(self, product_id: int, stock_delta: int) -> bool:
        if stock_delta < 0:
            cur = self.conn.execute(
                "UPDATE products SET stock = stock + ? WHERE id = ? AND stock >= ?",
                (int(stock_delta), int(product_id), -int(stock_delta)),
            )
        else:
            cur = self.conn.execute(
                "UPDATE products SET stock = stock + ? WHERE id = ?",
                (int(stock_delta), int(product_id)),
            )
        return cur.rowcount > 0

    def save_uploaded_image(self, filename: str, content_type: str, raw_bytes: bytes) -> None:
        raise NotImplementedError("SQLite does not store binary uploads; server handles local disk fallback.")

    def get_uploaded_image(self, filename: str) -> tuple[bytes, str] | None:
        return None


# ---------------------------------------------------------------------------
# 3. Redis Store — Shopping Cart & Sessions
# ---------------------------------------------------------------------------


class RedisStateStore:
    """Redis adapter (Upstash REST or `REDIS_URL`) for sessions and shopping carts."""

    backend_name = "redis"

    def __init__(
        self,
        config: dict[str, str],
        *,
        transport: Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]] | None = None,
        redis_client: Any = None,
    ) -> None:
        self.mode = config.get("mode", "upstash")
        self.url = config.get("url", "").rstrip("/")
        self.token = config.get("token", "")
        self._transport = transport or _default_http_transport
        self._injected_client = redis_client

    def _tcp_client(self) -> Any:
        if self._injected_client is not None:
            return self._injected_client
        cache_key = ("redis", self.url)
        client = _CLIENT_CACHE.get(cache_key)
        if client is None:
            try:
                import redis  # type: ignore[import-not-found]
            except ImportError as exc:
                raise BackendError(500, "redis package is required for REDIS_URL.") from exc
            client = redis.from_url(self.url, decode_responses=True, socket_timeout=5)
            _CLIENT_CACHE[cache_key] = client
        return client

    def _cmd(self, *parts: Any) -> Any:
        if self.mode == "redis":
            client = self._tcp_client()
            op = str(parts[0]).upper()
            if op == "GET":
                return client.get(parts[1])
            if op == "SET":
                ex = int(parts[4]) if len(parts) >= 5 and str(parts[3]).upper() == "EX" else None
                return client.set(parts[1], parts[2], ex=ex)
            if op == "DEL":
                return client.delete(parts[1])
            if op == "INCR":
                return client.incr(parts[1])
            raise ValueError(f"Unsupported Redis command: {op}")

        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "User-Agent": "TanvirDressesServer/1.0",
        }
        payload = json.dumps([str(p) for p in parts]).encode("utf-8")
        try:
            status, raw = self._transport("POST", self.url, headers, payload, 6.0)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BackendError(502, f"Unable to reach Redis service: {exc}") from exc

        text = raw.decode("utf-8", errors="replace").strip()
        if status >= 400:
            raise BackendError(502, f"Redis error ({status}): {text}")
        parsed = json.loads(text) if text else {}
        if isinstance(parsed, dict) and parsed.get("error"):
            raise BackendError(502, f"Redis command failed: {parsed['error']}")
        return parsed.get("result") if isinstance(parsed, dict) else parsed

    # -- Sessions --

    def set_session(self, token: str, user_id: int, created_at: str, expires_at: str) -> None:
        doc = json.dumps({"user_id": int(user_id), "created_at": created_at, "expires_at": expires_at})
        self._cmd("SET", f"tanvir:session:{token}", doc, "EX", SESSION_TTL_SECONDS)

    def get_session(self, token: str) -> dict[str, Any] | None:
        raw = self._cmd("GET", f"tanvir:session:{token}")
        if not raw:
            return None
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
            return {
                "token": token,
                "user_id": int(data["user_id"]),
                "created_at": str(data.get("created_at") or ""),
                "expires_at": str(data.get("expires_at") or ""),
            }
        except (ValueError, KeyError, TypeError):
            return None

    def delete_session(self, token: str) -> None:
        self._cmd("DEL", f"tanvir:session:{token}")

    # -- Shopping Cart --

    @staticmethod
    def _normalize_cart_item(it: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": int(it["id"]),
            "product_id": int(it["product_id"]),
            "size": str(it.get("size") or "Free Size"),
            "color": str(it.get("color") or ""),
            "return_type": str(it.get("return_type") or "all"),
            "quantity": max(1, int(it.get("quantity") or 1)),
            "resell_margin": max(0, int(it.get("resell_margin") or 0)),
            "created_at": str(it.get("created_at") or _utc_iso()),
        }

    def get_cart_items(self, owner_key: str) -> list[dict[str, Any]]:
        raw = self._cmd("GET", f"tanvir:cart:{owner_key}")
        if not raw:
            return []
        try:
            arr = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(arr, list):
                return []
            return [self._normalize_cart_item(it) for it in arr if isinstance(it, dict)]
        except ValueError:
            return []

    def save_cart_items(self, owner_key: str, items: list[dict[str, Any]]) -> None:
        key = f"tanvir:cart:{owner_key}"
        if not items:
            self._cmd("DEL", key)
        else:
            clean = [self._normalize_cart_item(it) for it in items]
            self._cmd("SET", key, json.dumps(clean), "EX", CART_TTL_SECONDS)

    def add_or_increment_cart_item(
        self,
        owner_key: str,
        *,
        product_id: int,
        size: str,
        color: str,
        return_type: str,
        quantity: int,
        resell_margin: int,
        max_qty: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        items = self.get_cart_items(owner_key)
        for it in items:
            if (
                it["product_id"] == int(product_id)
                and it["size"] == size
                and it["color"] == color
                and it["return_type"] == return_type
            ):
                it["quantity"] = min(max_qty, it["quantity"] + int(quantity))
                it["resell_margin"] = int(resell_margin)
                self.save_cart_items(owner_key, items)
                return int(it["id"]), items

        new_id = int(self._cmd("INCR", "tanvir:seq:cart_item") or 1)
        new_item = self._normalize_cart_item(
            {
                "id": new_id,
                "product_id": int(product_id),
                "size": size,
                "color": color,
                "return_type": return_type,
                "quantity": min(max_qty, int(quantity)),
                "resell_margin": int(resell_margin),
                "created_at": _utc_iso(),
            }
        )
        items.append(new_item)
        self.save_cart_items(owner_key, items)
        return new_id, items

    def update_cart_item(
        self,
        owner_key: str,
        item_id: int,
        *,
        quantity: int | None = None,
        return_type: str | None = None,
        resell_margin: int | None = None,
        max_qty: int = 10,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        items = self.get_cart_items(owner_key)
        target: dict[str, Any] | None = None
        for it in items:
            if int(it["id"]) == int(item_id):
                if quantity is not None:
                    if quantity > max_qty:
                        raise BackendError(400, f"Only {max_qty} units left in stock.")
                    it["quantity"] = max(1, int(quantity))
                if return_type is not None:
                    it["return_type"] = "defect_only" if return_type == "defect_only" else "all"
                if resell_margin is not None:
                    it["resell_margin"] = max(0, int(resell_margin))
                target = it
                break
        if target is None:
            return None, items
        self.save_cart_items(owner_key, items)
        return target, items

    def delete_cart_item(self, owner_key: str, item_id: int) -> tuple[bool, list[dict[str, Any]]]:
        items = self.get_cart_items(owner_key)
        remaining = [it for it in items if int(it["id"]) != int(item_id)]
        if len(remaining) == len(items):
            return False, items
        self.save_cart_items(owner_key, remaining)
        return True, remaining

    def clear_cart(self, owner_key: str) -> None:
        self._cmd("DEL", f"tanvir:cart:{owner_key}")

    def merge_guest_cart(
        self,
        guest_key: str,
        user_key: str,
        stock_lookup: Callable[[int], int],
    ) -> None:
        if guest_key == user_key:
            return
        guest_items = self.get_cart_items(guest_key)
        if not guest_items:
            return
        user_items = self.get_cart_items(user_key)
        by_variant = {
            (it["product_id"], it["size"], it["color"], it["return_type"]): it
            for it in user_items
        }
        for git in guest_items:
            key = (git["product_id"], git["size"], git["color"], git["return_type"])
            max_cap = min(10, max(1, int(stock_lookup(git["product_id"]))))
            if key in by_variant:
                existing = by_variant[key]
                existing["quantity"] = min(max_cap, existing["quantity"] + git["quantity"])
                existing["resell_margin"] = git["resell_margin"]
            else:
                user_items.append(git)
                by_variant[key] = git
        self.save_cart_items(user_key, user_items)
        self.clear_cart(guest_key)


class SqliteStateStore:
    """SQLite implementation matching `RedisStateStore`."""

    backend_name = "sqlite"

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def set_session(self, token: str, user_id: int, created_at: str, expires_at: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, int(user_id), created_at, expires_at),
        )

    def get_session(self, token: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def get_cart_items(self, owner_key: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM cart_items WHERE owner_key = ? ORDER BY id ASC",
            (owner_key,),
        ).fetchall()
        return [dict(r) for r in rows]

    def save_cart_items(self, owner_key: str, items: list[dict[str, Any]]) -> None:
        self.conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (owner_key,))
        for it in items:
            self.conn.execute(
                """
                INSERT INTO cart_items (id, owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(it["id"]),
                    owner_key,
                    int(it["product_id"]),
                    it["size"],
                    it["color"],
                    str(it.get("return_type") or "all"),
                    int(it["quantity"]),
                    int(it.get("resell_margin") or 0),
                    str(it.get("created_at") or _utc_iso()),
                ),
            )

    def add_or_increment_cart_item(
        self,
        owner_key: str,
        *,
        product_id: int,
        size: str,
        color: str,
        return_type: str,
        quantity: int,
        resell_margin: int,
        max_qty: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        existing = self.conn.execute(
            """
            SELECT * FROM cart_items
            WHERE owner_key = ? AND product_id = ? AND size = ? AND color = ? AND return_type = ?
            """,
            (owner_key, int(product_id), size, color, return_type),
        ).fetchone()
        if existing:
            new_qty = min(max_qty, int(existing["quantity"]) + int(quantity))
            self.conn.execute(
                "UPDATE cart_items SET quantity = ?, resell_margin = ? WHERE id = ?",
                (new_qty, int(resell_margin), existing["id"]),
            )
            item_id = int(existing["id"])
        else:
            cur = self.conn.execute(
                """
                INSERT INTO cart_items (owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (owner_key, int(product_id), size, color, return_type, min(max_qty, int(quantity)), int(resell_margin), _utc_iso()),
            )
            item_id = int(cur.lastrowid)
        return item_id, self.get_cart_items(owner_key)

    def update_cart_item(
        self,
        owner_key: str,
        item_id: int,
        *,
        quantity: int | None = None,
        return_type: str | None = None,
        resell_margin: int | None = None,
        max_qty: int = 10,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        row = self.conn.execute(
            "SELECT * FROM cart_items WHERE id = ? AND owner_key = ?",
            (int(item_id), owner_key),
        ).fetchone()
        if not row:
            return None, self.get_cart_items(owner_key)
        new_qty = int(row["quantity"])
        if quantity is not None:
            if quantity > max_qty:
                raise BackendError(400, f"Only {max_qty} units left in stock.")
            new_qty = max(1, int(quantity))
        new_rtype = str(row["return_type"])
        if return_type is not None:
            new_rtype = "defect_only" if return_type == "defect_only" else "all"
        new_margin = int(row["resell_margin"]) if resell_margin is None else max(0, int(resell_margin))
        self.conn.execute(
            "UPDATE cart_items SET quantity = ?, return_type = ?, resell_margin = ? WHERE id = ?",
            (new_qty, new_rtype, new_margin, int(item_id)),
        )
        updated = self.conn.execute("SELECT * FROM cart_items WHERE id = ?", (int(item_id),)).fetchone()
        return dict(updated), self.get_cart_items(owner_key)

    def delete_cart_item(self, owner_key: str, item_id: int) -> tuple[bool, list[dict[str, Any]]]:
        cur = self.conn.execute(
            "DELETE FROM cart_items WHERE id = ? AND owner_key = ?",
            (int(item_id), owner_key),
        )
        return cur.rowcount > 0, self.get_cart_items(owner_key)

    def clear_cart(self, owner_key: str) -> None:
        self.conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (owner_key,))

    def merge_guest_cart(
        self,
        guest_key: str,
        user_key: str,
        stock_lookup: Callable[[int], int],
    ) -> None:
        if guest_key == user_key:
            return
        guest_items = self.conn.execute("SELECT * FROM cart_items WHERE owner_key = ?", (guest_key,)).fetchall()
        for item in guest_items:
            existing = self.conn.execute(
                """
                SELECT * FROM cart_items
                WHERE owner_key = ? AND product_id = ? AND size = ? AND color = ? AND return_type = ?
                """,
                (user_key, item["product_id"], item["size"], item["color"], item["return_type"]),
            ).fetchone()
            if existing:
                max_cap = min(10, max(1, int(stock_lookup(int(item["product_id"])))))
                merged_qty = min(max_cap, int(existing["quantity"]) + int(item["quantity"]))
                self.conn.execute(
                    "UPDATE cart_items SET quantity = ?, resell_margin = ? WHERE id = ?",
                    (merged_qty, int(item["resell_margin"]), existing["id"]),
                )
            else:
                self.conn.execute("UPDATE cart_items SET owner_key = ? WHERE id = ?", (user_key, item["id"]))
        self.conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (guest_key,))


# ---------------------------------------------------------------------------
# 4. Elasticsearch Store — Product Search Engine
# ---------------------------------------------------------------------------


_ES_MAPPING = {
    "mappings": {
        "properties": {
            "id": {"type": "integer"},
            "code": {"type": "keyword"},
            "seller_id": {"type": "integer"},
            "category_slug": {"type": "keyword"},
            "subcategory": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "description": {"type": "text"},
            "fabric": {"type": "text"},
            "brand": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "seller_name": {"type": "text"},
            "shop_name": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
            "price": {"type": "integer"},
            "mrp": {"type": "integer"},
            "discount_pct": {"type": "integer"},
            "rating": {"type": "double"},
            "rating_count": {"type": "integer"},
            "m_trusted": {"type": "boolean"},
            "cod_available": {"type": "boolean"},
            "free_delivery": {"type": "boolean"},
            "is_active": {"type": "boolean"},
            "created_at": {"type": "keyword"},
        }
    }
}


class ElasticsearchSearchStore:
    """REST client for Elasticsearch product indexing and search queries."""

    backend_name = "elasticsearch"

    def __init__(
        self,
        config: dict[str, str],
        *,
        transport: Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, bytes]] | None = None,
    ) -> None:
        self.url = config["url"].rstrip("/")
        self.index = config.get("index") or "tanvir_products"
        self.api_key = config.get("api_key", "")
        self.username = config.get("username", "")
        self.password = config.get("password", "")
        self._transport = transport or _default_http_transport

    def _headers(self, *, has_body: bool = False) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "TanvirDressesServer/1.0",
        }
        if has_body:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = f"ApiKey {self.api_key}"
        elif self.username or self.password:
            creds = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {creds}"
        return headers

    def _request(self, method: str, path: str, payload: Any = None, *, allow_404: bool = False) -> Any:
        endpoint = f"{self.url}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        status, raw = self._transport(method, endpoint, self._headers(has_body=body is not None), body, 6.0)
        text = raw.decode("utf-8", errors="replace").strip()
        if allow_404 and status == 404:
            return None
        if status >= 400:
            raise BackendError(502, f"Elasticsearch error ({status}): {text}")
        return json.loads(text) if text else {}

    def ensure_index(self) -> None:
        token = f"es:{self.url}|{self.index}"
        if token in _INIT_FLAGS:
            return
        endpoint = f"{self.url}/{urllib.parse.quote(self.index)}"
        body = json.dumps(_ES_MAPPING).encode("utf-8")
        status, raw = self._transport("PUT", endpoint, self._headers(has_body=True), body, 6.0)
        text = raw.decode("utf-8", errors="replace")
        if status >= 400 and "resource_already_exists_exception" not in text:
            raise BackendError(502, f"Elasticsearch index init error ({status}): {text}")
        _INIT_FLAGS.add(token)

    def index_product(self, product: dict[str, Any], seller: dict[str, Any] | None = None) -> None:
        try:
            self.ensure_index()
            mrp = max(1, int(product["mrp"]))
            price = max(1, int(product["price"]))
            discount_pct = max(0, round((mrp - price) * 100 / mrp)) if mrp > price else 0
            doc = {
                "id": int(product["id"]),
                "code": str(product.get("code") or f"TD-{int(product['id']):05d}"),
                "seller_id": int(product["seller_id"]),
                "category_slug": str(product["category_slug"]),
                "subcategory": str(product.get("subcategory") or ""),
                "title": str(product["title"]),
                "description": str(product.get("description") or ""),
                "fabric": str(product.get("fabric") or ""),
                "brand": str(product.get("brand") or ""),
                "seller_name": str((seller or {}).get("name") or product.get("seller_name") or ""),
                "shop_name": str((seller or {}).get("shop_name") or product.get("shop_name") or ""),
                "price": price,
                "mrp": mrp,
                "discount_pct": discount_pct,
                "rating": float(product.get("rating") if product.get("rating") is not None else 4.2),
                "rating_count": int(product.get("rating_count") or 0),
                "m_trusted": bool(product.get("m_trusted", 1)),
                "cod_available": bool(product.get("cod_available", 1)),
                "free_delivery": bool(product.get("free_delivery", 1)),
                "is_active": bool(product.get("is_active", 1)),
                "created_at": str(product.get("created_at") or ""),
            }
            self._request(
                "PUT",
                f"/{urllib.parse.quote(self.index)}/_doc/{int(product['id'])}?refresh=wait_for",
                doc,
            )
        except Exception as exc:
            _log_warn(f"Elasticsearch index_product failed for id={product.get('id')}: {exc}")

    def delete_product(self, product_id: int) -> None:
        try:
            self._request(
                "DELETE",
                f"/{urllib.parse.quote(self.index)}/_doc/{int(product_id)}?refresh=wait_for",
                allow_404=True,
            )
        except Exception as exc:
            _log_warn(f"Elasticsearch delete_product failed for id={product_id}: {exc}")

    def build_search_body(self, filters: dict[str, Any]) -> dict[str, Any]:
        must: list[dict[str, Any]] = []
        flt: list[dict[str, Any]] = []
        if not filters.get("include_inactive"):
            flt.append({"term": {"is_active": True}})
        if filters.get("category"):
            flt.append({"term": {"category_slug": str(filters["category"])}})
        if filters.get("subcategory"):
            flt.append({"match_phrase_prefix": {"subcategory": str(filters["subcategory"])}})
        if filters.get("seller_id") is not None:
            flt.append({"term": {"seller_id": int(filters["seller_id"])}})

        price_range: dict[str, int] = {}
        if filters.get("min_price") is not None:
            price_range["gte"] = int(filters["min_price"])
        if filters.get("max_price") is not None:
            price_range["lte"] = int(filters["max_price"])
        if price_range:
            flt.append({"range": {"price": price_range}})

        if filters.get("min_rating") is not None:
            flt.append({"range": {"rating": {"gte": float(filters["min_rating"])}}})
        if filters.get("min_discount") is not None:
            flt.append({"range": {"discount_pct": {"gte": int(filters["min_discount"])}}})
        if filters.get("m_trusted"):
            flt.append({"term": {"m_trusted": True}})
        if filters.get("free_delivery"):
            flt.append({"term": {"free_delivery": True}})
        if filters.get("cod"):
            flt.append({"term": {"cod_available": True}})

        q = str(filters.get("q") or "").strip()
        if q:
            should: list[dict[str, Any]] = [
                {
                    "multi_match": {
                        "query": q,
                        "fields": ["title^4", "brand^3", "subcategory^2", "shop_name^2", "fabric^2", "description"],
                        "fuzziness": "AUTO" if len(q) >= 3 else "0",
                    }
                },
                {"term": {"code": q.upper()}},
            ]
            if q.isdigit():
                should.append({"term": {"id": int(q)}})
            must.append({"bool": {"should": should, "minimum_should_match": 1}})

        sort_map = {
            "relevance": (
                ["_score", {"rating": "desc"}, {"id": "desc"}]
                if q
                else [{"m_trusted": "desc"}, {"rating": "desc"}, {"rating_count": "desc"}, {"id": "desc"}]
            ),
            "popular": [{"rating_count": "desc"}, {"rating": "desc"}, {"id": "desc"}],
            "rating": [{"rating": "desc"}, {"rating_count": "desc"}],
            "discount": [{"discount_pct": "desc"}, {"price": "asc"}],
            "price_asc": [{"price": "asc"}, {"rating": "desc"}],
            "price_desc": [{"price": "desc"}, {"rating": "desc"}],
            "newest": [{"id": "desc"}],
        }
        page = max(1, int(filters.get("page") or 1))
        limit = max(1, min(48, int(filters.get("limit") or 24)))
        return {
            "from": (page - 1) * limit,
            "size": limit,
            "_source": ["id"],
            "query": {"bool": {"must": must or [{"match_all": {}}], "filter": flt}},
            "sort": sort_map.get(str(filters.get("sort") or "relevance"), sort_map["relevance"]),
        }

    def search(self, filters: dict[str, Any]) -> tuple[list[int], int] | None:
        try:
            self.ensure_index()
            body = self.build_search_body(filters)
            resp = self._request("POST", f"/{urllib.parse.quote(self.index)}/_search", body)
            hits_obj = (resp or {}).get("hits") or {}
            total_obj = hits_obj.get("total")
            total = int(total_obj.get("value") or 0) if isinstance(total_obj, dict) else int(total_obj or 0)
            ids = [int(h["_source"]["id"]) for h in (hits_obj.get("hits") or []) if h.get("_source", {}).get("id")]
            return ids, total
        except Exception as exc:
            _log_warn(f"Elasticsearch search fallback triggered: {exc}")
            return None


# ---------------------------------------------------------------------------
# 5. Unified MarketplaceStore Facade
# ---------------------------------------------------------------------------


class MarketplaceStore:
    """Unified access layer routing each domain to its configured cloud store."""

    def __init__(
        self,
        *,
        users_orders: SupabaseUserOrderStore | SqliteUserOrderStore,
        catalog: MongoCatalogStore | SqliteCatalogStore,
        state: RedisStateStore | SqliteStateStore,
        search: ElasticsearchSearchStore | None = None,
    ) -> None:
        self.users_orders = users_orders
        self.catalog = catalog
        self.state = state
        self.search = search

    @classmethod
    def from_conn(cls, conn: sqlite3.Connection | None = None) -> MarketplaceStore:
        """Construct a `MarketplaceStore` from environment config with SQLite fallback."""
        sb_url, sb_key = get_supabase_config()
        if sb_url and sb_key:
            users_orders: SupabaseUserOrderStore | SqliteUserOrderStore = SupabaseUserOrderStore(sb_url, sb_key)
        else:
            if conn is None:
                raise BackendError(500, "SQLite connection required when Supabase is not configured.")
            users_orders = SqliteUserOrderStore(conn)

        mongo_uri, mongo_db = get_mongodb_config()
        if mongo_uri:
            catalog: MongoCatalogStore | SqliteCatalogStore = MongoCatalogStore(mongo_uri, mongo_db)
        else:
            if conn is None:
                raise BackendError(500, "SQLite connection required when MongoDB is not configured.")
            catalog = SqliteCatalogStore(conn)

        redis_cfg = get_redis_config()
        if redis_cfg:
            state: RedisStateStore | SqliteStateStore = RedisStateStore(redis_cfg)
        else:
            if conn is None:
                raise BackendError(500, "SQLite connection required when Redis is not configured.")
            state = SqliteStateStore(conn)

        es_cfg = get_elasticsearch_config()
        search = ElasticsearchSearchStore(es_cfg) if es_cfg else None
        return cls(users_orders=users_orders, catalog=catalog, state=state, search=search)

    def get_session(self, token: str) -> dict[str, Any] | None:
        if self.state.backend_name == "redis":
            return self.state.get_session(token)
        if self.users_orders.backend_name == "supabase":
            return self.users_orders.get_db_session(token)
        return self.state.get_session(token)

    def set_session(self, token: str, user_id: int, created_at: str, expires_at: str) -> None:
        if self.state.backend_name == "redis":
            self.state.set_session(token, user_id, created_at, expires_at)
        elif self.users_orders.backend_name == "supabase":
            self.users_orders.create_db_session(token, user_id, created_at, expires_at)
        else:
            self.state.set_session(token, user_id, created_at, expires_at)

    def delete_session(self, token: str) -> None:
        if self.state.backend_name == "redis":
            self.state.delete_session(token)
        elif self.users_orders.backend_name == "supabase":
            self.users_orders.delete_db_session(token)
        else:
            self.state.delete_session(token)

    def hydrate_product(
        self,
        prod: dict[str, Any],
        sellers: dict[int, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Attach authoritative seller fields from `users_orders` onto a product dict."""
        sid = int(prod["seller_id"])
        seller = (sellers or {}).get(sid)
        if seller is None:
            seller = self.users_orders.get_user_by_id(sid) or {}
        out = dict(prod)
        out["seller_name"] = str(seller.get("name") or out.get("seller_name") or "")
        out["shop_name"] = str(seller.get("shop_name") or out.get("shop_name") or seller.get("name") or "")
        out["shop_city"] = str(seller.get("shop_city") or out.get("shop_city") or "")
        out["shop_rating"] = float(seller.get("shop_rating") if seller.get("shop_rating") is not None else 4.4)
        out["shop_followers"] = int(seller.get("shop_followers") if seller.get("shop_followers") is not None else 150)
        out["upi_id"] = str(seller.get("upi_id") or "")
        return out

    def query_products(self, filters: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        """Query products via Elasticsearch for text searches (`q`) or direct catalog."""
        rows: list[dict[str, Any]] | None = None
        total = 0
        if self.search is not None and str(filters.get("q") or "").strip():
            es_res = self.search.search(filters)
            if es_res is not None:
                es_ids, es_total = es_res
                if es_total > 0:
                    by_id = self.catalog.get_products_by_ids(es_ids)
                    rows = [by_id[pid] for pid in es_ids if pid in by_id]
                    total = es_total
                else:
                    catalog_rows, catalog_total = self.catalog.list_products(filters)
                    rows, total = catalog_rows, catalog_total
                    if catalog_rows:
                        sellers = self.users_orders.get_users_by_ids([int(r["seller_id"]) for r in catalog_rows])
                        for prod in catalog_rows:
                            self.search.index_product(prod, sellers.get(int(prod["seller_id"])))
        if rows is None:
            rows, total = self.catalog.list_products(filters)

        sellers = self.users_orders.get_users_by_ids([int(r["seller_id"]) for r in rows])
        return [self.hydrate_product(r, sellers) for r in rows], total

    def reindex_seller_products(self, seller: dict[str, Any]) -> None:
        if self.search is None:
            return
        for prod in self.catalog.list_seller_products(int(seller["id"])):
            self.search.index_product(prod, seller)


def get_cloud_uploaded_image(filename: str) -> tuple[bytes, str] | None:
    """Fetch an uploaded product image from MongoDB when configured."""
    uri, db_name = get_mongodb_config()
    if not uri:
        return None
    try:
        return MongoCatalogStore(uri, db_name).get_uploaded_image(filename)
    except Exception as exc:
        _log_warn(f"Failed to fetch image '{filename}' from MongoDB: {exc}")
        return None
