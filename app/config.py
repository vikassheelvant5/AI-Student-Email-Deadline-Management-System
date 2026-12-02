import importlib.util
import os
import platform
import ssl
import sys
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from cryptography.fernet import Fernet
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
ENV_FILE = os.path.join(BASE_DIR, ".env")

# Load environment variables deterministically from project .env without
# clobbering platform-provided production environment variables.
if os.path.exists(ENV_FILE):
    load_dotenv(dotenv_path=ENV_FILE, override=False)
else:
    load_dotenv()

_INSECURE_SECRET_DEFAULTS = {
    "",
    "student-ai-email-secret-key-2026-production-ready",
    "student-ai-email-secret-key-change-in-production",
    "student-ai-fallback-key",
    "dev",
    "secret",
    "change-me",
}


def is_cloudflare_worker() -> bool:
    """Return True when running inside Cloudflare Python Workers (Pyodide/Wasm) or explicit CF mode."""
    return (
        "pyodide" in sys.modules
        or platform.machine().lower() == "wasm32"
        or os.environ.get("CLOUDFLARE_WORKERS", "").strip().lower() in ("1", "true", "yes")
    )


def normalize_database_url(raw_url: str | None) -> str | None:
    """Normalize postgres:// URLs and select pure-Python pg8000 on Cloudflare Workers."""
    if not raw_url:
        return None
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]

    if (
        is_cloudflare_worker()
        and cleaned.startswith("postgresql://")
        and importlib.util.find_spec("psycopg2") is None
        and importlib.util.find_spec("pg8000") is not None
    ):
        cleaned = "postgresql+pg8000://" + cleaned[len("postgresql://") :]
    return cleaned


def build_engine_options(db_url: str) -> tuple[str, dict]:
    """Return (normalized_url, sqlalchemy_engine_options) safe across SQLite, psycopg2, and pg8000."""
    if not db_url:
        return db_url, {"pool_pre_ping": True}

    if db_url.startswith("sqlite:"):
        return db_url, {"pool_pre_ping": True}

    engine_opts: dict = {"pool_pre_ping": True, "pool_recycle": 300}
    if db_url.startswith("postgresql+pg8000://"):
        parsed = urlparse(db_url)
        query = parse_qs(parsed.query, keep_blank_values=True)
        ssl_modes = query.pop("sslmode", [])
        if ssl_modes:
            mode = (ssl_modes[-1] or "").strip().lower()
            if mode and mode != "disable":
                engine_opts["connect_args"] = {"ssl_context": ssl.create_default_context()}
            new_query = urlencode(query, doseq=True)
            db_url = urlunparse(parsed._replace(query=new_query))
    return db_url, engine_opts


def validate_production_config(cfg) -> None:
    """Ensure production does not start with missing or insecure fallback keys."""
    secret_key = (cfg.get("SECRET_KEY") or "").strip()
    if not secret_key or secret_key in _INSECURE_SECRET_DEFAULTS or len(secret_key) < 16:
        raise RuntimeError(
            "Production startup blocked: set a strong SECRET_KEY environment variable "
            "(minimum 16 characters; development defaults are disallowed in production)."
        )

    token_key = (cfg.get("TOKEN_ENCRYPTION_KEY") or "").strip()
    if not token_key or token_key in _INSECURE_SECRET_DEFAULTS:
        raise RuntimeError(
            "Production startup blocked: set a dedicated TOKEN_ENCRYPTION_KEY environment "
            "variable for encrypting OAuth tokens at rest."
        )
    try:
        Fernet(token_key.encode("utf-8"))
    except Exception as err:
        raise RuntimeError(
            "Production startup blocked: TOKEN_ENCRYPTION_KEY must be a valid "
            "32-byte url-safe base64-encoded Fernet key."
        ) from err


class Config:
    """Base application configuration."""

    SECRET_KEY = os.environ.get(
        "SECRET_KEY", "student-ai-email-secret-key-2026-production-ready"
    )

    # Database: Support PostgreSQL/MySQL via DATABASE_URL, with local SQLite fallback
    _default_sqlite_uri = f"sqlite:///{os.path.join(BASE_DIR, 'student_email_system.db')}"
    _raw_db_uri = normalize_database_url(os.environ.get("DATABASE_URL")) or _default_sqlite_uri
    SQLALCHEMY_DATABASE_URI, SQLALCHEMY_ENGINE_OPTIONS = build_engine_options(_raw_db_uri)

    # Upload configuration (aligned strictly to supported email text formats)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max upload
    ALLOWED_EXTENSIONS = {"txt", "eml", "csv"}
    SEND_FILE_MAX_AGE_DEFAULT = 3600

    # Session, Remember-Me & CSRF Cookie Security
    WTF_CSRF_ENABLED = True
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    # Background Scheduler
    SCHEDULER_API_ENABLED = False

    # Mail/SMTP settings (optional real notifications)
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() in ["true", "on", "1"]
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", None)
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", None)
    MAIL_DEFAULT_SENDER = os.environ.get(
        "MAIL_DEFAULT_SENDER", "notifications@studentai.edu"
    )

    # AI Model Settings: Default to fast local extractive engine; set USE_TRANSFORMERS=true in .env to use BART/T5
    USE_TRANSFORMERS = os.environ.get("USE_TRANSFORMERS", "false").lower() in [
        "true",
        "on",
        "1",
    ]
    SUMMARIZATION_MODEL = os.environ.get(
        "SUMMARIZATION_MODEL", "facebook/bart-large-cnn"
    )
    EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "all-MiniLM-L6-v2")

    # Google OAuth 2.0 & Gmail API Settings (Separate Mailbox Permission)
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI = os.environ.get(
        "GOOGLE_REDIRECT_URI", "http://127.0.0.1:5000/gmail/callback"
    )
    GOOGLE_CLIENT_SECRETS_FILE = os.environ.get(
        "GOOGLE_CLIENT_SECRETS_FILE", os.path.join(BASE_DIR, "client_secret.json")
    )
    GMAIL_SCOPES = [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/userinfo.email",
        "openid",
    ]

    # Supabase Auth Settings (User Identity Login Only)
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "").strip()
    SUPABASE_JWT_SECRET = os.environ.get("SUPABASE_JWT_SECRET", "").strip()
    SUPABASE_REDIRECT_URI = os.environ.get("SUPABASE_REDIRECT_URI", "").strip()

    # Symmetric Encryption Key for Stored OAuth Refresh Tokens
    TOKEN_ENCRYPTION_KEY = os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip()


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    SERVER_NAME = "localhost.localdomain"


class ProductionConfig(Config):
    DEBUG = False
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()


config_by_name = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
    "default": DevelopmentConfig,
}
