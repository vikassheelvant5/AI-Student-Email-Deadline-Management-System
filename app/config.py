import os
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
ENV_FILE = os.path.join(BASE_DIR, ".env")

# Load environment variables deterministically from project .env
if os.path.exists(ENV_FILE):
    load_dotenv(dotenv_path=ENV_FILE, override=True)
else:
    load_dotenv()


class Config:
    """Base application configuration."""

    SECRET_KEY = os.environ.get(
        "SECRET_KEY", "student-ai-email-secret-key-2026-production-ready"
    )

    # Database: Default to SQLite fallback in the project root, support MySQL via DATABASE_URL
    # Example MySQL URL: mysql+pymysql://user:password@localhost/student_email_db
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", f"sqlite:///{os.path.join(BASE_DIR, 'student_email_system.db')}"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
    }

    # Upload configuration
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max upload
    ALLOWED_EXTENSIONS = {"txt", "eml", "csv", "png", "jpg", "jpeg"}
    SEND_FILE_MAX_AGE_DEFAULT = 3600

    # Session & Cookie Security
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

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
    SESSION_COOKIE_SECURE = True


config_by_name = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
    "default": DevelopmentConfig,
}
