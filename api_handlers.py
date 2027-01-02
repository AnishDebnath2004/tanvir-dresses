"""HTTP JSON API handlers for the TANVIR DRESSES marketplace & supplier portal."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs

from auth import (
    CART_COOKIE,
    GUEST_COOKIE,
    SESSION_COOKIE,
    create_session,
    decode_cart_cookie,
    delete_session,
    encode_cart_cookie,
    hash_password,
    merge_guest_data,
    parse_cookies,
    resolve_identity,
    serialize_user,
    utc_iso,
    verify_password,
)
from backends import (
    BackendError,
    MarketplaceStore,
)
from db import BASE_DIR, IS_VERCEL, db_session
from env_loader import get_email_config, sqlite_fallback_needed, storage_status
from mailer import notify_sellers_of_order, send_test_seller_email
from qr import build_upi_uri, qr_svg_data_uri

_API_EXECUTOR = ThreadPoolExecutor(max_workers=6)

UPLOAD_DIR = Path("/tmp/uploads") if IS_VERCEL else (BASE_DIR / "static" / "uploads")
ALLOWED_UPLOAD_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_PRODUCT_IMAGES = 10

PINCODE_REGIONS = {
    "1": ("North India Zone", 3),
    "2": ("North & Central India Zone", 4),
    "3": ("West India Zone", 3),
    "4": ("Maharashtra, MP & CG Zone", 3),
    "5": ("South India Zone", 3),
    "6": ("Southern Peninsula Zone", 4),
    "7": ("East & North-East India Zone", 4),
    "8": ("Bihar & Jharkhand Zone", 5),
    "9": ("Army Postal Service", 6),
}

_PINCODE_METRO_PREFIXES = {"110", "380", "400", "411", "500", "560", "600", "700"}
_PINCODE_REMOTE_PREFIX3 = {"190", "191", "192", "193", "194", "737", "744"}


def _compute_pincode_delivery_fee(code: str | None) -> tuple[int, str]:
    """Compute variable delivery charge and zone label from a 6-digit Indian PIN code."""
    pin = str(code or "").strip()
    if not PINCODE_RE.match(pin):
        return 0, ""
    if pin[:3] in _PINCODE_METRO_PREFIXES:
        return 40, "Metro Zone"
    if pin[0] in {"8", "9"} or pin[:2] == "79" or pin[:3] in _PINCODE_REMOTE_PREFIX3:
        return 90, "Extended / Remote Zone"
    return 60, "Standard India Zone"

_PINCODE_PREFIX2_STATES = {
    "11": "Delhi",
    "12": "Haryana",
    "13": "Haryana",
    "14": "Punjab",
    "15": "Punjab",
    "16": "Punjab / Chandigarh",
    "17": "Himachal Pradesh",
    "18": "Jammu & Kashmir",
    "19": "Jammu & Kashmir / Ladakh",
    "20": "Uttar Pradesh",
    "21": "Uttar Pradesh",
    "22": "Uttar Pradesh",
    "23": "Uttar Pradesh",
    "24": "Uttar Pradesh / Uttarakhand",
    "25": "Uttar Pradesh",
    "26": "Uttar Pradesh / Uttarakhand",
    "27": "Uttar Pradesh",
    "28": "Uttar Pradesh",
    "30": "Rajasthan",
    "31": "Rajasthan",
    "32": "Rajasthan",
    "33": "Rajasthan",
    "34": "Rajasthan",
    "36": "Gujarat",
    "37": "Gujarat",
    "38": "Gujarat",
    "39": "Gujarat",
    "40": "Maharashtra",
    "41": "Maharashtra",
    "42": "Maharashtra",
    "43": "Maharashtra",
    "44": "Maharashtra",
    "45": "Madhya Pradesh",
    "46": "Madhya Pradesh",
    "47": "Madhya Pradesh",
    "48": "Madhya Pradesh",
    "49": "Chhattisgarh",
    "50": "Telangana",
    "51": "Andhra Pradesh",
    "52": "Andhra Pradesh",
    "53": "Andhra Pradesh",
    "56": "Karnataka",
    "57": "Karnataka",
    "58": "Karnataka",
    "59": "Karnataka",
    "60": "Tamil Nadu",
    "61": "Tamil Nadu",
    "62": "Tamil Nadu",
    "63": "Tamil Nadu",
    "64": "Tamil Nadu",
    "67": "Kerala",
    "68": "Kerala",
    "69": "Kerala",
    "70": "West Bengal",
    "71": "West Bengal",
    "72": "West Bengal",
    "73": "West Bengal",
    "74": "West Bengal",
    "75": "Odisha",
    "76": "Odisha",
    "77": "Odisha",
    "78": "Assam",
    "79": "North East India",
    "80": "Bihar",
    "81": "Bihar / Jharkhand",
    "82": "Bihar / Jharkhand",
    "83": "Jharkhand",
    "84": "Bihar",
    "85": "Bihar",
    "90": "Army Postal Service",
    "91": "Army Postal Service",
    "92": "Army Postal Service",
    "93": "Army Postal Service",
    "94": "Army Postal Service",
    "95": "Army Postal Service",
    "96": "Army Postal Service",
    "97": "Army Postal Service",
    "98": "Army Postal Service",
    "99": "Army Postal Service",
}

_PINCODE_PREFIX3_STATES = {
    "160": "Punjab / Chandigarh",
    "190": "Jammu & Kashmir",
    "191": "Jammu & Kashmir",
    "192": "Jammu & Kashmir",
    "193": "Jammu & Kashmir",
    "194": "Ladakh",
    "248": "Uttarakhand",
    "249": "Uttarakhand",
    "263": "Uttarakhand",
    "396": "Gujarat / Daman & Diu",
    "403": "Goa",
    "605": "Puducherry / Tamil Nadu",
    "682": "Kerala / Lakshadweep",
    "737": "Sikkim",
    "744": "Andaman & Nicobar Islands",
    "790": "Arunachal Pradesh",
    "791": "Arunachal Pradesh",
    "792": "Arunachal Pradesh",
    "793": "Meghalaya",
    "794": "Meghalaya",
    "795": "Manipur",
    "796": "Mizoram",
    "797": "Nagaland",
    "798": "Nagaland",
    "799": "Tripura",
    "810": "Bihar",
    "811": "Bihar",
    "812": "Bihar",
    "813": "Bihar",
    "814": "Jharkhand",
    "815": "Jharkhand",
    "816": "Jharkhand",
    "820": "Bihar",
    "821": "Bihar",
    "822": "Bihar",
    "823": "Bihar",
    "824": "Bihar",
    "825": "Jharkhand",
    "826": "Jharkhand",
    "827": "Jharkhand",
    "828": "Jharkhand",
    "829": "Jharkhand",
}

# Verified 6-digit PINs for offline fallback when external India Post API is unreachable.
_OFFLINE_KNOWN_PINCODES = {
    "110001": ("Connaught Place", "New Delhi", "Delhi"),
    "400001": ("Mumbai G.P.O.", "Mumbai", "Maharashtra"),
    "560038": ("Indiranagar", "Bengaluru", "Karnataka"),
    "700001": ("Kolkata G.P.O.", "Kolkata", "West Bengal"),
    "751001": ("Bhubaneswar G.P.O.", "Khordha", "Odisha"),
    "799001": ("Agartala H.O.", "West Tripura", "Tripura"),
}

_PINCODE_CACHE: dict[str, dict[str, Any]] = {}
_PINCODE_CACHE_LOCK = threading.Lock()


def _estimate_pincode_days(code: str) -> int:
    """Return estimated delivery days for an Indian 6-digit PIN code."""
    if code[:3] in _PINCODE_METRO_PREFIXES:
        return 3
    if code[:3] in {"737", "744"} or code[:2] == "79":
        return 5
    _, days = PINCODE_REGIONS.get(code[0], ("India Express Zone", 4))
    return days


def _format_pincode_location(*parts: str) -> str:
    """Join non-empty address parts cleanly while removing case-insensitive duplicates."""
    seen: list[str] = []
    for raw in parts:
        val = (raw or "").strip()
        if not val or val.lower() == "na":
            continue
        if any(val.lower() == existing.lower() for existing in seen):
            continue
        seen.append(val)
    return ", ".join(seen)


def _fetch_india_post_pincode(code: str) -> dict[str, Any] | None:
    """Query India Post PIN API; returns parsed dict, {'not_found': True}, or None on network error."""
    url = f"https://api.postalpincode.in/pincode/{code}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError):
        return None

    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        return None

    entry = payload[0]
    status_str = str(entry.get("Status") or "").strip().lower()
    post_offices = entry.get("PostOffice")
    if status_str == "error" and not post_offices:
        return {"not_found": True}
    if status_str != "success" or not isinstance(post_offices, list) or not post_offices:
        return None

    def _po_rank(po: dict[str, Any]) -> tuple[int, int]:
        delivery_rank = 0 if str(po.get("DeliveryStatus") or "").strip().lower() == "delivery" else 1
        btype = str(po.get("BranchType") or "").strip().lower()
        branch_rank = 0 if "head" in btype else (1 if "sub" in btype else 2)
        return (delivery_rank, branch_rank)

    chosen = min((po for po in post_offices if isinstance(po, dict)), key=_po_rank, default=None)
    if not chosen:
        return None

    area = str(chosen.get("Name") or "").strip()
    district = str(chosen.get("District") or "").strip()
    state = str(chosen.get("State") or "").strip()
    office_names: list[str] = []
    for po in post_offices:
        if isinstance(po, dict):
            po_name = str(po.get("Name") or "").strip()
            if po_name and po_name not in office_names:
                office_names.append(po_name)
    return {
        "area": area,
        "city": district or area,
        "state": state,
        "region": _format_pincode_location(area, district, state),
        "post_offices": office_names[:6],
        "source": "india_post",
    }


def _lookup_pincode(code: str) -> dict[str, Any]:
    """Resolve an Indian 6-digit PIN code via cache, live India Post lookup, or state fallback."""
    with _PINCODE_CACHE_LOCK:
        cached = _PINCODE_CACHE.get(code)
    if cached is not None:
        return dict(cached)

    live = _fetch_india_post_pincode(code)
    if live and live.get("not_found"):
        raise ApiError(400, f"No India Post records found for PIN code {code}. Please verify your PIN code.")

    if live:
        resolved = live
    elif code in _OFFLINE_KNOWN_PINCODES:
        area, city, state = _OFFLINE_KNOWN_PINCODES[code]
        resolved = {
            "area": area,
            "city": city,
            "state": state,
            "region": _format_pincode_location(area, city, state),
            "post_offices": [area],
            "source": "fallback",
        }
    else:
        state_or_circle = (
            _PINCODE_PREFIX3_STATES.get(code[:3])
            or _PINCODE_PREFIX2_STATES.get(code[:2])
            or PINCODE_REGIONS.get(code[0], ("India", 4))[0]
        )
        # Keep city empty on generic fallback so checkout does not auto-fill a guessed city name.
        clean_state = "" if "/" in state_or_circle or "Zone" in state_or_circle else state_or_circle
        resolved = {
            "area": "",
            "city": "",
            "state": clean_state,
            "region": state_or_circle,
            "post_offices": [],
            "source": "fallback",
        }

    resolved["days"] = _estimate_pincode_days(code)
    if live:
        with _PINCODE_CACHE_LOCK:
            _PINCODE_CACHE[code] = dict(resolved)
    return resolved

COUPONS = {
    "TANVIR10": {"type": "percent", "value": 10, "max_discount": 150, "min_order": 199, "label": "10% off up to ₹150"},
    "FIRST50": {"type": "flat", "value": 50, "max_discount": 50, "min_order": 299, "label": "Flat ₹50 off on ₹299+"},
    "SAVE100": {"type": "flat", "value": 100, "max_discount": 100, "min_order": 799, "label": "Flat ₹100 off on ₹799+"},
}

ORDER_STATUS_FLOW = ["Placed", "Packed", "Shipped", "Delivered"]
PACKAGING_FEE = 21.75
LOW_STOCK_THRESHOLD = 10
PINCODE_RE = re.compile(r"^[1-9][0-9]{5}$")
PHONE_RE = re.compile(r"^[6-9][0-9]{9}$")
UPI_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}@[a-zA-Z0-9]{2,32}$")


class ApiError(Exception):
    """Structured API error carrying HTTP status code."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _validate_upi_id(raw: Any, *, required: bool = False) -> str:
    val = str(raw or "").strip().lower()
    if not val:
        if required:
            raise ApiError(400, "Please enter a valid UPI ID (e.g. yourshop@okicici).")
        return ""
    if not UPI_ID_RE.match(val):
        raise ApiError(400, "Enter a valid UPI ID (e.g. name@okicici, shop@oksbi, mobile@ybl).")
    return val


def _validate_email_address(raw: Any) -> str:
    val = _clean_str(raw, "Email", max_len=120).lower()
    if "@" not in val or "." not in val.split("@")[-1]:
        raise ApiError(400, "Please enter a valid email address.")
    return val


def _notify_order_sellers(
    store: MarketplaceStore,
    order_row: dict[str, Any],
    *,
    event: str = "placed",
) -> list[dict[str, Any]]:
    """Notify every seller represented in an order via email and persist email logs."""
    items = order_row.get("items") or []
    seller_ids = sorted({int(it["seller_id"]) for it in items if it.get("seller_id") is not None})
    sellers_by_id = store.users_orders.get_users_by_ids(seller_ids)
    results = notify_sellers_of_order(order_row, sellers_by_id, event=event)
    now_iso = utc_iso()
    order_id = int(order_row["id"]) if order_row.get("id") is not None else None
    order_number = str(order_row.get("order_number") or "")
    public_results: list[dict[str, Any]] = []

    for r in results:
        try:
            store.users_orders.create_email_log(
                {
                    "seller_id": int(r["seller_id"]),
                    "order_id": order_id,
                    "order_number": order_number,
                    "recipient_email": str(r.get("recipient_email") or ""),
                    "event_type": event,
                    "subject": str(r.get("subject") or ""),
                    "provider": str(r.get("provider") or "unconfigured"),
                    "status": str(r.get("status") or ""),
                    "error_message": str(r.get("error") or ""),
                    "created_at": now_iso,
                }
            )
        except Exception:
            pass
        public_results.append(
            {
                "seller_id": int(r["seller_id"]),
                "shop_name": str(r.get("shop_name") or ""),
                "status": str(r.get("status") or ""),
            }
        )
    return public_results


def _build_upi_payment_entries(
    seller_buckets: list[dict[str, Any]],
    total_payable: int | float,
    *,
    note: str = "",
    txn_ref: str = "",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Build UPI intent URIs and embedded QR SVGs grouped per seller summing to total_payable."""
    gross_sum = sum(max(0, int(b["gross_amount"])) for b in seller_buckets)
    payable_amt = round(float(total_payable or 0), 2)
    if gross_sum <= 0 or payable_amt <= 0 or not seller_buckets:
        return None, []

    remaining = payable_amt
    payments: list[dict[str, Any]] = []
    for idx, b in enumerate(seller_buckets):
        if idx == len(seller_buckets) - 1:
            share = round(max(1.0, remaining), 2)
        else:
            share = round(max(1.0, payable_amt * int(b["gross_amount"]) / gross_sum), 2)
            remaining = round(remaining - share, 2)
        upi_id = str(b.get("upi_id") or "").strip()
        shop_name = str(b.get("shop_name") or "TANVIR DRESSES").strip()
        if upi_id:
            uri = build_upi_uri(
                upi_id=upi_id,
                payee_name=shop_name,
                amount=share,
                note=note or f"TANVIR DRESSES {txn_ref}".strip(),
                txn_ref=txn_ref,
            )
            payments.append(
                {
                    "seller_id": int(b["seller_id"]),
                    "shop_name": shop_name,
                    "upi_id": upi_id,
                    "amount": share,
                    "available": True,
                    "upi_uri": uri,
                    "qr_data_uri": qr_svg_data_uri(uri, scale=5, border=3),
                }
            )
        else:
            payments.append(
                {
                    "seller_id": int(b["seller_id"]),
                    "shop_name": shop_name,
                    "upi_id": "",
                    "amount": share,
                    "available": False,
                    "reason": f"{shop_name} has not uploaded a UPI ID yet.",
                }
            )
    return payments[0], payments


def _normalize_product_images(raw: Any) -> list[str]:
    if isinstance(raw, str):
        candidates = [s.strip() for s in re.split(r"[\n,]+", raw) if s.strip()]
    elif isinstance(raw, list):
        candidates = [str(s).strip() for s in raw if str(s).strip()]
    else:
        candidates = []

    seen: set[str] = set()
    imgs: list[str] = []
    placeholder = "/api/placeholder/product-default.svg"
    for item in candidates:
        if len(item) > 500:
            raise ApiError(400, "Image URL is too long; upload photos using the photo picker.")
        if item not in seen:
            seen.add(item)
            imgs.append(item)

    non_placeholder = [u for u in imgs if u != placeholder]
    if non_placeholder:
        imgs = non_placeholder
    if len(imgs) > MAX_PRODUCT_IMAGES:
        raise ApiError(400, f"Maximum {MAX_PRODUCT_IMAGES} photos allowed per product.")
    return imgs or [placeholder]


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


def _require_int(value: Any, name: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ApiError(400, f"Invalid {name}.") from exc
    if minimum is not None and num < minimum:
        raise ApiError(400, f"{name} must be at least {minimum}.")
    if maximum is not None and num > maximum:
        raise ApiError(400, f"{name} must be at most {maximum}.")
    return num


def _clean_str(value: Any, name: str, *, required: bool = True, max_len: int = 200) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ApiError(400, f"{name} is required.")
    if len(text) > max_len:
        raise ApiError(400, f"{name} exceeds {max_len} characters.")
    return text


def _serialize_product(
    row: sqlite3.Row,
    *,
    wishlist_ids: set[int] | None = None,
    followed_sellers: set[int] | None = None,
) -> dict[str, Any]:
    mrp = max(1, int(row["mrp"]))
    price = max(1, int(row["price"]))
    defect_disc = max(0, min(price - 1, int(row["wrong_defect_discount"] or 0)))
    discount_pct = max(0, round(((mrp - price) / mrp) * 100)) if mrp > price else 0
    sizes = _json_loads(row["sizes_json"], ["Free Size"])
    colors = _json_loads(row["colors_json"], [])
    images = _json_loads(row["images_json"], ["/api/placeholder/product-default.svg"])
    seller_id = int(row["seller_id"])

    return {
        "id": int(row["id"]),
        "code": row["code"],
        "seller_id": seller_id,
        "title": row["title"],
        "category_slug": row["category_slug"],
        "subcategory": row["subcategory"],
        "description": row["description"],
        "price": price,
        "mrp": mrp,
        "defect_price": max(1, price - defect_disc),
        "wrong_defect_discount": defect_disc,
        "discount_pct": discount_pct,
        "rating": round(float(row["rating"] or 4.2), 1),
        "rating_count": int(row["rating_count"] or 0),
        "review_count": int(row["review_count"] or 0),
        "stock": int(row["stock"] or 0),
        "sizes": sizes,
        "colors": colors,
        "fabric": row["fabric"] or "",
        "brand": row["brand"] or "",
        "images": images,
        "free_delivery": bool(row["free_delivery"]),
        "cod_available": bool(row["cod_available"]),
        "m_trusted": bool(row["m_trusted"]),
        "dispatch_days": int(row["dispatch_days"] or 2),
        "country_of_origin": row["country_of_origin"] or "India",
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "is_wishlisted": int(row["id"]) in (wishlist_ids or set()),
        "seller": {
            "id": seller_id,
            "name": row["seller_name"] if "seller_name" in row.keys() else "",
            "shop_name": row["shop_name"] if "shop_name" in row.keys() else "Verified Supplier",
            "shop_city": row["shop_city"] if "shop_city" in row.keys() else "Surat, Gujarat",
            "shop_rating": float(row["shop_rating"]) if "shop_rating" in row.keys() else 4.5,
            "shop_followers": int(row["shop_followers"]) if "shop_followers" in row.keys() else 0,
            "upi_enabled": bool(row["upi_id"]) if "upi_id" in row.keys() else False,
            "is_following": seller_id in (followed_sellers or set()),
        },
    }


def _can_parallelize(store: MarketplaceStore) -> bool:
    return (
        store.users_orders.backend_name != "sqlite"
        and store.catalog.backend_name != "sqlite"
        and store.state.backend_name != "sqlite"
    )


def _run_parallel(store: MarketplaceStore, *fns: Callable[[], Any]) -> tuple[Any, ...]:
    """Run independent store queries concurrently when cloud adapters handle all domains."""
    if len(fns) <= 1 or not _can_parallelize(store):
        return tuple(fn() for fn in fns)
    futures = [_API_EXECUTOR.submit(fn) for fn in fns]
    return tuple(f.result() for f in futures)


@contextmanager
def _optional_db_session(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection | None]:
    """Open SQLite only when at least one domain falls back to SQLite."""
    if not sqlite_fallback_needed():
        yield None
        return
    with db_session(db_path) as conn:
        yield conn


def _empty_cart_summary() -> dict[str, Any]:
    return {
        "items": [],
        "item_count": 0,
        "subtotal": 0,
        "selling_total": 0,
        "product_discount": 0,
        "return_type_discount": 0,
        "coupon_code": "",
        "coupon_discount": 0,
        "coupon_message": "",
        "upi_discount": 0,
        "delivery_fee": 0,
        "packaging_fee": 0.0,
        "delivery_pincode": "",
        "delivery_zone": "",
        "resell_margin_total": 0,
        "total_payable": 0,
        "customer_collect_total": 0,
        "total_savings": 0,
        "upi_payment": None,
        "upi_payments": [],
        "available_coupons": [],
    }


def _parse_product_filters(q1: Callable[[str, str], str]) -> dict[str, Any]:
    filters: dict[str, Any] = {
        "q": q1("q"),
        "sort": q1("sort", "relevance"),
        "page": _require_int(q1("page", "1"), "page", minimum=1),
        "limit": _require_int(q1("limit", "24"), "limit", minimum=1, maximum=60),
    }
    cat = q1("category")
    if cat and cat != "all":
        filters["category"] = cat
    subcat = q1("subcategory")
    if subcat:
        filters["subcategory"] = subcat
    seller_id_str = q1("seller_id")
    if seller_id_str:
        filters["seller_id"] = _require_int(seller_id_str, "seller_id", minimum=1)
    min_price_str = q1("min_price")
    if min_price_str:
        filters["min_price"] = _require_int(min_price_str, "min_price", minimum=0)
    max_price_str = q1("max_price")
    if max_price_str:
        filters["max_price"] = _require_int(max_price_str, "max_price", minimum=0)
    min_rating_str = q1("min_rating")
    if min_rating_str:
        try:
            filters["min_rating"] = float(min_rating_str)
        except ValueError as exc:
            raise ApiError(400, "Invalid min_rating.") from exc
    min_discount_str = q1("min_discount")
    if min_discount_str:
        filters["min_discount"] = _require_int(min_discount_str, "min_discount", minimum=0, maximum=95)
    if q1("m_trusted") in ("1", "true", "yes"):
        filters["m_trusted"] = True
    if q1("free_delivery") in ("1", "true", "yes"):
        filters["free_delivery"] = True
    if q1("cod") in ("1", "true", "yes"):
        filters["cod"] = True
    return filters


def _get_categories_payload(store: MarketplaceStore) -> list[dict[str, Any]]:
    rows, counts = _run_parallel(
        store,
        store.catalog.list_categories,
        store.catalog.count_products_by_category,
    )
    cats = []
    for r in rows:
        cats.append(
            {
                "id": int(r["id"]),
                "slug": r["slug"],
                "name": r["name"],
                "tagline": r["tagline"],
                "subcategories": _json_loads(r["subcategories_json"], []),
                "image": r["image"],
                "product_count": int(counts.get(r["slug"], 0)),
            }
        )
    return cats


def _build_cart_summary(
    store: MarketplaceStore,
    owner_key: str,
    *,
    pincode: str = "",
    payment_method: str = "COD",
) -> dict[str, Any]:
    raw_items = sorted(store.state.get_cart_items(owner_key), key=lambda x: -int(x["id"]))
    if not raw_items:
        return _empty_cart_summary()

    resolved_pin = str(pincode or "").strip()
    need_addr_lookup = not PINCODE_RE.match(resolved_pin)
    prod_ids = [int(it["product_id"]) for it in raw_items]
    if need_addr_lookup:
        prods_by_id, saved_addrs = _run_parallel(
            store,
            lambda: store.catalog.get_products_by_ids(prod_ids),
            lambda: store.users_orders.list_addresses(owner_key),
        )
        resolved_pin = str((saved_addrs[0].get("pincode") if saved_addrs else "") or "").strip()
    else:
        prods_by_id = store.catalog.get_products_by_ids(prod_ids)

    sellers_by_id = store.users_orders.get_users_by_ids(
        [int(p["seller_id"]) for p in prods_by_id.values()]
    )

    items: list[dict[str, Any]] = []
    seller_buckets: dict[int, dict[str, Any]] = {}
    selling_total = 0
    return_type_discount = 0
    total_qty = 0

    for citem in raw_items:
        row = prods_by_id.get(int(citem["product_id"]))
        if not row:
            continue
        seller = sellers_by_id.get(int(row["seller_id"]), {})
        qty = max(1, int(citem["quantity"]))
        price = int(row["price"])
        mrp = max(price, int(row["mrp"]))
        defect_disc = int(row["wrong_defect_discount"] or 0)
        is_defect = citem["return_type"] == "defect_only"
        eff_disc = defect_disc if is_defect else 0
        unit_effective = max(1, price - eff_disc)
        images = _json_loads(row["images_json"], ["/api/placeholder/product-default.svg"])
        line_total = unit_effective * qty
        seller_id = int(row["seller_id"])
        shop_name = str(seller.get("shop_name") or seller.get("name") or "")

        selling_total += price * qty
        return_type_discount += eff_disc * qty
        total_qty += qty

        bucket = seller_buckets.setdefault(
            seller_id,
            {
                "seller_id": seller_id,
                "shop_name": shop_name,
                "upi_id": str(seller.get("upi_id") or ""),
                "gross_amount": 0,
            },
        )
        bucket["gross_amount"] += line_total

        items.append(
            {
                "id": int(citem["id"]),
                "product_id": int(row["id"]),
                "seller_id": seller_id,
                "code": row["code"],
                "title": row["title"],
                "image": images[0],
                "shop_name": shop_name,
                "size": citem["size"],
                "color": citem["color"],
                "return_type": citem["return_type"],
                "quantity": qty,
                "stock": int(row["stock"]),
                "unit_mrp": mrp,
                "unit_price": price,
                "unit_effective_price": unit_effective,
                "wrong_defect_discount": defect_disc,
                "resell_margin": 0,
                "line_total": line_total,
                "customer_line_total": line_total,
                "is_active": bool(row["is_active"]),
            }
        )

    after_return_total = max(0, selling_total - return_type_discount)
    if after_return_total > 0 and PINCODE_RE.match(resolved_pin):
        delivery_fee, delivery_zone = _compute_pincode_delivery_fee(resolved_pin)
    else:
        delivery_fee, delivery_zone = 0, ""
        if not PINCODE_RE.match(resolved_pin):
            resolved_pin = ""

    packaging_fee = PACKAGING_FEE if after_return_total > 0 else 0.0
    total_payable = round(after_return_total + delivery_fee + packaging_fee, 2) if after_return_total > 0 else 0
    upi_payment, upi_payments = _build_upi_payment_entries(
        list(seller_buckets.values()),
        total_payable,
        note="TANVIR DRESSES Purchase",
    )

    return {
        "items": items,
        "item_count": total_qty,
        "subtotal": selling_total,
        "selling_total": selling_total,
        "product_discount": 0,
        "return_type_discount": return_type_discount,
        "coupon_code": "",
        "coupon_discount": 0,
        "coupon_message": "",
        "upi_discount": 0,
        "delivery_fee": delivery_fee,
        "packaging_fee": packaging_fee,
        "delivery_pincode": resolved_pin,
        "delivery_zone": delivery_zone,
        "resell_margin_total": 0,
        "total_payable": total_payable,
        "customer_collect_total": total_payable,
        "total_savings": return_type_discount,
        "upi_payment": upi_payment,
        "upi_payments": upi_payments,
        "available_coupons": [],
    }


def _hydrate_cart_from_cookie(
    store: MarketplaceStore,
    conn: sqlite3.Connection,
    owner_key: str,
    cookie_header: str | None,
) -> dict[int, int]:
    """Reconcile SQLite cart_items with signed CART_COOKIE when Redis is absent."""
    if store.state.backend_name == "redis" or store.catalog.backend_name != "sqlite":
        return {}
    raw_token = parse_cookies(cookie_header).get(CART_COOKIE, "")
    decoded = decode_cart_cookie(raw_token, owner_key)
    if decoded is None:
        return {}

    db_rows = conn.execute(
        "SELECT id, product_id, size, color, return_type, quantity, resell_margin FROM cart_items WHERE owner_key = ?",
        (owner_key,),
    ).fetchall()

    def _sig(items_seq: list[Any], *, from_row: bool) -> list[tuple[int, str, str, str, int, int]]:
        out = []
        for it in items_seq:
            out.append(
                (
                    int(it["product_id"]),
                    str(it["size"]),
                    str(it["color"]),
                    str(it["return_type"]),
                    int(it["quantity"]),
                    int(it["resell_margin"]),
                )
            )
        out.sort()
        return out

    db_by_key = {
        (int(r["product_id"]), str(r["size"]), str(r["color"]), str(r["return_type"])): int(r["id"])
        for r in db_rows
    }
    if _sig(db_rows, from_row=True) == _sig(decoded, from_row=False):
        return {
            int(it["id"]): db_by_key[(int(it["product_id"]), str(it["size"]), str(it["color"]), str(it["return_type"]))]
            for it in decoded
            if int(it["id"]) > 0 and (int(it["product_id"]), str(it["size"]), str(it["color"]), str(it["return_type"])) in db_by_key
        }

    conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (owner_key,))
    aliases: dict[int, int] = {}
    now = utc_iso()
    for it in decoded:
        prod = conn.execute("SELECT stock, is_active FROM products WHERE id = ?", (it["product_id"],)).fetchone()
        if not prod or not prod["is_active"] or int(prod["stock"]) <= 0:
            continue
        qty = min(int(it["quantity"]), min(10, int(prod["stock"])))
        pref_id = int(it.get("id") or 0)
        can_reuse = pref_id > 0 and conn.execute("SELECT 1 FROM cart_items WHERE id = ?", (pref_id,)).fetchone() is None
        if can_reuse:
            conn.execute(
                """
                INSERT INTO cart_items (id, owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pref_id, owner_key, it["product_id"], it["size"], it["color"], it["return_type"], qty, it["resell_margin"], now),
            )
            aliases[pref_id] = pref_id
        else:
            cur = conn.execute(
                """
                INSERT INTO cart_items (owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (owner_key, it["product_id"], it["size"], it["color"], it["return_type"], qty, it["resell_margin"], now),
            )
            if pref_id > 0 and cur.lastrowid:
                aliases[pref_id] = int(cur.lastrowid)
    return aliases


def _sync_cart_cookie(
    store: MarketplaceStore,
    owner_key: str,
    cookies_out: list[tuple[str, str]],
    summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach signed CART_COOKIE reflecting owner_key's current cart."""
    cart_summary = summary if summary is not None else _build_cart_summary(store, owner_key)
    cookies_out.append((CART_COOKIE, encode_cart_cookie(owner_key, cart_summary["items"])))
    return cart_summary


def _owner_sets(
    store: MarketplaceStore,
    owner_key: str,
    *,
    fresh_guest: bool = False,
) -> tuple[set[int], set[int]]:
    if fresh_guest:
        return set(), set()
    wishlist_raw, followed_sellers = _run_parallel(
        store,
        lambda: store.users_orders.list_wishlist_ids(owner_key),
        lambda: store.users_orders.list_followed_seller_ids(owner_key),
    )
    return set(wishlist_raw), followed_sellers


def _serialize_order(
    row: dict[str, Any],
    *,
    requests_list: list[dict[str, Any]] | None = None,
    products_by_id: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    items = row.get("items") or []
    seller_buckets: dict[int, dict[str, Any]] = {}
    for it in items:
        sid = int(it["seller_id"])
        bucket = seller_buckets.setdefault(
            sid,
            {
                "seller_id": sid,
                "shop_name": it.get("seller_shop_name") or it.get("seller_name") or "TANVIR DRESSES",
                "upi_id": it.get("seller_upi_id") or "",
                "gross_amount": 0,
            },
        )
        bucket["gross_amount"] += int(it["line_total"])

    total_payable_val = round(float(row["total_payable"] or 0), 2)
    pkg_fee_val = round(float((row["packaging_fee"] if "packaging_fee" in row.keys() else 0) or 0), 2)

    upi_payment, upi_payments = (
        _build_upi_payment_entries(
            list(seller_buckets.values()),
            total_payable_val,
            note=f"Order {row['order_number']} - TANVIR DRESSES",
            txn_ref=row["order_number"],
        )
        if row["payment_method"] == "UPI"
        else (None, [])
    )
    reqs = list(requests_list or [])
    p_map = products_by_id or {}

    def _item_variants(pid: int, cur_size: str, cur_color: str) -> tuple[list[str], list[str], int]:
        prod = p_map.get(pid)
        if not prod:
            return ([cur_size] if cur_size else ["Free Size"]), ([cur_color] if cur_color else []), 0
        sizes = _json_loads(prod.get("sizes_json"), [cur_size or "Free Size"])
        colors = _json_loads(prod.get("colors_json"), [])
        return sizes, colors, int(prod.get("stock") or 0)

    serialized_items = []
    for it in items:
        pid = int(it["product_id"])
        sizes, colors, cur_stock = _item_variants(pid, str(it["size"]), str(it["color"]))
        serialized_items.append(
            {
                "id": int(it["id"]),
                "product_id": pid,
                "seller_id": int(it["seller_id"]),
                "seller_shop_name": str(it.get("seller_shop_name") or it.get("seller_name") or ""),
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
                "unit_resell_margin": int(it["unit_resell_margin"]),
                "line_total": int(it["line_total"]),
                "item_status": it["item_status"],
                "available_sizes": sizes,
                "available_colors": colors,
                "product_stock": cur_stock,
            }
        )

    # Derive clear refund status summary for buyer display
    pay_status = str(row["payment_status"] or "")
    refund_reqs = [r for r in reqs if r.get("refund_status") in ("Initiated", "Completed") or float(r.get("refund_amount") or 0) > 0]
    if refund_reqs:
        latest_ref = refund_reqs[0]
        refund_info = {
            "status": "Completed" if (pay_status == "Refunded" or latest_ref.get("refund_status") == "Completed") else "Initiated",
            "amount": round(float(latest_ref.get("refund_amount") or total_payable_val), 2),
            "upi_id": str(latest_ref.get("refund_upi_id") or ""),
            "reference": str(latest_ref.get("refund_reference") or ""),
            "updated_at": str(latest_ref.get("updated_at") or ""),
        }
    elif pay_status in ("Refund Initiated", "Refunded"):
        refund_info = {
            "status": "Completed" if pay_status == "Refunded" else "Initiated",
            "amount": total_payable_val,
            "upi_id": "",
            "reference": "",
            "updated_at": "",
        }
    else:
        refund_info = None

    return {
        "id": int(row["id"]),
        "order_number": row["order_number"],
        "customer_name": row["customer_name"],
        "customer_phone": row["customer_phone"],
        "shipping_address": _json_loads(row["shipping_address_json"], {}),
        "payment_method": row["payment_method"],
        "payment_status": pay_status,
        "coupon_code": row["coupon_code"] or "",
        "subtotal": int(row["subtotal"]),
        "product_discount": int(row["product_discount"]),
        "return_type_discount": int(row["return_type_discount"]),
        "coupon_discount": int(row["coupon_discount"]),
        "upi_discount": int(row["upi_discount"]),
        "delivery_fee": int(row["delivery_fee"]),
        "packaging_fee": pkg_fee_val,
        "is_resell": bool(row["is_resell"]),
        "resell_margin_total": int(row["resell_margin_total"]),
        "total_payable": total_payable_val,
        "status": row["status"],
        "tracking_steps": _json_loads(row["tracking_steps_json"], []),
        "estimated_delivery": row["estimated_delivery"],
        "created_at": row["created_at"],
        "upi_payment": upi_payment,
        "upi_payments": upi_payments,
        "requests": reqs,
        "refund_info": refund_info,
        "items": serialized_items,
    }


def _hydrate_and_serialize_orders(store: MarketplaceStore, owner_key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    pids = sorted(
        {
            int(it["product_id"])
            for r in rows
            for it in (r.get("items") or [])
            if it.get("product_id") is not None
        }
    )
    all_reqs, prods_by_id = _run_parallel(
        store,
        lambda: store.users_orders.list_order_requests_for_owner(owner_key),
        lambda: store.catalog.get_products_by_ids(pids) if pids else {},
    )
    reqs_by_order: dict[int, list[dict[str, Any]]] = {}
    for req in all_reqs:
        reqs_by_order.setdefault(int(req["order_id"]), []).append(req)
    return [
        _serialize_order(
            r,
            requests_list=reqs_by_order.get(int(r["id"]), []),
            products_by_id=prods_by_id,
        )
        for r in rows
    ]


def _serialize_single_order(store: MarketplaceStore, row: dict[str, Any], owner_key: str) -> dict[str, Any]:
    pids = sorted({int(it["product_id"]) for it in (row.get("items") or []) if it.get("product_id") is not None})
    all_reqs, prods_by_id = _run_parallel(
        store,
        lambda: store.users_orders.list_order_requests_for_owner(owner_key),
        lambda: store.catalog.get_products_by_ids(pids) if pids else {},
    )
    oid = int(row["id"])
    return _serialize_order(
        row,
        requests_list=[r for r in all_reqs if int(r["order_id"]) == oid],
        products_by_id=prods_by_id,
    )


def _check_after_sales_window(order_row: dict[str, Any], item: dict[str, Any], existing_reqs: list[dict[str, Any]], action_label: str) -> None:
    st = str(item.get("item_status") or "")
    if st != "Delivered":
        if st in ("Placed", "Packed"):
            raise ApiError(400, f"Order has not shipped yet — please Cancel instead of {action_label}.")
        if st == "Shipped":
            raise ApiError(400, f"Order is currently Shipped. You can request a {action_label} after delivery.")
        if st in ("Return Requested", "Return Approved", "Returned", "Exchange Requested", "Exchange Approved", "Exchanged"):
            raise ApiError(400, f"An after-sales request ({st}) is already active for this item.")
        raise ApiError(400, f"Only Delivered items can be requested for {action_label} (current status: {st}).")

    item_id = int(item["id"])
    for req in existing_reqs:
        if req.get("order_item_id") == item_id and req.get("request_type") in ("return", "exchange") and req.get("status") != "Rejected":
            raise ApiError(400, "A return or exchange request already exists for this item.")

    steps = _json_loads(order_row.get("tracking_steps_json"), [])
    deliv_time = next((s.get("time") for s in reversed(steps) if s.get("step") == "Delivered"), "")
    ref_iso = str(deliv_time or order_row.get("created_at") or "")
    if ref_iso:
        try:
            dt = datetime.fromisoformat(ref_iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if (datetime.now(timezone.utc) - dt) > timedelta(days=7):
                raise ApiError(400, "The 7-day return & exchange window has closed for this item.")
        except ApiError:
            raise
        except ValueError:
            pass


def _serialize_supplier_request(
    req: dict[str, Any],
    orders_by_item: dict[int, dict[str, Any]],
    orders_by_order: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    item_row = orders_by_item.get(int(req["order_item_id"])) if req.get("order_item_id") else None
    order_row = item_row or orders_by_order.get(int(req["order_id"])) or {}
    out = dict(req)
    order_number = str(order_row.get("order_number") or "")
    customer_name = str(order_row.get("customer_name") or "Customer")
    out["order_number"] = order_number
    out["customer_name"] = customer_name
    out["customer_phone"] = str(order_row.get("customer_phone") or "")
    out["shipping_city"] = str(order_row.get("shipping_city") or "")
    out["payment_method"] = str(order_row.get("payment_method") or "")
    out["payment_status"] = str(order_row.get("payment_status") or "")
    out["product_title"] = str((item_row or {}).get("product_title") or "")
    out["product_code"] = str((item_row or {}).get("product_code") or "")
    out["product_image"] = str((item_row or {}).get("product_image") or "")
    out["current_size"] = str((item_row or {}).get("size") or "")
    out["current_color"] = str((item_row or {}).get("color") or "")
    out["quantity"] = int((item_row or {}).get("quantity") or 1)
    out["refund_qr"] = None
    if out["refund_amount"] > 0 and out["refund_upi_id"] and out["refund_status"] == "Initiated":
        uri = build_upi_uri(
            upi_id=out["refund_upi_id"],
            payee_name=customer_name,
            amount=out["refund_amount"],
            note=f"Refund {order_number} - TANVIR DRESSES",
            txn_ref=f"REF-{order_number}",
        )
        out["refund_qr"] = {
            "upi_id": out["refund_upi_id"],
            "amount": out["refund_amount"],
            "upi_uri": uri,
            "qr_data_uri": qr_svg_data_uri(uri, scale=5, border=3),
        }
    return out


def _serialize_supplier_order_row(r: dict[str, Any]) -> dict[str, Any]:
    """Format a seller-scoped order item joined with full customer & payment metadata."""
    shipping_addr = _json_loads(r.get("shipping_address_json"), {})
    if not isinstance(shipping_addr, dict):
        shipping_addr = {}
    customer_phone = str(r.get("customer_phone") or shipping_addr.get("phone") or "")
    return {
        "id": int(r["id"]),
        "order_id": int(r["order_id"]),
        "order_number": r["order_number"],
        "order_status": str(r.get("order_status") or r["item_status"]),
        "product_id": int(r["product_id"]),
        "product_title": r["product_title"],
        "product_code": r["product_code"],
        "product_image": r["product_image"],
        "size": r["size"],
        "color": r["color"],
        "return_type": str(r.get("return_type") or ""),
        "quantity": int(r["quantity"]),
        "unit_price": int(r.get("unit_price") or r["line_total"]),
        "unit_mrp": int(r.get("unit_mrp") or r.get("unit_price") or r["line_total"]),
        "unit_effective_price": int(r.get("unit_effective_price") or r.get("unit_price") or r["line_total"]),
        "line_total": int(r["line_total"]),
        "item_status": r["item_status"],
        "customer_name": r["customer_name"],
        "customer_phone": customer_phone,
        "shipping_city": str(shipping_addr.get("city") or ""),
        "shipping_address": {
            "full_name": str(shipping_addr.get("full_name") or r["customer_name"] or ""),
            "phone": str(shipping_addr.get("phone") or customer_phone or ""),
            "house": str(shipping_addr.get("house") or ""),
            "street": str(shipping_addr.get("street") or ""),
            "landmark": str(shipping_addr.get("landmark") or ""),
            "pincode": str(shipping_addr.get("pincode") or ""),
            "city": str(shipping_addr.get("city") or ""),
            "state": str(shipping_addr.get("state") or ""),
            "address_type": str(shipping_addr.get("address_type") or "Home"),
        },
        "payment_method": r["payment_method"],
        "payment_status": str(r.get("payment_status") or ""),
        "order_delivery_fee": int(r.get("delivery_fee") or 0),
        "order_packaging_fee": round(float(r.get("packaging_fee") or 0), 2),
        "order_total_payable": round(float(r.get("total_payable") or 0), 2),
        "estimated_delivery": str(r.get("estimated_delivery") or ""),
        "tracking_steps": _json_loads(r.get("tracking_steps_json"), []),
        "created_at": r["created_at"],
    }


def _recalculate_product_reviews(store: MarketplaceStore, product_id: int) -> dict[str, Any] | None:
    reviews = store.users_orders.list_reviews(product_id)
    cnt = len(reviews)
    existing = store.catalog.get_product(product_id)
    if cnt > 0:
        avg_r = round(sum(int(rv["rating"]) for rv in reviews) / cnt, 1)
        prev_rc = int((existing or {}).get("rating_count") or 0)
        updated = store.catalog.update_product_review_stats(product_id, avg_r, max(prev_rc, cnt), cnt)
        if updated and store.search is not None:
            store.search.index_product(store.hydrate_product(updated))
        return updated
    return existing


def handle_api_request(
    method: str,
    path: str,
    query_string: str,
    cookie_header: str | None,
    body: dict[str, Any] | None,
    db_path: str | Path | None = None,
) -> tuple[int, dict[str, Any], list[tuple[str, str]]]:
    """Dispatch an API request and return (status_code, payload_dict, cookies_to_set)."""
    query = parse_qs(query_string, keep_blank_values=False)
    payload = body or {}
    cookies_out: list[tuple[str, str]] = []

    def q1(name: str, default: str = "") -> str:
        vals = query.get(name)
        return vals[0].strip() if vals else default

    with _optional_db_session(db_path) as conn:
        try:
            store = MarketplaceStore.from_conn(conn)
            return _dispatch_api_request(conn, store, method, path, q1, cookie_header, payload)
        except BackendError as err:
            raise ApiError(err.status, err.message) from err


def _dispatch_api_request(
    conn: sqlite3.Connection | None,
    store: MarketplaceStore,
    method: str,
    path: str,
    q1: Any,
    cookie_header: str | None,
    payload: dict[str, Any],
) -> tuple[int, dict[str, Any], list[tuple[str, str]]]:
    cookies_out: list[tuple[str, str]] = []
    if True:
        user, owner_key, fresh_guest = resolve_identity(conn, cookie_header, store=store)
        fresh_guest_created = fresh_guest is not None
        if fresh_guest:
            cookies_out.append((GUEST_COOKIE, fresh_guest))
        cart_id_aliases = (
            {}
            if fresh_guest_created or conn is None
            else _hydrate_cart_from_cookie(store, conn, owner_key, cookie_header)
        )

        # ------------------------------------------------------------------
        # Health, Identity & Unified Storefront Bootstrap
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/health":
            prod_count = store.catalog.count_active_products()
            return 200, {"ok": True, "active_products": prod_count, "storage": storage_status()}, cookies_out

        if method == "GET" and path == "/api/me":
            if fresh_guest_created:
                return (
                    200,
                    {
                        "user": None,
                        "cart_count": 0,
                        "wishlist_count": 0,
                        "wishlist_ids": [],
                        "followed_seller_ids": [],
                    },
                    cookies_out,
                )
            cart, (wishlist_ids, followed_sellers) = _run_parallel(
                store,
                lambda: _build_cart_summary(store, owner_key),
                lambda: _owner_sets(store, owner_key),
            )
            return (
                200,
                {
                    "user": user,
                    "cart_count": cart["item_count"],
                    "wishlist_count": len(wishlist_ids),
                    "wishlist_ids": sorted(wishlist_ids),
                    "followed_seller_ids": sorted(followed_sellers),
                },
                cookies_out,
            )

        if method == "GET" and path == "/api/storefront":
            filters = _parse_product_filters(q1)
            if fresh_guest_created:
                categories, (rows, total) = _run_parallel(
                    store,
                    lambda: _get_categories_payload(store),
                    lambda: store.query_products(filters),
                )
                cart = _empty_cart_summary()
                wishlist_ids: set[int] = set()
                followed_sellers: set[int] = set()
            else:
                categories, (rows, total), cart, (wishlist_ids, followed_sellers) = _run_parallel(
                    store,
                    lambda: _get_categories_payload(store),
                    lambda: store.query_products(filters),
                    lambda: _build_cart_summary(store, owner_key),
                    lambda: _owner_sets(store, owner_key),
                )
            products = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rows
            ]
            return (
                200,
                {
                    "user": user,
                    "wishlist_ids": sorted(wishlist_ids),
                    "followed_seller_ids": sorted(followed_sellers),
                    "categories": categories,
                    "cart": cart,
                    "products": products,
                    "total": int(total),
                    "page": filters["page"],
                    "limit": filters["limit"],
                },
                cookies_out,
            )

        # ------------------------------------------------------------------
        # Auth
        # ------------------------------------------------------------------
        if method == "POST" and path == "/api/auth/register":
            name = _clean_str(payload.get("name"), "Full name", max_len=80)
            email = _validate_email_address(payload.get("email"))
            phone = _clean_str(payload.get("phone"), "Phone", required=False, max_len=20)
            password = _clean_str(payload.get("password"), "Password", max_len=120)
            if len(password) < 6:
                raise ApiError(400, "Password must be at least 6 characters.")
            if phone and not PHONE_RE.match(phone):
                raise ApiError(400, "Phone must be a valid 10-digit Indian mobile number.")

            role = "supplier" if payload.get("role") == "supplier" else "buyer"
            shop_name = _clean_str(payload.get("shop_name"), "Shop name", required=(role == "supplier"), max_len=80)
            shop_city = _clean_str(payload.get("shop_city") or "Surat, Gujarat", "City", required=False, max_len=80)
            upi_id = _validate_upi_id(payload.get("upi_id"), required=False) if role == "supplier" else ""

            if store.users_orders.get_user_by_email(email) or (
                phone and store.users_orders.get_user_by_phone(phone)
            ):
                raise ApiError(409, "An account with this email or phone already exists.")

            created_row = store.users_orders.create_user(
                {
                    "name": name,
                    "email": email,
                    "phone": phone or None,
                    "password_hash": hash_password(password),
                    "role": role,
                    "shop_name": shop_name,
                    "shop_city": shop_city,
                    "upi_id": upi_id,
                    "shop_rating": 4.5,
                    "shop_followers": 12 if role == "supplier" else 0,
                    "created_at": utc_iso(),
                }
            )
            new_user_id = int(created_row["id"])
            merge_guest_data(conn, owner_key, new_user_id, store=store)
            token = create_session(conn, new_user_id, store=store)
            cookies_out.append((SESSION_COOKIE, token))
            _sync_cart_cookie(store, f"user:{new_user_id}", cookies_out)

            created_user = serialize_user(created_row)
            return 201, {"user": created_user, "message": "Account created successfully."}, cookies_out

        if method == "POST" and path == "/api/auth/login":
            identifier = _clean_str(payload.get("identifier") or payload.get("email"), "Email or phone", max_len=120)
            password = _clean_str(payload.get("password"), "Password", max_len=120)

            row = store.users_orders.get_user_by_identifier(identifier)
            if not row or not verify_password(password, row["password_hash"]):
                raise ApiError(401, "Invalid email/phone or password.")

            req_cookies = parse_cookies(cookie_header)
            old_session = req_cookies.get(SESSION_COOKIE, "")
            if old_session:
                delete_session(conn, old_session, store=store)

            if owner_key.startswith("guest:"):
                merge_guest_data(conn, owner_key, int(row["id"]), store=store)

            token = create_session(conn, int(row["id"]), store=store)
            cookies_out.append((SESSION_COOKIE, token))
            _sync_cart_cookie(store, f"user:{int(row['id'])}", cookies_out)
            return 200, {"user": serialize_user(row), "message": "Signed in successfully."}, cookies_out

        if method == "POST" and path == "/api/auth/logout":
            req_cookies = parse_cookies(cookie_header)
            delete_session(conn, req_cookies.get(SESSION_COOKIE, ""), store=store)
            cookies_out.append((SESSION_COOKIE, ""))
            guest_tok = req_cookies.get(GUEST_COOKIE, "")
            cookies_out.append((CART_COOKIE, encode_cart_cookie(f"guest:{guest_tok}", []) if guest_tok else ""))
            return 200, {"ok": True}, cookies_out

        if method == "POST" and path == "/api/auth/become-supplier":
            if not user:
                raise ApiError(401, "Please sign in first to activate your Supplier Hub.")
            shop_name = _clean_str(payload.get("shop_name"), "Shop name", max_len=80)
            shop_city = _clean_str(payload.get("shop_city") or "Surat, Gujarat", "City", max_len=80)
            upi_id = _validate_upi_id(payload.get("upi_id"), required=False)
            upd_fields: dict[str, Any] = {
                "role": "supplier",
                "shop_name": shop_name,
                "shop_city": shop_city,
            }
            if upi_id:
                upd_fields["upi_id"] = upi_id
            updated_row = store.users_orders.update_user(user["id"], upd_fields) or user
            updated = serialize_user(updated_row)
            return 200, {"user": updated, "message": "Supplier Hub activated!"}, cookies_out

        # ------------------------------------------------------------------
        # Categories & Catalog
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/categories":
            return 200, {"categories": _get_categories_payload(store)}, cookies_out

        if method == "GET" and path == "/api/products":
            filters = _parse_product_filters(q1)
            (wishlist_ids, followed_sellers), (rows, total) = _run_parallel(
                store,
                lambda: _owner_sets(store, owner_key, fresh_guest=fresh_guest_created),
                lambda: store.query_products(filters),
            )
            products = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rows
            ]
            return (
                200,
                {
                    "products": products,
                    "total": int(total),
                    "page": filters["page"],
                    "limit": filters["limit"],
                },
                cookies_out,
            )

        prod_detail_match = re.fullmatch(r"/api/products/(\d+)", path)
        if method == "GET" and prod_detail_match:
            pid = int(prod_detail_match.group(1))
            prod_raw = store.catalog.get_product(pid)
            if not prod_raw:
                raise ApiError(404, "Product not found.")

            row, (wishlist_ids, followed_sellers), rev_rows, (rel_candidates, _) = _run_parallel(
                store,
                lambda: store.hydrate_product(prod_raw),
                lambda: _owner_sets(store, owner_key, fresh_guest=fresh_guest_created),
                lambda: store.users_orders.list_reviews(pid),
                lambda: store.query_products({"category": prod_raw["category_slug"], "sort": "rating", "limit": 6}),
            )
            product = _serialize_product(row, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)

            reviews = [
                {
                    "id": int(rv["id"]),
                    "reviewer_name": rv["reviewer_name"],
                    "rating": int(rv["rating"]),
                    "title": rv["title"] or "",
                    "comment": rv["comment"],
                    "verified_purchase": bool(rv["verified_purchase"]),
                    "helpful_count": int(rv["helpful_count"]),
                    "created_at": rv["created_at"],
                }
                for rv in rev_rows
            ]

            breakdown = {str(star): 0 for star in range(1, 6)}
            for rv in rev_rows:
                breakdown[str(int(rv["rating"]))] += 1

            related = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rel_candidates
                if int(r["id"]) != pid
            ][:4]

            return (
                200,
                {
                    "product": product,
                    "reviews": reviews,
                    "rating_breakdown": breakdown,
                    "related_products": related,
                },
                cookies_out,
            )

        rev_post_match = re.fullmatch(r"/api/products/(\d+)/reviews", path)
        if method == "POST" and rev_post_match:
            pid = int(rev_post_match.group(1))
            if not store.catalog.get_product(pid):
                raise ApiError(404, "Product not found.")

            rating = _require_int(payload.get("rating"), "Rating", minimum=1, maximum=5)
            reviewer_name = _clean_str(
                payload.get("reviewer_name") or (user["name"] if user else ""),
                "Your name",
                max_len=60,
            )
            title = _clean_str(payload.get("title") or "", "Review title", required=False, max_len=100)
            comment = _clean_str(payload.get("comment"), "Review comment", max_len=800)

            verified = 1 if (user and store.users_orders.has_user_purchased_product(owner_key, pid)) else 0
            created = store.users_orders.create_review(
                {
                    "product_id": pid,
                    "user_id": user["id"] if user else None,
                    "reviewer_name": reviewer_name,
                    "rating": rating,
                    "title": title,
                    "comment": comment,
                    "verified_purchase": verified,
                    "created_at": utc_iso(),
                }
            )
            updated_prod = _recalculate_product_reviews(store, pid) or {}

            return (
                201,
                {
                    "review": {
                        "id": int(created["id"]),
                        "reviewer_name": created["reviewer_name"],
                        "rating": int(created["rating"]),
                        "title": created["title"],
                        "comment": created["comment"],
                        "verified_purchase": bool(created["verified_purchase"]),
                        "helpful_count": int(created["helpful_count"]),
                        "created_at": created["created_at"],
                    },
                    "product_stats": {
                        "rating": float(updated_prod.get("rating", 4.2)),
                        "rating_count": int(updated_prod.get("rating_count", 0)),
                        "review_count": int(updated_prod.get("review_count", 0)),
                    },
                },
                cookies_out,
            )

        rev_helpful_match = re.fullmatch(r"/api/reviews/(\d+)/helpful", path)
        if method == "POST" and rev_helpful_match:
            rid = int(rev_helpful_match.group(1))
            cnt = store.users_orders.increment_review_helpful(rid)
            if cnt is None:
                raise ApiError(404, "Review not found.")
            return 200, {"helpful_count": int(cnt)}, cookies_out

        # ------------------------------------------------------------------
        # Seller Follow
        # ------------------------------------------------------------------
        follow_match = re.fullmatch(r"/api/sellers/(\d+)/follow", path)
        if method == "POST" and follow_match:
            seller_id = int(follow_match.group(1))
            following, followers = store.users_orders.toggle_follow_seller(owner_key, seller_id)
            return 200, {"following": following, "shop_followers": int(followers)}, cookies_out

        # ------------------------------------------------------------------
        # Wishlist
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/wishlist":
            wishlist_ids, followed_sellers = _owner_sets(store, owner_key)
            ordered_ids = store.users_orders.list_wishlist_ids(owner_key)
            by_id = store.catalog.get_products_by_ids(ordered_ids)
            sellers = store.users_orders.get_users_by_ids([int(p["seller_id"]) for p in by_id.values()])
            products = [
                _serialize_product(
                    store.hydrate_product(by_id[pid], sellers),
                    wishlist_ids=wishlist_ids,
                    followed_sellers=followed_sellers,
                )
                for pid in ordered_ids
                if pid in by_id
            ]
            return 200, {"items": products, "wishlist_ids": sorted(wishlist_ids)}, cookies_out

        if method == "POST" and path == "/api/wishlist/toggle":
            pid = _require_int(payload.get("product_id"), "product_id", minimum=1)
            if not store.catalog.get_product(pid):
                raise ApiError(404, "Product not found.")
            wishlisted, updated_ids = store.users_orders.toggle_wishlist(owner_key, pid)
            wishlist_set = set(updated_ids)
            return 200, {"wishlisted": wishlisted, "wishlist_count": len(wishlist_set), "wishlist_ids": sorted(wishlist_set)}, cookies_out

        # ------------------------------------------------------------------
        # Cart & Coupons
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/cart":
            pin = q1("pincode")
            pay_method = q1("payment_method", "COD")
            return 200, _build_cart_summary(store, owner_key, pincode=pin, payment_method=pay_method), cookies_out

        if method == "POST" and path == "/api/cart/coupon":
            raise ApiError(400, "Promo coupons are currently disabled.")

        if method == "POST" and path == "/api/cart":
            pid = _require_int(payload.get("product_id"), "product_id", minimum=1)
            prod = store.catalog.get_product(pid)
            if not prod or not int(prod.get("is_active", 1)):
                raise ApiError(404, "Product not found or currently unavailable.")
            if int(prod["stock"]) <= 0:
                raise ApiError(400, "This product is currently out of stock.")

            sizes = _json_loads(prod["sizes_json"], ["Free Size"])
            colors = _json_loads(prod["colors_json"], [""])
            size = str(payload.get("size") or (sizes[0] if sizes else "Free Size")).strip()
            color = str(payload.get("color") or (colors[0] if colors else "")).strip()
            return_type = "defect_only" if payload.get("return_type") == "defect_only" else "all"
            quantity = _require_int(payload.get("quantity", 1), "quantity", minimum=1, maximum=10)
            resell_margin = 0

            existing_items = store.state.get_cart_items(owner_key)
            has_variant = any(
                int(it["product_id"]) == pid
                and it["size"] == size
                and it["color"] == color
                and it["return_type"] == return_type
                for it in existing_items
            )
            if not has_variant and quantity > int(prod["stock"]):
                raise ApiError(400, f"Only {prod['stock']} units available in stock.")

            max_allowed = min(10, int(prod["stock"]))
            store.state.add_or_increment_cart_item(
                owner_key,
                product_id=pid,
                size=size,
                color=color,
                return_type=return_type,
                quantity=quantity,
                resell_margin=resell_margin,
                max_qty=max_allowed,
            )
            return 201, _sync_cart_cookie(store, owner_key, cookies_out), cookies_out

        cart_item_match = re.fullmatch(r"/api/cart/(\d+)", path)
        if method == "PATCH" and cart_item_match:
            raw_cid = int(cart_item_match.group(1))
            cid = cart_id_aliases.get(raw_cid, raw_cid)
            current_items = store.state.get_cart_items(owner_key)
            target_item = next((it for it in current_items if int(it["id"]) == cid), None)
            if not target_item:
                raise ApiError(404, "Cart item not found.")

            prod = store.catalog.get_product(int(target_item["product_id"]))
            stock_limit = int((prod or {}).get("stock") or 0)

            if "quantity" in payload:
                qty = _require_int(payload["quantity"], "quantity", minimum=0, maximum=10)
                if qty == 0:
                    store.state.delete_cart_item(owner_key, cid)
                    return 200, _sync_cart_cookie(store, owner_key, cookies_out), cookies_out
            else:
                qty = None

            rtype = (
                ("defect_only" if payload["return_type"] == "defect_only" else "all")
                if "return_type" in payload
                else None
            )
            margin = 0 if "resell_margin" in payload else None
            store.state.update_cart_item(
                owner_key,
                cid,
                quantity=qty,
                return_type=rtype,
                resell_margin=margin,
                max_qty=stock_limit,
            )
            return 200, _sync_cart_cookie(store, owner_key, cookies_out), cookies_out

        if method == "DELETE" and cart_item_match:
            raw_cid = int(cart_item_match.group(1))
            cid = cart_id_aliases.get(raw_cid, raw_cid)
            store.state.delete_cart_item(owner_key, cid)
            return 200, _sync_cart_cookie(store, owner_key, cookies_out), cookies_out

        # ------------------------------------------------------------------
        # Addresses & Pincode Serviceability
        # ------------------------------------------------------------------
        pin_match = re.fullmatch(r"/api/pincode/([^/]+)", path)
        if method == "GET" and pin_match:
            code = pin_match.group(1)
            if not PINCODE_RE.match(code):
                raise ApiError(400, "Enter a valid 6-digit Indian pincode (cannot start with 0).")
            info = _lookup_pincode(code)
            days = info["days"]
            deliv_fee, deliv_zone = _compute_pincode_delivery_fee(code)
            eta_dt = datetime.now(timezone.utc) + timedelta(days=days)
            return (
                200,
                {
                    "pincode": code,
                    "serviceable": True,
                    "region": info["region"],
                    "area": info["area"],
                    "city": info["city"],
                    "state": info["state"],
                    "post_offices": info["post_offices"],
                    "source": info["source"],
                    "cod_available": True,
                    "free_delivery": deliv_fee == 0,
                    "delivery_fee": deliv_fee,
                    "delivery_zone": deliv_zone,
                    "estimated_days": days,
                    "estimated_date": eta_dt.strftime("%a, %d %b"),
                },
                cookies_out,
            )

        if method == "GET" and path == "/api/addresses":
            return 200, {"addresses": store.users_orders.list_addresses(owner_key)}, cookies_out

        if method == "POST" and path == "/api/addresses":
            full_name = _clean_str(payload.get("full_name"), "Full name", max_len=80)
            phone = _clean_str(payload.get("phone"), "Phone number", max_len=15)
            house = _clean_str(payload.get("house"), "House / Flat / Building", max_len=120)
            street = _clean_str(payload.get("street"), "Road / Area / Colony", max_len=140)
            landmark = _clean_str(payload.get("landmark") or "", "Landmark", required=False, max_len=120)
            pincode = _clean_str(payload.get("pincode"), "Pincode", max_len=6)
            city = _clean_str(payload.get("city"), "City", max_len=60)
            state = _clean_str(payload.get("state"), "State", max_len=60)
            addr_type = payload.get("address_type") if payload.get("address_type") in ("Home", "Work", "Other") else "Home"

            if not PHONE_RE.match(phone):
                raise ApiError(400, "Enter a valid 10-digit Indian mobile number.")
            if not PINCODE_RE.match(pincode):
                raise ApiError(400, "Enter a valid 6-digit Indian pincode.")

            created = store.users_orders.create_address(
                owner_key,
                {
                    "full_name": full_name,
                    "phone": phone,
                    "house": house,
                    "street": street,
                    "landmark": landmark,
                    "pincode": pincode,
                    "city": city,
                    "state": state,
                    "address_type": addr_type,
                    "is_default": bool(payload.get("is_default", True)),
                    "created_at": utc_iso(),
                },
            )
            return 201, {"address": created}, cookies_out

        addr_match = re.fullmatch(r"/api/addresses/(\d+)", path)
        if method == "PATCH" and addr_match:
            aid = int(addr_match.group(1))
            updated = store.users_orders.update_address(
                owner_key,
                aid,
                {"is_default": 1} if payload.get("is_default") else {},
            )
            if not updated:
                raise ApiError(404, "Address not found.")
            return 200, {"address": updated}, cookies_out

        if method == "DELETE" and addr_match:
            aid = int(addr_match.group(1))
            store.users_orders.delete_address(owner_key, aid)
            return 200, {"ok": True}, cookies_out

        # ------------------------------------------------------------------
        # Orders & Checkout
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/orders":
            rows = store.users_orders.list_orders_for_owner(owner_key)
            return 200, {"orders": _hydrate_and_serialize_orders(store, owner_key, rows)}, cookies_out

        if method == "POST" and path == "/api/orders":
            pay_method = str(payload.get("payment_method") or "COD").upper()
            if pay_method not in ("UPI", "COD", "CARD", "NETBANKING"):
                raise ApiError(400, "Unsupported payment method.")

            if not store.state.get_cart_items(owner_key):
                raise ApiError(400, "Your bag is empty. Add products before checking out.")

            # Resolve or validate address
            address_id = payload.get("address_id")
            if address_id:
                addr_row = store.users_orders.get_address(
                    owner_key,
                    _require_int(address_id, "address_id", minimum=1),
                )
                if not addr_row:
                    raise ApiError(404, "Selected delivery address not found.")
                shipping_addr = {
                    "full_name": addr_row["full_name"],
                    "phone": addr_row["phone"],
                    "house": addr_row["house"],
                    "street": addr_row["street"],
                    "landmark": addr_row["landmark"],
                    "pincode": addr_row["pincode"],
                    "city": addr_row["city"],
                    "state": addr_row["state"],
                    "address_type": addr_row["address_type"],
                }
            else:
                addr_in = payload.get("address") or {}
                shipping_addr = {
                    "full_name": _clean_str(addr_in.get("full_name"), "Recipient name", max_len=80),
                    "phone": _clean_str(addr_in.get("phone"), "Recipient phone", max_len=15),
                    "house": _clean_str(addr_in.get("house"), "House / Flat", max_len=120),
                    "street": _clean_str(addr_in.get("street"), "Street / Area", max_len=140),
                    "landmark": _clean_str(addr_in.get("landmark") or "", "Landmark", required=False, max_len=120),
                    "pincode": _clean_str(addr_in.get("pincode"), "Pincode", max_len=6),
                    "city": _clean_str(addr_in.get("city"), "City", max_len=60),
                    "state": _clean_str(addr_in.get("state"), "State", max_len=60),
                    "address_type": addr_in.get("address_type") if addr_in.get("address_type") in ("Home", "Work", "Other") else "Home",
                }
                if not PHONE_RE.match(shipping_addr["phone"]):
                    raise ApiError(400, "Recipient phone must be a valid 10-digit Indian number.")
                if not PINCODE_RE.match(shipping_addr["pincode"]):
                    raise ApiError(400, "Pincode must be a valid 6-digit Indian pincode.")

            cart_summary = _build_cart_summary(
                store,
                owner_key,
                pincode=shipping_addr["pincode"],
                payment_method=pay_method,
            )
            if not cart_summary["items"]:
                raise ApiError(400, "Your bag is empty. Add products before checking out.")

            # Verify stock for every item before committing
            prods_by_id = store.catalog.get_products_by_ids([int(it["product_id"]) for it in cart_summary["items"]])
            for it in cart_summary["items"]:
                prod = prods_by_id.get(int(it["product_id"]))
                if not prod or not int(prod.get("is_active", 1)):
                    raise ApiError(400, f"'{it['title']}' is no longer available.")
                if int(prod["stock"]) < int(it["quantity"]):
                    raise ApiError(400, f"Insufficient stock for '{it['title']}' (only {prod['stock']} left).")

            resell_mode = False
            total_margin = 0

            if pay_method == "UPI":
                missing_sellers = [p["shop_name"] for p in cart_summary.get("upi_payments", []) if not p.get("available")]
                if missing_sellers or not cart_summary.get("upi_payment"):
                    names = ", ".join(missing_sellers) or "Seller"
                    raise ApiError(400, f"Online UPI is unavailable until {names} sets a UPI ID in Supplier Studio. Please select COD or Card.")

            # Deduct stock atomically per item with rollback if a concurrent check fails
            deducted: list[tuple[int, int]] = []
            try:
                for item in cart_summary["items"]:
                    ok = store.catalog.adjust_product_stock(int(item["product_id"]), -int(item["quantity"]))
                    if not ok:
                        raise ApiError(400, f"Insufficient stock for '{item['title']}'.")
                    deducted.append((int(item["product_id"]), int(item["quantity"])))

                order_num = f"TD-{100000 + secrets.randbelow(900000)}"
                now_iso = utc_iso()
                pin_first = shipping_addr["pincode"][0]
                _, eta_days = PINCODE_REGIONS.get(pin_first, ("India", 4))
                est_date = (datetime.now(timezone.utc) + timedelta(days=eta_days)).strftime("%a, %d %b %Y")
                payment_status = "Pending UPI" if pay_method == "UPI" else ("Pending COD" if pay_method == "COD" else "Paid")
                tracking_steps = [
                    {"step": "Placed", "time": now_iso, "note": "Order placed & confirmed"},
                ]

                order_payload = {
                    "order_number": order_num,
                    "owner_key": owner_key,
                    "user_id": user["id"] if user else None,
                    "customer_name": shipping_addr["full_name"],
                    "customer_phone": shipping_addr["phone"],
                    "shipping_address_json": json.dumps(shipping_addr),
                    "payment_method": pay_method,
                    "payment_status": payment_status,
                    "coupon_code": cart_summary["coupon_code"],
                    "subtotal": cart_summary["subtotal"],
                    "product_discount": cart_summary["product_discount"],
                    "return_type_discount": cart_summary["return_type_discount"],
                    "coupon_discount": cart_summary["coupon_discount"],
                    "upi_discount": cart_summary["upi_discount"],
                    "delivery_fee": cart_summary["delivery_fee"],
                    "packaging_fee": cart_summary["packaging_fee"],
                    "is_resell": 1 if resell_mode else 0,
                    "resell_margin_total": total_margin,
                    "total_payable": cart_summary["total_payable"],
                    "status": "Placed",
                    "tracking_steps_json": json.dumps(tracking_steps),
                    "estimated_delivery": est_date,
                    "created_at": now_iso,
                }
                order_items_payload = [
                    {
                        "product_id": item["product_id"],
                        "seller_id": item["seller_id"],
                        "product_title": item["title"],
                        "product_code": item["code"],
                        "product_image": item["image"],
                        "size": item["size"],
                        "color": item["color"],
                        "return_type": item["return_type"],
                        "quantity": item["quantity"],
                        "unit_price": item["unit_price"],
                        "unit_mrp": item["unit_mrp"],
                        "unit_effective_price": item["unit_effective_price"],
                        "unit_resell_margin": item["resell_margin"],
                        "line_total": item["line_total"],
                        "item_status": "Placed",
                    }
                    for item in cart_summary["items"]
                ]
                created_order = store.users_orders.create_order(order_payload, order_items_payload)
            except Exception:
                for pid_d, qty_d in deducted:
                    store.catalog.adjust_product_stock(pid_d, qty_d)
                raise

            store.state.clear_cart(owner_key)
            cookies_out.append((CART_COOKIE, encode_cart_cookie(owner_key, [])))
            email_notifications = _notify_order_sellers(store, created_order, event="placed")
            return (
                201,
                {
                    "order": _serialize_order(created_order),
                    "seller_email_notifications": email_notifications,
                },
                cookies_out,
            )

        order_detail_match = re.fullmatch(r"/api/orders/(\d+)", path)
        if method == "GET" and order_detail_match:
            oid = int(order_detail_match.group(1))
            row = store.users_orders.get_order(oid, owner_key=owner_key)
            if not row:
                raise ApiError(404, "Order not found.")
            return 200, {"order": _serialize_single_order(store, row, owner_key)}, cookies_out

        order_cancel_match = re.fullmatch(r"/api/orders/(\d+)/cancel", path)
        if method == "POST" and order_cancel_match:
            oid = int(order_cancel_match.group(1))
            row = store.users_orders.get_order(oid, owner_key=owner_key)
            if not row:
                raise ApiError(404, "Order not found.")
            if row["status"] in ("Shipped", "Delivered", "Cancelled", "Return Requested", "Return Approved", "Returned", "Exchange Requested", "Exchange Approved", "Exchanged"):
                raise ApiError(400, f"Order cannot be cancelled once it is {row['status']}.")

            reason = _clean_str(payload.get("reason") or "Cancelled by customer", "Cancellation reason", required=False, max_len=160)
            notes = _clean_str(payload.get("notes") or "", "Notes", required=False, max_len=400)
            raw_refund_upi = payload.get("refund_upi_id")
            refund_upi_id = _validate_upi_id(raw_refund_upi, required=False) if raw_refund_upi else ""
            was_paid = row["payment_status"] == "Paid"
            total_amt = round(float(row["total_payable"] or 0), 2)

            for it in row.get("items") or []:
                store.catalog.adjust_product_stock(int(it["product_id"]), int(it["quantity"]))

            now_iso = utc_iso()
            next_pay_status = "Refund Initiated" if was_paid else "Cancelled"
            refund_status = "Initiated" if was_paid else "Not Required"
            refund_note = (
                f"Refund of Rs. {total_amt:.2f} initiated" + (f" to {refund_upi_id}" if refund_upi_id else "")
                if was_paid
                else "No payment collected (no refund required)"
            )

            tracking = _json_loads(row["tracking_steps_json"], [])
            tracking.append(
                {
                    "step": "Cancelled",
                    "time": now_iso,
                    "note": f"{reason} · {refund_note}",
                }
            )
            updated = store.users_orders.update_order(
                oid,
                {
                    "status": "Cancelled",
                    "payment_status": next_pay_status,
                    "tracking_steps_json": json.dumps(tracking),
                },
                sync_item_status="Cancelled",
            )

            order_after = updated or row
            items_by_seller: dict[int, list[dict[str, Any]]] = {}
            for it in order_after.get("items") or []:
                items_by_seller.setdefault(int(it["seller_id"]), []).append(it)
            total_items_sum = sum(int(it.get("line_total") or 0) for it in order_after.get("items") or [])
            num_sellers = max(1, len(items_by_seller))
            for sid, sitems in items_by_seller.items():
                if not was_paid:
                    seller_ref_amt = 0.0
                elif num_sellers == 1:
                    seller_ref_amt = total_amt
                else:
                    seller_ref_amt = round(float(sum(int(x.get("line_total") or 0) for x in sitems)), 2)
                store.users_orders.create_order_request(
                    {
                        "order_id": oid,
                        "order_item_id": int(sitems[0]["id"]),
                        "seller_id": sid,
                        "owner_key": owner_key,
                        "request_type": "cancel",
                        "status": "Cancelled",
                        "reason": reason,
                        "notes": notes,
                        "refund_amount": seller_ref_amt if (was_paid or total_items_sum == 0) else 0.0,
                        "refund_upi_id": refund_upi_id,
                        "refund_status": refund_status,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                )

            order_for_mail = dict(order_after)
            order_for_mail["_event_note"] = f"Reason: {reason}. {refund_note}."
            _notify_order_sellers(store, order_for_mail, event="cancelled")
            return 200, {"order": _serialize_single_order(store, order_after, owner_key)}, cookies_out

        order_return_match = re.fullmatch(r"/api/orders/(\d+)/return", path)
        if method == "POST" and order_return_match:
            oid = int(order_return_match.group(1))
            row = store.users_orders.get_order(oid, owner_key=owner_key)
            if not row:
                raise ApiError(404, "Order not found.")
            order_items = row.get("items") or []
            if not order_items:
                raise ApiError(400, "No items found in this order.")

            item_id = _require_int(payload.get("item_id") or order_items[0]["id"], "item_id", minimum=1)
            item = next((it for it in order_items if int(it["id"]) == item_id), None)
            if not item:
                raise ApiError(404, "Order item not found.")

            existing_reqs = store.users_orders.list_order_requests_for_owner(owner_key)
            _check_after_sales_window(row, item, existing_reqs, "Return")

            reason = _clean_str(payload.get("reason"), "Return reason", max_len=160)
            notes = _clean_str(payload.get("notes") or "", "Notes", required=False, max_len=400)
            if item.get("return_type") == "defect_only":
                low_r = reason.lower()
                if not any(tok in low_r for tok in ("defect", "damage", "wrong", "missing", "broken", "stain", "torn")):
                    raise ApiError(
                        400,
                        "This item was bought under 'Wrong / Defect Only' returns. Select a Wrong, Damaged, or Defective reason.",
                    )

            refund_upi_id = _validate_upi_id(payload.get("refund_upi_id"), required=True)
            refund_amount = round(float(item["line_total"]), 2)
            now_iso = utc_iso()
            tracking = _json_loads(row["tracking_steps_json"], [])
            tracking.append(
                {
                    "step": "Return Requested",
                    "time": now_iso,
                    "note": f"Return requested for {item['product_title']} ({reason}) · Refund Rs. {refund_amount:.2f} to {refund_upi_id}",
                }
            )
            store.users_orders.update_order_item_and_parent(
                item_id,
                oid,
                "Return Requested",
                {"status": "Return Requested", "tracking_steps_json": json.dumps(tracking)},
            )
            req_row = store.users_orders.create_order_request(
                {
                    "order_id": oid,
                    "order_item_id": item_id,
                    "seller_id": int(item["seller_id"]),
                    "owner_key": owner_key,
                    "request_type": "return",
                    "status": "Requested",
                    "reason": reason,
                    "notes": notes,
                    "refund_amount": refund_amount,
                    "refund_upi_id": refund_upi_id,
                    "refund_status": "Initiated",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )
            updated_row = store.users_orders.get_order(oid, owner_key=owner_key) or row
            order_for_mail = dict(updated_row)
            order_for_mail["items"] = [item]
            order_for_mail["_event_note"] = f"Reason: {reason}. Refund Rs. {refund_amount:.2f} -> {refund_upi_id}."
            _notify_order_sellers(store, order_for_mail, event="return_requested")
            return 200, {"order": _serialize_single_order(store, updated_row, owner_key), "request": req_row}, cookies_out

        order_exchange_match = re.fullmatch(r"/api/orders/(\d+)/exchange", path)
        if method == "POST" and order_exchange_match:
            oid = int(order_exchange_match.group(1))
            row = store.users_orders.get_order(oid, owner_key=owner_key)
            if not row:
                raise ApiError(404, "Order not found.")
            order_items = row.get("items") or []
            if not order_items:
                raise ApiError(400, "No items found in this order.")

            item_id = _require_int(payload.get("item_id") or order_items[0]["id"], "item_id", minimum=1)
            item = next((it for it in order_items if int(it["id"]) == item_id), None)
            if not item:
                raise ApiError(404, "Order item not found.")

            existing_reqs = store.users_orders.list_order_requests_for_owner(owner_key)
            _check_after_sales_window(row, item, existing_reqs, "Exchange")

            prod = store.catalog.get_product(int(item["product_id"]))
            if not prod or int(prod.get("stock") or 0) <= 0:
                raise ApiError(400, "Product is currently out of stock for exchange. Please use Return & Refund instead.")

            avail_sizes = _json_loads(prod.get("sizes_json"), [item["size"]])
            avail_colors = _json_loads(prod.get("colors_json"), [])
            ex_size = _clean_str(payload.get("exchange_size") or item["size"], "New size", max_len=40)
            ex_color = _clean_str(payload.get("exchange_color") or item["color"], "New color", required=False, max_len=40)
            if avail_sizes and ex_size not in avail_sizes:
                raise ApiError(400, f"Selected size '{ex_size}' is unavailable. Choose from: {', '.join(avail_sizes)}.")
            if avail_colors and ex_color and ex_color not in avail_colors:
                raise ApiError(400, f"Selected color '{ex_color}' is unavailable. Choose from: {', '.join(avail_colors)}.")

            reason = _clean_str(payload.get("reason") or "Size / Color exchange", "Exchange reason", max_len=160)
            notes = _clean_str(payload.get("notes") or "", "Notes", required=False, max_len=400)
            if ex_size == item["size"] and ex_color == item["color"] and "defect" not in reason.lower() and "wrong" not in reason.lower():
                raise ApiError(400, "Select a different size or color (or pick Wrong/Defective reason for replacement).")

            now_iso = utc_iso()
            variant_note = f"{ex_size}" + (f" / {ex_color}" if ex_color else "")
            tracking = _json_loads(row["tracking_steps_json"], [])
            tracking.append(
                {
                    "step": "Exchange Requested",
                    "time": now_iso,
                    "note": f"Exchange requested for {item['product_title']} -> {variant_note} ({reason})",
                }
            )
            store.users_orders.update_order_item_and_parent(
                item_id,
                oid,
                "Exchange Requested",
                {"status": "Exchange Requested", "tracking_steps_json": json.dumps(tracking)},
            )
            req_row = store.users_orders.create_order_request(
                {
                    "order_id": oid,
                    "order_item_id": item_id,
                    "seller_id": int(item["seller_id"]),
                    "owner_key": owner_key,
                    "request_type": "exchange",
                    "status": "Requested",
                    "reason": reason,
                    "notes": notes,
                    "exchange_size": ex_size,
                    "exchange_color": ex_color,
                    "refund_amount": 0.0,
                    "refund_status": "None",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )
            updated_row = store.users_orders.get_order(oid, owner_key=owner_key) or row
            order_for_mail = dict(updated_row)
            order_for_mail["items"] = [item]
            order_for_mail["_event_note"] = f"Requested replacement variant: {variant_note}. Reason: {reason}."
            _notify_order_sellers(store, order_for_mail, event="exchange_requested")
            return 200, {"order": _serialize_single_order(store, updated_row, owner_key), "request": req_row}, cookies_out

        order_confirm_match = re.fullmatch(r"/api/orders/(\d+)/confirm-payment", path)
        if method == "POST" and order_confirm_match:
            oid = int(order_confirm_match.group(1))
            row = store.users_orders.get_order(oid, owner_key=owner_key)
            if not row:
                raise ApiError(404, "Order not found.")
            if row["status"] == "Cancelled":
                raise ApiError(400, "Cancelled order cannot be paid.")
            tracking = _json_loads(row["tracking_steps_json"], [])
            was_unpaid = row["payment_status"] != "Paid"
            if was_unpaid:
                tracking.append({"step": row["status"], "time": utc_iso(), "note": "UPI payment confirmed by customer"})
            updated = store.users_orders.update_order(
                oid,
                {"payment_status": "Paid", "tracking_steps_json": json.dumps(tracking)},
            )
            order_after = updated or row
            if was_unpaid:
                _notify_order_sellers(store, order_after, event="payment_confirmed")
            return 200, {"order": _serialize_order(order_after)}, cookies_out

        # ------------------------------------------------------------------
        # Supplier Hub
        # ------------------------------------------------------------------
        if path.startswith("/api/supplier/"):
            if not user:
                raise ApiError(401, "Sign in with a supplier account to manage catalog & orders.")
            if user["role"] != "supplier":
                raise ApiError(403, "Supplier access required. Activate Supplier Hub in your account.")

            if method == "GET" and path == "/api/supplier/dashboard":
                seller_dict = {
                    "id": user["id"],
                    "name": user["name"],
                    "shop_name": user["shop_name"],
                    "shop_city": user["shop_city"],
                    "shop_rating": user["shop_rating"],
                    "shop_followers": user["shop_followers"],
                    "upi_id": user.get("upi_id", ""),
                }
                prod_rows, order_rows, categories, email_logs, req_rows = _run_parallel(
                    store,
                    lambda: store.catalog.list_seller_products(user["id"]),
                    lambda: store.users_orders.list_supplier_order_rows(user["id"]),
                    lambda: _get_categories_payload(store),
                    lambda: store.users_orders.list_email_logs(user["id"], limit=30),
                    lambda: store.users_orders.list_order_requests_for_seller(user["id"]),
                )
                seller_threshold = int(
                    user.get("low_stock_threshold") if user.get("low_stock_threshold") is not None else LOW_STOCK_THRESHOLD
                )
                products = [
                    _serialize_product(store.hydrate_product(r, {user["id"]: seller_dict}))
                    for r in prod_rows
                ]

                seller_orders = [_serialize_supplier_order_row(r) for r in order_rows]
                orders_by_item = {int(o["id"]): o for o in seller_orders}
                orders_by_order = {int(o["order_id"]): o for o in seller_orders}
                seller_requests = [
                    _serialize_supplier_request(req, orders_by_item, orders_by_order)
                    for req in req_rows
                ]

                non_cancelled = [it for it in seller_orders if it["item_status"] not in ("Cancelled", "Returned")]
                revenue = sum(it["line_total"] for it in non_cancelled)
                pending = sum(
                    1 for it in seller_orders if it["item_status"] in ("Placed", "Packed", "Shipped")
                )
                pending_returns = sum(
                    1 for r in seller_requests if r["request_type"] == "return" and r["status"] in ("Requested", "Approved")
                )
                pending_exchanges = sum(
                    1 for r in seller_requests if r["request_type"] == "exchange" and r["status"] in ("Requested", "Approved")
                )
                pending_refund_amt = round(
                    sum(float(r["refund_amount"] or 0) for r in seller_requests if r["refund_status"] == "Initiated"),
                    2,
                )
                refunded_amt = round(
                    sum(float(r["refund_amount"] or 0) for r in seller_requests if r["refund_status"] == "Completed"),
                    2,
                )

                upi_preview_qr = None
                if user.get("upi_id"):
                    s_name = user["shop_name"] or user["name"]
                    sample_uri = build_upi_uri(
                        upi_id=user["upi_id"],
                        payee_name=s_name,
                        amount=200,
                        note=f"Sample payment to {s_name}",
                    )
                    upi_preview_qr = {
                        "upi_id": user["upi_id"],
                        "amount": 200,
                        "upi_uri": sample_uri,
                        "qr_data_uri": qr_svg_data_uri(sample_uri, scale=5, border=3),
                    }

                email_cfg = get_email_config()
                return (
                    200,
                    {
                        "stats": {
                            "total_revenue": revenue,
                            "active_listings": sum(1 for p in products if p["is_active"]),
                            "total_orders": len(seller_orders),
                            "pending_orders": pending,
                            "shop_rating": user["shop_rating"],
                            "shop_followers": user["shop_followers"],
                            "low_stock_threshold": seller_threshold,
                            "total_stock_units": sum(int(p["stock"]) for p in products),
                            "inventory_value": sum(int(p["price"]) * int(p["stock"]) for p in products),
                            "inventory_mrp_value": sum(int(p["mrp"]) * int(p["stock"]) for p in products),
                            "low_stock_count": sum(1 for p in products if 0 < int(p["stock"]) <= seller_threshold),
                            "out_of_stock_count": sum(1 for p in products if int(p["stock"]) == 0),
                            "upi_revenue": sum(it["line_total"] for it in non_cancelled if it["payment_method"] == "UPI"),
                            "cod_revenue": sum(it["line_total"] for it in non_cancelled if it["payment_method"] == "COD"),
                            "card_revenue": sum(it["line_total"] for it in non_cancelled if it["payment_method"] == "CARD"),
                            "paid_revenue": sum(it["line_total"] for it in non_cancelled if it["payment_status"] == "Paid"),
                            "pending_payment_revenue": sum(it["line_total"] for it in non_cancelled if it["payment_status"] != "Paid"),
                            "cancelled_revenue": sum(it["line_total"] for it in seller_orders if it["item_status"] in ("Cancelled", "Returned")),
                            "pending_returns_count": pending_returns,
                            "pending_exchanges_count": pending_exchanges,
                            "pending_refund_amount": pending_refund_amt,
                            "refunded_revenue": refunded_amt,
                        },
                        "seller": user,
                        "email_delivery": {
                            "configured": bool(email_cfg),
                            "provider": email_cfg.get("provider", "unconfigured"),
                            "recipient_email": user.get("email") or "",
                        },
                        "email_logs": email_logs,
                        "requests": seller_requests,
                        "categories": categories,
                        "upi_preview_qr": upi_preview_qr,
                        "products": products,
                        "orders": seller_orders,
                    },
                    cookies_out,
                )

            if method == "PATCH" and path == "/api/supplier/profile":
                upi_id = _validate_upi_id(
                    payload["upi_id"] if "upi_id" in payload else user.get("upi_id"),
                    required=False,
                )
                shop_name = _clean_str(payload.get("shop_name", user["shop_name"] or user["name"]), "Shop name", max_len=80)
                shop_city = _clean_str(payload.get("shop_city", user["shop_city"] or "Surat, Gujarat"), "City", max_len=80)
                upd_fields: dict[str, Any] = {
                    "upi_id": upi_id,
                    "shop_name": shop_name,
                    "shop_city": shop_city,
                }
                if "email" in payload:
                    new_email = _validate_email_address(payload.get("email"))
                    if new_email != str(user.get("email") or "").lower():
                        existing_owner = store.users_orders.get_user_by_email(new_email)
                        if existing_owner and int(existing_owner["id"]) != int(user["id"]):
                            raise ApiError(409, "Another account is already using this email address.")
                        upd_fields["email"] = new_email
                if "low_stock_threshold" in payload:
                    upd_fields["low_stock_threshold"] = _require_int(
                        payload.get("low_stock_threshold"),
                        "Low-stock alert threshold",
                        minimum=0,
                        maximum=1000,
                    )
                updated_row = store.users_orders.update_user(user["id"], upd_fields) or user
                store.reindex_seller_products(updated_row)
                updated_user = serialize_user(updated_row)
                preview_qr = None
                if upi_id:
                    sample_uri = build_upi_uri(
                        upi_id=upi_id,
                        payee_name=shop_name,
                        amount=200,
                        note=f"Sample payment to {shop_name}",
                    )
                    preview_qr = {
                        "upi_id": upi_id,
                        "amount": 200,
                        "upi_uri": sample_uri,
                        "qr_data_uri": qr_svg_data_uri(sample_uri, scale=5, border=3),
                    }
                return 200, {"user": updated_user, "preview_qr": preview_qr}, cookies_out

            if method == "POST" and path == "/api/supplier/test-email":
                now_iso = utc_iso()
                try:
                    result = send_test_seller_email(user)
                except ValueError as exc:
                    raise ApiError(400, str(exc)) from exc
                except RuntimeError as exc:
                    try:
                        store.users_orders.create_email_log(
                            {
                                "seller_id": int(user["id"]),
                                "order_id": None,
                                "order_number": "TD-SAMPLE01",
                                "recipient_email": str(user.get("email") or ""),
                                "event_type": "test",
                                "subject": "[TANVIR DRESSES] New Order TD-SAMPLE01 from Sample Buyer",
                                "provider": "unconfigured",
                                "status": "skipped_unconfigured",
                                "error_message": str(exc),
                                "created_at": now_iso,
                            }
                        )
                    except Exception:
                        pass
                    raise ApiError(400, str(exc)) from exc
                except Exception as exc:
                    email_cfg = get_email_config()
                    try:
                        store.users_orders.create_email_log(
                            {
                                "seller_id": int(user["id"]),
                                "order_id": None,
                                "order_number": "TD-SAMPLE01",
                                "recipient_email": str(user.get("email") or ""),
                                "event_type": "test",
                                "subject": "[TANVIR DRESSES] New Order TD-SAMPLE01 from Sample Buyer",
                                "provider": str(email_cfg.get("provider") or "unconfigured"),
                                "status": "failed",
                                "error_message": str(exc),
                                "created_at": now_iso,
                            }
                        )
                    except Exception:
                        pass
                    raise ApiError(502, f"Email delivery failed: {exc}") from exc

                try:
                    store.users_orders.create_email_log(
                        {
                            "seller_id": int(user["id"]),
                            "order_id": None,
                            "order_number": "TD-SAMPLE01",
                            "recipient_email": str(result.get("to") or user.get("email") or ""),
                            "event_type": "test",
                            "subject": str(result.get("subject") or ""),
                            "provider": str(result.get("provider") or "custom"),
                            "status": "sent",
                            "error_message": "",
                            "created_at": now_iso,
                        }
                    )
                except Exception:
                    pass
                return 200, result, cookies_out

            if method == "POST" and path == "/api/supplier/upload":
                filename = str(payload.get("filename") or "upload.png")
                data_url = str(payload.get("data_url") or "")
                b64_data = data_url.split(",", 1)[1] if "," in data_url else str(payload.get("content_base64") or "")
                if not b64_data:
                    raise ApiError(400, "No image data provided.")

                ext = Path(filename).suffix.lower()
                if ext not in ALLOWED_UPLOAD_EXTS:
                    raise ApiError(400, "Only PNG, JPG, JPEG, WEBP, or SVG images are allowed.")

                try:
                    raw_bytes = base64.b64decode(b64_data, validate=True)
                except Exception as exc:
                    raise ApiError(400, "Invalid base64 image payload.") from exc
                if len(raw_bytes) > MAX_UPLOAD_BYTES:
                    raise ApiError(400, "Image size must be under 2 MB.")

                safe_name = f"prod-{user['id']}-{secrets.token_hex(6)}{ext}"
                if store.catalog.backend_name == "mongodb":
                    ctype, _ = mimetypes.guess_type(safe_name)
                    if ext == ".svg":
                        ctype = "image/svg+xml"
                    elif not ctype:
                        ctype = "image/png"
                    store.catalog.save_uploaded_image(safe_name, ctype, raw_bytes)
                else:
                    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                    (UPLOAD_DIR / safe_name).write_bytes(raw_bytes)
                return 201, {"url": f"/static/uploads/{safe_name}"}, cookies_out

            if method == "POST" and path == "/api/supplier/products":
                title = _clean_str(payload.get("title"), "Product title", max_len=140)
                category_slug = _clean_str(payload.get("category_slug"), "Category", max_len=60)
                if not store.catalog.category_exists(category_slug):
                    raise ApiError(400, "Selected category does not exist.")
                subcategory = _clean_str(payload.get("subcategory") or "General", "Subcategory", max_len=60)
                description = _clean_str(payload.get("description"), "Description", max_len=1500)
                price = _require_int(payload.get("price"), "Selling price", minimum=49, maximum=250000)
                mrp = _require_int(payload.get("mrp") or price, "MRP", minimum=price, maximum=500000)
                defect_disc = _require_int(
                    payload.get("wrong_defect_discount", 20),
                    "Defect return discount",
                    minimum=0,
                    maximum=max(0, price - 1),
                )
                stock = _require_int(payload.get("stock", 25), "Stock", minimum=0, maximum=10000)
                fabric = _clean_str(payload.get("fabric") or "Premium Blend", "Fabric / Material", required=False, max_len=80)
                brand = _clean_str(payload.get("brand") or user["shop_name"] or user["name"], "Brand", required=False, max_len=60)

                sizes = payload.get("sizes")
                if isinstance(sizes, str):
                    sizes = [s.strip() for s in sizes.split(",") if s.strip()]
                if not isinstance(sizes, list) or not sizes:
                    sizes = ["Free Size"]

                colors = payload.get("colors")
                if isinstance(colors, str):
                    colors = [c.strip() for c in colors.split(",") if c.strip()]
                if not isinstance(colors, list) or not colors:
                    colors = ["Standard"]

                images = _normalize_product_images(payload.get("images"))

                code = f"TD-{2000 + secrets.randbelow(7999)}"
                while store.catalog.product_code_exists(code):
                    code = f"TD-{2000 + secrets.randbelow(7999)}"

                created_raw = store.catalog.create_product(
                    {
                        "code": code,
                        "seller_id": user["id"],
                        "title": title,
                        "category_slug": category_slug,
                        "subcategory": subcategory,
                        "description": description,
                        "price": price,
                        "mrp": mrp,
                        "wrong_defect_discount": defect_disc,
                        "rating": 4.5,
                        "rating_count": 1,
                        "review_count": 0,
                        "stock": stock,
                        "sizes_json": json.dumps(sizes),
                        "colors_json": json.dumps(colors),
                        "fabric": fabric,
                        "brand": brand,
                        "images_json": json.dumps(images),
                        "free_delivery": 1,
                        "cod_available": 1,
                        "m_trusted": 1,
                        "dispatch_days": 2,
                        "country_of_origin": "India",
                        "is_active": 1,
                        "created_at": utc_iso(),
                    }
                )
                hydrated = store.hydrate_product(created_raw, {user["id"]: user})
                if store.search is not None:
                    store.search.index_product(hydrated, user)
                return 201, {"product": _serialize_product(hydrated)}, cookies_out

            sup_prod_match = re.fullmatch(r"/api/supplier/products/(\d+)", path)
            if method == "PATCH" and sup_prod_match:
                pid = int(sup_prod_match.group(1))
                existing = store.catalog.get_product(pid)
                if not existing or int(existing["seller_id"]) != int(user["id"]):
                    raise ApiError(404, "Product not found in your catalog.")

                title = _clean_str(payload.get("title", existing["title"]), "Product title", max_len=140)
                category_slug = _clean_str(payload.get("category_slug", existing["category_slug"]), "Category", max_len=60)
                if not store.catalog.category_exists(category_slug):
                    raise ApiError(400, "Selected category does not exist.")
                subcategory = _clean_str(payload.get("subcategory", existing["subcategory"]), "Subcategory", max_len=60)
                price = _require_int(payload.get("price", existing["price"]), "Price", minimum=49, maximum=250000)
                mrp = _require_int(payload.get("mrp", existing["mrp"]), "MRP", minimum=price, maximum=500000)
                stock = _require_int(payload.get("stock", existing["stock"]), "Stock", minimum=0, maximum=10000)
                is_active = 1 if payload.get("is_active", bool(existing["is_active"])) else 0

                patch_fields: dict[str, Any] = {
                    "title": title,
                    "category_slug": category_slug,
                    "subcategory": subcategory,
                    "price": price,
                    "mrp": mrp,
                    "stock": stock,
                    "is_active": is_active,
                }
                if "images" in payload:
                    patch_fields["images_json"] = json.dumps(_normalize_product_images(payload.get("images")))

                updated_raw = store.catalog.update_product(
                    pid,
                    user["id"],
                    patch_fields,
                )
                hydrated = store.hydrate_product(updated_raw or existing, {user["id"]: user})
                if store.search is not None:
                    store.search.index_product(hydrated, user)
                return 200, {"product": _serialize_product(hydrated)}, cookies_out

            if method == "DELETE" and sup_prod_match:
                pid = int(sup_prod_match.group(1))
                existing = store.catalog.get_product(pid)
                if not existing or int(existing["seller_id"]) != int(user["id"]):
                    raise ApiError(404, "Product not found in your catalog.")

                if store.users_orders.has_orders_for_product(pid):
                    archived = store.catalog.update_product(pid, user["id"], {"is_active": 0})
                    if archived and store.search is not None:
                        store.search.index_product(archived, user)
                    return 200, {"archived": True, "deleted": False}, cookies_out
                store.catalog.delete_product(pid, user["id"])
                if store.search is not None:
                    store.search.delete_product(pid)
                return 200, {"archived": False, "deleted": True}, cookies_out

            sup_order_match = re.fullmatch(r"/api/supplier/orders/(\d+)/status", path)
            if method == "PATCH" and sup_order_match:
                item_id = int(sup_order_match.group(1))
                item = store.users_orders.get_order_item_for_seller(item_id, user["id"])
                if not item:
                    raise ApiError(404, "Order item not found for this supplier.")
                if item["item_status"] == "Cancelled":
                    raise ApiError(400, "Cannot update a cancelled order item.")

                new_status = str(payload.get("status") or "").strip()
                if new_status not in ORDER_STATUS_FLOW:
                    raise ApiError(400, f"Status must be one of: {', '.join(ORDER_STATUS_FLOW)}.")

                tracking = _json_loads(item["tracking_steps_json"], [])
                if not any(t.get("step") == new_status for t in tracking):
                    note_map = {
                        "Placed": "Order placed & confirmed",
                        "Packed": f"Packed by {user['shop_name'] or user['name']}",
                        "Shipped": "Dispatched via TANVIR DRESSES Express",
                        "Delivered": "Delivered to customer",
                    }
                    tracking.append({"step": new_status, "time": utc_iso(), "note": note_map[new_status]})

                order_fields: dict[str, Any] = {
                    "status": new_status,
                    "tracking_steps_json": json.dumps(tracking),
                }
                if new_status == "Delivered":
                    order_fields["payment_status"] = "Paid"
                store.users_orders.update_order_item_and_parent(item_id, int(item["order_id"]), new_status, order_fields)
                return 200, {"item_status": new_status, "order_id": int(item["order_id"])}, cookies_out

            sup_req_match = re.fullmatch(r"/api/supplier/requests/(\d+)", path)
            if method == "PATCH" and sup_req_match:
                req_id = int(sup_req_match.group(1))
                req = store.users_orders.get_order_request_for_seller(req_id, user["id"])
                if not req:
                    raise ApiError(404, "Order request not found for this seller.")
                action = str(payload.get("action") or "").strip().lower()
                if action not in ("approve", "reject", "complete", "refund"):
                    raise ApiError(400, "Action must be one of: approve, reject, complete, refund.")

                item_id = int(req["order_item_id"] or 0)
                item = store.users_orders.get_order_item_for_seller(item_id, user["id"]) if item_id else None
                if not item:
                    raise ApiError(404, "Associated order item not found.")

                oid = int(req["order_id"])
                now_iso = utc_iso()
                tracking = _json_loads(item["tracking_steps_json"], [])
                rtype = req["request_type"]
                seller_label = user["shop_name"] or user["name"]

                if action == "approve":
                    if rtype not in ("return", "exchange"):
                        raise ApiError(400, "Only Return and Exchange requests can be approved.")
                    new_item_status = "Return Approved" if rtype == "return" else "Exchange Approved"
                    tracking.append({"step": new_item_status, "time": now_iso, "note": f"{new_item_status} by {seller_label}"})
                    store.users_orders.update_order_item_and_parent(
                        item_id, oid, new_item_status, {"status": new_item_status, "tracking_steps_json": json.dumps(tracking)}
                    )
                    updated_req = store.users_orders.update_order_request(req_id, {"status": "Approved"})
                    return 200, {"request": updated_req, "item_status": new_item_status}, cookies_out

                if action == "reject":
                    if rtype not in ("return", "exchange"):
                        raise ApiError(400, "Only Return and Exchange requests can be rejected.")
                    rej_note = _clean_str(payload.get("reason") or "Request declined by seller", "Rejection note", required=False, max_len=200)
                    tracking.append({"step": f"{rtype.title()} Rejected", "time": now_iso, "note": rej_note})
                    store.users_orders.update_order_item_and_parent(
                        item_id, oid, "Delivered", {"status": "Delivered", "tracking_steps_json": json.dumps(tracking)}
                    )
                    updated_req = store.users_orders.update_order_request(
                        req_id, {"status": "Rejected", "refund_status": "Cancelled", "notes": rej_note}
                    )
                    return 200, {"request": updated_req, "item_status": "Delivered"}, cookies_out

                if action == "complete":
                    if rtype == "return":
                        if req["status"] != "Completed":
                            store.catalog.adjust_product_stock(int(item["product_id"]), int(item["quantity"]))
                        tracking.append({"step": "Returned", "time": now_iso, "note": f"Returned item received by {seller_label}; stock restored"})
                        store.users_orders.update_order_item_and_parent(
                            item_id, oid, "Returned", {"status": "Returned", "tracking_steps_json": json.dumps(tracking)}
                        )
                        updated_req = store.users_orders.update_order_request(req_id, {"status": "Completed"})
                        return 200, {"request": updated_req, "item_status": "Returned"}, cookies_out

                    if rtype == "exchange":
                        ex_size = req["exchange_size"] or item["size"]
                        ex_color = req["exchange_color"] or item["color"]
                        tracking.append(
                            {
                                "step": "Exchanged",
                                "time": now_iso,
                                "note": f"Replacement ({ex_size}" + (f" / {ex_color}" if ex_color else "") + f") dispatched by {seller_label}",
                            }
                        )
                        store.users_orders.update_order_item_and_parent(
                            item_id,
                            oid,
                            "Exchanged",
                            {"status": "Exchanged", "tracking_steps_json": json.dumps(tracking)},
                            item_fields={"size": ex_size, "color": ex_color},
                        )
                        updated_req = store.users_orders.update_order_request(req_id, {"status": "Completed"})
                        return 200, {"request": updated_req, "item_status": "Exchanged"}, cookies_out

                    raise ApiError(400, "Cancel requests do not have a complete action; use refund if prepaid.")

                # action == "refund"
                if req["refund_status"] not in ("Initiated",):
                    raise ApiError(400, "No pending refund is active for this request.")
                ref_code = _clean_str(payload.get("refund_reference") or f"UPI-{secrets.token_hex(4).upper()}", "Refund reference", required=False, max_len=60)
                if rtype == "return" and req["status"] != "Completed":
                    store.catalog.adjust_product_stock(int(item["product_id"]), int(item["quantity"]))
                    new_item_st = "Returned"
                    new_ord_st = "Returned"
                else:
                    new_item_st = item["item_status"]
                    new_ord_st = item["order_status"]
                tracking.append(
                    {
                        "step": "Refund Completed",
                        "time": now_iso,
                        "note": f"Refund of Rs. {float(req['refund_amount'] or 0):.2f} sent (Ref: {ref_code})",
                    }
                )
                store.users_orders.update_order_item_and_parent(
                    item_id,
                    oid,
                    new_item_st,
                    {
                        "status": new_ord_st,
                        "payment_status": "Refunded",
                        "tracking_steps_json": json.dumps(tracking),
                    },
                )
                updated_req = store.users_orders.update_order_request(
                    req_id,
                    {
                        "status": "Completed" if rtype == "return" else req["status"],
                        "refund_status": "Completed",
                        "refund_reference": ref_code,
                    },
                )
                return 200, {"request": updated_req, "payment_status": "Refunded"}, cookies_out

            sup_ord_refund_match = re.fullmatch(r"/api/supplier/orders/(\d+)/refund", path)
            if method == "POST" and sup_ord_refund_match:
                item_id = int(sup_ord_refund_match.group(1))
                item = store.users_orders.get_order_item_for_seller(item_id, user["id"])
                if not item:
                    raise ApiError(404, "Order item not found for this supplier.")
                if item.get("payment_status") != "Refund Initiated":
                    raise ApiError(400, "Order is not awaiting a refund.")
                ref_code = _clean_str(payload.get("refund_reference") or f"UPI-{secrets.token_hex(4).upper()}", "Refund reference", required=False, max_len=60)
                now_iso = utc_iso()
                tracking = _json_loads(item["tracking_steps_json"], [])
                tracking.append({"step": "Refund Completed", "time": now_iso, "note": f"Refund sent by seller (Ref: {ref_code})"})
                store.users_orders.update_order_item_and_parent(
                    item_id,
                    int(item["order_id"]),
                    item["item_status"],
                    {"payment_status": "Refunded", "tracking_steps_json": json.dumps(tracking)},
                )
                for req in store.users_orders.list_order_requests_for_seller(user["id"]):
                    if int(req["order_id"]) == int(item["order_id"]) and req["refund_status"] == "Initiated":
                        store.users_orders.update_order_request(
                            int(req["id"]),
                            {"refund_status": "Completed", "refund_reference": ref_code},
                        )
                return 200, {"payment_status": "Refunded", "refund_reference": ref_code}, cookies_out

        raise ApiError(404, f"Endpoint not found: {method} {path}")
