import os
import sys
import unittest

from cryptography.fernet import Fernet
from flask import url_for

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import normalize_database_url
from app.models import db


class RenderReadinessTestCase(unittest.TestCase):
    def test_normalize_database_url_converts_legacy_postgres_scheme(self):
        self.assertEqual(
            normalize_database_url("postgres://user:pass@host:5432/studentdb"),
            "postgresql://user:pass@host:5432/studentdb",
        )
        self.assertEqual(
            normalize_database_url("postgresql://user:pass@host:5432/studentdb"),
            "postgresql://user:pass@host:5432/studentdb",
        )
        self.assertEqual(
            normalize_database_url("sqlite:///student_email_system.db"),
            "sqlite:///student_email_system.db",
        )

    def test_health_endpoints_return_200_and_db_status(self):
        app = create_app("testing")
        with app.app_context():
            db.create_all()
        with app.test_client() as client:
            for path in ("/health", "/healthz"):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 200)
                data = resp.get_json()
                self.assertEqual(data["status"], "ok")
                self.assertEqual(data["database"], "connected")

    def test_proxy_fix_honors_forwarded_https_headers(self):
        app = create_app("testing")
        app.config["SERVER_NAME"] = None
        with app.test_client() as client:
            # Verify Flask generates https:// external callback URLs behind Render's TLS proxy
            @app.route("/_proxy_test")
            def _proxy_test():
                return url_for("gmail.callback", _external=True)

            resp = client.get(
                "/_proxy_test",
                headers={
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Host": "studentai.onrender.com",
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.get_data(as_text=True), "https://studentai.onrender.com/gmail/callback")

    def test_production_rejects_missing_or_insecure_keys(self):
        old_env = dict(os.environ)
        try:
            os.environ["DATABASE_URL"] = "sqlite:///:memory:"
            os.environ["SCHEDULER_ENABLED"] = "false"
            os.environ["SECRET_KEY"] = "student-ai-email-secret-key-2026-production-ready"
            os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
            with self.assertRaises(RuntimeError):
                create_app("production")

            os.environ["SECRET_KEY"] = "prod-strong-secret-key-value-123456"
            os.environ["TOKEN_ENCRYPTION_KEY"] = ""
            with self.assertRaises(RuntimeError):
                create_app("production")

            os.environ["TOKEN_ENCRYPTION_KEY"] = "arbitrary-non-fernet-passphrase"
            with self.assertRaises(RuntimeError):
                create_app("production")

            os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
            os.environ.pop("GOOGLE_REDIRECT_URI", None)
            prod_app = create_app("production")
            self.assertFalse(prod_app.config["DEBUG"])
            self.assertTrue(prod_app.config["SESSION_COOKIE_SECURE"])
            self.assertEqual(prod_app.config["GOOGLE_REDIRECT_URI"], "")

            os.environ["GOOGLE_REDIRECT_URI"] = "https://studentai.onrender.com/gmail/callback"
            prod_app_explicit = create_app("production")
            self.assertEqual(
                prod_app_explicit.config["GOOGLE_REDIRECT_URI"],
                "https://studentai.onrender.com/gmail/callback",
            )
        finally:
            os.environ.clear()
            os.environ.update(old_env)


if __name__ == "__main__":
    unittest.main()
