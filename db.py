"""SQLite database initialization and connection helpers for TANVIR DRESSES."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent
IS_VERCEL = bool(os.environ.get("VERCEL"))
DEFAULT_DB_PATH = (
    Path(os.environ["TANVIR_DRESSES_DB"])
    if os.environ.get("TANVIR_DRESSES_DB")
    else (Path("/tmp/tanvir_dresses.db") if IS_VERCEL else BASE_DIR / "tanvir_dresses.db")
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT UNIQUE,
    phone TEXT UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'buyer',
    shop_name TEXT DEFAULT '',
    shop_city TEXT DEFAULT 'Surat, Gujarat',
    upi_id TEXT DEFAULT '',
    shop_rating REAL NOT NULL DEFAULT 4.4,
    shop_followers INTEGER NOT NULL DEFAULT 150,
    low_stock_threshold INTEGER NOT NULL DEFAULT 10,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    tagline TEXT DEFAULT '',
    subcategories_json TEXT NOT NULL,
    image TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    seller_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    category_slug TEXT NOT NULL,
    subcategory TEXT NOT NULL,
    description TEXT NOT NULL,
    price INTEGER NOT NULL,
    mrp INTEGER NOT NULL,
    wrong_defect_discount INTEGER NOT NULL DEFAULT 20,
    rating REAL NOT NULL DEFAULT 4.2,
    rating_count INTEGER NOT NULL DEFAULT 0,
    review_count INTEGER NOT NULL DEFAULT 0,
    stock INTEGER NOT NULL DEFAULT 50,
    sizes_json TEXT NOT NULL,
    colors_json TEXT NOT NULL,
    fabric TEXT DEFAULT '',
    brand TEXT DEFAULT '',
    images_json TEXT NOT NULL,
    free_delivery INTEGER NOT NULL DEFAULT 1,
    cod_available INTEGER NOT NULL DEFAULT 1,
    m_trusted INTEGER NOT NULL DEFAULT 1,
    dispatch_days INTEGER NOT NULL DEFAULT 2,
    country_of_origin TEXT NOT NULL DEFAULT 'India',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewer_name TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    title TEXT DEFAULT '',
    comment TEXT NOT NULL,
    verified_purchase INTEGER NOT NULL DEFAULT 1,
    helpful_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cart_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_key TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    size TEXT NOT NULL DEFAULT 'Free Size',
    color TEXT NOT NULL DEFAULT '',
    return_type TEXT NOT NULL DEFAULT 'all',
    quantity INTEGER NOT NULL DEFAULT 1,
    resell_margin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(owner_key, product_id, size, color, return_type)
);

CREATE TABLE IF NOT EXISTS wishlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_key TEXT NOT NULL,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    UNIQUE(owner_key, product_id)
);

CREATE TABLE IF NOT EXISTS addresses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_key TEXT NOT NULL,
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    house TEXT NOT NULL,
    street TEXT NOT NULL,
    landmark TEXT DEFAULT '',
    pincode TEXT NOT NULL,
    city TEXT NOT NULL,
    state TEXT NOT NULL,
    address_type TEXT NOT NULL DEFAULT 'Home',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT UNIQUE NOT NULL,
    owner_key TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    customer_name TEXT NOT NULL,
    customer_phone TEXT NOT NULL,
    shipping_address_json TEXT NOT NULL,
    payment_method TEXT NOT NULL,
    payment_status TEXT NOT NULL,
    coupon_code TEXT DEFAULT '',
    subtotal INTEGER NOT NULL,
    product_discount INTEGER NOT NULL,
    return_type_discount INTEGER NOT NULL,
    coupon_discount INTEGER NOT NULL,
    upi_discount INTEGER NOT NULL,
    delivery_fee INTEGER NOT NULL DEFAULT 0,
    packaging_fee REAL NOT NULL DEFAULT 0,
    is_resell INTEGER NOT NULL DEFAULT 0,
    resell_margin_total INTEGER NOT NULL DEFAULT 0,
    total_payable REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'Placed',
    tracking_steps_json TEXT NOT NULL,
    estimated_delivery TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    seller_id INTEGER NOT NULL REFERENCES users(id),
    product_title TEXT NOT NULL,
    product_code TEXT NOT NULL,
    product_image TEXT NOT NULL,
    size TEXT NOT NULL,
    color TEXT NOT NULL,
    return_type TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    unit_mrp INTEGER NOT NULL,
    unit_effective_price INTEGER NOT NULL,
    unit_resell_margin INTEGER NOT NULL DEFAULT 0,
    line_total INTEGER NOT NULL,
    item_status TEXT NOT NULL DEFAULT 'Placed'
);

CREATE TABLE IF NOT EXISTS seller_follows (
    owner_key TEXT NOT NULL,
    seller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (owner_key, seller_id)
);

CREATE TABLE IF NOT EXISTS email_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
    order_number TEXT NOT NULL DEFAULT '',
    recipient_email TEXT NOT NULL,
    event_type TEXT NOT NULL DEFAULT 'placed',
    subject TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'unconfigured',
    status TEXT NOT NULL,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    order_item_id INTEGER REFERENCES order_items(id) ON DELETE CASCADE,
    seller_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_key TEXT NOT NULL,
    request_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Requested',
    reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    exchange_size TEXT NOT NULL DEFAULT '',
    exchange_color TEXT NOT NULL DEFAULT '',
    refund_amount REAL NOT NULL DEFAULT 0,
    refund_upi_id TEXT NOT NULL DEFAULT '',
    refund_reference TEXT NOT NULL DEFAULT '',
    refund_status TEXT NOT NULL DEFAULT 'None',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_slug);
CREATE INDEX IF NOT EXISTS idx_products_active ON products(is_active);
CREATE INDEX IF NOT EXISTS idx_cart_owner ON cart_items(owner_key);
CREATE INDEX IF NOT EXISTS idx_orders_owner ON orders(owner_key);
CREATE INDEX IF NOT EXISTS idx_reviews_product ON reviews(product_id);
CREATE INDEX IF NOT EXISTS idx_email_logs_seller ON email_logs(seller_id);
CREATE INDEX IF NOT EXISTS idx_email_logs_order ON email_logs(order_id);
CREATE INDEX IF NOT EXISTS idx_order_requests_order ON order_requests(order_id);
CREATE INDEX IF NOT EXISTS idx_order_requests_seller ON order_requests(seller_id);
CREATE INDEX IF NOT EXISTS idx_order_requests_owner ON order_requests(owner_key);
"""


def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection with row access and FK enforcement."""
    target = str(db_path or DEFAULT_DB_PATH)
    conn = sqlite3.connect(target, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def db_session(
    db_path: str | Path | None = None,
    *,
    commit: bool = True,
) -> Iterator[sqlite3.Connection]:
    """Context manager that handles transaction commit/rollback and closing."""
    conn = get_connection(db_path)
    try:
        yield conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | Path | None = None) -> None:
    """Initialize all database tables and indexes idempotently."""
    target = Path(db_path or DEFAULT_DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    with db_session(target) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(SCHEMA_SQL)
        user_cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "upi_id" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN upi_id TEXT DEFAULT ''")
        if "low_stock_threshold" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN low_stock_threshold INTEGER NOT NULL DEFAULT 10")
        order_cols = {row["name"] for row in conn.execute("PRAGMA table_info(orders)").fetchall()}
        if "packaging_fee" not in order_cols:
            conn.execute("ALTER TABLE orders ADD COLUMN packaging_fee REAL NOT NULL DEFAULT 0")
