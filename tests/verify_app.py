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
        cls._prev_force_sqlite = os.environ.get("TANVIR_FORCE_SQLITE")
        os.environ["TANVIR_FORCE_SQLITE"] = "1"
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
        if cls._prev_force_sqlite is None:
            os.environ.pop("TANVIR_FORCE_SQLITE", None)
        else:
            os.environ["TANVIR_FORCE_SQLITE"] = cls._prev_force_sqlite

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
        self.assertNotIn('href="/supplier"', html_text)
        self.assertNotIn("Supplier Studio", html_text)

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
        self.assertEqual(odisha_pin["delivery_fee"], 60)
        self.assertNotIn("Kolkata", odisha_pin["region"])
        self.assertNotIn("Guwahati", odisha_pin["region"])

        status, tripura_pin = client.request("GET", "/api/pincode/799001")
        self.assertEqual(status, 200)
        self.assertEqual(tripura_pin["state"], "Tripura")
        self.assertEqual(tripura_pin["delivery_fee"], 90)
        self.assertNotIn("Kolkata", tripura_pin["region"])

        status, metro_pin = client.request("GET", "/api/pincode/400001")
        self.assertEqual(status, 200)
        self.assertEqual(metro_pin["delivery_fee"], 40)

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

        # Guest adds 2 items (any supplied resell_margin is ignored cleanly)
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
        self.assertEqual(cart["resell_margin_total"], 0)
        self.assertEqual(cart["product_discount"], 0)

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

        # Promo coupons are disabled, and UPI prepaid discount is removed
        status, dis_cp = guest.request("POST", "/api/cart/coupon", {"coupon_code": "TANVIR10"})
        self.assertEqual(status, 400)

        status, metro_cart = guest.request("GET", "/api/cart?payment_method=UPI&pincode=400001")
        self.assertEqual(status, 200)
        self.assertEqual(metro_cart["delivery_fee"], 40)
        self.assertAlmostEqual(metro_cart["packaging_fee"], 21.75)
        self.assertEqual(metro_cart["product_discount"], 0)
        self.assertEqual(metro_cart["coupon_discount"], 0)
        self.assertEqual(metro_cart["upi_discount"], 0)
        self.assertAlmostEqual(metro_cart["total_payable"], round(prod["price"] * 2 + 40 + 21.75, 2))

        status, remote_cart = guest.request("GET", "/api/cart?payment_method=COD&pincode=799001")
        self.assertEqual(status, 200)
        self.assertEqual(remote_cart["delivery_fee"], 90)
        self.assertAlmostEqual(remote_cart["packaging_fee"], 21.75)
        self.assertAlmostEqual(remote_cart["total_payable"], round(prod["price"] * 2 + 90 + 21.75, 2))

        # Place order with inline Metro address (Mumbai 400001 -> ₹40 delivery + ₹21.75 packaging) & UPI
        status, placed = guest.request(
            "POST",
            "/api/orders",
            {
                "payment_method": "UPI",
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
        self.assertFalse(order["is_resell"])
        self.assertEqual(order["resell_margin_total"], 0)
        self.assertEqual(order["product_discount"], 0)
        self.assertEqual(order["coupon_discount"], 0)
        self.assertEqual(order["upi_discount"], 0)
        self.assertEqual(order["delivery_fee"], 40)
        self.assertAlmostEqual(order["packaging_fee"], 21.75)
        self.assertAlmostEqual(order["total_payable"], round(prod["price"] * 2 + 40 + 21.75, 2))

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
            {
                "category_slug": "women-western",
                "subcategory": "Dresses",
                "price": 329,
                "stock": 12,
                "images": [up["url"]],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(edited["product"]["category_slug"], "women-western")
        self.assertEqual(edited["product"]["subcategory"], "Dresses")
        self.assertEqual(edited["product"]["price"], 329)
        self.assertEqual(edited["product"]["images"], [up["url"]])

        # Storefront catalog immediately lists product and serves its uploaded image
        st_list, pub_list = HttpClient(self.base_url).request("GET", "/api/products")
        self.assertEqual(st_list, 200)
        matched = [p for p in pub_list["products"] if p["id"] == new_pid]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["images"], [up["url"]])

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

        # Create a 0-stock item & low-stock item to verify stock valuation and alert stats
        st, zero_prod = supplier.request(
            "POST",
            "/api/supplier/products",
            {
                "title": "Out of Stock Clutch",
                "category_slug": "women-western",
                "subcategory": "Dresses",
                "description": "Limited edition zero-stock check.",
                "price": 250,
                "mrp": 500,
                "stock": 0,
            },
        )
        self.assertEqual(st, 201)
        st, low_prod = supplier.request(
            "POST",
            "/api/supplier/products",
            {
                "title": "Low Stock Kurti",
                "category_slug": "women-ethnic",
                "subcategory": "Kurtis",
                "description": "Low stock threshold check.",
                "price": 400,
                "mrp": 800,
                "stock": 6,
            },
        )
        self.assertEqual(st, 201)

        # Supplier dashboard exposes full customer address/phone, payment_status, stock valuation & txn totals
        st, dash = supplier.request("GET", "/api/supplier/dashboard")
        self.assertEqual(st, 200)
        stats = dash["stats"]
        self.assertEqual(stats["low_stock_threshold"], 10)
        self.assertEqual(stats["out_of_stock_count"], 1)
        self.assertEqual(stats["low_stock_count"], 1)  # Low Stock Kurti (6); first item had stock 11
        self.assertEqual(stats["total_stock_units"], 11 + 0 + 6)
        self.assertEqual(stats["inventory_value"], (11 * 329) + (6 * 400))
        self.assertEqual(stats["cod_revenue"], 329)
        self.assertEqual(stats["paid_revenue"], 329)
        self.assertEqual(stats["pending_payment_revenue"], 0)

        self.assertEqual(len(dash["orders"]), 1)
        sup_ord = dash["orders"][0]
        self.assertEqual(sup_ord["payment_method"], "COD")
        self.assertEqual(sup_ord["payment_status"], "Paid")
        self.assertEqual(sup_ord["customer_phone"], "9844556677")
        self.assertEqual(sup_ord["color"], "Rose Pink")
        self.assertEqual(sup_ord["shipping_address"]["house"], "22 MG Road")
        self.assertEqual(sup_ord["shipping_address"]["street"], "Indiranagar")
        self.assertEqual(sup_ord["shipping_address"]["pincode"], "560038")
        self.assertEqual(sup_ord["shipping_address"]["state"], "Karnataka")
        self.assertEqual(sup_ord["order_delivery_fee"], 40)
        self.assertAlmostEqual(sup_ord["order_packaging_fee"], 21.75)
        self.assertGreaterEqual(len(sup_ord["tracking_steps"]), 4)

        # Verify Supplier Studio HTML/JS/CSS serve cleanly and contain new reporting UI hooks
        st_sup_html, sup_html_bytes = HttpClient(self.base_url).request("GET", "/supplier")
        self.assertEqual(st_sup_html, 200)
        self.assertIn(b"printReportRoot", sup_html_bytes)
        st_sup_js, sup_js_bytes = HttpClient(self.base_url).request("GET", "/static/js/supplier.js")
        self.assertEqual(st_sup_js, 200)
        self.assertIn(b"exportStockCsvBtn", sup_js_bytes)
        self.assertIn(b"exportTxnCsvBtn", sup_js_bytes)
        self.assertIn(b"openOrderDetailModal", sup_js_bytes)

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

        # Buyer refreshes UPI cart with delivery PIN & sees QR locked to seller UPI ID + payable (₹200 + ₹40 PIN delivery + ₹21.75 packaging = ₹261.75)
        st, upi_cart = buyer.request("GET", "/api/cart?payment_method=UPI&pincode=700029")
        self.assertEqual(st, 200)
        self.assertTrue(upi_cart["upi_payment"]["available"])
        self.assertEqual(upi_cart["delivery_fee"], 40)
        self.assertAlmostEqual(upi_cart["packaging_fee"], 21.75)
        self.assertAlmostEqual(upi_cart["total_payable"], 261.75)
        self.assertEqual(upi_cart["upi_payment"]["upi_id"], "zoyaboutique@oksbi")
        self.assertAlmostEqual(upi_cart["upi_payment"]["amount"], upi_cart["total_payable"])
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

        st, dash_after = seller.request("GET", "/api/supplier/dashboard")
        self.assertEqual(st, 200)
        self.assertEqual(dash_after["stats"]["upi_revenue"], 200)
        self.assertEqual(dash_after["stats"]["paid_revenue"], 200)
        self.assertEqual(dash_after["orders"][0]["payment_status"], "Paid")
        self.assertEqual(dash_after["orders"][0]["customer_phone"], "9811122233")
        self.assertEqual(dash_after["orders"][0]["shipping_address"]["pincode"], "700029")
        self.assertEqual(dash_after["orders"][0]["shipping_address"]["house"], "14 Lake Road")


# ---------------------------------------------------------------------------
# In-memory protocol fakes for external cloud service integration tests
# ---------------------------------------------------------------------------


class _FakeMongoCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []

    @staticmethod
    def _matches(doc: dict, query: dict) -> bool:
        for key, expected in query.items():
            val = doc.get(key)
            if isinstance(expected, dict):
                if "$in" in expected and val not in expected["$in"]:
                    return False
                if "$gte" in expected and (val is None or val < expected["$gte"]):
                    return False
            elif val != expected:
                return False
        return True

    def find(self, query: dict | None = None, projection: dict | None = None) -> list[dict]:
        q = query or {}
        out = [dict(d) for d in self.docs if self._matches(d, q)]
        if projection:
            keep = {k for k, v in projection.items() if v}
            out = [{k: d[k] for k in keep if k in d} for d in out]
        return out

    def find_one(self, query: dict) -> dict | None:
        for d in self.docs:
            if self._matches(d, query):
                return dict(d)
        return None

    def insert_one(self, doc: dict) -> None:
        self.docs.append(dict(doc))

    def update_one(self, query: dict, update: dict, upsert: bool = False):
        matched = 0
        for d in self.docs:
            if self._matches(d, query):
                matched += 1
                if "$set" in update:
                    d.update(update["$set"])
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        d[k] = (d.get(k) or 0) + delta
                break
        if matched == 0 and upsert:
            new_doc = dict(query)
            if "$setOnInsert" in update:
                new_doc.update(update["$setOnInsert"])
            if "$set" in update:
                new_doc.update(update["$set"])
            if "$inc" in update:
                for k, delta in update["$inc"].items():
                    new_doc[k] = (new_doc.get(k) or 0) + delta
            self.docs.append(new_doc)
        return type("_UpdateResult", (), {"matched_count": matched})()

    def delete_one(self, query: dict):
        for idx, d in enumerate(self.docs):
            if self._matches(d, query):
                del self.docs[idx]
                return type("_DeleteResult", (), {"deleted_count": 1})()
        return type("_DeleteResult", (), {"deleted_count": 0})()

    def find_one_and_update(self, query: dict, update: dict, upsert: bool = False, **_kwargs) -> dict:
        self.update_one(query, update, upsert=upsert)
        return self.find_one(query) or {}


class _FakeMongoDB:
    def __init__(self) -> None:
        self.collections: dict[str, _FakeMongoCollection] = {}

    def __getitem__(self, name: str) -> _FakeMongoCollection:
        return self.collections.setdefault(name, _FakeMongoCollection())


class _FakeSupabaseRest:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {
            t: []
            for t in (
                "users",
                "sessions",
                "addresses",
                "wishlist_items",
                "seller_follows",
                "reviews",
                "orders",
                "order_items",
                "email_logs",
                "order_requests",
            )
        }
        self.seq: dict[str, int] = {t: 0 for t in self.tables}
        self.recorded_headers: list[dict[str, str]] = []

    @staticmethod
    def _filter_match(row: dict, key: str, expr: str) -> bool:
        val = row.get(key)
        if expr.startswith("eq."):
            target = expr[3:]
            if isinstance(val, int):
                return str(val) == target
            return str(val or "") == target
        if expr.startswith("neq."):
            return str(val or "") != expr[4:]
        if expr.startswith("in.(") and expr.endswith(")"):
            items = [x for x in expr[4:-1].split(",") if x != ""]
            return str(val) in items
        return True

    def handle(self, method: str, url: str, headers: dict, body: bytes | None, _timeout: float):
        self.recorded_headers.append(dict(headers))
        import urllib.parse

        parsed = urllib.parse.urlsplit(url)
        table = parsed.path.rsplit("/rest/v1/", 1)[-1]
        if table not in self.tables:
            return 404, json.dumps({"code": "PGRST205", "message": "Could not find the table"}).encode("utf-8")

        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        rows = self.tables[table]

        def matched_indices() -> list[int]:
            out = []
            for idx, r in enumerate(rows):
                ok = True
                for k, vals in qs.items():
                    if k in {"select", "order", "limit"}:
                        continue
                    for v in vals:
                        if not self._filter_match(r, k, v):
                            ok = False
                            break
                if ok:
                    out.append(idx)
            return out

        if method == "GET":
            res = [dict(rows[i]) for i in matched_indices()]
            if "order" in qs:
                for order_spec in reversed(qs["order"][0].split(",")):
                    col, _, direction = order_spec.partition(".")
                    res.sort(key=lambda r: (r.get(col) is None, r.get(col)), reverse=(direction == "desc"))
            if "limit" in qs:
                res = res[: int(qs["limit"][0])]
            return 200, json.dumps(res).encode("utf-8")

        payload = json.loads(body.decode("utf-8")) if body else None
        if method == "POST":
            entries = payload if isinstance(payload, list) else [payload]
            created = []
            for item in entries:
                row = dict(item)
                if table == "users" and row.get("email") and any(r.get("email") == row["email"] for r in rows):
                    return 409, json.dumps({"code": "23505", "message": "duplicate key"}).encode("utf-8")
                if "id" not in row and table != "sessions":
                    self.seq[table] += 1
                    row["id"] = self.seq[table]
                rows.append(row)
                created.append(dict(row))
            return 201, json.dumps(created).encode("utf-8")

        if method == "PATCH":
            updated = []
            for i in matched_indices():
                rows[i].update(payload or {})
                updated.append(dict(rows[i]))
            return 200, json.dumps(updated).encode("utf-8")

        if method == "DELETE":
            for i in reversed(matched_indices()):
                rows.pop(i)
            return 204, b""

        return 400, b"{}"


class _FakeUpstashRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.calls: list[list[str]] = []

    def handle(self, _method: str, _url: str, _headers: dict, body: bytes | None, _timeout: float):
        cmd = json.loads((body or b"[]").decode("utf-8"))
        self.calls.append(cmd)
        op = cmd[0].upper()
        if op == "GET":
            return 200, json.dumps({"result": self.kv.get(cmd[1])}).encode("utf-8")
        if op == "SET":
            self.kv[cmd[1]] = cmd[2]
            if len(cmd) >= 5 and cmd[3].upper() == "EX":
                self.ttl[cmd[1]] = int(cmd[4])
            return 200, json.dumps({"result": "OK"}).encode("utf-8")
        if op == "DEL":
            existed = 1 if cmd[1] in self.kv else 0
            self.kv.pop(cmd[1], None)
            self.ttl.pop(cmd[1], None)
            return 200, json.dumps({"result": existed}).encode("utf-8")
        if op == "INCR":
            nxt = int(self.kv.get(cmd[1]) or 0) + 1
            self.kv[cmd[1]] = str(nxt)
            return 200, json.dumps({"result": nxt}).encode("utf-8")
        return 400, json.dumps({"error": f"Unknown command {op}"}).encode("utf-8")


class _FakeElasticsearch:
    def __init__(self) -> None:
        self.docs: dict[int, dict] = {}
        self.search_requests: list[dict] = []

    def handle(self, method: str, url: str, _headers: dict, body: bytes | None, _timeout: float):
        import urllib.parse

        parsed = urllib.parse.urlsplit(url)
        parts = [p for p in parsed.path.split("/") if p]
        payload = json.loads(body.decode("utf-8")) if body else {}

        if method == "PUT" and len(parts) == 1:
            return 200, json.dumps({"acknowledged": True}).encode("utf-8")
        if method == "PUT" and len(parts) == 3 and parts[1] == "_doc":
            pid = int(parts[2])
            self.docs[pid] = payload
            return 201, json.dumps({"_id": str(pid), "result": "created"}).encode("utf-8")
        if method == "DELETE" and len(parts) == 3 and parts[1] == "_doc":
            pid = int(parts[2])
            self.docs.pop(pid, None)
            return 200, json.dumps({"result": "deleted"}).encode("utf-8")
        if method == "POST" and parts[-1] == "_search":
            self.search_requests.append(payload)
            q_text = ""
            bool_q = (payload.get("query") or {}).get("bool") or {}
            for m in bool_q.get("must") or []:
                for sh in (m.get("bool") or {}).get("should") or []:
                    if "multi_match" in sh:
                        q_text = str(sh["multi_match"].get("query") or "").lower()
            hits = []
            for pid, doc in sorted(self.docs.items(), key=lambda x: -x[0]):
                if not doc.get("is_active", True):
                    continue
                if q_text:
                    hay = f"{doc.get('title','')} {doc.get('brand','')} {doc.get('shop_name','')} {doc.get('subcategory','')}".lower()
                    if q_text not in hay:
                        continue
                hits.append({"_source": {"id": pid}})
            return 200, json.dumps({"hits": {"total": {"value": len(hits)}, "hits": hits}}).encode("utf-8")
        return 404, b"{}"


class ExternalServiceAdaptersTests(unittest.TestCase):
    def test_09_external_service_adapters(self) -> None:
        """Verify Supabase, MongoDB, Redis, and Elasticsearch wiring without secrets or network."""
        import backends

        backends._CLIENT_CACHE.clear()
        backends._INIT_FLAGS.clear()
        backends._USER_CACHE.clear()
        backends._MONGO_CATS_CACHE.clear()
        backends._MONGO_COUNTS_CACHE.clear()

        sb = _FakeSupabaseRest()
        mongo_db = _FakeMongoDB()
        upstash = _FakeUpstashRedis()
        es = _FakeElasticsearch()

        # 1. Verify Supabase sb_secret_ header rules vs legacy JWT keys & error mapping
        sb_secret_store = backends.SupabaseUserOrderStore(
            "https://example.supabase.co",
            "sb_secret_unit_test_placeholder",
            transport=sb.handle,
        )
        sb_secret_store.get_user_by_email("nobody@example.com")
        hdrs = sb.recorded_headers[-1]
        self.assertEqual(hdrs["apikey"], "sb_secret_unit_test_placeholder")
        self.assertEqual(hdrs["User-Agent"], "TanvirDressesServer/1.0")
        self.assertNotIn("Authorization", hdrs)

        sb_jwt_store = backends.SupabaseUserOrderStore(
            "https://example.supabase.co",
            "eyJhbGciOiJIUzI1NiJ9.test.sig",
            transport=sb.handle,
        )
        sb_jwt_store.get_user_by_email("nobody@example.com")
        self.assertEqual(sb.recorded_headers[-1]["Authorization"], "Bearer eyJhbGciOiJIUzI1NiJ9.test.sig")

        with self.assertRaises(backends.BackendError) as ctx_503:
            sb_secret_store._request("GET", "nonexistent_table")
        self.assertEqual(ctx_503.exception.status, 503)
        self.assertIn("supabase_schema.sql", ctx_503.exception.message)

        # 2. Full API dispatch wiring all 4 external stores cleanly
        mongo_store = backends.MongoCatalogStore("mongodb://fake", "tanvir_test", database=mongo_db)
        redis_store = backends.RedisStateStore(
            {"mode": "upstash", "url": "https://fake.upstash.io", "token": "tok"},
            transport=upstash.handle,
        )
        es_store = backends.ElasticsearchSearchStore(
            {"url": "https://fake.es.local", "api_key": "es-test-key", "index": "tanvir_products"},
            transport=es.handle,
        )

        env_patch = {
            "TANVIR_FORCE_SQLITE": "0",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_unit_test_placeholder",
            "MONGODB_URI": "mongodb://fake",
            "UPSTASH_REDIS_REST_URL": "https://fake.upstash.io",
            "UPSTASH_REDIS_REST_TOKEN": "tok",
            "ELASTICSEARCH_URL": "https://fake.es.local",
            "ELASTICSEARCH_API_KEY": "es-test-key",
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = Path(tmpdir) / "fallback.db"
            seed_database(tmp_db)
            with (
                patch.dict(os.environ, env_patch, clear=False),
                patch.object(backends, "SupabaseUserOrderStore", return_value=sb_secret_store),
                patch.object(backends, "MongoCatalogStore", return_value=mongo_store),
                patch.object(backends, "RedisStateStore", return_value=redis_store),
                patch.object(backends, "ElasticsearchSearchStore", return_value=es_store),
            ):
                # Health check reflects all 4 cloud services active
                st, health, _ = api_handlers.handle_api_request("GET", "/api/health", "", None, None, db_path=tmp_db)
                self.assertEqual(st, 200)
                self.assertEqual(
                    health["storage"],
                    {
                        "users_orders_payments": "supabase",
                        "product_catalogue": "mongodb",
                        "uploaded_media": "mongodb",
                        "cart_and_sessions": "redis:upstash",
                        "search_engine": "elasticsearch",
                        "email_delivery": "unconfigured",
                        "forced_sqlite": False,
                    },
                )

                # Categories auto-seeded in MongoDB
                st, cats_res, _ = api_handlers.handle_api_request("GET", "/api/categories", "", None, None, db_path=tmp_db)
                self.assertEqual(st, 200)
                self.assertEqual(len(cats_res["categories"]), 4)

                # Supplier registration -> User in Supabase, Session in Redis
                st, sup_reg, sup_cookies = api_handlers.handle_api_request(
                    "POST",
                    "/api/auth/register",
                    "",
                    None,
                    {
                        "name": "Meera",
                        "email": "meera@example.com",
                        "password": "Password123",
                        "role": "supplier",
                        "shop_name": "Meera Silks",
                        "upi_id": "meerasilks@okicici",
                    },
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                sup_cookie_hdr = "; ".join(f"{k}={v}" for k, v in sup_cookies if v)
                self.assertEqual(len(sb.tables["users"]), 1)
                self.assertTrue(any(k.startswith("tanvir:session:") for k in upstash.kv))

                # Upload product image -> Stored persistently in MongoDB product_images
                png_1x1 = base64.b64encode(
                    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
                ).decode("ascii")
                st, up_res, _ = api_handlers.handle_api_request(
                    "POST",
                    "/api/supplier/upload",
                    "",
                    sup_cookie_hdr,
                    {"filename": "dress.png", "content_base64": png_1x1},
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                uploaded_fname = up_res["url"].rsplit("/", 1)[-1]
                cloud_img = backends.get_cloud_uploaded_image(uploaded_fname)
                self.assertIsNotNone(cloud_img)
                self.assertEqual(cloud_img[1], "image/png")

                # Create product -> Stored in MongoDB & indexed in Elasticsearch
                st, prod_res, _ = api_handlers.handle_api_request(
                    "POST",
                    "/api/supplier/products",
                    "",
                    sup_cookie_hdr,
                    {
                        "title": "Silk Anarkali Kurti",
                        "category_slug": "women-ethnic",
                        "subcategory": "Kurtis",
                        "description": "Festive Chanderi silk kurta set",
                        "price": 599,
                        "mrp": 999,
                        "stock": 5,
                        "images": [up_res["url"]],
                    },
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                pid = prod_res["product"]["id"]
                self.assertIn(pid, es.docs)
                self.assertEqual(mongo_db["products"].find_one({"id": pid})["title"], "Silk Anarkali Kurti")

                # Guest adds to cart in Redis, then logs in / registers -> cart merges into user cart in Redis
                st, _, guest_cookies = api_handlers.handle_api_request(
                    "POST",
                    "/api/cart",
                    "",
                    None,
                    {"product_id": pid, "quantity": 2},
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                guest_hdr = "; ".join(f"{k}={v}" for k, v in guest_cookies if v)

                st, buyer_reg, buyer_cookies = api_handlers.handle_api_request(
                    "POST",
                    "/api/auth/register",
                    "",
                    guest_hdr,
                    {"name": "Ananya", "email": "ananya@example.com", "password": "Password123"},
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                buyer_uid = buyer_reg["user"]["id"]
                buyer_hdr = "; ".join(f"{k}={v}" for k, v in buyer_cookies if v)
                self.assertIn(f"tanvir:cart:user:{buyer_uid}", upstash.kv)

                # Search via Elasticsearch -> Hydrated from MongoDB + Supabase
                st, search_res, _ = api_handlers.handle_api_request(
                    "GET", "/api/products", "q=Anarkali", buyer_hdr, None, db_path=tmp_db
                )
                self.assertEqual(st, 200)
                self.assertEqual(len(search_res["products"]), 1)
                self.assertEqual(search_res["products"][0]["seller"]["shop_name"], "Meera Silks")
                self.assertTrue(es.search_requests)

                # Checkout -> Supabase order + order_items, MongoDB stock decremented, Redis cart cleared
                st, ord_res, _ = api_handlers.handle_api_request(
                    "POST",
                    "/api/orders",
                    "",
                    buyer_hdr,
                    {
                        "payment_method": "UPI",
                        "address": {
                            "full_name": "Ananya",
                            "phone": "9811122233",
                            "house": "21 Park St",
                            "street": "Sector 5",
                            "pincode": "700091",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                self.assertEqual(len(sb.tables["orders"]), 1)
                self.assertEqual(len(sb.tables["order_items"]), 1)
                self.assertEqual(ord_res["order"]["delivery_fee"], 40)
                self.assertAlmostEqual(ord_res["order"]["packaging_fee"], 21.75)
                self.assertAlmostEqual(ord_res["order"]["total_payable"], round(599 * 2 + 40 + 21.75, 2))
                self.assertEqual(mongo_db["products"].find_one({"id": pid})["stock"], 3)
                self.assertNotIn(f"tanvir:cart:user:{buyer_uid}", upstash.kv)
                self.assertIn("pa=meerasilks@okicici", ord_res["order"]["upi_payment"]["upi_uri"])

                # Seller dashboard works cleanly with Supabase + MongoDB cloud stack
                st, sup_dash, _ = api_handlers.handle_api_request(
                    "GET", "/api/supplier/dashboard", "", sup_cookie_hdr, None, db_path=tmp_db
                )
                self.assertEqual(st, 200)
                self.assertEqual(sup_dash["stats"]["upi_revenue"], 599 * 2)
                self.assertEqual(sup_dash["stats"]["pending_payment_revenue"], 599 * 2)
                self.assertEqual(sup_dash["stats"]["low_stock_count"], 1)
                self.assertEqual(sup_dash["orders"][0]["payment_status"], "Pending UPI")
                self.assertEqual(sup_dash["orders"][0]["customer_phone"], "9811122233")
                self.assertEqual(sup_dash["orders"][0]["shipping_address"]["pincode"], "700091")

                # Order email delivery log & per-seller low_stock_threshold persist in Supabase
                self.assertEqual(len(sb.tables["email_logs"]), 1)
                self.assertEqual(len(sup_dash["email_logs"]), 1)
                self.assertEqual(sup_dash["email_logs"][0]["recipient_email"], "meera@example.com")
                self.assertEqual(sup_dash["email_logs"][0]["status"], "skipped_unconfigured")

                st, prof_thr, _ = api_handlers.handle_api_request(
                    "PATCH",
                    "/api/supplier/profile",
                    "",
                    sup_cookie_hdr,
                    {"low_stock_threshold": 2},
                    db_path=tmp_db,
                )
                self.assertEqual(st, 200)
                self.assertEqual(prof_thr["user"]["low_stock_threshold"], 2)
                self.assertEqual(sb.tables["users"][0]["low_stock_threshold"], 2)

                st, sup_dash2, _ = api_handlers.handle_api_request(
                    "GET", "/api/supplier/dashboard", "", sup_cookie_hdr, None, db_path=tmp_db
                )
                self.assertEqual(st, 200)
                self.assertEqual(sup_dash2["stats"]["low_stock_threshold"], 2)
                self.assertEqual(sup_dash2["stats"]["low_stock_count"], 0)

        # Graceful 503 resilience when Supabase email_logs table has not been migrated yet
        unmigrated_sb = _FakeSupabaseRest()
        unmigrated_sb.tables.pop("email_logs", None)
        unmigrated_store = backends.SupabaseUserOrderStore(
            "https://unmigrated.supabase.co", "sb_secret_unm", transport=unmigrated_sb.handle
        )
        self.assertIsNone(
            unmigrated_store.create_email_log(
                {
                    "seller_id": 1,
                    "recipient_email": "x@y.com",
                    "subject": "Test",
                    "status": "sent",
                }
            )
        )
        self.assertEqual(unmigrated_store.list_email_logs(1), [])


class SellerOrderEmailTests(unittest.TestCase):
    def test_10_seller_order_email_delivery_and_resilience(self) -> None:
        import mailer

        with (
            patch.dict(os.environ, {"TANVIR_FORCE_SQLITE": "1"}, clear=False),
            tempfile.TemporaryDirectory() as td,
        ):
            tmp_db = Path(td) / "email_test.db"
            seed_database(tmp_db)

            # Register Seller A & Seller B and publish one product each
            _, sup_a_reg, ck_a = api_handlers.handle_api_request(
                "POST",
                "/api/auth/register",
                "",
                None,
                {
                    "name": "Alpha Owner",
                    "email": "alpha@shop.com",
                    "password": "Password123",
                    "role": "supplier",
                    "shop_name": "Alpha Studio",
                    "upi_id": "alpha@okicici",
                },
                db_path=tmp_db,
            )
            hdr_a = "; ".join(f"{k}={v}" for k, v in ck_a if v)

            _, sup_b_reg, ck_b = api_handlers.handle_api_request(
                "POST",
                "/api/auth/register",
                "",
                None,
                {
                    "name": "Beta Owner",
                    "email": "beta@shop.com",
                    "password": "Password123",
                    "role": "supplier",
                    "shop_name": "Beta Looms",
                    "upi_id": "beta@oksbi",
                },
                db_path=tmp_db,
            )
            hdr_b = "; ".join(f"{k}={v}" for k, v in ck_b if v)

            # Seller A updates notification email without wiping UPI ID
            st, upd_prof, _ = api_handlers.handle_api_request(
                "PATCH",
                "/api/supplier/profile",
                "",
                hdr_a,
                {"email": "alerts-alpha@shop.com"},
                db_path=tmp_db,
            )
            self.assertEqual(st, 200)
            self.assertEqual(upd_prof["user"]["email"], "alerts-alpha@shop.com")
            self.assertEqual(upd_prof["user"]["upi_id"], "alpha@okicici")

            # Switching to another seller's email is rejected
            with self.assertRaises(api_handlers.ApiError) as cm:
                api_handlers.handle_api_request(
                    "PATCH",
                    "/api/supplier/profile",
                    "",
                    hdr_a,
                    {"email": "beta@shop.com"},
                    db_path=tmp_db,
                )
            self.assertEqual(cm.exception.status, 409)

            _, p_a, _ = api_handlers.handle_api_request(
                "POST",
                "/api/supplier/products",
                "",
                hdr_a,
                {
                    "title": "Alpha Silk Saree",
                    "category_slug": "women-ethnic",
                    "subcategory": "Sarees",
                    "description": "Festive woven saree.",
                    "price": 799,
                    "mrp": 1499,
                    "stock": 10,
                    "sizes": ["Free Size"],
                    "colors": ["Crimson"],
                },
                db_path=tmp_db,
            )
            _, p_b, _ = api_handlers.handle_api_request(
                "POST",
                "/api/supplier/products",
                "",
                hdr_b,
                {
                    "title": "Beta Linen Kurta",
                    "category_slug": "men",
                    "subcategory": "Kurtas",
                    "description": "Breathable summer kurta.",
                    "price": 599,
                    "mrp": 999,
                    "stock": 10,
                    "sizes": ["L"],
                    "colors": ["Ivory"],
                },
                db_path=tmp_db,
            )

            buyer_jar: dict[str, str] = {}

            def _apply_buyer_cookies(cookies_out):
                for k, v in cookies_out:
                    if v == "":
                        buyer_jar.pop(k, None)
                    else:
                        buyer_jar[k] = v
                return "; ".join(f"{k}={v}" for k, v in buyer_jar.items())

            _, _, buyer_ck = api_handlers.handle_api_request(
                "POST",
                "/api/auth/register",
                "",
                None,
                {"name": "Ritu Sen", "email": "ritu@example.com", "password": "Password123"},
                db_path=tmp_db,
            )
            buyer_hdr = _apply_buyer_cookies(buyer_ck)
            _, _, cart_ck1 = api_handlers.handle_api_request(
                "POST", "/api/cart", "", buyer_hdr, {"product_id": p_a["product"]["id"], "quantity": 1}, db_path=tmp_db
            )
            buyer_hdr = _apply_buyer_cookies(cart_ck1)
            _, _, cart_ck2 = api_handlers.handle_api_request(
                "POST", "/api/cart", "", buyer_hdr, {"product_id": p_b["product"]["id"], "quantity": 2}, db_path=tmp_db
            )
            buyer_hdr = _apply_buyer_cookies(cart_ck2)

            sent_emails: list[dict] = []

            def _capture_send(cfg, *, to_email, subject, text_body, html_body, reply_to=""):
                sent_emails.append(
                    {
                        "provider": cfg.get("provider"),
                        "to": to_email,
                        "subject": subject,
                        "text": text_body,
                        "html": html_body,
                    }
                )

            fake_cfg = {
                "provider": "smtp",
                "host": "smtp.gmail.com",
                "port": 587,
                "user": "mailer@tanvirdresses.com",
                "password": "app-password",
                "use_ssl": False,
                "from_email": "mailer@tanvirdresses.com",
            }
            with patch.object(mailer, "get_email_config", return_value=fake_cfg), patch.object(
                mailer, "dispatch_email", side_effect=_capture_send
            ), patch.object(api_handlers, "get_email_config", return_value=fake_cfg):
                st, ord_res, ord_ck = api_handlers.handle_api_request(
                    "POST",
                    "/api/orders",
                    "",
                    buyer_hdr,
                    {
                        "payment_method": "UPI",
                        "address": {
                            "full_name": "Ritu Sen",
                            "phone": "9830011223",
                            "house": "45 Park Street",
                            "street": "Mullick Bazar",
                            "landmark": "Near Metro Gate",
                            "pincode": "700016",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                    db_path=tmp_db,
                )
                buyer_hdr = _apply_buyer_cookies(ord_ck)
                self.assertEqual(st, 201)
                self.assertEqual(len(sent_emails), 2)
                self.assertTrue(all(n["status"] == "sent" for n in ord_res["seller_email_notifications"]))
                # Buyer response must never leak private seller login email
                self.assertNotIn("alerts-alpha@shop.com", json.dumps(ord_res))

                by_to = {m["to"]: m for m in sent_emails}
                self.assertIn("alerts-alpha@shop.com", by_to)
                self.assertIn("beta@shop.com", by_to)

                alpha_mail = by_to["alerts-alpha@shop.com"]
                self.assertIn(ord_res["order"]["order_number"], alpha_mail["subject"])
                self.assertIn("Alpha Silk Saree", alpha_mail["text"])
                self.assertNotIn("Beta Linen Kurta", alpha_mail["text"])
                self.assertIn("9830011223", alpha_mail["text"])
                self.assertIn("45 Park Street, Mullick Bazar", alpha_mail["text"])
                self.assertIn("700016", alpha_mail["text"])
                self.assertIn("Crimson", alpha_mail["html"])

                beta_mail = by_to["beta@shop.com"]
                self.assertIn("Beta Linen Kurta", beta_mail["text"])
                self.assertNotIn("Alpha Silk Saree", beta_mail["text"])

                # UPI payment confirmation triggers a Paid confirmation email too
                sent_emails.clear()
                st, _, _ = api_handlers.handle_api_request(
                    "POST", f"/api/orders/{ord_res['order']['id']}/confirm-payment", "", buyer_hdr, {}, db_path=tmp_db
                )
                self.assertEqual(st, 200)
                self.assertEqual(len(sent_emails), 2)
                self.assertIn("UPI Payment Confirmed", sent_emails[0]["subject"])

                # Test email endpoint sends sample notification to updated email
                sent_emails.clear()
                st, test_res, _ = api_handlers.handle_api_request(
                    "POST", "/api/supplier/test-email", "", hdr_a, {}, db_path=tmp_db
                )
                self.assertEqual(st, 200)
                self.assertEqual(test_res["to"], "alerts-alpha@shop.com")
                self.assertEqual(len(sent_emails), 1)

            # Resilience: SMTP error during checkout never fails the buyer's order
            _, _, cart_ck3 = api_handlers.handle_api_request(
                "POST", "/api/cart", "", buyer_hdr, {"product_id": p_a["product"]["id"], "quantity": 1}, db_path=tmp_db
            )
            buyer_hdr = _apply_buyer_cookies(cart_ck3)

            def _failing_send(*args, **kwargs):
                raise RuntimeError("SMTP connection refused")

            with patch.object(mailer, "get_email_config", return_value=fake_cfg), patch.object(
                mailer, "dispatch_email", side_effect=_failing_send
            ):
                st, res_fail_mail, _ = api_handlers.handle_api_request(
                    "POST",
                    "/api/orders",
                    "",
                    buyer_hdr,
                    {
                        "payment_method": "COD",
                        "address": {
                            "full_name": "Ritu Sen",
                            "phone": "9830011223",
                            "house": "45 Park Street",
                            "street": "Mullick Bazar",
                            "pincode": "700016",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                    db_path=tmp_db,
                )
                self.assertEqual(st, 201)
                self.assertEqual(res_fail_mail["seller_email_notifications"][0]["status"], "failed")

            # Verify persisted email_logs (placed, payment_confirmed, test, failed) and saved low_stock_threshold
            st, thr_res, _ = api_handlers.handle_api_request(
                "PATCH",
                "/api/supplier/profile",
                "",
                hdr_a,
                {"low_stock_threshold": 15},
                db_path=tmp_db,
            )
            self.assertEqual(st, 200)
            self.assertEqual(thr_res["user"]["low_stock_threshold"], 15)

            st, dash_a, _ = api_handlers.handle_api_request(
                "GET", "/api/supplier/dashboard", "", hdr_a, None, db_path=tmp_db
            )
            self.assertEqual(st, 200)
            self.assertEqual(dash_a["stats"]["low_stock_threshold"], 15)
            self.assertEqual(dash_a["stats"]["low_stock_count"], 1)  # p_a remaining stock = 8 <= 15
            logs = dash_a["email_logs"]
            self.assertEqual(len(logs), 4)
            self.assertEqual(logs[0]["status"], "failed")
            self.assertIn("SMTP connection refused", logs[0]["error_message"])
            self.assertEqual({lg["event_type"] for lg in logs}, {"placed", "payment_confirmed", "test"})
            self.assertTrue(all(lg["recipient_email"] == "alerts-alpha@shop.com" for lg in logs))

            # Verify SMTP and Resend transport adapters execute cleanly with mocked stdlib clients
            sent_smtp_msgs = []

            class _FakeSMTP:
                def __init__(self, host, port, timeout=None):
                    self.host = host
                    self.port = port

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def ehlo(self):
                    pass

                def starttls(self, context=None):
                    pass

                def login(self, user, password):
                    self.logged_in = (user, password)

                def send_message(self, msg):
                    sent_smtp_msgs.append(msg)

            with patch("smtplib.SMTP", _FakeSMTP):
                mailer.dispatch_email(
                    fake_cfg,
                    to_email="alerts-alpha@shop.com",
                    subject="SMTP Test",
                    text_body="Hello",
                    html_body="<p>Hello</p>",
                )
            self.assertEqual(len(sent_smtp_msgs), 1)
            self.assertEqual(sent_smtp_msgs[0]["To"], "alerts-alpha@shop.com")

            resend_reqs = []

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self):
                    return b'{"id":"email_123"}'

            def _fake_urlopen(req, timeout=None):
                resend_reqs.append(json.loads(req.data.decode("utf-8")))
                return _FakeResp()

            with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                mailer.dispatch_email(
                    {"provider": "resend", "api_key": "re_test_123", "from_email": "orders@tanvirdresses.com"},
                    to_email="beta@shop.com",
                    subject="Resend Test",
                    text_body="Hi",
                    html_body="<p>Hi</p>",
                )
            self.assertEqual(len(resend_reqs), 1)
            self.assertEqual(resend_reqs[0]["to"], ["beta@shop.com"])


class PerformanceOptimizationTests(unittest.TestCase):
    def test_11_storefront_bootstrap_gzip_cache_and_http_keepalive(self) -> None:
        import gzip
        import http.server
        from http.server import BaseHTTPRequestHandler
        import backends
        from env_loader import sqlite_fallback_needed
        from server import create_server

        with (
            patch.dict(os.environ, {"TANVIR_FORCE_SQLITE": "1"}, clear=False),
            tempfile.TemporaryDirectory() as td,
        ):
            tmp_db = Path(td) / "perf.db"
            srv = create_server(host="127.0.0.1", port=0, db_path=tmp_db)
            base_url = f"http://127.0.0.1:{srv.server_port}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                # 1. Unified GET /api/storefront returns user, categories, cart, and products in one roundtrip
                client = HttpClient(base_url)
                st, sup_reg = client.request(
                    "POST",
                    "/api/auth/register",
                    {
                        "name": "Perf Seller",
                        "email": "perfseller@example.com",
                        "password": "Password123",
                        "role": "supplier",
                        "shop_name": "Perf Studio",
                    },
                )
                self.assertEqual(st, 201)
                svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"></svg>').decode()
                st, up = client.request(
                    "POST",
                    "/api/supplier/upload",
                    {"filename": "perf.svg", "data_url": f"data:image/svg+xml;base64,{svg_b64}"},
                )
                self.assertEqual(st, 201)
                uploaded_path = Path(__file__).resolve().parent.parent / up["url"].lstrip("/")
                try:
                    st, prod = client.request(
                        "POST",
                        "/api/supplier/products",
                        {
                            "title": "Perf Kurti",
                            "category_slug": "women-ethnic",
                            "subcategory": "Kurtis",
                            "description": "Fast loading kurti.",
                            "price": 499,
                            "mrp": 999,
                            "stock": 20,
                            "images": [up["url"]],
                        },
                    )
                    self.assertEqual(st, 201)
                    pid = prod["product"]["id"]

                    # Uploaded asset returns long-lived immutable cache header
                    with urllib.request.urlopen(f"{base_url}{up['url']}", timeout=5) as img_resp:
                        self.assertEqual(img_resp.status, 200)
                        self.assertIn("immutable", img_resp.headers.get("Cache-Control", ""))

                    # Anonymous fresh guest hits GET /api/storefront with Accept-Encoding: gzip
                    req = urllib.request.Request(
                        f"{base_url}/api/storefront?category=women-ethnic",
                        headers={"Accept-Encoding": "gzip"},
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        raw = resp.read()
                        if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
                            raw = gzip.decompress(raw)
                        boot = json.loads(raw.decode("utf-8"))
                        self.assertIsNone(boot["user"])
                        self.assertEqual(len(boot["categories"]), 4)
                        self.assertEqual(boot["cart"]["item_count"], 0)
                        self.assertEqual(len(boot["products"]), 1)
                        self.assertEqual(boot["products"][0]["id"], pid)

                    # Storefront HTML preloads hero banner and app.js bootstraps via /api/storefront
                    with urllib.request.urlopen(f"{base_url}/", timeout=5) as idx_resp:
                        idx_html = idx_resp.read().decode("utf-8")
                        self.assertIn('rel="preload" as="image" href="/static/images/hero-banner.jpg"', idx_html)
                    with urllib.request.urlopen(f"{base_url}/static/js/app.js", timeout=5) as js_resp:
                        app_js = js_resp.read().decode("utf-8")
                        self.assertIn("/api/storefront", app_js)
                finally:
                    uploaded_path.unlink(missing_ok=True)
            finally:
                srv.shutdown()
                srv.server_close()

        # 2. Fresh guest fast-path skips wishlist, follow, and cart queries completely on cloud backend
        with (
            patch.dict(
                os.environ,
                {
                    "TANVIR_FORCE_SQLITE": "0",
                    "SUPABASE_URL": "https://fast.supabase.co",
                    "SUPABASE_SERVICE_ROLE_KEY": "sb_secret_fast",
                    "MONGODB_URI": "mongodb://localhost:27017",
                    "UPSTASH_REDIS_REST_URL": "https://fast.upstash.io",
                    "UPSTASH_REDIS_REST_TOKEN": "tok",
                },
                clear=False,
            ),
        ):
            self.assertFalse(sqlite_fallback_needed())

            backends._CLIENT_CACHE.clear()
            backends._INIT_FLAGS.clear()
            backends._USER_CACHE.clear()
            backends._MONGO_CATS_CACHE.clear()
            backends._MONGO_COUNTS_CACHE.clear()

            sb = _FakeSupabaseRest()
            upstash = _FakeUpstashRedis()
            mongo_db = _FakeMongoDB()
            sb_store = backends.SupabaseUserOrderStore("https://fast.supabase.co", "sb_secret_fast", transport=sb.handle)
            mongo_store = backends.MongoCatalogStore("mongodb://localhost:27017", "tanvir_dresses", database=mongo_db)
            redis_store = backends.RedisStateStore(
                {"mode": "upstash", "url": "https://fast.upstash.io", "token": "tok"},
                transport=upstash.handle,
            )
            with (
                patch.object(backends, "SupabaseUserOrderStore", return_value=sb_store),
                patch.object(backends, "MongoCatalogStore", return_value=mongo_store),
                patch.object(backends, "RedisStateStore", return_value=redis_store),
            ):
                upstash.calls.clear()
                st, boot, ck = api_handlers.handle_api_request("GET", "/api/storefront", "", None, None)
                self.assertEqual(st, 200)
                self.assertEqual(len(boot["categories"]), 4)
                # Fresh guest without cookies triggers 0 Redis cart/session calls and 0 Supabase queries!
                self.assertEqual(len(upstash.calls), 0)
                self.assertEqual(len(sb.recorded_headers), 0)
                self.assertTrue(any(k == "tanvir_guest" for k, _ in ck))

        # 3. Verify _default_http_transport reuses HTTP keep-alive connections & decodes gzip
        accepted_sockets = 0
        handled_requests = 0

        class _KeepAliveHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                nonlocal handled_requests
                handled_requests += 1
                payload = gzip.compress(json.dumps({"ok": True, "n": handled_requests}).encode("utf-8"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        # Verify HTTP keep-alive socket reuse against local HTTP/1.1 test server
        import http.server

        class _KeepAliveServer(http.server.ThreadingHTTPServer):
            def get_request(self):
                nonlocal accepted_sockets
                accepted_sockets += 1
                return super().get_request()

        ka_srv = _KeepAliveServer(("127.0.0.1", 0), _KeepAliveHandler)
        ka_th = threading.Thread(target=ka_srv.serve_forever, daemon=True)
        ka_th.start()
        try:
            url = f"http://127.0.0.1:{ka_srv.server_port}/ping"
            for idx in range(1, 4):
                st, raw = backends._default_http_transport("GET", url, {"Accept": "application/json"}, None, 3.0)
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(raw.decode("utf-8"))["n"], idx)
            self.assertEqual(handled_requests, 3)
            self.assertEqual(accepted_sockets, 1)
        finally:
            ka_srv.shutdown()
            ka_srv.server_close()


class AfterSalesCancelReturnExchangeTests(unittest.TestCase):
    def test_12_cancel_refund_return_and_exchange_flows(self) -> None:
        from server import create_server

        with (
            patch.dict(os.environ, {"TANVIR_FORCE_SQLITE": "1"}, clear=False),
            tempfile.TemporaryDirectory() as td,
        ):
            tmp_db = Path(td) / "aftersales.db"
            srv = create_server(host="127.0.0.1", port=0, db_path=tmp_db)
            base_url = f"http://127.0.0.1:{srv.server_port}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                seller = HttpClient(base_url)
                st, _ = seller.request(
                    "POST",
                    "/api/auth/register",
                    {
                        "name": "Meena Handloom",
                        "email": "meena.returns@example.com",
                        "password": "Password123",
                        "role": "supplier",
                        "shop_name": "Meena Looms",
                        "upi_id": "meenalooms@okicici",
                    },
                )
                self.assertEqual(st, 201)

                st, prod_res = seller.request(
                    "POST",
                    "/api/supplier/products",
                    {
                        "title": "Festive Chanderi Set",
                        "category_slug": "women-ethnic",
                        "subcategory": "Kurta Sets",
                        "description": "Embroidered festive kurta set.",
                        "price": 600,
                        "mrp": 1200,
                        "wrong_defect_discount": 20,
                        "stock": 10,
                        "sizes": ["S", "M", "L"],
                        "colors": ["Red", "Blue"],
                    },
                )
                self.assertEqual(st, 201)
                pid = prod_res["product"]["id"]

                buyer = HttpClient(base_url)
                st, _ = buyer.request(
                    "POST",
                    "/api/auth/register",
                    {"name": "Anjali Das", "email": "anjali.ret@example.com", "password": "Password123"},
                )
                self.assertEqual(st, 201)

                # --- 1. Prepaid UPI Order Cancel + Refund QR + Mark Refunded ---
                buyer.request("POST", "/api/cart", {"product_id": pid, "size": "M", "color": "Red", "quantity": 1})
                st, placed = buyer.request(
                    "POST",
                    "/api/orders",
                    {
                        "payment_method": "UPI",
                        "address": {
                            "full_name": "Anjali Das",
                            "phone": "9811122233",
                            "house": "10 Salt Lake",
                            "street": "Sector 2",
                            "pincode": "700091",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                )
                self.assertEqual(st, 201)
                oid1 = placed["order"]["id"]
                st, _ = buyer.request("POST", f"/api/orders/{oid1}/confirm-payment", {})
                self.assertEqual(st, 200)

                st, cancel_res = buyer.request(
                    "POST",
                    f"/api/orders/{oid1}/cancel",
                    {"reason": "Ordered by mistake", "refund_upi_id": "anjali@ybl"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(cancel_res["order"]["status"], "Cancelled")
                self.assertEqual(cancel_res["order"]["payment_status"], "Refund Initiated")
                self.assertEqual(cancel_res["order"]["refund_info"]["upi_id"], "anjali@ybl")

                # Stock restored to 10
                _, p_chk = buyer.request("GET", f"/api/products/{pid}")
                self.assertEqual(p_chk["product"]["stock"], 10)

                # Seller sees cancel refund request + buyer UPI refund QR
                st, dash = seller.request("GET", "/api/supplier/dashboard")
                self.assertEqual(st, 200)
                cancel_req = dash["requests"][0]
                self.assertEqual(cancel_req["request_type"], "cancel")
                self.assertEqual(cancel_req["refund_status"], "Initiated")
                self.assertIn("pa=anjali@ybl", cancel_req["refund_qr"]["upi_uri"])

                # Seller marks refund sent with UTR
                st, ref_done = seller.request(
                    "PATCH",
                    f"/api/supplier/requests/{cancel_req['id']}",
                    {"action": "refund", "refund_reference": "UTR88776655"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(ref_done["payment_status"], "Refunded")

                _, ord1_after = buyer.request("GET", f"/api/orders/{oid1}")
                self.assertEqual(ord1_after["order"]["payment_status"], "Refunded")
                self.assertEqual(ord1_after["order"]["refund_info"]["status"], "Completed")
                self.assertEqual(ord1_after["order"]["refund_info"]["reference"], "UTR88776655")

                # --- 2. Delivered Order Return (defect_only policy + pickup stock restore + refund) ---
                buyer.request(
                    "POST",
                    "/api/cart",
                    {"product_id": pid, "size": "S", "color": "Red", "return_type": "defect_only", "quantity": 1},
                )
                st, placed2 = buyer.request(
                    "POST",
                    "/api/orders",
                    {
                        "payment_method": "COD",
                        "address": {
                            "full_name": "Anjali Das",
                            "phone": "9811122233",
                            "house": "10 Salt Lake",
                            "street": "Sector 2",
                            "pincode": "700091",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                )
                self.assertEqual(st, 201)
                oid2 = placed2["order"]["id"]
                item2_id = placed2["order"]["items"][0]["id"]
                for step in ("Packed", "Shipped", "Delivered"):
                    st, _ = seller.request("PATCH", f"/api/supplier/orders/{item2_id}/status", {"status": step})
                    self.assertEqual(st, 200)

                # Delivered order cannot be cancelled
                st, err_c = buyer.request("POST", f"/api/orders/{oid2}/cancel", {})
                self.assertEqual(err_c and st, 400)

                # defect_only item rejects non-defect return reason
                st, err_r = buyer.request(
                    "POST",
                    f"/api/orders/{oid2}/return",
                    {"item_id": item2_id, "reason": "Size issue", "refund_upi_id": "anjali@ybl"},
                )
                self.assertEqual(st, 400)

                # Valid defect reason succeeds
                st, ret_res = buyer.request(
                    "POST",
                    f"/api/orders/{oid2}/return",
                    {"item_id": item2_id, "reason": "Defective / Damaged stitching", "refund_upi_id": "anjali@ybl"},
                )
                self.assertEqual(st, 200)
                ret_req_id = ret_res["request"]["id"]
                self.assertEqual(ret_res["order"]["status"], "Return Requested")

                # Seller approves -> marks returned (restores stock) -> refunds
                st, _ = seller.request("PATCH", f"/api/supplier/requests/{ret_req_id}", {"action": "approve"})
                self.assertEqual(st, 200)
                st, _ = seller.request("PATCH", f"/api/supplier/requests/{ret_req_id}", {"action": "complete"})
                self.assertEqual(st, 200)
                _, p_chk2 = buyer.request("GET", f"/api/products/{pid}")
                self.assertEqual(p_chk2["product"]["stock"], 10)
                st, ref2 = seller.request(
                    "PATCH",
                    f"/api/supplier/requests/{ret_req_id}",
                    {"action": "refund", "refund_reference": "UTR554433"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(ref2["payment_status"], "Refunded")

                # --- 3. Delivered Order Exchange (Size & Color replacement) ---
                buyer.request("POST", "/api/cart", {"product_id": pid, "size": "S", "color": "Red", "quantity": 1})
                st, placed3 = buyer.request(
                    "POST",
                    "/api/orders",
                    {
                        "payment_method": "COD",
                        "address": {
                            "full_name": "Anjali Das",
                            "phone": "9811122233",
                            "house": "10 Salt Lake",
                            "street": "Sector 2",
                            "pincode": "700091",
                            "city": "Kolkata",
                            "state": "West Bengal",
                        },
                    },
                )
                self.assertEqual(st, 201)
                oid3 = placed3["order"]["id"]
                item3_id = placed3["order"]["items"][0]["id"]
                for step in ("Packed", "Shipped", "Delivered"):
                    seller.request("PATCH", f"/api/supplier/orders/{item3_id}/status", {"status": step})

                # Invalid size rejected
                st, _ = buyer.request(
                    "POST",
                    f"/api/orders/{oid3}/exchange",
                    {"item_id": item3_id, "exchange_size": "XXL", "exchange_color": "Blue", "reason": "Need larger size"},
                )
                self.assertEqual(st, 400)

                # Valid exchange
                st, ex_res = buyer.request(
                    "POST",
                    f"/api/orders/{oid3}/exchange",
                    {"item_id": item3_id, "exchange_size": "L", "exchange_color": "Blue", "reason": "Need larger size"},
                )
                self.assertEqual(st, 200)
                ex_req_id = ex_res["request"]["id"]
                self.assertEqual(ex_res["order"]["status"], "Exchange Requested")

                st, _ = seller.request("PATCH", f"/api/supplier/requests/{ex_req_id}", {"action": "approve"})
                self.assertEqual(st, 200)
                st, _ = seller.request("PATCH", f"/api/supplier/requests/{ex_req_id}", {"action": "complete"})
                self.assertEqual(st, 200)

                _, ord3_after = buyer.request("GET", f"/api/orders/{oid3}")
                self.assertEqual(ord3_after["order"]["status"], "Exchanged")
                self.assertEqual(ord3_after["order"]["items"][0]["size"], "L")
                self.assertEqual(ord3_after["order"]["items"][0]["color"], "Blue")
            finally:
                srv.shutdown()
                srv.server_close()


class MultiPhotoCatalogTests(unittest.TestCase):
    def test_13_multi_photo_product_upload_and_gallery(self) -> None:
        import backends
        from server import create_server

        uploaded_files: list[Path] = []
        png_1x1 = (
            "data:image/png;base64,"
            + base64.b64encode(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            ).decode("ascii")
        )
        with (
            patch.dict(os.environ, {"TANVIR_FORCE_SQLITE": "1"}, clear=False),
            tempfile.TemporaryDirectory() as td,
        ):
            tmp_db = Path(td) / "multiphotos.db"
            srv = create_server(host="127.0.0.1", port=0, db_path=tmp_db)
            base_url = f"http://127.0.0.1:{srv.server_port}"
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                seller = HttpClient(base_url)
                st, _ = seller.request(
                    "POST",
                    "/api/auth/register",
                    {
                        "name": "Noor Fashion",
                        "email": "noor.photos@example.com",
                        "password": "Password123",
                        "role": "supplier",
                        "shop_name": "Noor Styles",
                        "upi_id": "noorstyles@okicici",
                    },
                )
                self.assertEqual(st, 201)

                # Upload 4 separate photos via /api/supplier/upload
                urls: list[str] = []
                for idx in range(4):
                    st, up = seller.request(
                        "POST",
                        "/api/supplier/upload",
                        {"filename": f"look_{idx + 1}.png", "data_url": png_1x1},
                    )
                    self.assertEqual(st, 201)
                    url = up["url"]
                    urls.append(url)
                    uploaded_files.append(api_handlers.UPLOAD_DIR / url.rsplit("/", 1)[-1])

                # Create product with 3 photos + duplicate/placeholder cleanup
                st, created = seller.request(
                    "POST",
                    "/api/supplier/products",
                    {
                        "title": "Mirrorwork Festive Lehenga",
                        "category_slug": "women-ethnic",
                        "subcategory": "Lehengas",
                        "description": "Multi-angle boutique lehenga catalog listing.",
                        "price": 1299,
                        "mrp": 2499,
                        "stock": 12,
                        "sizes": ["S", "M", "L"],
                        "colors": ["Wine", "Emerald"],
                        "images": [urls[0], "/api/placeholder/product-default.svg", urls[1], urls[0], urls[2]],
                    },
                )
                self.assertEqual(st, 201)
                prod = created["product"]
                pid = prod["id"]
                self.assertEqual(prod["images"], [urls[0], urls[1], urls[2]])

                # Storefront listing, product detail, supplier dashboard, and image bytes all serve all photos
                buyer = HttpClient(base_url)
                st, list_res = buyer.request("GET", "/api/products?q=Mirrorwork")
                self.assertEqual(st, 200)
                self.assertEqual(list_res["products"][0]["images"], [urls[0], urls[1], urls[2]])

                st, detail_res = buyer.request("GET", f"/api/products/{pid}")
                self.assertEqual(st, 200)
                self.assertEqual(detail_res["product"]["images"], [urls[0], urls[1], urls[2]])

                for u in urls[:3]:
                    img_st, img_bytes = buyer.request("GET", u)
                    self.assertEqual(img_st, 200)
                    self.assertTrue(len(img_bytes) > 10)

                # Seller adds photo 4 as new Cover (#1) & reorders via PATCH
                new_order = [urls[3], urls[1], urls[2], urls[0]]
                st, patched = seller.request(
                    "PATCH",
                    f"/api/supplier/products/{pid}",
                    {"images": new_order},
                )
                self.assertEqual(st, 200)
                self.assertEqual(patched["product"]["images"], new_order)

                st, detail_after = buyer.request("GET", f"/api/products/{pid}")
                self.assertEqual(st, 200)
                self.assertEqual(detail_after["product"]["images"], new_order)

                # Reject more than MAX_PRODUCT_IMAGES (10)
                too_many = [f"/static/uploads/fake-{i}.png" for i in range(11)]
                st, err_res = seller.request(
                    "PATCH",
                    f"/api/supplier/products/{pid}",
                    {"images": too_many},
                )
                self.assertEqual(st, 400)
                self.assertIn("Maximum 10 photos", err_res["error"])

                # _normalize_product_row prefers updated images_json over stale images field
                norm = backends._normalize_product_row(
                    {
                        "id": 1,
                        "seller_id": 1,
                        "price": 499,
                        "mrp": 999,
                        "images": [urls[0]],
                        "images_json": json.dumps(new_order),
                    }
                )
                self.assertEqual(json.loads(norm["images_json"]), new_order)

                # Frontend assets include multi-photo uploader & gallery controls
                _, sup_js = buyer.request("GET", "/static/js/supplier.js")
                sup_text = sup_js.decode("utf-8")
                self.assertIn("startMultipleImageUploads", sup_text)
                self.assertIn("multiple />", sup_text)

                _, app_js = buyer.request("GET", "/static/js/app.js")
                app_text = app_js.decode("utf-8")
                self.assertIn("detail-thumbs-row", app_text)
                self.assertIn("data-pick-image", app_text)
            finally:
                srv.shutdown()
                srv.server_close()
                for p in uploaded_files:
                    p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
