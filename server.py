"""Standalone threaded HTTP server for the TANVIR DRESSES web application."""

from __future__ import annotations

import argparse
import gzip
import json
import mimetypes
import os
import threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from api_handlers import UPLOAD_DIR, ApiError, handle_api_request
from db import BASE_DIR, DEFAULT_DB_PATH, IS_VERCEL
from env_loader import sqlite_fallback_needed
from placeholders import render_placeholder_svg
from seed_data import seed_database

STATIC_DIR = (BASE_DIR / "static").resolve()
MAX_BODY_BYTES = 4 * 1024 * 1024
_SEED_LOCK = threading.Lock()
_SEEDED_PATHS: set[Path] = set()

# Ensure SVG and modern asset MIME types resolve cleanly on Windows
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _ensure_seeded(db_path: Path) -> None:
    """Seed the target database once per process or if its file is missing."""
    resolved = db_path.resolve()
    if resolved in _SEEDED_PATHS and resolved.exists():
        return
    with _SEED_LOCK:
        if resolved not in _SEEDED_PATHS or not resolved.exists():
            seed_database(resolved)
            _SEEDED_PATHS.add(resolved)


def _resolve_request_target(raw_path: str) -> tuple[str, str]:
    """Resolve effective request path and query string, including Vercel rewrites."""
    parsed = urlparse(raw_path)
    req_path = parsed.path
    query_string = parsed.query
    if req_path in ("/api/index", "/api/index.py"):
        params = parse_qs(parsed.query, keep_blank_values=True)
        rewritten = params.pop("__path", [])
        if rewritten and rewritten[0]:
            target = rewritten[0]
            req_path = target if target.startswith("/") else f"/{target}"
            query_string = urlencode(params, doseq=True)
    return req_path, query_string


class TanvirDressesHandlerMixin:
    """Shared HTTP request handling mixin for local server and Vercel handler."""

    server_version = "TanvirDressesHTTP/1.0"
    db_path: Path = DEFAULT_DB_PATH
    auto_seed: bool = False

    def log_message(self, format: str, *args: Any) -> None:
        # Keep server stdout clean during test runs unless VERBOSE_HTTP=1
        if os.environ.get("VERBOSE_HTTP") == "1":
            super().log_message(format, *args)

    def _maybe_gzip(self, raw: bytes, content_type: str) -> tuple[bytes, bool]:
        if len(raw) < 512:
            return raw, False
        accept = str(self.headers.get("Accept-Encoding") or "").lower()
        if "gzip" not in accept:
            return raw, False
        ctype = content_type.lower()
        if not any(t in ctype for t in ("json", "text/", "javascript", "svg", "xml")):
            return raw, False
        return gzip.compress(raw, compresslevel=5), True

    def _send_json(
        self,
        status: int,
        data: dict[str, Any],
        cookies: list[tuple[str, str]] | None = None,
    ) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        body, is_gz = self._maybe_gzip(raw, "application/json; charset=utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, val in cookies or []:
            jar = SimpleCookie()
            jar[name] = val
            jar[name]["path"] = "/"
            jar[name]["httponly"] = True
            jar[name]["samesite"] = "Lax"
            if IS_VERCEL:
                jar[name]["secure"] = True
            if val == "":
                jar[name]["max-age"] = 0
            else:
                jar[name]["max-age"] = 60 * 60 * 24 * 14
            self.send_header("Set-Cookie", jar[name].OutputString())
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path, *, cache_control: str | None = None) -> None:
        if not file_path.exists() or not file_path.is_file():
            self._send_json(404, {"error": "File not found."})
            return
        data = file_path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(file_path))
        content_type = ctype or "application/octet-stream"
        body, is_gz = self._maybe_gzip(data, content_type)
        default_cc = (
            "no-cache"
            if file_path.suffix in (".html", ".js", ".css")
            else "public, max-age=604800, stale-while-revalidate=86400"
        )
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control or default_cc)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ApiError(400, "Invalid Content-Length header.") from exc
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "Request payload exceeds 4 MB limit.")
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "Invalid JSON request body.") from exc
        if not isinstance(parsed, dict):
            raise ApiError(400, "JSON body must be an object.")
        return parsed

    def _dispatch_api(self, method: str) -> None:
        req_path, query_string = _resolve_request_target(self.path)
        target_db = Path(self.db_path).resolve()
        try:
            if self.auto_seed and sqlite_fallback_needed():
                _ensure_seeded(target_db)
            body = self._read_json_body() if method in ("POST", "PATCH", "PUT") else {}
            status, data, cookies = handle_api_request(
                method=method,
                path=req_path,
                query_string=query_string,
                cookie_header=self.headers.get("Cookie"),
                body=body,
                db_path=target_db,
            )
            self._send_json(status, data, cookies)
        except ApiError as err:
            self._send_json(err.status, {"error": err.message})
        except Exception as exc:
            self._send_json(500, {"error": f"Internal server error: {exc}"})

    def do_GET(self) -> None:
        req_path, _ = _resolve_request_target(self.path)

        if req_path.startswith("/api/placeholder/"):
            slug = req_path[len("/api/placeholder/"):].strip("/")
            svg_bytes = render_placeholder_svg(slug).encode("utf-8")
            body, is_gz = self._maybe_gzip(svg_bytes, "image/svg+xml; charset=utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            if is_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=604800, stale-while-revalidate=86400")
            self.end_headers()
            self.wfile.write(body)
            return

        if req_path.startswith("/api/"):
            self._dispatch_api("GET")
            return

        if req_path == "/" or req_path == "/index.html":
            self._send_file(STATIC_DIR / "index.html")
            return

        if req_path in ("/supplier", "/supplier/", "/supplier.html") or req_path.startswith("/supplier/"):
            self._send_file(STATIC_DIR / "supplier.html")
            return

        if req_path.startswith("/static/uploads/"):
            rel_upload = req_path[len("/static/uploads/"):].lstrip("/")
            upload_root = UPLOAD_DIR.resolve()
            target_upload = (upload_root / rel_upload).resolve()
            if not target_upload.is_relative_to(upload_root):
                self._send_json(403, {"error": "Forbidden path."})
                return
            from backends import get_cloud_uploaded_image

            cloud_media = get_cloud_uploaded_image(target_upload.name)
            if cloud_media is not None:
                raw_bytes, ctype = cloud_media
                body, is_gz = self._maybe_gzip(raw_bytes, ctype)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                if is_gz:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.end_headers()
                if getattr(self, "command", "GET") != "HEAD":
                    self.wfile.write(body)
                return
            self._send_file(target_upload, cache_control="public, max-age=31536000, immutable")
            return

        if req_path.startswith("/static/"):
            rel = req_path[len("/static/"):].lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            if not target.is_relative_to(STATIC_DIR):
                self._send_json(403, {"error": "Forbidden path."})
                return
            self._send_file(target)
            return

        # SPA fallback for clean browser routes
        self._send_file(STATIC_DIR / "index.html")

    def do_POST(self) -> None:
        req_path, _ = _resolve_request_target(self.path)
        if req_path.startswith("/api/"):
            self._dispatch_api("POST")
        else:
            self._send_json(404, {"error": "Not found."})

    def do_PATCH(self) -> None:
        req_path, _ = _resolve_request_target(self.path)
        if req_path.startswith("/api/"):
            self._dispatch_api("PATCH")
        else:
            self._send_json(404, {"error": "Not found."})

    def do_DELETE(self) -> None:
        req_path, _ = _resolve_request_target(self.path)
        if req_path.startswith("/api/"):
            self._dispatch_api("DELETE")
        else:
            self._send_json(404, {"error": "Not found."})


def make_handler(db_path: Path | None = None, *, auto_seed: bool = False):
    """Create a request handler bound to a specific SQLite database path."""
    bound_db = Path(db_path or DEFAULT_DB_PATH).resolve()
    seed_on_request = auto_seed

    class TanvirDressesRequestHandler(TanvirDressesHandlerMixin, BaseHTTPRequestHandler):
        db_path = bound_db
        auto_seed = seed_on_request

    return TanvirDressesRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Initialize database, seed demo data, and bind ThreadingHTTPServer."""
    target_db = Path(db_path or DEFAULT_DB_PATH).resolve()
    seed_database(target_db)
    handler_cls = make_handler(target_db)
    return ThreadingHTTPServer((host, port), handler_cls)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the TANVIR DRESSES Marketplace Server")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--db", default=os.environ.get("TANVIR_DRESSES_DB") or os.environ.get("MEESHO_DB", str(DEFAULT_DB_PATH)))
    args = parser.parse_args()

    os.environ.setdefault("VERBOSE_HTTP", "1")
    from env_loader import load_local_env

    load_local_env()
    srv = create_server(host=args.host, port=args.port, db_path=args.db)
    print(f"TANVIR DRESSES running at http://{args.host}:{srv.server_port}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
