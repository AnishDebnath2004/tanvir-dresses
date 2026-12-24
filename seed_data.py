"""Idempotent catalog, user, review, and demo order seed data."""

from __future__ import annotations

import json
from pathlib import Path

from auth import hash_password, utc_iso
from db import db_session, init_db

DEMO_PASSWORD = "Demo@123"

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


def _seed_products(supplier_ids: dict[str, int]) -> list[dict]:
    radha = supplier_ids["supplier@tanvirdresses.demo"]
    urban = supplier_ids["urban@tanvirdresses.demo"]
    craft = supplier_ids["craft@tanvirdresses.demo"]

    return [
        {
            "code": "TD-1001",
            "seller_id": radha,
            "title": "Aaradhya Festive Magenta Banarasi Zari Silk Saree With Unstitched Blouse",
            "category_slug": "women-ethnic",
            "subcategory": "Sarees",
            "description": (
                "Rich woven Banarasi silk-blend saree featuring intricate gold zari floral butis, "
                "grand pallu border, and a matching 0.8m unstitched magenta blouse piece. "
                "Ideal for weddings, pujas, and festive occasions."
            ),
            "price": 549,
            "mrp": 1499,
            "wrong_defect_discount": 30,
            "stock": 48,
            "sizes": ["Free Size"],
            "colors": ["Magenta", "Royal Maroon", "Peacock Green"],
            "fabric": "Banarasi Art Silk (5.5m Saree + 0.8m Blouse)",
            "brand": "Radha Silk Looms",
            "images": ["/api/placeholder/saree-banarasi.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1002",
            "seller_id": radha,
            "title": "Noor Pastel Teal Embroidered Cotton Anarkali Kurti Set With Dupatta",
            "category_slug": "women-ethnic",
            "subcategory": "Kurta Sets",
            "description": (
                "Breathable flared Anarkali kurti crafted in soft cambric cotton with delicate "
                "yoke thread-work, matching palazzo pants, and a lightweight chiffon dupatta."
            ),
            "price": 479,
            "mrp": 1199,
            "wrong_defect_discount": 25,
            "stock": 62,
            "sizes": ["S", "M", "L", "XL", "XXL"],
            "colors": ["Pastel Teal", "Blush Pink", "Ivory"],
            "fabric": "100% Cambric Cotton",
            "brand": "Noor Ethnic",
            "images": ["/api/placeholder/kurti-anarkali.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1003",
            "seller_id": urban,
            "title": "UrbanThread Men Olive Slim-Fit Cotton Linen Casual Shirt",
            "category_slug": "men",
            "subcategory": "Casual Shirts",
            "description": (
                "Pre-washed cotton-linen casual shirt with spread collar, rolled-cuff button tabs, "
                "and tailored slim fit suited for office, college, or weekend wear."
            ),
            "price": 389,
            "mrp": 999,
            "wrong_defect_discount": 20,
            "stock": 75,
            "sizes": ["M", "L", "XL", "XXL"],
            "colors": ["Olive Green", "Classic White", "Steel Blue"],
            "fabric": "70% Cotton, 30% Linen",
            "brand": "UrbanThread",
            "images": ["/api/placeholder/mens-shirt.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1009",
            "seller_id": radha,
            "title": "LittleRoyals Festive Yellow Embroidered Kids Silk Kurta & Pajama Set",
            "category_slug": "kids",
            "subcategory": "Boys Ethnic",
            "description": (
                "Soft breathable art-silk kurta with subtle golden gotta-patti collar detailing and "
                "elasticated cotton-silk pajama for comfortable all-day festive celebrations."
            ),
            "price": 329,
            "mrp": 899,
            "wrong_defect_discount": 20,
            "stock": 45,
            "sizes": ["2-3 Yrs", "4-5 Yrs", "6-7 Yrs", "8-9 Yrs"],
            "colors": ["Marigold Yellow", "Royal Blue"],
            "fabric": "Soft Art Silk Blend",
            "brand": "LittleRoyals",
            "images": ["/api/placeholder/kids-ethnic.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1012",
            "seller_id": urban,
            "title": "UrbanThread Men Navy & White Colorblock Cotton Pique Polo T-Shirt",
            "category_slug": "men",
            "subcategory": "T-Shirts & Polos",
            "description": (
                "220 GSM breathable honey-comb cotton pique polo with contrast collar tipping, "
                "ribbed sleeve cuffs, and fade-resistant dye."
            ),
            "price": 299,
            "mrp": 799,
            "wrong_defect_discount": 20,
            "stock": 80,
            "sizes": ["S", "M", "L", "XL", "XXL"],
            "colors": ["Navy White", "Charcoal", "Burgundy"],
            "fabric": "100% Cotton Pique (220 GSM)",
            "brand": "UrbanThread",
            "images": ["/api/placeholder/mens-polo.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1013",
            "seller_id": radha,
            "title": "RoseBloom Dusty Pink Floral Georgette Wrap Midi Western Dress",
            "category_slug": "women-western",
            "subcategory": "Dresses",
            "description": (
                "Flowy V-neck wrap midi dress with soft crepe inner lining, tie-waist belt, and "
                "flutter sleeves—tailored for brunches, vacations, and evening outings."
            ),
            "price": 429,
            "mrp": 1299,
            "wrong_defect_discount": 25,
            "stock": 52,
            "sizes": ["XS", "S", "M", "L", "XL"],
            "colors": ["Dusty Pink", "Emerald Floral"],
            "fabric": "Poly Georgette with Crepe Lining",
            "brand": "RoseBloom",
            "images": ["/api/placeholder/western-dress.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1015",
            "seller_id": urban,
            "title": "DenimCraft Men Dark Indigo Stretch Slim-Fit Cotton Jeans",
            "category_slug": "men",
            "subcategory": "Jeans & Trousers",
            "description": (
                "Comfortable 2% elastane stretch denim jeans in deep indigo enzyme wash with "
                "reinforced copper rivets, YKK zip fly, and clean 5-pocket styling."
            ),
            "price": 529,
            "mrp": 1499,
            "wrong_defect_discount": 30,
            "stock": 60,
            "sizes": ["28", "30", "32", "34", "36"],
            "colors": ["Dark Indigo", "Charcoal Wash"],
            "fabric": "98% Cotton, 2% Elastane Denim",
            "brand": "DenimCraft",
            "images": ["/api/placeholder/denim-jeans.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
        {
            "code": "TD-1017",
            "seller_id": radha,
            "title": "Shantipur Sky-Blue Silver Zari Handloom Pure Cotton Tant Saree",
            "category_slug": "women-ethnic",
            "subcategory": "Sarees",
            "description": (
                "Featherlight authentic handloom Bengal cotton Tant saree woven in crisp sky blue "
                "with temple silver-zari borders for breathable summer & office elegance."
            ),
            "price": 449,
            "mrp": 1099,
            "wrong_defect_discount": 25,
            "stock": 40,
            "sizes": ["Free Size"],
            "colors": ["Sky Blue", "Mint Green"],
            "fabric": "100% Handloom Pure Cotton",
            "brand": "Radha Silk Looms",
            "images": ["/api/placeholder/cotton-saree.svg"],
            "m_trusted": 1,
            "dispatch_days": 2,
        },
    ]


SEED_REVIEWS = [
    ("TD-1001", "Priya Deshmukh", 5, "Gorgeous zari work for the price!", "Wore this to my cousin's sangeet and got so many compliments. The magenta shine and gold border look truly premium.", 14),
    ("TD-1001", "Sneha Kulkarni", 4, "Soft drape and authentic colour", "Fabric feels light and drapes neatly. Unstitched blouse length was generous too.", 6),
    ("TD-1002", "Ritika Verma", 5, "Super comfortable cotton kurti set", "Pure breathable cotton, embroidery looks very neat even after two gentle washes.", 11),
    ("TD-1003", "Rohan Mehta", 4, "Great office & casual shirt", "Nice cotton-linen texture, fits true to size L. Olive shade matches the photo.", 5),
    ("TD-1013", "Aishwarya Nair", 4, "Flattering wrap silhouette", "Has soft lining underneath so it's not sheer at all. Great summer dress!", 4),
]


def seed_database(db_path: str | Path | None = None) -> None:
    """Populate initial demo users, categories, products, reviews, and sample order."""
    init_db(db_path)
    now = utc_iso()
    pw_hash = hash_password(DEMO_PASSWORD)

    with db_session(db_path) as conn:
        # Migrate any legacy removed static category/product image paths in existing DBs.
        cat_img_map = {
            "women-ethnic": "/api/placeholder/women-ethnic.svg",
            "women-western": "/api/placeholder/women-western.svg",
            "men": "/api/placeholder/men.svg",
            "kids": "/api/placeholder/kids.svg",
        }
        legacy_img_map = {
            "/static/images/saree-banarasi.jpg": "/api/placeholder/saree-banarasi.svg",
            "/static/images/western-dress.svg": "/api/placeholder/western-dress.svg",
            "/static/images/mens-shirt.jpg": "/api/placeholder/mens-shirt.svg",
            "/static/images/kids-ethnic.jpg": "/api/placeholder/kids-ethnic.svg",
            "/static/images/kurti-anarkali.jpg": "/api/placeholder/kurti-anarkali.svg",
            "/static/images/mens-polo.jpg": "/api/placeholder/mens-polo.svg",
            "/static/images/denim-jeans.svg": "/api/placeholder/denim-jeans.svg",
            "/static/images/cotton-saree.svg": "/api/placeholder/cotton-saree.svg",
        }
        for slug, new_img in cat_img_map.items():
            conn.execute(
                "UPDATE categories SET image = ? WHERE slug = ? AND image LIKE '/static/images/%'",
                (new_img, slug),
            )
        for old_img, new_img in legacy_img_map.items():
            conn.execute(
                "UPDATE products SET images_json = replace(images_json, ?, ?) WHERE images_json LIKE ?",
                (old_img, new_img, f"%{old_img}%"),
            )
            conn.execute(
                "UPDATE order_items SET product_image = ? WHERE product_image = ?",
                (new_img, old_img),
            )

        existing_cats = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        existing_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if existing_cats > 0 and existing_users > 0:
            return

        users_to_seed = [
            ("Ananya Sharma", "buyer@tanvirdresses.demo", "9876543210", "buyer", "", "Bengaluru, Karnataka", "", 4.4, 0),
            ("Meera Patel", "supplier@tanvirdresses.demo", "9825011223", "supplier", "Radha Silk Looms", "Surat, Gujarat", "radhasilk@okicici", 4.6, 1840),
            ("Arjun Nair", "urban@tanvirdresses.demo", "9845099887", "supplier", "UrbanThread Studio", "Bengaluru, Karnataka", "urbanthread@okhdfcbank", 4.4, 920),
            ("Kavita Rathore", "craft@tanvirdresses.demo", "9829044556", "supplier", "Kala & Craft Retail", "Jaipur, Rajasthan", "kalacraft@oksbi", 4.5, 1310),
        ]

        for name, email, phone, role, shop_name, shop_city, upi_id, shop_rating, shop_followers in users_to_seed:
            conn.execute(
                """
                INSERT OR IGNORE INTO users
                    (name, email, phone, password_hash, role, shop_name, shop_city, upi_id, shop_rating, shop_followers, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, email, phone, pw_hash, role, shop_name, shop_city, upi_id, shop_rating, shop_followers, now),
            )

        user_rows = conn.execute("SELECT id, email FROM users").fetchall()
        email_to_id = {row["email"]: row["id"] for row in user_rows}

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

        for prod in _seed_products(email_to_id):
            conn.execute(
                """
                INSERT OR IGNORE INTO products (
                    code, seller_id, title, category_slug, subcategory, description,
                    price, mrp, wrong_defect_discount, rating, rating_count, review_count,
                    stock, sizes_json, colors_json, fabric, brand, images_json,
                    free_delivery, cod_available, m_trusted, dispatch_days, country_of_origin,
                    is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, 'India', 1, ?)
                """,
                (
                    prod["code"],
                    prod["seller_id"],
                    prod["title"],
                    prod["category_slug"],
                    prod["subcategory"],
                    prod["description"],
                    prod["price"],
                    prod["mrp"],
                    prod["wrong_defect_discount"],
                    4.3,
                    24,
                    0,
                    prod["stock"],
                    json.dumps(prod["sizes"]),
                    json.dumps(prod["colors"]),
                    prod["fabric"],
                    prod["brand"],
                    json.dumps(prod["images"]),
                    prod["m_trusted"],
                    prod["dispatch_days"],
                    now,
                ),
            )

        code_to_prod = {
            row["code"]: row
            for row in conn.execute("SELECT id, code, seller_id, title, price, mrp, images_json FROM products").fetchall()
        }

        if conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0:
            for code, reviewer_name, rating, title, comment, helpful in SEED_REVIEWS:
                prod = code_to_prod.get(code)
                if not prod:
                    continue
                conn.execute(
                    """
                    INSERT INTO reviews (product_id, user_id, reviewer_name, rating, title, comment, verified_purchase, helpful_count, created_at)
                    VALUES (?, NULL, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (prod["id"], reviewer_name, rating, title, comment, helpful, now),
                )

            # Sync product aggregate stats
            for prod_id in {p["id"] for p in code_to_prod.values()}:
                agg = conn.execute(
                    "SELECT COUNT(*) AS cnt, AVG(rating) AS avg_r FROM reviews WHERE product_id = ?",
                    (prod_id,),
                ).fetchone()
                cnt = int(agg["cnt"] or 0)
                if cnt > 0:
                    avg_rating = round(float(agg["avg_r"]), 1)
                    conn.execute(
                        "UPDATE products SET rating = ?, rating_count = ?, review_count = ? WHERE id = ?",
                        (avg_rating, cnt * 18 + 12, cnt, prod_id),
                    )
                else:
                    # Give unreviewed products varied realistic ratings
                    base_rating = round(4.0 + ((prod_id % 5) * 0.1), 1)
                    conn.execute(
                        "UPDATE products SET rating = ?, rating_count = ? WHERE id = ?",
                        (base_rating, 35 + prod_id * 11, prod_id),
                    )

        # Seed default address & sample delivered order for Demo Buyer
        buyer_id = email_to_id.get("buyer@tanvirdresses.demo")
        if buyer_id:
            buyer_owner = f"user:{buyer_id}"
            if conn.execute("SELECT COUNT(*) FROM addresses WHERE owner_key = ?", (buyer_owner,)).fetchone()[0] == 0:
                conn.execute(
                    """
                    INSERT INTO addresses (
                        owner_key, full_name, phone, house, street, landmark,
                        pincode, city, state, address_type, is_default, created_at
                    ) VALUES (?, 'Ananya Sharma', '9876543210', 'Flat 402, Lotus Residency',
                              '12th Main Road, Indiranagar', 'Near Metro Pillar 44',
                              '560038', 'Bengaluru', 'Karnataka', 'Home', 1, ?)
                    """,
                    (buyer_owner, now),
                )

            if conn.execute("SELECT COUNT(*) FROM orders WHERE owner_key = ?", (buyer_owner,)).fetchone()[0] == 0:
                sample_prod = code_to_prod.get("TD-1002")
                if sample_prod:
                    img = json.loads(sample_prod["images_json"])[0]
                    tracking = [
                        {"step": "Placed", "time": now, "note": "Order confirmed"},
                        {"step": "Packed", "time": now, "note": "Packed by Radha Silk Looms"},
                        {"step": "Shipped", "time": now, "note": "Dispatched via TANVIR DRESSES Express"},
                        {"step": "Delivered", "time": now, "note": "Delivered to Indiranagar, Bengaluru"},
                    ]
                    shipping_addr = {
                        "full_name": "Ananya Sharma",
                        "phone": "9876543210",
                        "house": "Flat 402, Lotus Residency",
                        "street": "12th Main Road, Indiranagar",
                        "landmark": "Near Metro Pillar 44",
                        "pincode": "560038",
                        "city": "Bengaluru",
                        "state": "Karnataka",
                        "address_type": "Home",
                    }
                    cur = conn.execute(
                        """
                        INSERT INTO orders (
                            order_number, owner_key, user_id, customer_name, customer_phone,
                            shipping_address_json, payment_method, payment_status, coupon_code,
                            subtotal, product_discount, return_type_discount, coupon_discount,
                            upi_discount, delivery_fee, is_resell, resell_margin_total,
                            total_payable, status, tracking_steps_json, estimated_delivery, created_at
                        ) VALUES (
                            'TD-842190', ?, ?, 'Ananya Sharma', '9876543210',
                            ?, 'UPI', 'Paid', '',
                            1199, 720, 0, 0,
                            20, 0, 0, 0,
                            459, 'Delivered', ?, 'Delivered', ?
                        )
                        """,
                        (buyer_owner, buyer_id, json.dumps(shipping_addr), json.dumps(tracking), now),
                    )
                    conn.execute(
                        """
                        INSERT INTO order_items (
                            order_id, product_id, seller_id, product_title, product_code,
                            product_image, size, color, return_type, quantity,
                            unit_price, unit_mrp, unit_effective_price, unit_resell_margin,
                            line_total, item_status
                        ) VALUES (?, ?, ?, ?, ?, ?, 'M', 'Pastel Teal', 'all', 1, 479, 1199, 479, 0, 479, 'Delivered')
                        """,
                        (
                            cur.lastrowid,
                            sample_prod["id"],
                            sample_prod["seller_id"],
                            sample_prod["title"],
                            sample_prod["code"],
                            img,
                        ),
                    )
