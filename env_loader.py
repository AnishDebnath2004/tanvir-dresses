"""Environment variable loading and non-secret backend configuration status."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent


def load_local_env(env_path: Path | None = None, *, override: bool = False) -> list[str]:
    """Load key=value pairs from a local .env file without overwriting OS env vars.

    Intended only for local CLI server startup (`server.py:main()`). Serverless
    runtimes and isolated unit tests read directly from `os.environ`.
    """
    target = Path(env_path) if env_path is not None else (BASE_DIR / ".env")
    if not target.exists() or not target.is_file():
        return []

    loaded: list[str] = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if (len(val) >= 2) and ((val[0] == val[-1]) and val[0] in {"'", '"'}):
            val = val[1:-1]
        if override or key not in os.environ:
            os.environ[key] = val
            loaded.append(key)
    return loaded


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return default


def force_sqlite_enabled() -> bool:
    """Return True when tests or local debugging explicitly force SQLite fallback."""
    return _env("TANVIR_FORCE_SQLITE").lower() in {"1", "true", "yes", "on"}


def get_supabase_config() -> tuple[str, str]:
    """Return `(url, key)` for Supabase if enabled and configured."""
    if force_sqlite_enabled():
        return "", ""
    url = _env("SUPABASE_URL").rstrip("/")
    key = _env("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SECRET_KEY", "SUPABASE_ANON_KEY")
    if not (url and key):
        return "", ""
    return url, key


def get_mongodb_config() -> tuple[str, str]:
    """Return `(uri, db_name)` for MongoDB if enabled and configured."""
    if force_sqlite_enabled():
        return "", ""
    uri = _env("MONGODB_URI", "MONGO_URI")
    if not uri:
        return "", ""
    db_name = _env("MONGODB_DB", "MONGO_DB", default="tanvir_dresses")
    return uri, db_name


def get_redis_config() -> dict[str, str]:
    """Return Redis connection config for Upstash REST or standard `REDIS_URL`."""
    if force_sqlite_enabled():
        return {}
    upstash_url = _env("UPSTASH_REDIS_REST_URL", "KV_REST_API_URL").rstrip("/")
    upstash_token = _env("UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_TOKEN")
    if upstash_url and upstash_token:
        return {
            "mode": "upstash",
            "url": upstash_url,
            "token": upstash_token,
        }
    redis_url = _env("REDIS_URL")
    if redis_url:
        return {
            "mode": "redis",
            "url": redis_url,
        }
    return {}


def get_elasticsearch_config() -> dict[str, str]:
    """Return Elasticsearch connection settings if enabled and configured."""
    if force_sqlite_enabled():
        return {}
    url = _env("ELASTICSEARCH_URL").rstrip("/")
    if not url:
        return {}
    return {
        "url": url,
        "api_key": _env("ELASTICSEARCH_API_KEY"),
        "username": _env("ELASTICSEARCH_USERNAME"),
        "password": _env("ELASTICSEARCH_PASSWORD"),
        "index": _env("ELASTICSEARCH_INDEX", default="tanvir_products"),
    }


def supabase_configured() -> bool:
    return bool(get_supabase_config()[0])


def mongodb_configured() -> bool:
    return bool(get_mongodb_config()[0])


def redis_configured() -> bool:
    return bool(get_redis_config())


def elasticsearch_configured() -> bool:
    return bool(get_elasticsearch_config())


def get_email_config() -> dict[str, Any]:
    """Return email transport config for Resend HTTPS API or SMTP (Gmail / custom)."""
    if force_sqlite_enabled():
        return {}
    resend_key = _env("RESEND_API_KEY")
    from_addr = _env("EMAIL_FROM", "SMTP_FROM", "RESEND_FROM")
    if resend_key:
        return {
            "provider": "resend",
            "api_key": resend_key,
            "from_email": from_addr or "TANVIR DRESSES <onboarding@resend.dev>",
        }
    smtp_user = _env("SMTP_USER", "SMTP_USERNAME")
    smtp_pass = _env("SMTP_PASS", "SMTP_PASSWORD")
    smtp_host = _env("SMTP_HOST") or ("smtp.gmail.com" if (smtp_user and smtp_pass) else "")
    if smtp_host:
        port_raw = _env("SMTP_PORT", default="587")
        try:
            port = int(port_raw)
        except ValueError:
            port = 587
        use_ssl_raw = _env("SMTP_USE_SSL").lower()
        use_ssl = (port == 465) if not use_ssl_raw else (use_ssl_raw in {"1", "true", "yes", "on"})
        return {
            "provider": "smtp",
            "host": smtp_host,
            "port": port,
            "user": smtp_user,
            "password": smtp_pass,
            "use_ssl": use_ssl,
            "from_email": from_addr or smtp_user or "no-reply@tanvirdresses.com",
        }
    return {}


def email_configured() -> bool:
    return bool(get_email_config())


def sqlite_fallback_needed() -> bool:
    """Return True when any storage domain falls back to local SQLite."""
    return not (supabase_configured() and mongodb_configured() and redis_configured())


def storage_status() -> dict[str, Any]:
    """Return non-secret backend status summary for health diagnostics."""
    redis_cfg = get_redis_config()
    email_cfg = get_email_config()
    return {
        "users_orders_payments": "supabase" if supabase_configured() else "sqlite",
        "product_catalogue": "mongodb" if mongodb_configured() else "sqlite",
        "uploaded_media": "mongodb" if mongodb_configured() else "local_disk",
        "cart_and_sessions": f"redis:{redis_cfg['mode']}" if redis_cfg else "sqlite",
        "search_engine": (
            "elasticsearch"
            if elasticsearch_configured()
            else ("mongodb" if mongodb_configured() else "sqlite")
        ),
        "email_delivery": email_cfg.get("provider", "unconfigured"),
        "forced_sqlite": force_sqlite_enabled(),
    }
