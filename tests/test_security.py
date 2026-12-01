import os
import re
import sys
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import GmailConnection, Task, User, UserProfile, UserSettings, db
from app.services.crypto_service import ENC_PREFIX, TokenCipher


def _extract_meta_csrf(html_bytes: bytes) -> str:
    html = html_bytes.decode("utf-8", errors="ignore")
    m = re.search(r'<meta\s+name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html)
    assert m, "Missing <meta name='csrf-token'> in HTML response"
    return m.group(1)


def _extract_form_csrf(html_bytes: bytes) -> str:
    html = html_bytes.decode("utf-8", errors="ignore")
    m = re.search(r'<input[^>]+name=["\']csrf_token["\'][^>]+value=["\']([^"\']+)["\']', html)
    assert m, "Missing hidden csrf_token input in HTML form"
    return m.group(1)


class SecurityAuditTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(
            username="sec_student",
            email="sec_student@college.edu",
            full_name="Security Student",
        )
        self.user.set_password("StrongPass123!")
        db.session.add(self.user)
        db.session.flush()
        db.session.add(UserProfile(user_id=self.user.id, cgpa=8.5, branch="CSE", graduation_year=2027))
        db.session.add(UserSettings(user_id=self.user.id))
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login_with_csrf(self):
        page = self.client.get("/login")
        self.assertEqual(page.status_code, 200)
        token = _extract_form_csrf(page.data)
        res = self.client.post(
            "/login",
            data={"login_id": "sec_student", "password": "StrongPass123!", "csrf_token": token},
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dashboard", res.data)
        return _extract_meta_csrf(res.data)

    def test_html_form_csrf_protection_enforced(self):
        # Missing CSRF on POST /login is rejected with 400
        bad = self.client.post("/login", data={"login_id": "sec_student", "password": "StrongPass123!"})
        self.assertEqual(bad.status_code, 400)

        # Valid hidden form CSRF token succeeds
        csrf_token = self._login_with_csrf()
        self.assertTrue(csrf_token)

        # Authenticated POST form without CSRF fails with 400
        no_csrf = self.client.post("/tasks/create", data={"title": "Blocked Task"})
        self.assertEqual(no_csrf.status_code, 400)

        # With CSRF token succeeds
        tasks_page = self.client.get("/tasks/")
        form_token = _extract_form_csrf(tasks_page.data)
        ok = self.client.post(
            "/tasks/create",
            data={"title": "CSRF Protected Task", "priority": "High", "csrf_token": form_token},
            follow_redirects=True,
        )
        self.assertEqual(ok.status_code, 200)
        self.assertIsNotNone(Task.query.filter_by(user_id=self.user.id, title="CSRF Protected Task").first())

    def test_ajax_json_endpoints_require_csrf_header(self):
        csrf_token = self._login_with_csrf()
        task = Task(user_id=self.user.id, title="Toggle API Task", status="Pending", priority="Medium")
        db.session.add(task)
        db.session.commit()

        # Missing CSRF header on /api/tasks/<id>/toggle returns 400 JSON
        r_bad_api = self.client.post(f"/api/tasks/{task.id}/toggle")
        self.assertEqual(r_bad_api.status_code, 400)
        self.assertEqual(r_bad_api.get_json()["status"], "error")

        # Valid X-CSRFToken header toggles task
        r_ok_api = self.client.post(
            f"/api/tasks/{task.id}/toggle",
            headers={"X-CSRFToken": csrf_token, "X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(r_ok_api.status_code, 200)
        self.assertEqual(r_ok_api.get_json()["task_status"], "Completed")

        # Missing CSRF header on /toggle-theme returns 400
        r_bad_theme = self.client.post("/toggle-theme", data={"theme": "dark"})
        self.assertEqual(r_bad_theme.status_code, 400)

        # Valid X-CSRFToken succeeds
        r_ok_theme = self.client.post(
            "/toggle-theme",
            data={"theme": "dark"},
            headers={"X-CSRFToken": csrf_token, "X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(r_ok_theme.status_code, 200)

        # Missing CSRF header on /chat/send returns 400 JSON
        r_bad_chat = self.client.post("/chat/send", json={"message": "hello"})
        self.assertEqual(r_bad_chat.status_code, 400)

    def test_gmail_disconnect_requires_post_and_csrf(self):
        csrf_token = self._login_with_csrf()
        db.session.add(
            GmailConnection(
                user_id=self.user.id,
                email_address="sec@gmail.com",
                access_token=TokenCipher.encrypt_token("ya29.test"),
            )
        )
        db.session.commit()

        # GET must not revoke Gmail connection (405 Method Not Allowed)
        r_get = self.client.get("/gmail/disconnect")
        self.assertEqual(r_get.status_code, 405)
        self.assertIsNotNone(GmailConnection.query.filter_by(user_id=self.user.id).first())

        # POST without CSRF must fail (400)
        r_no_csrf = self.client.post("/gmail/disconnect")
        self.assertEqual(r_no_csrf.status_code, 400)
        self.assertIsNotNone(GmailConnection.query.filter_by(user_id=self.user.id).first())

        # POST with CSRF succeeds
        r_ok = self.client.post("/gmail/disconnect", data={"csrf_token": csrf_token}, follow_redirects=True)
        self.assertEqual(r_ok.status_code, 200)
        self.assertIsNone(GmailConnection.query.filter_by(user_id=self.user.id).first())

    def test_oauth_callbacks_and_supabase_session_csrf(self):
        # 1. GET /gmail/callback keeps OAuth state protection without CSRF blocking GET
        self._login_with_csrf()
        r_gm_bad_state = self.client.get("/gmail/callback?state=wrong&code=abc", follow_redirects=True)
        self.assertEqual(r_gm_bad_state.status_code, 200)
        self.assertIn(b"Invalid OAuth state parameter", r_gm_bad_state.data)

        # 2. Logout and verify Supabase fragment callback renders CSRF meta tag & enforces POST CSRF
        self.client.get("/logout")
        cb_page = self.client.get("/auth/supabase/callback")
        self.assertEqual(cb_page.status_code, 200)
        sb_csrf = _extract_meta_csrf(cb_page.data)

        r_sb_no_csrf = self.client.post("/auth/supabase/session", json={"access_token": "tok"})
        self.assertEqual(r_sb_no_csrf.status_code, 400)

        with patch(
            "app.services.supabase_auth_service.SupabaseAuthService.verify_access_token",
            return_value={
                "supabase_uid": "sb-sec-uid",
                "email": "sec_student@college.edu",
                "full_name": "Security Student",
                "email_verified": True,
            },
        ):
            r_sb_ok = self.client.post(
                "/auth/supabase/session",
                json={"access_token": "valid-mock-jwt"},
                headers={"X-CSRFToken": sb_csrf},
            )
        self.assertEqual(r_sb_ok.status_code, 200)
        self.assertEqual(r_sb_ok.get_json()["status"], "ok")

    def test_cookie_security_fernet_and_upload_isolation(self):
        # Cookie flags
        self.assertTrue(self.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(self.app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertTrue(self.app.config["REMEMBER_COOKIE_HTTPONLY"])
        self.assertEqual(self.app.config["REMEMBER_COOKIE_SAMESITE"], "Lax")

        # Allowed upload extensions & no public /uploads route
        self.assertEqual(self.app.config["ALLOWED_EXTENSIONS"], {"txt", "eml", "csv"})
        self.assertEqual(self.client.get("/uploads/.gitkeep").status_code, 404)

        # Production cookie & valid Fernet check
        old_env = dict(os.environ)
        try:
            os.environ["DATABASE_URL"] = "sqlite:///:memory:"
            os.environ["SCHEDULER_ENABLED"] = "false"
            os.environ["SECRET_KEY"] = "strong-production-secret-key-987654321"
            os.environ["TOKEN_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
            prod_app = create_app("production")
            self.assertTrue(prod_app.config["SESSION_COOKIE_SECURE"])
            self.assertTrue(prod_app.config["REMEMBER_COOKIE_SECURE"])
            with prod_app.app_context():
                enc = TokenCipher.encrypt_token("ya29.sample_oauth_token")
                self.assertTrue(enc.startswith(ENC_PREFIX))
                self.assertEqual(TokenCipher.decrypt_token(enc), "ya29.sample_oauth_token")
        finally:
            os.environ.clear()
            os.environ.update(old_env)


if __name__ == "__main__":
    unittest.main()
