"""Idempotent category seed and legacy demo cleanup for TANVIR DRESSES."""

from __future__ import annotations

import json
from pathlib import Path

from db import db_session, init_db

SEED_CATEGORIES = [
    {
        "slug": "women-ethnic",
        "name": "Women Ethnic",
        "tagline": "Sarees, Kurtis & Festive Suits",
        "subcategories": ["Sarees", "Kurtis", "Kurta Sets", "Lehengas"],
        "image": "/api/placeholder/women-ethnic.svg",
        "sort_order": 1,
    },
    {
        "slug": "women-western",
        "name": "Women Western",
        "tagline": "Dresses, Tops & Co-ord Sets",
        "subcategories": ["Dresses", "Topwear", "Jeans & Jeggings", "Co-ord Sets"],
        "image": "/api/placeholder/women-western.svg",
        "sort_order": 2,
    },
    {
        "slug": "men",
        "name": "Men",
        "tagline": "Shirts, Polos, Denim & Kurtas",
        "subcategories": ["Casual Shirts", "T-Shirts & Polos", "Jeans & Trousers", "Ethnic Kurtas"],
        "image": "/api/placeholder/men.svg",
        "sort_order": 3,
    },
    {
        "slug": "kids",
        "name": "Kids",
        "tagline": "Festive Wear, Sets & Toys",
        "subcategories": ["Boys Ethnic", "Girls Dresses", "Infant Sets", "Toys & Games"],
        "image": "/api/placeholder/kids.svg",
        "sort_order": 4,
    },
]


def seed_database(db_path: str | Path | None = None) -> None:
    """Initialize schema, ensure core apparel categories exist, and purge legacy demo rows."""
    init_db(db_path)

    cat_img_map = {
        "women-ethnic": "/api/placeholder/women-ethnic.svg",
        "women-western": "/api/placeholder/women-western.svg",
        "men": "/api/placeholder/men.svg",
        "kids": "/api/placeholder/kids.svg",
    }

    with db_session(db_path) as conn:
        for cat in SEED_CATEGORIES:
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (slug, name, tagline, subcategories_json, image, sort_order)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    cat["slug"],
                    cat["name"],
                    cat["tagline"],
                    json.dumps(cat["subcategories"]),
                    cat["image"],
                    cat["sort_order"],
                ),
            )

        for slug, new_img in cat_img_map.items():
            conn.execute(
                "UPDATE categories SET image = ? WHERE slug = ? AND image LIKE '/static/images/%'",
                (new_img, slug),
            )

        # Remove any pre-existing *.demo accounts and their seeded catalog/order records.
        demo_rows = conn.execute("SELECT id FROM users WHERE lower(email) LIKE '%.demo'").fetchall()
        demo_ids = [int(r["id"]) for r in demo_rows]
        if demo_ids:
            placeholders = ",".join("?" for _ in demo_ids)
            owner_keys = [f"user:{uid}" for uid in demo_ids]
            owner_ph = ",".join("?" for _ in owner_keys)

            conn.execute(
                f"""
                DELETE FROM order_items
                WHERE seller_id IN ({placeholders})
                   OR order_id IN (SELECT id FROM orders WHERE user_id IN ({placeholders}) OR owner_key IN ({owner_ph}))
                """,
                [*demo_ids, *demo_ids, *owner_keys],
            )
            conn.execute(
                f"DELETE FROM orders WHERE user_id IN ({placeholders}) OR owner_key IN ({owner_ph})",
                [*demo_ids, *owner_keys],
            )
            conn.execute(
                f"""
                DELETE FROM reviews
                WHERE user_id IN ({placeholders})
                   OR product_id IN (SELECT id FROM products WHERE seller_id IN ({placeholders}))
                """,
                [*demo_ids, *demo_ids],
            )
            conn.execute(f"DELETE FROM cart_items WHERE owner_key IN ({owner_ph})", owner_keys)
            conn.execute(f"DELETE FROM wishlist_items WHERE owner_key IN ({owner_ph})", owner_keys)
            conn.execute(f"DELETE FROM addresses WHERE owner_key IN ({owner_ph})", owner_keys)
            conn.execute(
                f"DELETE FROM seller_follows WHERE seller_id IN ({placeholders}) OR owner_key IN ({owner_ph})",
                [*demo_ids, *owner_keys],
            )
            conn.execute(f"DELETE FROM sessions WHERE user_id IN ({placeholders})", demo_ids)
            conn.execute(f"DELETE FROM products WHERE seller_id IN ({placeholders})", demo_ids)
            conn.execute(f"DELETE FROM users WHERE id IN ({placeholders})", demo_ids)
