"""Vercel Python serverless function entrypoint for TANVIR DRESSES."""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db import DEFAULT_DB_PATH
from server import TanvirDressesHandlerMixin


class handler(TanvirDressesHandlerMixin, BaseHTTPRequestHandler):
    """Vercel serverless HTTP request handler."""

    db_path = DEFAULT_DB_PATH
    auto_seed = True
