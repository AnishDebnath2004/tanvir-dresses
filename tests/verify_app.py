"""End-to-end integration test suite for the TANVIR DRESSES web application."""

from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import api_handlers
from seed_data import seed_database
from server import create_server


class HttpClient:
    """Minimal cookie-preserving JSON HTTP client for integration tests."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | bytes]:
        url = f"{self.base_url}{path}"
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=10) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return resp.status, json.loads(raw.decode("utf-8"))
                return resp.status, raw
        except urllib.error.HTTPError as err:
            try:
                raw = err.read()
                try:
                    return err.code, json.loads(raw.decode("utf-8"))
                except Exception:
                    return err.code, raw
            finally:
                err.close()


class TanvirDressesEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls._tmp_dir.name) / "test_tanvir_dresses.db"
        cls.server = create_server(host="127.0.0.1", port=0, db_path=cls.db_path)
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.created_uploads: list[Path] = []

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        for path in cls.created_uploads:
            path.unlink(missing_ok=True)
        cls._tmp_dir.cleanup()

    def _register_user(
        self,
        email: str,
        *,
        role: str = "buyer",
        name: str = "Test User",
        phone: str = "",
        shop_name: str = "",
        shop_city: str = "Surat, Gujarat",
        upi_id: str = "",
    ) -> tuple[HttpClient, dict]:
        client = HttpClient(self.base_url)
        payload = {
            "name": name,
            "email": email,
            "phone": phone,
            "password": "TestPassword123",
            "role": role,
        }
        if role == "supplier":
            payload.update({"shop_name": shop_name, "shop_city": shop_city, "upi_id": upi_id})
        status, res = client.request("POST", "/api/auth/register", payload)
        self.assertEqual(status, 201, f"Register failed: {res}")
        return client, res["user"]

    def _create_product(
        self,
        supplier: HttpClient,
        *,
        title: str,
        price: int,
        mrp: int | None = None,
        category_slug: str = "women-ethnic",
        subcategory: str = "Sarees",
        stock: int = 30,
    ) -> dict:
        status, created = supplier.request(
            "POST",
            "/api/supplier/products",
            {
                "title": title,
                "category_slug": category_slug,
                "subcategory": subcategory,
                "description": f"{title} in quality tailored fabric.",
                "price": price,
                "mrp": mrp or (price * 2),
                "wrong_defect_discount": 0,
                "stock": stock,
                "sizes": ["S", "M", "L"],
                "colors": ["Rose Maroon", "Ivory"],
            },
        )
        self.assertEqual(status, 201, f"Create product failed: {created}")
        return created["product"]

    def test_01_static_categories_and_no_demo_content(self) -> None:
        client = HttpClient(self.base_url)
        for asset in (
            "/",
            "/supplier",
            "/supplier/",
            "/static/css/styles.css",
            "/static/js/app.js",
            "/static/css/supplier.css",
            "/static/js/supplier.js",
            "/static/images/tanvir-dresses-logo.png",
            "/static/images/tanvir-dresses-icon.png",
            "/static/images/hero-banner.jpg",
        ):
            status, body = client.request("GET", asset)
            self.assertEqual(status, 200, f"Asset {asset} failed")
            self.assertTrue(len(body) > 100)

        _, html_bytes = client.request("GET", "/")
        html_text = html_bytes.decode("utf-8")
        self.assertIn("TANVIR DRESSES", html_text)
        self.assertNotIn("meesho", html_text.lower())
        self.assertNotIn("demo", html_text.lower())
        self.assertIn('href="/supplier"', html_text)

        _, sup_bytes = client.request("GET", "/supplier")
        sup_text = sup_bytes.decode("utf-8")
        self.assertIn("Supplier Studio", sup_text)
        self.assertIn("/static/js/supplier.js", sup_text)
        self.assertNotIn("/static/js/app.js", sup_text)
        self.assertNotIn("demo", sup_text.lower())

        for js_path in ("/static/js/app.js", "/static/js/supplier.js"):
            _, js_bytes = client.request("GET", js_path)
            js_text = js_bytes.decode("utf-8")
            self.assertNotIn("Demo@123", js_text)
            self.assertNotIn("tanvirdresses.demo", js_text)

        status, cats = client.request("GET", "/api/categories")
        self.assertEqual(status, 200)
        self.assertEqual(len(cats["categories"]), 4)
        for cat in cats["categories"]:
            img_status, _ = client.request("GET", cat["image"])
            self.assertEqual(img_status, 200, f"Missing category image: {cat['image']}")

        # Initial catalog starts clean with 0 seeded demo products
        status, prods = client.request("GET", "/api/products?limit=50")
        self.assertEqual(status, 200)
        self.assertEqual(prods["total"], 0)
        self.assertEqual(prods["products"], [])

    def test_02_catalog_search_filters_and_pincode(self) -> None:
        supplier, _ = self._register_user(
            "loomshop@example.com",
            role="supplier",
            name="Meera Textiles",
            shop_name="Meera Looms",
            upi_id="meeralooms@okicici",
        )
        self._create_product(supplier, title="Banarasi Festive Silk Saree", price=699, category_slug="women-ethnic", subcategory="Sarees")
        self._create_product(supplier, title="Cotton Floral Kurti", price=399, category_slug="women-ethnic", subcategory="Kurtis")
        self._create_product(supplier, title="Slim Casual Men Shirt", price=499, category_slug="men", subcategory="Casual Shirts")

        client = HttpClient(self.base_url)
        status, res = client.request("GET", "/api/products?q=Banarasi")
        self.assertEqual(status, 200)
        self.assertTrue(any("Banarasi" in p["title"] for p in res["products"]))

        status, filtered = client.request("GET", "/api/products?category=women-ethnic&sort=price_asc")
        self.assertEqual(status, 200)
        prices = [p["price"] for p in filtered["products"]]
        self.assertEqual(prices, sorted(prices))
        self.assertGreaterEqual(len(prices), 2)
        self.assertTrue(all(p["category_slug"] == "women-ethnic" for p in filtered["products"]))

        status, pin_ok = client.request("GET", "/api/pincode/560038")
        self.assertEqual(status, 200)
        self.assertTrue(pin_ok["serviceable"])
        self.assertTrue(pin_ok["cod_available"])
        self.assertIn("Bengaluru", pin_ok["region"])
        self.assertEqual(pin_ok["state"], "Karnataka")

        # Verify regional PINs never display another city's address (e.g. Kolkata/Guwahati for 7xxxxx)
        status, odisha_pin = client.request("GET", "/api/pincode/751001")
        self.assertEqual(status, 200)
        self.assertEqual(odisha_pin["state"], "Odisha")
        self.assertNotIn("Kolkata", odisha_pin["region"])
        self.assertNotIn("Guwahati", odisha_pin["region"])

        status, tripura_pin = client.request("GET", "/api/pincode/799001")
        self.assertEqual(status, 200)
        self.assertEqual(tripura_pin["state"], "Tripura")
        self.assertNotIn("Kolkata", tripura_pin["region"])

        status, wb_pin = client.request("GET", "/api/pincode/734001")
        self.assertEqual(status, 200)
        self.assertIn("West Bengal", wb_pin["region"])
        self.assertNotIn("Guwahati", wb_pin["region"])

        # Verify India Post JSON parsing picks primary delivery office & rejects unassigned PINs
        class _FakeResp:
            def __init__(self, payload: list[dict]) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        mock_hit = [
            {
                "Status": "Success",
                "PostOffice": [
                    {
                        "Name": "Siliguri Bazar",
                        "BranchType": "Sub Post Office",
                        "DeliveryStatus": "Non-Delivery",
                        "District": "Darjeeling",
                        "State": "West Bengal",
                    },
                    {
                        "Name": "Siliguri H.O",
                        "BranchType": "Head Post Office",
                        "DeliveryStatus": "Delivery",
                        "District": "Darjeeling",
                        "State": "West Bengal",
                    },
                ],
            }
        ]
        with api_handlers._PINCODE_CACHE_LOCK:
            api_handlers._PINCODE_CACHE.pop("734001", None)
            api_handlers._PINCODE_CACHE.pop("999999", None)

        with patch("api_handlers.urllib.request.urlopen", return_value=_FakeResp(mock_hit)):
            status, live_pin = client.request("GET", "/api/pincode/734001")
            self.assertEqual(status, 200)
            self.assertEqual(live_pin["source"], "india_post")
            self.assertEqual(live_pin["area"], "Siliguri H.O")
            self.assertEqual(live_pin["city"], "Darjeeling")
            self.assertEqual(live_pin["state"], "West Bengal")
            self.assertEqual(live_pin["region"], "Siliguri H.O, Darjeeling, West Bengal")

        mock_miss = [{"Message": "No records found", "Status": "Error", "PostOffice": None}]
        with patch("api_handlers.urllib.request.urlopen", return_value=_FakeResp(mock_miss)):
            status, miss_pin = client.request("GET", "/api/pincode/999999")
            self.assertEqual(status, 400)
            self.assertIn("999999", miss_pin["error"])

        with api_handlers._PINCODE_CACHE_LOCK:
            api_handlers._PINCODE_CACHE.pop("734001", None)
            api_handlers._PINCODE_CACHE.pop("999999", None)

        status, _ = client.request("GET", "/api/pincode/012345")
        self.assertEqual(status, 400)

        status, _ = client.request("GET", "/api/pincode/5600")
        self.assertEqual(status, 400)

    def test_03_guest_cart_merge_coupons_checkout_and_cancel_stock(self) -> None:
        guest = HttpClient(self.base_url)

        _, listing = guest.request("GET", "/api/products?limit=1")
        prod = listing["products"][0]
        pid = prod["id"]
        initial_stock = prod["stock"]

        # Guest adds 2 items with resell margin
        status, cart = guest.request(
            "POST",
            "/api/cart",
            {
                "product_id": pid,
                "size": prod["sizes"][0],
                "color": prod["colors"][0],
                "quantity": 2,
                "resell_margin": 100,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(cart["item_count"], 2)
        self.assertEqual(cart["resell_margin_total"], 200)

        # Guest toggles wishlist
        status, wish = guest.request("POST", "/api/wishlist/toggle", {"product_id": pid})
        self.assertEqual(status, 200)
        self.assertTrue(wish["wishlisted"])

        # Register new user and verify guest cart + wishlist merge seamlessly
        status, reg = guest.request(
            "POST",
            "/api/auth/register",
            {
                "name": "Riya Kapoor",
                "email": "riya.kapoor@example.com",
                "phone": "9811223344",
                "password": "TestPassword123",
                "role": "buyer",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(reg["user"]["role"], "buyer")

        _, me = guest.request("GET", "/api/me")
        self.assertEqual(me["cart_count"], 2)
        self.assertIn(pid, me["wishlist_ids"])

        # Apply coupon & check invalid coupon
        status, bad_cp = guest.request("POST", "/api/cart/coupon", {"coupon_code": "INVALID99"})
        self.assertEqual(status, 400)
        self.assertIn("Invalid coupon", bad_cp["error"])

        status, good_cp = guest.request("POST", "/api/cart/coupon", {"coupon_code": "TANVIR10", "payment_method": "UPI"})
        self.assertEqual(status, 200)
        self.assertGreater(good_cp["coupon_discount"], 0)
        self.assertGreater(good_cp["upi_discount"], 0)

        # Place order with inline address & UPI
        status, placed = guest.request(
            "POST",
            "/api/orders",
            {
                "payment_method": "UPI",
                "coupon_code": "TANVIR10",
                "address": {
                    "full_name": "Riya Kapoor",
                    "phone": "9811223344",
                    "house": "A-12 Park View",
                    "street": "MG Road",
                    "pincode": "400001",
                    "city": "Mumbai",
                    "state": "Maharashtra",
                },
            },
        )
        self.assertEqual(status, 201)
        order = placed["order"]
        self.assertEqual(order["status"], "Placed")
        self.assertTrue(order["is_resell"])
        self.assertEqual(order["resell_margin_total"], 200)

        # Verify stock decreased by 2
        _, after_order = guest.request("GET", f"/api/products/{pid}")
        self.assertEqual(after_order["product"]["stock"], initial_stock - 2)

        # Cancel order and verify stock is restored
        status, cancelled = guest.request("POST", f"/api/orders/{order['id']}/cancel", {})
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["order"]["status"], "Cancelled")

        _, after_cancel = guest.request("GET", f"/api/products/{pid}")
        self.assertEqual(after_cancel["product"]["stock"], initial_stock)

    def test_04_reviews_and_seller_follow(self) -> None:
        buyer, _ = self._register_user("buyer.reviews@example.com", name="Neha Verma", phone="9822334455")
        _, listing = buyer.request("GET", "/api/products?limit=1")
        prod = listing["products"][0]
        pid = prod["id"]
        sid = prod["seller_id"]

        status, rev = buyer.request(
            "POST",
            f"/api/products/{pid}/reviews",
            {
                "rating": 5,
                "title": "Crisp fabric quality",
                "comment": "Very comfortable fit for festive and casual wear.",
            },
        )
        self.assertEqual(status, 201)
        rid = rev["review"]["id"]

        status, help_res = buyer.request("POST", f"/api/reviews/{rid}/helpful", {})
        self.assertEqual(status, 200)
        self.assertEqual(help_res["helpful_count"], 1)

        status, follow1 = buyer.request("POST", f"/api/sellers/{sid}/follow", {})
        self.assertEqual(status, 200)
        self.assertTrue(follow1["following"])

    def test_05_supplier_catalog_upload_and_order_fulfillment(self) -> None:
        supplier, seller_user = self._register_user(
            "silkhouse@example.com",
            role="supplier",
            name="Kavita Patel",
            phone="9833445566",
            shop_name="Kavita Silk House",
            upi_id="kavitasilk@oksbi",
        )
        self.assertEqual(seller_user["role"], "supplier")

        # Upload a tiny SVG image via /api/supplier/upload
        svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>').decode()
        status, up = supplier.request(
            "POST",
            "/api/supplier/upload",
            {"filename": "test_item.svg", "data_url": f"data:image/svg+xml;base64,{svg_b64}"},
        )
        self.assertEqual(status, 201)
        self.assertTrue(up["url"].startswith("/static/uploads/"))
        uploaded_file = ROOT_DIR / up["url"].lstrip("/")
        self.created_uploads.append(uploaded_file)

        img_status, _ = supplier.request("GET", up["url"])
        self.assertEqual(img_status, 200)

        # Create new product
        status, created = supplier.request(
            "POST",
            "/api/supplier/products",
            {
                "title": "Organza Festive Dupatta",
                "category_slug": "women-ethnic",
                "subcategory": "Kurtis",
                "description": "Lightweight embroidered festive dupatta.",
                "price": 349,
                "mrp": 899,
                "wrong_defect_discount": 0,
                "stock": 15,
                "sizes": ["Free Size"],
                "colors": ["Rose Pink"],
                "images": [up["url"]],
            },
        )
        self.assertEqual(status, 201)
        new_pid = created["product"]["id"]

        # Edit category, subcategory, price & stock
        status, bad_cat = supplier.request(
            "PATCH",
            f"/api/supplier/products/{new_pid}",
            {"category_slug": "nonexistent-cat"},
        )
        self.assertEqual(status, 400)

        status, edited = supplier.request(
            "PATCH",
            f"/api/supplier/products/{new_pid}",
            {"category_slug": "women-western", "subcategory": "Dresses", "price": 329, "stock": 12},
        )
        self.assertEqual(status, 200)
        self.assertEqual(edited["product"]["category_slug"], "women-western")
        self.assertEqual(edited["product"]["subcategory"], "Dresses")
        self.assertEqual(edited["product"]["price"], 329)

        # Buyer places COD order on the supplier's new product
        buyer, _ = self._register_user("codbuyer@example.com", name="Pooja Nair", phone="9844556677")
        _, _ = buyer.request("POST", "/api/cart", {"product_id": new_pid, "quantity": 1})
        status, order_res = buyer.request(
            "POST",
            "/api/orders",
            {
                "payment_method": "COD",
                "address": {
                    "full_name": "Pooja Nair",
                    "phone": "9844556677",
                    "house": "22 MG Road",
                    "street": "Indiranagar",
                    "pincode": "560038",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                },
            },
        )
        self.assertEqual(status, 201)
        order_id = order_res["order"]["id"]
        order_item_id = order_res["order"]["items"][0]["id"]

        # Supplier advances order item status Placed -> Packed -> Shipped -> Delivered
        for step in ("Packed", "Shipped", "Delivered"):
            st, upd = supplier.request("PATCH", f"/api/supplier/orders/{order_item_id}/status", {"status": step})
            self.assertEqual(st, 200)
            self.assertEqual(upd["item_status"], step)

        # Buyer sees Delivered & Paid
        _, buyer_order = buyer.request("GET", f"/api/orders/{order_id}")
        self.assertEqual(buyer_order["order"]["status"], "Delivered")
        self.assertEqual(buyer_order["order"]["payment_status"], "Paid")

    def test_06_vercel_entrypoint_and_rewrite_dispatch(self) -> None:
        from http.server import BaseHTTPRequestHandler
        from api.index import handler

        self.assertTrue(issubclass(handler, BaseHTTPRequestHandler))

        client = HttpClient(self.base_url)
        status, res = client.request("GET", "/api/index?__path=/api/products&category=women-ethnic&sort=price_asc")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(res["products"]), 2)
        self.assertTrue(all(p["category_slug"] == "women-ethnic" for p in res["products"]))

        ph_status, ph_body = client.request("GET", "/api/index?__path=/api/placeholder/saree-banarasi.svg")
        self.assertEqual(ph_status, 200)
        self.assertIn(b"<svg", ph_body)

    def test_07_cross_container_cart_and_session_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_a = Path(td) / "container_a.db"
            db_b = Path(td) / "container_b.db"
            seed_database(db_a)
            seed_database(db_b)

            def _apply_cookies(jar: dict[str, str], cookies_out: list[tuple[str, str]]) -> str:
                for k, v in cookies_out:
                    if v == "":
                        jar.pop(k, None)
                    else:
                        jar[k] = v
                return "; ".join(f"{k}={v}" for k, v in jar.items())

            # Create identical product catalog ID 1 on both containers (representing shared catalog)
            for db_path in (db_a, db_b):
                st_s, _, ck_s = api_handlers.handle_api_request(
                    "POST",
                    "/api/auth/register",
                    "",
                    "",
                    {
                        "name": "Store Seller",
                        "email": "seller@example.com",
                        "password": "TestPassword123",
                        "role": "supplier",
                        "shop_name": "Store Looms",
                    },
                    db_path,
                )
                self.assertEqual(st_s, 201)
                hdr_s = "; ".join(f"{k}={v}" for k, v in ck_s if v)
                st_p, _, _ = api_handlers.handle_api_request(
                    "POST",
                    "/api/supplier/products",
                    "",
                    hdr_s,
                    {
                        "title": "Handloom Kurta",
                        "category_slug": "women-ethnic",
                        "subcategory": "Kurtis",
                        "description": "Soft handloom cotton kurta.",
                        "price": 499,
                        "mrp": 999,
                        "stock": 10,
                    },
                    db_path,
                )
                self.assertEqual(st_p, 201)

            # Seed an unrelated cart row on container B so cart item IDs differ across containers.
            api_handlers.handle_api_request("POST", "/api/cart", "", "tanvir_guest=otherguest1", {"product_id": 1, "quantity": 1}, db_b)

            jar: dict[str, str] = {}
            with patch.dict(os.environ, {"VERCEL": "1"}):
                # Register fresh buyer & add 1 item on Container A (buyer does not exist in Container B yet)
                st, reg_a, ck = api_handlers.handle_api_request(
                    "POST",
                    "/api/auth/register",
                    "",
                    "",
                    {"name": "Anika Sen", "email": "anika.cross@example.com", "password": "TestPassword123", "role": "buyer"},
                    db_a,
                )
                self.assertEqual(st, 201)
                cookie_hdr = _apply_cookies(jar, ck)

                st, cart_a, ck = api_handlers.handle_api_request(
                    "POST",
                    "/api/cart",
                    "",
                    cookie_hdr,
                    {"product_id": 1, "quantity": 1},
                    db_a,
                )
                self.assertEqual(st, 201)
                self.assertEqual(cart_a["item_count"], 1)
                item_id = cart_a["items"][0]["id"]
                cookie_hdr = _apply_cookies(jar, ck)

                # Container B materializes signed session & cart item, and handles PATCH despite ID collision
                st, me_b, ck = api_handlers.handle_api_request("GET", "/api/me", "", cookie_hdr, None, db_b)
                self.assertEqual(st, 200)
                self.assertIsNotNone(me_b["user"])
                self.assertEqual(me_b["user"]["email"], reg_a["user"]["email"])
                self.assertEqual(me_b["cart_count"], 1)
                cookie_hdr = _apply_cookies(jar, ck)

                st, patch_b, ck = api_handlers.handle_api_request(
                    "PATCH",
                    f"/api/cart/{item_id}",
                    "",
                    cookie_hdr,
                    {"quantity": 2},
                    db_b,
                )
                self.assertEqual(st, 200)
                self.assertEqual(patch_b["item_count"], 2)
                cookie_hdr = _apply_cookies(jar, ck)

                # Remove item on Container B -> updates cookie to empty cart
                st, del_b, ck = api_handlers.handle_api_request(
                    "DELETE",
                    f"/api/cart/{patch_b['items'][0]['id']}",
                    "",
                    cookie_hdr,
                    None,
                    db_b,
                )
                self.assertEqual(st, 200)
                self.assertEqual(del_b["item_count"], 0)
                self.assertEqual(del_b["items"], [])
                cookie_hdr = _apply_cookies(jar, ck)

                # Container A (with stale DB row) reconciles cleanly and stays empty for both /api/me & /api/cart
                st, me_a, _ = api_handlers.handle_api_request("GET", "/api/me", "", cookie_hdr, None, db_a)
                self.assertEqual(st, 200)
                self.assertEqual(me_a["cart_count"], 0)

                st, cart_a_after, _ = api_handlers.handle_api_request("GET", "/api/cart", "", cookie_hdr, None, db_a)
                self.assertEqual(st, 200)
                self.assertEqual(cart_a_after["item_count"], 0)
                self.assertEqual(cart_a_after["items"], [])

    def test_08_seller_upi_upload_and_buyer_upi_qr(self) -> None:
        import qr

        # Verify ISO 18004 Level M format BCH & Golay bits, finder/timing structure, and SVG generation
        expected_fmt = (0x5412, 0x5125, 0x5E7C, 0x5B4B, 0x45F9, 0x40CE, 0x4F97, 0x4AA0)
        self.assertEqual(tuple(qr._format_bch_bits(m) for m in range(8)), expected_fmt)
        self.assertEqual(qr._version_golay_bits(7), 0x07C94)

        sample_mat = qr.qr_matrix("upi://pay?pa=test@oksbi&pn=Shop&am=200.00&cu=INR")
        sz = len(sample_mat)
        self.assertGreaterEqual(sz, 25)
        self.assertTrue(sample_mat[sz - 8][8])  # Dark module
        long_mat = qr.qr_matrix("upi://pay?pa=verylongsellername@okicici&pn=Tanvir%20Dresses%20Boutique%20Collection&am=200.00&cu=INR&tn=Order%20TD-123456%20Direct%20Payment&tr=TD-123456")
        self.assertGreaterEqual(len(long_mat), 45)

        # Seller registers without UPI, uploads invalid -> 400, then valid UPI ID
        seller, reg_user = self._register_user(
            "zoya.shop@example.com",
            role="supplier",
            name="Zoya Textiles",
            phone="9812345678",
            shop_name="Zoya Ethnic House",
            shop_city="Kolkata, West Bengal",
        )
        self.assertEqual(reg_user["upi_id"], "")

        prod = self._create_product(
            seller,
            title="Daily Cotton Printed Top",
            price=200,
            mrp=399,
            category_slug="women-western",
            subcategory="Tops & Tees",
            stock=20,
        )
        prod_id = prod["id"]

        # Buyer tries UPI order before seller sets UPI ID -> cleanly rejected
        buyer = HttpClient(self.base_url)
        st, _ = buyer.request("POST", "/api/cart", {"product_id": prod_id, "quantity": 1})
        self.assertEqual(st, 201)
        st, err_ord = buyer.request(
            "POST",
            "/api/orders",
            {
                "payment_method": "UPI",
                "address": {
                    "full_name": "Asha Roy",
                    "phone": "9811122233",
                    "house": "14 Lake Road",
                    "street": "Ballygunge",
                    "pincode": "700029",
                    "city": "Kolkata",
                    "state": "West Bengal",
                },
            },
        )
        self.assertEqual(st, 400)
        self.assertIn("UPI ID", err_ord["error"])

        # Seller validates and uploads UPI ID via /api/supplier/profile
        st, bad_upi = seller.request("PATCH", "/api/supplier/profile", {"upi_id": "invalid-upi"})
        self.assertEqual(st, 400)

        st, prof = seller.request("PATCH", "/api/supplier/profile", {"upi_id": "zoyaboutique@oksbi"})
        self.assertEqual(st, 200)
        self.assertEqual(prof["user"]["upi_id"], "zoyaboutique@oksbi")
        self.assertEqual(prof["preview_qr"]["amount"], 200)
        self.assertIn("pa=zoyaboutique@oksbi", prof["preview_qr"]["upi_uri"])
        self.assertIn("am=200.00", prof["preview_qr"]["upi_uri"])

        st, dash = seller.request("GET", "/api/supplier/dashboard")
        self.assertEqual(st, 200)
        self.assertEqual(dash["seller"]["upi_id"], "zoyaboutique@oksbi")
        self.assertTrue(dash["upi_preview_qr"]["qr_data_uri"].startswith("data:image/svg+xml;base64,"))

        # Buyer refreshes UPI cart & sees QR locked to seller UPI ID + exact payable amount
        st, upi_cart = buyer.request("GET", "/api/cart?payment_method=UPI")
        self.assertEqual(st, 200)
        self.assertTrue(upi_cart["upi_payment"]["available"])
        self.assertEqual(upi_cart["upi_payment"]["upi_id"], "zoyaboutique@oksbi")
        self.assertEqual(upi_cart["upi_payment"]["amount"], upi_cart["total_payable"])
        expected_am = f"am={upi_cart['total_payable']:.2f}"
        self.assertIn("pa=zoyaboutique@oksbi", upi_cart["upi_payment"]["upi_uri"])
        self.assertIn(expected_am, upi_cart["upi_payment"]["upi_uri"])
        self.assertIn("cu=INR", upi_cart["upi_payment"]["upi_uri"])
        svg_raw = base64.b64decode(upi_cart["upi_payment"]["qr_data_uri"].split(",", 1)[1]).decode("utf-8")
        self.assertIn("<svg", svg_raw)

        # Buyer places UPI order -> Pending UPI with Order-tagged QR, then confirms payment
        st, placed = buyer.request(
            "POST",
            "/api/orders",
            {
                "payment_method": "UPI",
                "address": {
                    "full_name": "Asha Roy",
                    "phone": "9811122233",
                    "house": "14 Lake Road",
                    "street": "Ballygunge",
                    "pincode": "700029",
                    "city": "Kolkata",
                    "state": "West Bengal",
                },
            },
        )
        self.assertEqual(st, 201)
        order = placed["order"]
        self.assertEqual(order["payment_status"], "Pending UPI")
        self.assertEqual(order["upi_payment"]["upi_id"], "zoyaboutique@oksbi")
        self.assertIn(order["order_number"], order["upi_payment"]["upi_uri"])
        self.assertIn(expected_am, order["upi_payment"]["upi_uri"])

        st, confirmed = buyer.request("POST", f"/api/orders/{order['id']}/confirm-payment", {})
        self.assertEqual(st, 200)
        self.assertEqual(confirmed["order"]["payment_status"], "Paid")


if __name__ == "__main__":
    unittest.main(verbosity=2)
