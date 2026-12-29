# TANVIR DRESSES — Social E-Commerce Marketplace & Supplier Hub

A full-stack social e-commerce web application built with **Python 3** and **Vanilla HTML/CSS/JavaScript**, supporting environment-configured cloud backends (**Supabase** for Users, Orders & Payments, **MongoDB** for Product Catalogue & Uploaded Media, **Redis** for Shopping Cart & Sessions, and **Elasticsearch** for Product Search) with automatic **SQLite** fallback for offline local development and testing.

## Features

- **Marketplace Catalog & Smart Filters**:
  - 4 core apparel categories (`Women Ethnic`, `Women Western`, `Men`, `Kids`), live search suggestions, sorting (`Relevance`, `New Arrivals`, `Price`, `Rating`, `Discount`), price range, rating, discount, `TD-Trusted`, and `COD` filters.
- **Buyer Experience**:
  - **Resell & Earn Margin Mode**: Set a reseller profit margin (`+₹50`, `+₹100`, `+₹150`, or custom) and generate a copy-ready WhatsApp catalog pitch.
  - **Pincode Delivery Checker**: Live India Post 6-digit Indian PIN code address resolution & delivery ETA check, plus checkout City/State auto-fill.
  - **Seller Stores & Reviews**: Follow supplier shops, view rating breakdowns, submit reviews, and upvote helpful reviews.
- **Bag, Promo Coupons, Addresses & Direct UPI QR Checkout**:
  - Persistent SQLite + signed-cookie cart sync across requests and serverless containers, with automatic guest-to-user merge upon sign in/signup.
  - Promo codes: `TANVIR10` (10% off up to ₹150), `FIRST50` (₹50 off ₹299+), `SAVE100` (₹100 off ₹799+), plus instant UPI prepaid discount.
  - Online **UPI Payment QR**: Generates amount-locked NPCI `upi://pay` SVG QR codes (`qr.py`) targeting each seller's configured UPI ID.
- **Live Order Tracking & Cancellation**:
  - 4-stage milestone tracker (`Placed` → `Packed` → `Shipped` → `Delivered`) and one-click cancellation before dispatch with automatic inventory restoration.
- **Dedicated Supplier Studio Website (`/supplier`) (`0% Commission`)**:
  - Standalone seller portal at `/supplier` ([supplier.html](static/supplier.html), [supplier.css](static/css/supplier.css), [supplier.js](static/js/supplier.js)) with seller registration, **UPI Settings** (with live ₹200 QR preview), KPI overview, catalog management with image uploads (`/static/uploads/`), and order fulfillment.

## Project Structure

- [server.py](server.py) — Threaded HTTP server, static/cloud-media routing, and API dispatch
- [api_handlers.py](api_handlers.py) — REST JSON handlers for catalog, auth, cart, checkout, orders, reviews, PIN lookup, and supplier portal
- [backends.py](backends.py) — Storage adapters for Supabase (PostgREST), MongoDB, Redis (Upstash REST & TCP), Elasticsearch, and SQLite fallback
- [env_loader.py](env_loader.py) — Environment configuration loader (`.env` for local CLI dev only) and non-secret backend status helper
- [supabase_schema.sql](supabase_schema.sql) — PostgreSQL table definitions to run once in Supabase SQL Editor
- [db.py](db.py) — SQLite connection management and fallback relational schema
- [.env.example](.env.example) — Reference template for environment variables (Vercel / local `.env`)
- [auth.py](auth.py) — PBKDF2-SHA256 password hashing, HttpOnly session & cart tokens, and guest-to-user merge
- [qr.py](qr.py) — Pure-Python ISO/IEC 18004 QR Code SVG generator and UPI intent URI builder
- [placeholders.py](placeholders.py) — Dynamic SVG placeholders for apparel categories & default listings
- [seed_data.py](seed_data.py) — Idempotent core apparel category setup and database initialization
- [static/index.html](static/index.html), [static/css/styles.css](static/css/styles.css), [static/js/app.js](static/js/app.js) — Storefront SPA frontend (`/`)
- [static/supplier.html](static/supplier.html), [static/css/supplier.css](static/css/supplier.css), [static/js/supplier.js](static/js/supplier.js) — Dedicated Supplier Studio portal (`/supplier`)
- [tests/verify_app.py](tests/verify_app.py) — End-to-end integration test suite

## Cloud Architecture & Environment Variables

All credentials are loaded exclusively from environment variables (`Vercel Project Environment Variables` in production, or a gitignored `.env` locally via `server.py`). See [.env.example](.env.example) for the complete list:

| Domain | Service | Required Environment Variables |
| --- | --- | --- |
| Users, Orders & Payments | **Supabase** | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` (run [supabase_schema.sql](supabase_schema.sql) in SQL Editor) |
| Product Catalogue & Media | **MongoDB** | `MONGODB_URI`, optional `MONGODB_DB` |
| Shopping Cart & Sessions | **Redis** | `UPSTASH_REDIS_REST_URL` + `UPSTASH_REDIS_REST_TOKEN` (or `REDIS_URL`) |
| Product Search Engine | **Elasticsearch** | `ELASTICSEARCH_URL`, `ELASTICSEARCH_API_KEY` (or `ELASTICSEARCH_USERNAME`/`ELASTICSEARCH_PASSWORD`) |

When any service's variables are omitted (or `TANVIR_FORCE_SQLITE=1`), that domain automatically falls back to SQLite/local storage.

## Running Locally

```powershell
python server.py --port 8000
```

Open `http://127.0.0.1:8000/` for the storefront, or `http://127.0.0.1:8000/supplier` to register a supplier account, set your UPI ID, and publish clothing items.

## Running Automated Tests

```powershell
python -m unittest tests/verify_app.py -v
```
