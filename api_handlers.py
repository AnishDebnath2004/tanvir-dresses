"""HTTP JSON API handlers for the TANVIR DRESSES marketplace & supplier portal."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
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
from db import BASE_DIR, IS_VERCEL, db_session
from qr import build_upi_uri, qr_svg_data_uri

UPLOAD_DIR = Path("/tmp/uploads") if IS_VERCEL else (BASE_DIR / "static" / "uploads")
ALLOWED_UPLOAD_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024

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


def _build_upi_payment_entries(
    seller_buckets: list[dict[str, Any]],
    total_payable: int,
    *,
    note: str = "",
    txn_ref: str = "",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Build UPI intent URIs and embedded QR SVGs grouped per seller summing to total_payable."""
    gross_sum = sum(max(0, int(b["gross_amount"])) for b in seller_buckets)
    if gross_sum <= 0 or total_payable <= 0 or not seller_buckets:
        return None, []

    remaining = total_payable
    payments: list[dict[str, Any]] = []
    for idx, b in enumerate(seller_buckets):
        if idx == len(seller_buckets) - 1:
            share = max(1, remaining)
        else:
            share = max(1, round(total_payable * int(b["gross_amount"]) / gross_sum))
            remaining -= share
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


def _compute_coupon(coupon_code: str, base_amount: int) -> tuple[str, int, str]:
    code = (coupon_code or "").strip().upper()
    if not code:
        return "", 0, ""
    rule = COUPONS.get(code)
    if not rule:
        raise ApiError(400, f"Invalid coupon '{code}'. Try TANVIR10, FIRST50, or SAVE100.")
    if base_amount < rule["min_order"]:
        raise ApiError(400, f"Coupon {code} requires minimum cart value of ₹{rule['min_order']}.")
    if rule["type"] == "percent":
        disc = min(rule["max_discount"], round(base_amount * rule["value"] / 100))
    else:
        disc = min(rule["max_discount"], base_amount)
    return code, int(disc), rule["label"]


def _build_cart_summary(
    conn: sqlite3.Connection,
    owner_key: str,
    *,
    coupon_code: str = "",
    payment_method: str = "COD",
    strict_coupon: bool = False,
) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT
            c.id AS cart_id,
            c.size,
            c.color,
            c.return_type,
            c.quantity,
            c.resell_margin,
            p.*,
            u.name AS seller_name,
            u.shop_name,
            u.shop_city,
            u.shop_rating,
            u.shop_followers,
            u.upi_id AS seller_upi_id
        FROM cart_items c
        JOIN products p ON p.id = c.product_id
        JOIN users u ON u.id = p.seller_id
        WHERE c.owner_key = ?
        ORDER BY c.id DESC
        """,
        (owner_key,),
    ).fetchall()

    items: list[dict[str, Any]] = []
    seller_buckets: dict[int, dict[str, Any]] = {}
    subtotal_mrp = 0
    selling_total = 0
    return_type_discount = 0
    resell_margin_total = 0
    total_qty = 0

    for row in rows:
        qty = max(1, int(row["quantity"]))
        price = int(row["price"])
        mrp = max(price, int(row["mrp"]))
        defect_disc = int(row["wrong_defect_discount"] or 0)
        is_defect = row["return_type"] == "defect_only"
        eff_disc = defect_disc if is_defect else 0
        unit_effective = max(1, price - eff_disc)
        margin = max(0, int(row["resell_margin"] or 0))
        images = _json_loads(row["images_json"], ["/api/placeholder/product-default.svg"])
        line_total = unit_effective * qty
        seller_id = int(row["seller_id"])
        shop_name = row["shop_name"] or row["seller_name"]

        subtotal_mrp += mrp * qty
        selling_total += price * qty
        return_type_discount += eff_disc * qty
        resell_margin_total += margin * qty
        total_qty += qty

        bucket = seller_buckets.setdefault(
            seller_id,
            {
                "seller_id": seller_id,
                "shop_name": shop_name,
                "upi_id": row["seller_upi_id"] or "",
                "gross_amount": 0,
            },
        )
        bucket["gross_amount"] += line_total

        items.append(
            {
                "id": int(row["cart_id"]),
                "product_id": int(row["id"]),
                "seller_id": seller_id,
                "code": row["code"],
                "title": row["title"],
                "image": images[0],
                "shop_name": shop_name,
                "size": row["size"],
                "color": row["color"],
                "return_type": row["return_type"],
                "quantity": qty,
                "stock": int(row["stock"]),
                "unit_mrp": mrp,
                "unit_price": price,
                "unit_effective_price": unit_effective,
                "wrong_defect_discount": defect_disc,
                "resell_margin": margin,
                "line_total": line_total,
                "customer_line_total": (unit_effective + margin) * qty,
                "is_active": bool(row["is_active"]),
            }
        )

    product_discount = max(0, subtotal_mrp - selling_total)
    after_return_total = max(0, selling_total - return_type_discount)

    applied_coupon = ""
    coupon_discount = 0
    coupon_message = ""
    if coupon_code and after_return_total > 0:
        try:
            applied_coupon, coupon_discount, coupon_message = _compute_coupon(coupon_code, after_return_total)
        except ApiError:
            if strict_coupon:
                raise
            applied_coupon = ""
            coupon_discount = 0
            coupon_message = ""

    after_coupon = max(0, after_return_total - coupon_discount)
    upi_discount = 0
    if payment_method.upper() == "UPI" and after_coupon >= 199:
        upi_discount = min(50, max(15, round(after_coupon * 0.05)))

    delivery_fee = 0
    total_payable = max(0, after_coupon - upi_discount + delivery_fee)
    total_savings = product_discount + return_type_discount + coupon_discount + upi_discount
    upi_payment, upi_payments = _build_upi_payment_entries(
        list(seller_buckets.values()),
        total_payable,
        note="TANVIR DRESSES Purchase",
    )

    return {
        "items": items,
        "item_count": total_qty,
        "subtotal": subtotal_mrp,
        "selling_total": selling_total,
        "product_discount": product_discount,
        "return_type_discount": return_type_discount,
        "coupon_code": applied_coupon,
        "coupon_discount": coupon_discount,
        "coupon_message": coupon_message,
        "upi_discount": upi_discount,
        "delivery_fee": delivery_fee,
        "resell_margin_total": resell_margin_total,
        "total_payable": total_payable,
        "customer_collect_total": total_payable + resell_margin_total,
        "total_savings": total_savings,
        "upi_payment": upi_payment,
        "upi_payments": upi_payments,
        "available_coupons": [
            {"code": k, "label": v["label"], "min_order": v["min_order"]}
            for k, v in COUPONS.items()
        ],
    }


def _hydrate_cart_from_cookie(
    conn: sqlite3.Connection,
    owner_key: str,
    cookie_header: str | None,
) -> dict[int, int]:
    """Reconcile cart_items with signed CART_COOKIE when present; return {cookie_id: db_id} map."""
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
    conn: sqlite3.Connection,
    owner_key: str,
    cookies_out: list[tuple[str, str]],
    summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach signed CART_COOKIE reflecting owner_key's current cart."""
    cart_summary = summary if summary is not None else _build_cart_summary(conn, owner_key)
    cookies_out.append((CART_COOKIE, encode_cart_cookie(owner_key, cart_summary["items"])))
    return cart_summary


def _owner_sets(conn: sqlite3.Connection, owner_key: str) -> tuple[set[int], set[int]]:
    wishlist_ids = {
        int(r["product_id"])
        for r in conn.execute("SELECT product_id FROM wishlist_items WHERE owner_key = ?", (owner_key,)).fetchall()
    }
    followed_sellers = {
        int(r["seller_id"])
        for r in conn.execute("SELECT seller_id FROM seller_follows WHERE owner_key = ?", (owner_key,)).fetchall()
    }
    return wishlist_ids, followed_sellers


def _serialize_order(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    items = conn.execute(
        """
        SELECT oi.*, u.shop_name, u.name AS seller_name, u.upi_id AS seller_upi_id
        FROM order_items oi
        LEFT JOIN users u ON u.id = oi.seller_id
        WHERE oi.order_id = ?
        ORDER BY oi.id ASC
        """,
        (row["id"],),
    ).fetchall()
    seller_buckets: dict[int, dict[str, Any]] = {}
    for it in items:
        sid = int(it["seller_id"])
        bucket = seller_buckets.setdefault(
            sid,
            {
                "seller_id": sid,
                "shop_name": it["shop_name"] or it["seller_name"] or "TANVIR DRESSES",
                "upi_id": it["seller_upi_id"] or "",
                "gross_amount": 0,
            },
        )
        bucket["gross_amount"] += int(it["line_total"])

    upi_payment, upi_payments = (
        _build_upi_payment_entries(
            list(seller_buckets.values()),
            int(row["total_payable"]),
            note=f"Order {row['order_number']} - TANVIR DRESSES",
            txn_ref=row["order_number"],
        )
        if row["payment_method"] == "UPI"
        else (None, [])
    )
    return {
        "id": int(row["id"]),
        "order_number": row["order_number"],
        "customer_name": row["customer_name"],
        "customer_phone": row["customer_phone"],
        "shipping_address": _json_loads(row["shipping_address_json"], {}),
        "payment_method": row["payment_method"],
        "payment_status": row["payment_status"],
        "coupon_code": row["coupon_code"] or "",
        "subtotal": int(row["subtotal"]),
        "product_discount": int(row["product_discount"]),
        "return_type_discount": int(row["return_type_discount"]),
        "coupon_discount": int(row["coupon_discount"]),
        "upi_discount": int(row["upi_discount"]),
        "delivery_fee": int(row["delivery_fee"]),
        "is_resell": bool(row["is_resell"]),
        "resell_margin_total": int(row["resell_margin_total"]),
        "total_payable": int(row["total_payable"]),
        "status": row["status"],
        "tracking_steps": _json_loads(row["tracking_steps_json"], []),
        "estimated_delivery": row["estimated_delivery"],
        "created_at": row["created_at"],
        "upi_payment": upi_payment,
        "upi_payments": upi_payments,
        "items": [
            {
                "id": int(it["id"]),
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
                "unit_resell_margin": int(it["unit_resell_margin"]),
                "line_total": int(it["line_total"]),
                "item_status": it["item_status"],
            }
            for it in items
        ],
    }


def _recalculate_product_reviews(conn: sqlite3.Connection, product_id: int) -> None:
    agg = conn.execute(
        "SELECT COUNT(*) AS cnt, AVG(rating) AS avg_r FROM reviews WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    cnt = int(agg["cnt"] or 0)
    if cnt > 0:
        avg_r = round(float(agg["avg_r"]), 1)
        conn.execute(
            "UPDATE products SET rating = ?, review_count = ?, rating_count = MAX(rating_count, ?) WHERE id = ?",
            (avg_r, cnt, cnt, product_id),
        )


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

    with db_session(db_path) as conn:
        user, owner_key, fresh_guest = resolve_identity(conn, cookie_header)
        if fresh_guest:
            cookies_out.append((GUEST_COOKIE, fresh_guest))
        cart_id_aliases = _hydrate_cart_from_cookie(conn, owner_key, cookie_header)

        # ------------------------------------------------------------------
        # Health & Identity
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/health":
            prod_count = conn.execute("SELECT COUNT(*) FROM products WHERE is_active = 1").fetchone()[0]
            return 200, {"ok": True, "active_products": prod_count}, cookies_out

        if method == "GET" and path == "/api/me":
            cart = _build_cart_summary(conn, owner_key)
            wishlist_ids, followed_sellers = _owner_sets(conn, owner_key)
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

        # ------------------------------------------------------------------
        # Auth
        # ------------------------------------------------------------------
        if method == "POST" and path == "/api/auth/register":
            name = _clean_str(payload.get("name"), "Full name", max_len=80)
            email = _clean_str(payload.get("email"), "Email", max_len=120).lower()
            phone = _clean_str(payload.get("phone"), "Phone", required=False, max_len=20)
            password = _clean_str(payload.get("password"), "Password", max_len=120)
            if len(password) < 6:
                raise ApiError(400, "Password must be at least 6 characters.")
            if "@" not in email or "." not in email.split("@")[-1]:
                raise ApiError(400, "Please enter a valid email address.")
            if phone and not PHONE_RE.match(phone):
                raise ApiError(400, "Phone must be a valid 10-digit Indian mobile number.")

            role = "supplier" if payload.get("role") == "supplier" else "buyer"
            shop_name = _clean_str(payload.get("shop_name"), "Shop name", required=(role == "supplier"), max_len=80)
            shop_city = _clean_str(payload.get("shop_city") or "Surat, Gujarat", "City", required=False, max_len=80)
            upi_id = _validate_upi_id(payload.get("upi_id"), required=False) if role == "supplier" else ""

            dup = conn.execute(
                "SELECT id FROM users WHERE lower(email) = ? OR (phone IS NOT NULL AND phone != '' AND phone = ?)",
                (email, phone),
            ).fetchone()
            if dup:
                raise ApiError(409, "An account with this email or phone already exists.")

            cur = conn.execute(
                """
                INSERT INTO users (name, email, phone, password_hash, role, shop_name, shop_city, upi_id, shop_rating, shop_followers, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 4.5, ?, ?)
                """,
                (name, email, phone or None, hash_password(password), role, shop_name, shop_city, upi_id, 12 if role == "supplier" else 0, utc_iso()),
            )
            new_user_id = int(cur.lastrowid)
            merge_guest_data(conn, owner_key, new_user_id)
            token = create_session(conn, new_user_id)
            cookies_out.append((SESSION_COOKIE, token))
            _sync_cart_cookie(conn, f"user:{new_user_id}", cookies_out)

            created_user = serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (new_user_id,)).fetchone())
            return 201, {"user": created_user, "message": "Account created successfully."}, cookies_out

        if method == "POST" and path == "/api/auth/login":
            identifier = _clean_str(payload.get("identifier") or payload.get("email"), "Email or phone", max_len=120)
            password = _clean_str(payload.get("password"), "Password", max_len=120)

            row = conn.execute(
                "SELECT * FROM users WHERE lower(email) = ? OR phone = ?",
                (identifier.lower(), identifier),
            ).fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                raise ApiError(401, "Invalid email/phone or password.")

            req_cookies = parse_cookies(cookie_header)
            old_session = req_cookies.get(SESSION_COOKIE, "")
            if old_session:
                delete_session(conn, old_session)

            if owner_key.startswith("guest:"):
                merge_guest_data(conn, owner_key, int(row["id"]))

            token = create_session(conn, int(row["id"]))
            cookies_out.append((SESSION_COOKIE, token))
            _sync_cart_cookie(conn, f"user:{int(row['id'])}", cookies_out)
            return 200, {"user": serialize_user(row), "message": "Signed in successfully."}, cookies_out

        if method == "POST" and path == "/api/auth/logout":
            req_cookies = parse_cookies(cookie_header)
            delete_session(conn, req_cookies.get(SESSION_COOKIE, ""))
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
            conn.execute(
                "UPDATE users SET role = 'supplier', shop_name = ?, shop_city = ?, upi_id = COALESCE(NULLIF(?, ''), upi_id) WHERE id = ?",
                (shop_name, shop_city, upi_id, user["id"]),
            )
            updated = serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())
            return 200, {"user": updated, "message": "Supplier Hub activated!"}, cookies_out

        # ------------------------------------------------------------------
        # Categories & Catalog
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/categories":
            rows = conn.execute("SELECT * FROM categories ORDER BY sort_order ASC, id ASC").fetchall()
            cats = []
            for r in rows:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM products WHERE category_slug = ? AND is_active = 1",
                    (r["slug"],),
                ).fetchone()[0]
                cats.append(
                    {
                        "id": int(r["id"]),
                        "slug": r["slug"],
                        "name": r["name"],
                        "tagline": r["tagline"],
                        "subcategories": _json_loads(r["subcategories_json"], []),
                        "image": r["image"],
                        "product_count": int(cnt),
                    }
                )
            return 200, {"categories": cats}, cookies_out

        if method == "GET" and path == "/api/products":
            wishlist_ids, followed_sellers = _owner_sets(conn, owner_key)
            where = ["p.is_active = 1"]
            params: list[Any] = []

            search_q = q1("q")
            if search_q:
                like = f"%{search_q}%"
                where.append(
                    "(p.title LIKE ? OR p.description LIKE ? OR p.brand LIKE ? OR p.subcategory LIKE ? OR u.shop_name LIKE ?)"
                )
                params.extend([like, like, like, like, like])

            cat = q1("category")
            if cat and cat != "all":
                where.append("p.category_slug = ?")
                params.append(cat)

            subcat = q1("subcategory")
            if subcat:
                where.append("p.subcategory = ?")
                params.append(subcat)

            seller_id_str = q1("seller_id")
            if seller_id_str:
                where.append("p.seller_id = ?")
                params.append(_require_int(seller_id_str, "seller_id", minimum=1))

            min_price_str = q1("min_price")
            if min_price_str:
                where.append("p.price >= ?")
                params.append(_require_int(min_price_str, "min_price", minimum=0))

            max_price_str = q1("max_price")
            if max_price_str:
                where.append("p.price <= ?")
                params.append(_require_int(max_price_str, "max_price", minimum=0))

            min_rating_str = q1("min_rating")
            if min_rating_str:
                try:
                    min_r = float(min_rating_str)
                except ValueError as exc:
                    raise ApiError(400, "Invalid min_rating.") from exc
                where.append("p.rating >= ?")
                params.append(min_r)

            min_discount_str = q1("min_discount")
            if min_discount_str:
                min_d = _require_int(min_discount_str, "min_discount", minimum=0, maximum=95)
                where.append("((p.mrp - p.price) * 100.0 / MAX(p.mrp, 1)) >= ?")
                params.append(min_d)

            if q1("m_trusted") in ("1", "true", "yes"):
                where.append("p.m_trusted = 1")
            if q1("free_delivery") in ("1", "true", "yes"):
                where.append("p.free_delivery = 1")
            if q1("cod") in ("1", "true", "yes"):
                where.append("p.cod_available = 1")

            sort_key = q1("sort", "relevance")
            order_by_map = {
                "relevance": "p.m_trusted DESC, p.rating DESC, p.rating_count DESC, p.id ASC",
                "newest": "p.id DESC",
                "price_asc": "p.price ASC, p.id ASC",
                "price_desc": "p.price DESC, p.id ASC",
                "rating": "p.rating DESC, p.rating_count DESC",
                "discount": "((p.mrp - p.price) * 1.0 / MAX(p.mrp, 1)) DESC, p.id ASC",
            }
            order_sql = order_by_map.get(sort_key, order_by_map["relevance"])

            where_sql = " AND ".join(where)
            page = _require_int(q1("page", "1"), "page", minimum=1)
            limit = _require_int(q1("limit", "24"), "limit", minimum=1, maximum=60)
            offset = (page - 1) * limit

            total = conn.execute(
                f"SELECT COUNT(*) FROM products p JOIN users u ON u.id = p.seller_id WHERE {where_sql}",
                params,
            ).fetchone()[0]

            rows = conn.execute(
                f"""
                SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                FROM products p
                JOIN users u ON u.id = p.seller_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

            products = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rows
            ]
            return (
                200,
                {
                    "products": products,
                    "total": int(total),
                    "page": page,
                    "limit": limit,
                },
                cookies_out,
            )

        prod_detail_match = re.fullmatch(r"/api/products/(\d+)", path)
        if method == "GET" and prod_detail_match:
            pid = int(prod_detail_match.group(1))
            row = conn.execute(
                """
                SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers, u.upi_id
                FROM products p
                JOIN users u ON u.id = p.seller_id
                WHERE p.id = ?
                """,
                (pid,),
            ).fetchone()
            if not row:
                raise ApiError(404, "Product not found.")

            wishlist_ids, followed_sellers = _owner_sets(conn, owner_key)
            product = _serialize_product(row, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)

            rev_rows = conn.execute(
                "SELECT * FROM reviews WHERE product_id = ? ORDER BY id DESC",
                (pid,),
            ).fetchall()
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

            rel_rows = conn.execute(
                """
                SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                FROM products p
                JOIN users u ON u.id = p.seller_id
                WHERE p.category_slug = ? AND p.id != ? AND p.is_active = 1
                ORDER BY p.rating DESC
                LIMIT 4
                """,
                (row["category_slug"], pid),
            ).fetchall()
            related = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rel_rows
            ]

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
            prod = conn.execute("SELECT id FROM products WHERE id = ?", (pid,)).fetchone()
            if not prod:
                raise ApiError(404, "Product not found.")

            rating = _require_int(payload.get("rating"), "Rating", minimum=1, maximum=5)
            reviewer_name = _clean_str(
                payload.get("reviewer_name") or (user["name"] if user else ""),
                "Your name",
                max_len=60,
            )
            title = _clean_str(payload.get("title") or "", "Review title", required=False, max_len=100)
            comment = _clean_str(payload.get("comment"), "Review comment", max_len=800)

            verified = 0
            if user:
                bought = conn.execute(
                    """
                    SELECT 1 FROM order_items oi
                    JOIN orders o ON o.id = oi.order_id
                    WHERE o.owner_key = ? AND oi.product_id = ?
                    LIMIT 1
                    """,
                    (owner_key, pid),
                ).fetchone()
                verified = 1 if bought else 0

            cur = conn.execute(
                """
                INSERT INTO reviews (product_id, user_id, reviewer_name, rating, title, comment, verified_purchase, helpful_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (pid, user["id"] if user else None, reviewer_name, rating, title, comment, verified, utc_iso()),
            )
            _recalculate_product_reviews(conn, pid)
            created = conn.execute("SELECT * FROM reviews WHERE id = ?", (cur.lastrowid,)).fetchone()
            updated_prod = conn.execute("SELECT rating, rating_count, review_count FROM products WHERE id = ?", (pid,)).fetchone()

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
                        "rating": float(updated_prod["rating"]),
                        "rating_count": int(updated_prod["rating_count"]),
                        "review_count": int(updated_prod["review_count"]),
                    },
                },
                cookies_out,
            )

        rev_helpful_match = re.fullmatch(r"/api/reviews/(\d+)/helpful", path)
        if method == "POST" and rev_helpful_match:
            rid = int(rev_helpful_match.group(1))
            row = conn.execute("SELECT id FROM reviews WHERE id = ?", (rid,)).fetchone()
            if not row:
                raise ApiError(404, "Review not found.")
            conn.execute("UPDATE reviews SET helpful_count = helpful_count + 1 WHERE id = ?", (rid,))
            cnt = conn.execute("SELECT helpful_count FROM reviews WHERE id = ?", (rid,)).fetchone()[0]
            return 200, {"helpful_count": int(cnt)}, cookies_out

        # ------------------------------------------------------------------
        # Seller Follow
        # ------------------------------------------------------------------
        follow_match = re.fullmatch(r"/api/sellers/(\d+)/follow", path)
        if method == "POST" and follow_match:
            seller_id = int(follow_match.group(1))
            seller = conn.execute("SELECT id, shop_followers FROM users WHERE id = ?", (seller_id,)).fetchone()
            if not seller:
                raise ApiError(404, "Seller not found.")
            existing = conn.execute(
                "SELECT 1 FROM seller_follows WHERE owner_key = ? AND seller_id = ?",
                (owner_key, seller_id),
            ).fetchone()
            if existing:
                conn.execute("DELETE FROM seller_follows WHERE owner_key = ? AND seller_id = ?", (owner_key, seller_id))
                conn.execute("UPDATE users SET shop_followers = MAX(0, shop_followers - 1) WHERE id = ?", (seller_id,))
                following = False
            else:
                conn.execute("INSERT INTO seller_follows (owner_key, seller_id) VALUES (?, ?)", (owner_key, seller_id))
                conn.execute("UPDATE users SET shop_followers = shop_followers + 1 WHERE id = ?", (seller_id,))
                following = True
            followers = conn.execute("SELECT shop_followers FROM users WHERE id = ?", (seller_id,)).fetchone()[0]
            return 200, {"following": following, "shop_followers": int(followers)}, cookies_out

        # ------------------------------------------------------------------
        # Wishlist
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/wishlist":
            wishlist_ids, followed_sellers = _owner_sets(conn, owner_key)
            rows = conn.execute(
                """
                SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                FROM wishlist_items w
                JOIN products p ON p.id = w.product_id
                JOIN users u ON u.id = p.seller_id
                WHERE w.owner_key = ?
                ORDER BY w.id DESC
                """,
                (owner_key,),
            ).fetchall()
            products = [
                _serialize_product(r, wishlist_ids=wishlist_ids, followed_sellers=followed_sellers)
                for r in rows
            ]
            return 200, {"items": products, "wishlist_ids": sorted(wishlist_ids)}, cookies_out

        if method == "POST" and path == "/api/wishlist/toggle":
            pid = _require_int(payload.get("product_id"), "product_id", minimum=1)
            if not conn.execute("SELECT 1 FROM products WHERE id = ?", (pid,)).fetchone():
                raise ApiError(404, "Product not found.")
            existing = conn.execute(
                "SELECT id FROM wishlist_items WHERE owner_key = ? AND product_id = ?",
                (owner_key, pid),
            ).fetchone()
            if existing:
                conn.execute("DELETE FROM wishlist_items WHERE id = ?", (existing["id"],))
                wishlisted = False
            else:
                conn.execute(
                    "INSERT INTO wishlist_items (owner_key, product_id, created_at) VALUES (?, ?, ?)",
                    (owner_key, pid, utc_iso()),
                )
                wishlisted = True
            wishlist_ids, _ = _owner_sets(conn, owner_key)
            return 200, {"wishlisted": wishlisted, "wishlist_count": len(wishlist_ids), "wishlist_ids": sorted(wishlist_ids)}, cookies_out

        # ------------------------------------------------------------------
        # Cart & Coupons
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/cart":
            coupon = q1("coupon")
            pay_method = q1("payment_method", "COD")
            return 200, _build_cart_summary(conn, owner_key, coupon_code=coupon, payment_method=pay_method), cookies_out

        if method == "POST" and path == "/api/cart/coupon":
            coupon = _clean_str(payload.get("coupon_code"), "Coupon code", max_len=30)
            pay_method = _clean_str(payload.get("payment_method") or "COD", "Payment method", required=False, max_len=20)
            summary = _build_cart_summary(
                conn,
                owner_key,
                coupon_code=coupon,
                payment_method=pay_method,
                strict_coupon=True,
            )
            return 200, summary, cookies_out

        if method == "POST" and path == "/api/cart":
            pid = _require_int(payload.get("product_id"), "product_id", minimum=1)
            prod = conn.execute("SELECT * FROM products WHERE id = ? AND is_active = 1", (pid,)).fetchone()
            if not prod:
                raise ApiError(404, "Product not found or currently unavailable.")
            if int(prod["stock"]) <= 0:
                raise ApiError(400, "This product is currently out of stock.")

            sizes = _json_loads(prod["sizes_json"], ["Free Size"])
            colors = _json_loads(prod["colors_json"], [""])
            size = str(payload.get("size") or (sizes[0] if sizes else "Free Size")).strip()
            color = str(payload.get("color") or (colors[0] if colors else "")).strip()
            return_type = "defect_only" if payload.get("return_type") == "defect_only" else "all"
            quantity = _require_int(payload.get("quantity", 1), "quantity", minimum=1, maximum=10)
            resell_margin = _require_int(payload.get("resell_margin", 0), "resell_margin", minimum=0, maximum=10000)

            existing = conn.execute(
                """
                SELECT id, quantity FROM cart_items
                WHERE owner_key = ? AND product_id = ? AND size = ? AND color = ? AND return_type = ?
                """,
                (owner_key, pid, size, color, return_type),
            ).fetchone()
            max_allowed = min(10, int(prod["stock"]))

            if existing:
                new_qty = min(max_allowed, int(existing["quantity"]) + quantity)
                conn.execute(
                    "UPDATE cart_items SET quantity = ?, resell_margin = ? WHERE id = ?",
                    (new_qty, resell_margin, existing["id"]),
                )
            else:
                if quantity > int(prod["stock"]):
                    raise ApiError(400, f"Only {prod['stock']} units available in stock.")
                conn.execute(
                    """
                    INSERT INTO cart_items (owner_key, product_id, size, color, return_type, quantity, resell_margin, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (owner_key, pid, size, color, return_type, quantity, resell_margin, utc_iso()),
                )

            return 201, _sync_cart_cookie(conn, owner_key, cookies_out), cookies_out

        cart_item_match = re.fullmatch(r"/api/cart/(\d+)", path)
        if method == "PATCH" and cart_item_match:
            raw_cid = int(cart_item_match.group(1))
            cid = cart_id_aliases.get(raw_cid, raw_cid)
            row = conn.execute(
                """
                SELECT c.*, p.stock FROM cart_items c
                JOIN products p ON p.id = c.product_id
                WHERE c.id = ? AND c.owner_key = ?
                """,
                (cid, owner_key),
            ).fetchone()
            if not row:
                raise ApiError(404, "Cart item not found.")

            if "quantity" in payload:
                qty = _require_int(payload["quantity"], "quantity", minimum=0, maximum=10)
                if qty == 0:
                    conn.execute("DELETE FROM cart_items WHERE id = ?", (cid,))
                    return 200, _sync_cart_cookie(conn, owner_key, cookies_out), cookies_out
                if qty > int(row["stock"]):
                    raise ApiError(400, f"Only {row['stock']} units left in stock.")
                conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?", (qty, cid))

            if "return_type" in payload:
                rtype = "defect_only" if payload["return_type"] == "defect_only" else "all"
                conn.execute("UPDATE cart_items SET return_type = ? WHERE id = ?", (rtype, cid))

            if "resell_margin" in payload:
                margin = _require_int(payload["resell_margin"], "resell_margin", minimum=0, maximum=10000)
                conn.execute("UPDATE cart_items SET resell_margin = ? WHERE id = ?", (margin, cid))

            return 200, _sync_cart_cookie(conn, owner_key, cookies_out), cookies_out

        if method == "DELETE" and cart_item_match:
            raw_cid = int(cart_item_match.group(1))
            cid = cart_id_aliases.get(raw_cid, raw_cid)
            conn.execute("DELETE FROM cart_items WHERE id = ? AND owner_key = ?", (cid, owner_key))
            return 200, _sync_cart_cookie(conn, owner_key, cookies_out), cookies_out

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
                    "free_delivery": True,
                    "estimated_days": days,
                    "estimated_date": eta_dt.strftime("%a, %d %b"),
                },
                cookies_out,
            )

        if method == "GET" and path == "/api/addresses":
            rows = conn.execute(
                "SELECT * FROM addresses WHERE owner_key = ? ORDER BY is_default DESC, id DESC",
                (owner_key,),
            ).fetchall()
            return 200, {"addresses": [dict(r) for r in rows]}, cookies_out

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

            is_default = 1 if payload.get("is_default", True) else 0
            if is_default:
                conn.execute("UPDATE addresses SET is_default = 0 WHERE owner_key = ?", (owner_key,))

            cur = conn.execute(
                """
                INSERT INTO addresses (
                    owner_key, full_name, phone, house, street, landmark,
                    pincode, city, state, address_type, is_default, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (owner_key, full_name, phone, house, street, landmark, pincode, city, state, addr_type, is_default, utc_iso()),
            )
            created = conn.execute("SELECT * FROM addresses WHERE id = ?", (cur.lastrowid,)).fetchone()
            return 201, {"address": dict(created)}, cookies_out

        addr_match = re.fullmatch(r"/api/addresses/(\d+)", path)
        if method == "PATCH" and addr_match:
            aid = int(addr_match.group(1))
            row = conn.execute("SELECT * FROM addresses WHERE id = ? AND owner_key = ?", (aid, owner_key)).fetchone()
            if not row:
                raise ApiError(404, "Address not found.")
            if payload.get("is_default"):
                conn.execute("UPDATE addresses SET is_default = 0 WHERE owner_key = ?", (owner_key,))
                conn.execute("UPDATE addresses SET is_default = 1 WHERE id = ?", (aid,))
            updated = conn.execute("SELECT * FROM addresses WHERE id = ?", (aid,)).fetchone()
            return 200, {"address": dict(updated)}, cookies_out

        if method == "DELETE" and addr_match:
            aid = int(addr_match.group(1))
            conn.execute("DELETE FROM addresses WHERE id = ? AND owner_key = ?", (aid, owner_key))
            return 200, {"ok": True}, cookies_out

        # ------------------------------------------------------------------
        # Orders & Checkout
        # ------------------------------------------------------------------
        if method == "GET" and path == "/api/orders":
            rows = conn.execute(
                "SELECT * FROM orders WHERE owner_key = ? ORDER BY id DESC",
                (owner_key,),
            ).fetchall()
            return 200, {"orders": [_serialize_order(conn, r) for r in rows]}, cookies_out

        if method == "POST" and path == "/api/orders":
            pay_method = str(payload.get("payment_method") or "COD").upper()
            if pay_method not in ("UPI", "COD", "CARD", "NETBANKING"):
                raise ApiError(400, "Unsupported payment method.")

            coupon_code = str(payload.get("coupon_code") or "").strip()
            cart_summary = _build_cart_summary(
                conn,
                owner_key,
                coupon_code=coupon_code,
                payment_method=pay_method,
                strict_coupon=bool(coupon_code),
            )
            if not cart_summary["items"]:
                raise ApiError(400, "Your bag is empty. Add products before checking out.")

            # Resolve or validate address
            address_id = payload.get("address_id")
            if address_id:
                addr_row = conn.execute(
                    "SELECT * FROM addresses WHERE id = ? AND owner_key = ?",
                    (_require_int(address_id, "address_id", minimum=1), owner_key),
                ).fetchone()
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

            # Verify stock for every item before committing
            cart_db_items = conn.execute(
                """
                SELECT c.*, p.seller_id, p.title, p.code, p.stock, p.is_active
                FROM cart_items c
                JOIN products p ON p.id = c.product_id
                WHERE c.owner_key = ?
                """,
                (owner_key,),
            ).fetchall()

            for it in cart_db_items:
                if not it["is_active"]:
                    raise ApiError(400, f"'{it['title']}' is no longer available.")
                if int(it["stock"]) < int(it["quantity"]):
                    raise ApiError(400, f"Insufficient stock for '{it['title']}' (only {it['stock']} left).")

            resell_mode = bool(payload.get("is_resell")) or cart_summary["resell_margin_total"] > 0
            extra_margin = _require_int(payload.get("extra_resell_margin", 0), "extra_resell_margin", minimum=0, maximum=10000)
            total_margin = cart_summary["resell_margin_total"] + extra_margin

            if pay_method == "UPI":
                missing_sellers = [p["shop_name"] for p in cart_summary.get("upi_payments", []) if not p.get("available")]
                if missing_sellers or not cart_summary.get("upi_payment"):
                    names = ", ".join(missing_sellers) or "Seller"
                    raise ApiError(400, f"Online UPI is unavailable until {names} sets a UPI ID in Supplier Studio. Please select COD or Card.")

            order_num = f"TD-{100000 + secrets.randbelow(900000)}"
            now_iso = utc_iso()
            pin_first = shipping_addr["pincode"][0]
            _, eta_days = PINCODE_REGIONS.get(pin_first, ("India", 4))
            est_date = (datetime.now(timezone.utc) + timedelta(days=eta_days)).strftime("%a, %d %b %Y")
            payment_status = "Pending UPI" if pay_method == "UPI" else ("Pending COD" if pay_method == "COD" else "Paid")

            tracking_steps = [
                {"step": "Placed", "time": now_iso, "note": "Order placed & confirmed"},
            ]

            cur = conn.execute(
                """
                INSERT INTO orders (
                    order_number, owner_key, user_id, customer_name, customer_phone,
                    shipping_address_json, payment_method, payment_status, coupon_code,
                    subtotal, product_discount, return_type_discount, coupon_discount,
                    upi_discount, delivery_fee, is_resell, resell_margin_total,
                    total_payable, status, tracking_steps_json, estimated_delivery, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Placed', ?, ?, ?)
                """,
                (
                    order_num,
                    owner_key,
                    user["id"] if user else None,
                    shipping_addr["full_name"],
                    shipping_addr["phone"],
                    json.dumps(shipping_addr),
                    pay_method,
                    payment_status,
                    cart_summary["coupon_code"],
                    cart_summary["subtotal"],
                    cart_summary["product_discount"],
                    cart_summary["return_type_discount"],
                    cart_summary["coupon_discount"],
                    cart_summary["upi_discount"],
                    cart_summary["delivery_fee"],
                    1 if resell_mode else 0,
                    total_margin,
                    cart_summary["total_payable"],
                    json.dumps(tracking_steps),
                    est_date,
                    now_iso,
                ),
            )
            order_id = int(cur.lastrowid)

            seller_by_prod = {int(r["product_id"]): int(r["seller_id"]) for r in cart_db_items}
            for item in cart_summary["items"]:
                conn.execute(
                    """
                    INSERT INTO order_items (
                        order_id, product_id, seller_id, product_title, product_code,
                        product_image, size, color, return_type, quantity,
                        unit_price, unit_mrp, unit_effective_price, unit_resell_margin,
                        line_total, item_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Placed')
                    """,
                    (
                        order_id,
                        item["product_id"],
                        seller_by_prod[item["product_id"]],
                        item["title"],
                        item["code"],
                        item["image"],
                        item["size"],
                        item["color"],
                        item["return_type"],
                        item["quantity"],
                        item["unit_price"],
                        item["unit_mrp"],
                        item["unit_effective_price"],
                        item["resell_margin"],
                        item["line_total"],
                    ),
                )
                conn.execute(
                    "UPDATE products SET stock = stock - ? WHERE id = ?",
                    (item["quantity"], item["product_id"]),
                )

            conn.execute("DELETE FROM cart_items WHERE owner_key = ?", (owner_key,))
            cookies_out.append((CART_COOKIE, encode_cart_cookie(owner_key, [])))
            order_row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            return 201, {"order": _serialize_order(conn, order_row)}, cookies_out

        order_detail_match = re.fullmatch(r"/api/orders/(\d+)", path)
        if method == "GET" and order_detail_match:
            oid = int(order_detail_match.group(1))
            row = conn.execute("SELECT * FROM orders WHERE id = ? AND owner_key = ?", (oid, owner_key)).fetchone()
            if not row:
                raise ApiError(404, "Order not found.")
            return 200, {"order": _serialize_order(conn, row)}, cookies_out

        order_cancel_match = re.fullmatch(r"/api/orders/(\d+)/cancel", path)
        if method == "POST" and order_cancel_match:
            oid = int(order_cancel_match.group(1))
            row = conn.execute("SELECT * FROM orders WHERE id = ? AND owner_key = ?", (oid, owner_key)).fetchone()
            if not row:
                raise ApiError(404, "Order not found.")
            if row["status"] in ("Shipped", "Delivered", "Cancelled"):
                raise ApiError(400, f"Order cannot be cancelled once it is {row['status']}.")

            items = conn.execute("SELECT product_id, quantity FROM order_items WHERE order_id = ?", (oid,)).fetchall()
            for it in items:
                conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (it["quantity"], it["product_id"]))

            tracking = _json_loads(row["tracking_steps_json"], [])
            tracking.append({"step": "Cancelled", "time": utc_iso(), "note": "Cancelled by customer"})
            conn.execute(
                "UPDATE orders SET status = 'Cancelled', tracking_steps_json = ? WHERE id = ?",
                (json.dumps(tracking), oid),
            )
            conn.execute("UPDATE order_items SET item_status = 'Cancelled' WHERE order_id = ?", (oid,))
            updated = conn.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
            return 200, {"order": _serialize_order(conn, updated)}, cookies_out

        order_confirm_match = re.fullmatch(r"/api/orders/(\d+)/confirm-payment", path)
        if method == "POST" and order_confirm_match:
            oid = int(order_confirm_match.group(1))
            row = conn.execute("SELECT * FROM orders WHERE id = ? AND owner_key = ?", (oid, owner_key)).fetchone()
            if not row:
                raise ApiError(404, "Order not found.")
            if row["status"] == "Cancelled":
                raise ApiError(400, "Cancelled order cannot be paid.")
            tracking = _json_loads(row["tracking_steps_json"], [])
            if row["payment_status"] != "Paid":
                tracking.append({"step": row["status"], "time": utc_iso(), "note": "UPI payment confirmed by customer"})
            conn.execute(
                "UPDATE orders SET payment_status = 'Paid', tracking_steps_json = ? WHERE id = ?",
                (json.dumps(tracking), oid),
            )
            updated = conn.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
            return 200, {"order": _serialize_order(conn, updated)}, cookies_out

        # ------------------------------------------------------------------
        # Supplier Hub
        # ------------------------------------------------------------------
        if path.startswith("/api/supplier/"):
            if not user:
                raise ApiError(401, "Sign in with a supplier account to manage catalog & orders.")
            if user["role"] != "supplier":
                raise ApiError(403, "Supplier access required. Activate Supplier Hub in your account.")

            if method == "GET" and path == "/api/supplier/dashboard":
                prod_rows = conn.execute(
                    """
                    SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                    FROM products p
                    JOIN users u ON u.id = p.seller_id
                    WHERE p.seller_id = ?
                    ORDER BY p.id DESC
                    """,
                    (user["id"],),
                ).fetchall()
                products = [_serialize_product(r) for r in prod_rows]

                order_rows = conn.execute(
                    """
                    SELECT oi.*, o.order_number, o.customer_name, o.customer_phone,
                           o.shipping_address_json, o.payment_method, o.created_at
                    FROM order_items oi
                    JOIN orders o ON o.id = oi.order_id
                    WHERE oi.seller_id = ?
                    ORDER BY oi.id DESC
                    """,
                    (user["id"],),
                ).fetchall()

                seller_orders = [
                    {
                        "id": int(r["id"]),
                        "order_id": int(r["order_id"]),
                        "order_number": r["order_number"],
                        "product_id": int(r["product_id"]),
                        "product_title": r["product_title"],
                        "product_code": r["product_code"],
                        "product_image": r["product_image"],
                        "size": r["size"],
                        "color": r["color"],
                        "quantity": int(r["quantity"]),
                        "line_total": int(r["line_total"]),
                        "item_status": r["item_status"],
                        "customer_name": r["customer_name"],
                        "payment_method": r["payment_method"],
                        "shipping_city": _json_loads(r["shipping_address_json"], {}).get("city", ""),
                        "created_at": r["created_at"],
                    }
                    for r in order_rows
                ]

                revenue = sum(
                    it["line_total"] for it in seller_orders if it["item_status"] != "Cancelled"
                )
                pending = sum(
                    1 for it in seller_orders if it["item_status"] in ("Placed", "Packed", "Shipped")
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
                        },
                        "seller": user,
                        "upi_preview_qr": upi_preview_qr,
                        "products": products,
                        "orders": seller_orders,
                    },
                    cookies_out,
                )

            if method == "PATCH" and path == "/api/supplier/profile":
                upi_id = _validate_upi_id(payload.get("upi_id"), required=False)
                shop_name = _clean_str(payload.get("shop_name", user["shop_name"] or user["name"]), "Shop name", max_len=80)
                shop_city = _clean_str(payload.get("shop_city", user["shop_city"] or "Surat, Gujarat"), "City", max_len=80)
                conn.execute(
                    "UPDATE users SET upi_id = ?, shop_name = ?, shop_city = ? WHERE id = ?",
                    (upi_id, shop_name, shop_city, user["id"]),
                )
                updated_user = serialize_user(conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())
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

                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                safe_name = f"prod-{user['id']}-{secrets.token_hex(6)}{ext}"
                (UPLOAD_DIR / safe_name).write_bytes(raw_bytes)
                return 201, {"url": f"/static/uploads/{safe_name}"}, cookies_out

            if method == "POST" and path == "/api/supplier/products":
                title = _clean_str(payload.get("title"), "Product title", max_len=140)
                category_slug = _clean_str(payload.get("category_slug"), "Category", max_len=60)
                if not conn.execute("SELECT 1 FROM categories WHERE slug = ?", (category_slug,)).fetchone():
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

                images = payload.get("images")
                if isinstance(images, str):
                    images = [images.strip()] if images.strip() else []
                if not isinstance(images, list) or not images:
                    images = ["/api/placeholder/product-default.svg"]

                code = f"TD-{2000 + secrets.randbelow(7999)}"
                while conn.execute("SELECT 1 FROM products WHERE code = ?", (code,)).fetchone():
                    code = f"TD-{2000 + secrets.randbelow(7999)}"

                cur = conn.execute(
                    """
                    INSERT INTO products (
                        code, seller_id, title, category_slug, subcategory, description,
                        price, mrp, wrong_defect_discount, rating, rating_count, review_count,
                        stock, sizes_json, colors_json, fabric, brand, images_json,
                        free_delivery, cod_available, m_trusted, dispatch_days, country_of_origin,
                        is_active, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 4.5, 1, 0, ?, ?, ?, ?, ?, ?, 1, 1, 1, 2, 'India', 1, ?)
                    """,
                    (
                        code,
                        user["id"],
                        title,
                        category_slug,
                        subcategory,
                        description,
                        price,
                        mrp,
                        defect_disc,
                        stock,
                        json.dumps(sizes),
                        json.dumps(colors),
                        fabric,
                        brand,
                        json.dumps(images),
                        utc_iso(),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                    FROM products p JOIN users u ON u.id = p.seller_id WHERE p.id = ?
                    """,
                    (cur.lastrowid,),
                ).fetchone()
                return 201, {"product": _serialize_product(row)}, cookies_out

            sup_prod_match = re.fullmatch(r"/api/supplier/products/(\d+)", path)
            if method == "PATCH" and sup_prod_match:
                pid = int(sup_prod_match.group(1))
                existing = conn.execute(
                    "SELECT * FROM products WHERE id = ? AND seller_id = ?",
                    (pid, user["id"]),
                ).fetchone()
                if not existing:
                    raise ApiError(404, "Product not found in your catalog.")

                title = _clean_str(payload.get("title", existing["title"]), "Product title", max_len=140)
                category_slug = _clean_str(payload.get("category_slug", existing["category_slug"]), "Category", max_len=60)
                if not conn.execute("SELECT 1 FROM categories WHERE slug = ?", (category_slug,)).fetchone():
                    raise ApiError(400, "Selected category does not exist.")
                subcategory = _clean_str(payload.get("subcategory", existing["subcategory"]), "Subcategory", max_len=60)
                price = _require_int(payload.get("price", existing["price"]), "Price", minimum=49, maximum=250000)
                mrp = _require_int(payload.get("mrp", existing["mrp"]), "MRP", minimum=price, maximum=500000)
                stock = _require_int(payload.get("stock", existing["stock"]), "Stock", minimum=0, maximum=10000)
                is_active = 1 if payload.get("is_active", bool(existing["is_active"])) else 0

                conn.execute(
                    "UPDATE products SET title = ?, category_slug = ?, subcategory = ?, price = ?, mrp = ?, stock = ?, is_active = ? WHERE id = ?",
                    (title, category_slug, subcategory, price, mrp, stock, is_active, pid),
                )
                updated = conn.execute(
                    """
                    SELECT p.*, u.name AS seller_name, u.shop_name, u.shop_city, u.shop_rating, u.shop_followers
                    FROM products p JOIN users u ON u.id = p.seller_id WHERE p.id = ?
                    """,
                    (pid,),
                ).fetchone()
                return 200, {"product": _serialize_product(updated)}, cookies_out

            if method == "DELETE" and sup_prod_match:
                pid = int(sup_prod_match.group(1))
                existing = conn.execute(
                    "SELECT id FROM products WHERE id = ? AND seller_id = ?",
                    (pid, user["id"]),
                ).fetchone()
                if not existing:
                    raise ApiError(404, "Product not found in your catalog.")

                has_orders = conn.execute("SELECT 1 FROM order_items WHERE product_id = ? LIMIT 1", (pid,)).fetchone()
                if has_orders:
                    conn.execute("UPDATE products SET is_active = 0 WHERE id = ?", (pid,))
                    return 200, {"archived": True, "deleted": False}, cookies_out
                conn.execute("DELETE FROM products WHERE id = ?", (pid,))
                return 200, {"archived": False, "deleted": True}, cookies_out

            sup_order_match = re.fullmatch(r"/api/supplier/orders/(\d+)/status", path)
            if method == "PATCH" and sup_order_match:
                item_id = int(sup_order_match.group(1))
                item = conn.execute(
                    """
                    SELECT oi.*, o.status AS order_status, o.tracking_steps_json
                    FROM order_items oi
                    JOIN orders o ON o.id = oi.order_id
                    WHERE oi.id = ? AND oi.seller_id = ?
                    """,
                    (item_id, user["id"]),
                ).fetchone()
                if not item:
                    raise ApiError(404, "Order item not found for this supplier.")
                if item["item_status"] == "Cancelled":
                    raise ApiError(400, "Cannot update a cancelled order item.")

                new_status = str(payload.get("status") or "").strip()
                if new_status not in ORDER_STATUS_FLOW:
                    raise ApiError(400, f"Status must be one of: {', '.join(ORDER_STATUS_FLOW)}.")

                conn.execute("UPDATE order_items SET item_status = ? WHERE id = ?", (new_status, item_id))
                tracking = _json_loads(item["tracking_steps_json"], [])
                if not any(t.get("step") == new_status for t in tracking):
                    note_map = {
                        "Placed": "Order placed & confirmed",
                        "Packed": f"Packed by {user['shop_name'] or user['name']}",
                        "Shipped": "Dispatched via TANVIR DRESSES Express",
                        "Delivered": "Delivered to customer",
                    }
                    tracking.append({"step": new_status, "time": utc_iso(), "note": note_map[new_status]})

                pay_status_sql = ", payment_status = 'Paid'" if new_status == "Delivered" else ""
                conn.execute(
                    f"UPDATE orders SET status = ?, tracking_steps_json = ?{pay_status_sql} WHERE id = ?",
                    (new_status, json.dumps(tracking), item["order_id"]),
                )
                return 200, {"item_status": new_status, "order_id": int(item["order_id"])}, cookies_out

        raise ApiError(404, f"Endpoint not found: {method} {path}")
