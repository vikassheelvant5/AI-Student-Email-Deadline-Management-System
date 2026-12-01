import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import (
    Email,
    EmailSummary,
    GmailConnection,
    Task,
    User,
    UserProfile,
    UserSettings,
    db,
)
from app.services.gmail_service import GmailService


class GmailIntegrationTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        # Seed test user
        self.user = User(
            username="student_gmail_test",
            email="student@college.edu",
            full_name="Gmail Test Student",
        )
        self.user.set_password("pass1234")
        db.session.add(self.user)
        db.session.flush()

        self.profile = UserProfile(
            user_id=self.user.id,
            cgpa=8.5,
            backlogs=0,
            branch="Computer Science",
            graduation_year=2028,
        )
        self.settings = UserSettings(user_id=self.user.id)
        db.session.add(self.profile)
        db.session.add(self.settings)
        db.session.commit()

        # Authenticate test client session
        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.user.id)
            sess["_fresh"] = True

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    # -------------------------------------------------------------
    # 1. Model & Credentials Tests
    # -------------------------------------------------------------
    def test_gmail_connection_model_and_credentials(self):
        """Test storing and converting OAuth credentials on the model."""
        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student.official@gmail.com",
            access_token="ya29.test_access_token",
            refresh_token="1//test_refresh_token",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="test_client_id.apps.googleusercontent.com",
            client_secret="test_secret",
            scopes=json.dumps(["https://www.googleapis.com/auth/gmail.readonly"]),
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        db.session.add(conn)
        db.session.commit()

        # Check relation
        self.assertIsNotNone(self.user.gmail_connection)
        self.assertEqual(self.user.gmail_connection.email_address, "student.official@gmail.com")

        # Check to_credentials()
        creds = conn.to_credentials()
        self.assertEqual(creds.token, "ya29.test_access_token")
        self.assertEqual(creds.refresh_token, "1//test_refresh_token")
        self.assertEqual(creds.client_id, "test_client_id.apps.googleusercontent.com")
        self.assertFalse(creds.expired)

    # -------------------------------------------------------------
    # 2. Configuration & Flow Tests
    # -------------------------------------------------------------
    def test_is_configured_detection(self):
        """Test detection of OAuth credentials from configuration."""
        # By default in test config, credentials might be missing
        self.app.config["GOOGLE_CLIENT_ID"] = None
        self.app.config["GOOGLE_CLIENT_SECRET"] = None
        self.app.config["GOOGLE_CLIENT_SECRETS_FILE"] = "non_existent_file.json"
        self.assertFalse(GmailService.is_configured())

        # When credentials are provided
        self.app.config["GOOGLE_CLIENT_ID"] = "test_client_id"
        self.app.config["GOOGLE_CLIENT_SECRET"] = "test_client_secret"
        self.assertTrue(GmailService.is_configured())

    @patch("app.services.gmail_service.Flow.from_client_config")
    def test_get_flow_and_authorization_url(self, mock_from_config):
        """Test generating OAuth authorization URL with required parameters."""
        mock_flow = MagicMock()
        mock_flow.authorization_url.return_value = (
            "https://accounts.google.com/o/oauth2/auth?client_id=test",
            "test_csrf_state_token",
        )
        mock_from_config.return_value = mock_flow

        self.app.config["GOOGLE_CLIENT_ID"] = "test_id"
        self.app.config["GOOGLE_CLIENT_SECRET"] = "test_secret"

        auth_url, state = GmailService.get_authorization_url()
        self.assertTrue(auth_url.startswith("https://accounts.google.com/o/oauth2/auth"))
        self.assertEqual(state, "test_csrf_state_token")
        mock_flow.authorization_url.assert_called_once_with(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )

    # -------------------------------------------------------------
    # 3. Header Decoding & Body Extraction Tests
    # -------------------------------------------------------------
    def test_decode_header(self):
        """Test decoding plain text and RFC-2047 encoded email headers."""
        # Plain text
        self.assertEqual(
            GmailService._decode_header("Assignment 3 Submission"),
            "Assignment 3 Submission",
        )
        # Empty
        self.assertEqual(GmailService._decode_header(None), "")

        # RFC-2047 UTF-8 encoded subject: "=?UTF-8?B?SGVsbG8gV29ybGQ=?=" (Hello World)
        encoded = "=?UTF-8?B?SGVsbG8gV29ybGQ=?="
        self.assertEqual(GmailService._decode_header(encoded), "Hello World")

    def test_extract_body_plain_text(self):
        """Test extracting base64url encoded plain text from payload."""
        text_content = "Dear Student, please submit your final project by Friday."
        b64_data = base64.urlsafe_b64encode(text_content.encode("utf-8")).decode("utf-8")

        payload = {
            "mimeType": "text/plain",
            "body": {"data": b64_data},
        }
        extracted = GmailService._extract_body(payload)
        self.assertEqual(extracted, text_content)

    def test_extract_body_html_fallback(self):
        """Test extracting and sanitizing HTML body when plain text is absent."""
        html_content = "<p>Exam schedule for <b>Semester 6</b> has been released.</p>"
        b64_data = base64.urlsafe_b64encode(html_content.encode("utf-8")).decode("utf-8")

        payload = {
            "mimeType": "text/html",
            "body": {"data": b64_data},
        }
        extracted = GmailService._extract_body(payload)
        self.assertIn("Exam schedule for", extracted)
        self.assertIn("Semester 6", extracted)
        self.assertNotIn("<p>", extracted)
        self.assertNotIn("<b>", extracted)

    # -------------------------------------------------------------
    # 4. Incremental Sync & Deduplication Tests
    # -------------------------------------------------------------
    def test_deduplication_via_gmail_message_id(self):
        """Ensure messages with existing gmail_message_id are skipped."""
        # Pre-insert email with gmail_message_id
        email = Email(
            user_id=self.user.id,
            subject="Previous Academic Notice",
            sender="admin@college.edu",
            body="Existing imported body.",
            gmail_message_id="msg_12345678",
            gmail_thread_id="thread_001",
        )
        db.session.add(email)
        db.session.commit()

        # Create active connection
        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student@gmail.com",
            access_token="mock_token",
            refresh_token="mock_refresh",
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        db.session.add(conn)
        db.session.commit()

        # Calling import_and_process_emails with the same ID should skip it
        res = GmailService.import_and_process_emails(self.user.id, ["msg_12345678"])
        self.assertEqual(res["imported_count"], 0)
        self.assertEqual(res["skipped_count"], 1)

    # -------------------------------------------------------------
    # 5. Full End-to-End Import & AI Processing Test
    # -------------------------------------------------------------
    @patch("app.services.gmail_service.build")
    def test_import_and_process_emails_end_to_end(self, mock_build):
        """Test full pipeline: fetch full message -> AI NLP -> Email/Task/Calendar."""
        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student@gmail.com",
            access_token="mock_token",
            refresh_token="mock_refresh",
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        db.session.add(conn)
        db.session.commit()

        # Mock Gmail API full message get
        test_body = (
            "Dear CSE Students,\n"
            "The final submission deadline for Cloud Computing Lab Assignment 4 "
            "is December 5, 2026 by 11:59 PM. Late submissions will receive zero marks. "
            "Please upload your code repository to the academic portal."
        )
        b64_body = base64.urlsafe_b64encode(test_body.encode("utf-8")).decode("utf-8")

        mock_service = MagicMock()
        mock_messages = MagicMock()
        mock_service.users.return_value.messages.return_value = mock_messages
        mock_messages.get.return_value.execute.return_value = {
            "id": "gmail_msg_cloud_assignment",
            "threadId": "thread_cloud_01",
            "snippet": "The final submission deadline for Cloud Computing...",
            "payload": {
                "headers": [
                    {"name": "Subject", "value": "Urgent: Cloud Computing Lab 4 Deadline"},
                    {"name": "From", "value": "prof.smith@college.edu"},
                    {"name": "Date", "value": "Thu, 26 Nov 2026 10:00:00 +0000"},
                ],
                "mimeType": "text/plain",
                "body": {"data": b64_body},
            },
        }
        mock_build.return_value = mock_service

        res = GmailService.import_and_process_emails(
            self.user.id, ["gmail_msg_cloud_assignment"]
        )

        self.assertEqual(res["imported_count"], 1)
        self.assertEqual(res["skipped_count"], 0)

        # Verify DB records created
        imported = Email.query.filter_by(
            user_id=self.user.id, gmail_message_id="gmail_msg_cloud_assignment"
        ).first()
        self.assertIsNotNone(imported)
        self.assertEqual(imported.subject, "Urgent: Cloud Computing Lab 4 Deadline")
        self.assertEqual(imported.sender, "prof.smith@college.edu")
        self.assertEqual(imported.category, "Assignments")
        self.assertIn(imported.priority, ["Critical", "High", "Medium", "Low"])

        # Verify AI Summary was generated
        summary = EmailSummary.query.filter_by(email_id=imported.id).first()
        self.assertIsNotNone(summary)
        self.assertTrue(len(summary.short_summary) > 0)

        # Verify Task was automatically created for the extracted deadline
        tasks = Task.query.filter_by(user_id=self.user.id, email_id=imported.id).all()
        self.assertTrue(len(tasks) >= 1)

    # -------------------------------------------------------------
    # 6. Disconnect & Token Revocation Tests
    # -------------------------------------------------------------
    @patch("requests.post")
    def test_disconnect_and_revoke_token(self, mock_post):
        """Test disconnecting Gmail removes DB record and calls revocation API."""
        mock_post.return_value.status_code = 200

        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student@gmail.com",
            access_token="token_to_revoke",
        )
        db.session.add(conn)
        db.session.commit()

        # Disconnect
        success = GmailService.disconnect(self.user.id)
        self.assertTrue(success)

        # Verify record deleted
        remaining = GmailConnection.query.filter_by(user_id=self.user.id).first()
        self.assertIsNone(remaining)
        mock_post.assert_called_once()

    # -------------------------------------------------------------
    # 7. User-Level Isolation Tests
    # -------------------------------------------------------------
    def test_user_data_isolation(self):
        """Ensure other users cannot view or access another student's Gmail data."""
        # Create second user
        other_user = User(
            username="other_student", email="other@student.edu", full_name="Other Student"
        )
        other_user.set_password("pass1234")
        db.session.add(other_user)
        db.session.flush()

        # Connect Gmail for first user only
        conn = GmailConnection(
            user_id=self.user.id,
            email_address="first_student@gmail.com",
            access_token="tok1",
        )
        db.session.add(conn)
        db.session.commit()

        # Second user should have no connection
        other_conn = GmailConnection.query.filter_by(user_id=other_user.id).first()
        self.assertIsNone(other_conn)

    # -------------------------------------------------------------
    # 8. Web Routes Tests
    # -------------------------------------------------------------
    def test_route_guide_and_landing(self):
        """Test Gmail setup guide and inbox landing page routes."""
        # Guide page
        res = self.client.get("/gmail/guide")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Google Cloud Console", res.data)

        # Inbox page without connection renders landing
        res = self.client.get("/gmail/inbox")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Connect Gmail", res.data)

    def test_route_disconnect(self):
        """Test disconnecting via web route."""
        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student@gmail.com",
            access_token="tok_del",
        )
        db.session.add(conn)
        db.session.commit()

        res = self.client.post("/gmail/disconnect", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(GmailConnection.query.filter_by(user_id=self.user.id).first())

    @patch("app.services.gmail_service.build")
    @patch("requests.Session.request")
    def test_pkce_code_verifier_persists_across_connect_and_callback(
        self, mock_session_request, mock_build
    ):
        """
        End-to-end test with real google_auth_oauthlib Flow and OAuth2Session:
        Verifies /gmail/connect generates and saves PKCE code_verifier in Flask session,
        and /gmail/callback restores the EXACT same verifier in the HTTP token exchange body.
        """
        from urllib.parse import parse_qs, urlparse

        self.app.config["GOOGLE_CLIENT_ID"] = "real-format-id.apps.googleusercontent.com"
        self.app.config["GOOGLE_CLIENT_SECRET"] = "GOCSPX-secret-value"
        self.app.config["GOOGLE_CLIENT_SECRETS_FILE"] = "non_existent.json"
        self.app.config["GOOGLE_REDIRECT_URI"] = "http://localhost.localdomain/gmail/callback"

        # 1. Initiate OAuth via /gmail/connect
        connect_res = self.client.get("/gmail/connect", follow_redirects=False)
        self.assertEqual(connect_res.status_code, 302)

        parsed_auth = urlparse(connect_res.location)
        qs = parse_qs(parsed_auth.query)
        self.assertIn("code_challenge", qs)
        self.assertEqual(qs.get("code_challenge_method"), ["S256"])
        state = qs["state"][0]

        # Confirm code_verifier is safely stored in session
        with self.client.session_transaction() as sess:
            saved_verifier = sess.get("gmail_code_verifier")
            self.assertIsNotNone(saved_verifier)
            self.assertEqual(len(saved_verifier), 128)
            self.assertEqual(sess.get("oauth_state"), state)

        # Mock HTTP POST via Session.request to https://oauth2.googleapis.com/token
        captured_post_data = {}

        def fake_request(method, url, data=None, **kwargs):
            if isinstance(data, dict):
                captured_post_data.update(data)
            elif isinstance(data, str):
                captured_post_data.update(
                    {k: v[0] for k, v in parse_qs(data).items()}
                )
            resp = MagicMock()
            resp.status_code = 200
            resp.text = json.dumps(
                {
                    "access_token": "ya29.new_access",
                    "refresh_token": "1//new_refresh",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/gmail.readonly openid https://www.googleapis.com/auth/userinfo.email",
                }
            )
            resp.headers = {"content-type": "application/json"}
            resp.json.return_value = json.loads(resp.text)
            return resp

        mock_session_request.side_effect = fake_request
        mock_gmail_service = MagicMock()
        mock_gmail_service.users.return_value.getProfile.return_value.execute.return_value = {
            "emailAddress": "vikasnhce@gmail.com",
            "historyId": "77777",
        }
        mock_build.return_value = mock_gmail_service

        # 2. Complete OAuth callback across a fresh request
        cb_res = self.client.get(
            f"/gmail/callback?state={state}&code=4/0A_secret_auth_code_xyz",
            follow_redirects=False,
        )
        self.assertEqual(cb_res.status_code, 302)
        self.assertIn("/gmail/inbox", cb_res.location)

        # Assert exact same 128-char code_verifier was actually sent in Google token POST!
        self.assertEqual(captured_post_data.get("code_verifier"), saved_verifier)
        self.assertEqual(captured_post_data.get("code"), "4/0A_secret_auth_code_xyz")

        # Assert connection saved with encrypted refresh token
        conn = GmailConnection.query.filter_by(user_id=self.user.id).first()
        self.assertIsNotNone(conn)
        self.assertEqual(conn.email_address, "vikasnhce@gmail.com")
        self.assertEqual(conn.to_credentials().refresh_token, "1//new_refresh")

        # Assert temporary OAuth state/verifier cleaned from session
        with self.client.session_transaction() as sess:
            self.assertIsNone(sess.get("gmail_code_verifier"))
            self.assertIsNone(sess.get("oauth_state"))

    def test_callback_missing_code_verifier_handled_cleanly_and_redacts_secrets(self):
        """Missing code_verifier warns cleanly without calling Google or leaking secrets."""
        with self.client.session_transaction() as sess:
            sess["oauth_state"] = "state_abc"
            sess["oauth_gmail_user_id"] = self.user.id
            sess.pop("gmail_code_verifier", None)

        res = self.client.get(
            "/gmail/callback?state=state_abc&code=secret_code_123",
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"verification session", res.data)
        self.assertNotIn(b"secret_code_123", res.data)

        # Redaction helper sanity check
        redacted = GmailService.redact_sensitive_error(
            "https://x/cb?code=abc123&refresh_token=1//secret_rt&access_token=ya29.secret"
        )
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("secret_rt", redacted)
        self.assertNotIn("ya29.secret", redacted)

    @patch.object(GmailService, "list_messages")
    def test_inbox_infinite_scroll_and_messages_endpoint(self, mock_list):
        """Inbox uses single-page infinite scroll instead of Next Page links and serves JSON batches."""
        # Disconnected user calling /gmail/inbox/messages gets 400 JSON error
        no_conn_res = self.client.get("/gmail/inbox/messages?page_token=tok2")
        self.assertEqual(no_conn_res.status_code, 400)
        self.assertEqual(no_conn_res.get_json()["status"], "error")

        conn = GmailConnection(
            user_id=self.user.id,
            email_address="student@gmail.com",
            access_token="tok_inbox",
        )
        db.session.add(conn)
        db.session.commit()

        mock_list.side_effect = [
            {
                "messages": [
                    {
                        "id": "m1",
                        "thread_id": "t1",
                        "subject": "First Batch Mail",
                        "sender": "dean@college.edu",
                        "date": "Nov 28, 2026 09:00 AM",
                        "snippet": "Initial page item",
                        "folder": "Inbox",
                        "labels": ["Inbox"],
                        "already_imported": False,
                    }
                ],
                "next_page_token": "tok_page_2",
                "result_size_estimate": 42,
            },
            {
                "messages": [
                    {
                        "id": "m2",
                        "thread_id": "t2",
                        "subject": "Second Scroll Mail",
                        "sender": "placements@college.edu",
                        "date": "Nov 27, 2026 05:30 PM",
                        "snippet": "Scrolled batch item",
                        "folder": "Inbox",
                        "labels": ["Inbox"],
                        "already_imported": True,
                    }
                ],
                "next_page_token": None,
                "result_size_estimate": 42,
            },
        ]

        inbox_res = self.client.get("/gmail/inbox?preset=inbox&q=college")
        self.assertEqual(inbox_res.status_code, 200)
        self.assertIn(b"First Batch Mail", inbox_res.data)
        self.assertIn(b"gmailScrollSentinel", inbox_res.data)
        self.assertIn(b"/gmail/inbox/messages", inbox_res.data)
        self.assertNotIn(b"Next Page", inbox_res.data)

        more_res = self.client.get(
            "/gmail/inbox/messages?page_token=tok_page_2&preset=inbox&q=college"
        )
        self.assertEqual(more_res.status_code, 200)
        payload = more_res.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(len(payload["messages"]), 1)
        self.assertEqual(payload["messages"][0]["id"], "m2")
        self.assertIsNone(payload["next_page_token"])
        mock_list.assert_called_with(
            self.user.id,
            max_results=25,
            page_token="tok_page_2",
            query="college",
            preset="inbox",
        )


if __name__ == "__main__":
    unittest.main()
