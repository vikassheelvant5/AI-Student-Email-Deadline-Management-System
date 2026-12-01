import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
from googleapiclient.errors import HttpError

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import Email, GmailConnection, GmailSyncJob, User, db
from app.services.crypto_service import ENC_PREFIX, TokenCipher
from app.services.gmail_service import GmailService
from app.services.supabase_auth_service import FlaskSessionStorage, SupabaseAuthService


def _encode_msg_body(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("utf-8")


def _make_gmail_message(
    msg_id: str,
    subject: str,
    sender: str,
    body: str,
    label_ids: list[str],
    date_str: str = "Sat, 28 Nov 2026 09:00:00 +0000",
    thread_id: str | None = None,
):
    return {
        "id": msg_id,
        "threadId": thread_id or f"thread_{msg_id}",
        "labelIds": label_ids,
        "snippet": body[:60],
        "payload": {
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "Date", "value": date_str},
            ],
            "mimeType": "text/plain",
            "body": {"data": _encode_msg_body(body)},
        },
    }


class SupabaseAndFullSyncTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.app.config["SECRET_KEY"] = "test-secret-key-for-encryption-123"
        self.app.config["TOKEN_ENCRYPTION_KEY"] = ""
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        # Existing local user account (to verify account preservation & reconciliation)
        self.existing_user = User(
            username="vikas",
            email="vikasnhce@gmail.com",
            full_name="Vikas N",
            auth_provider="local",
        )
        self.existing_user.set_password("existingpass123")
        db.session.add(self.existing_user)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    # -----------------------------------------------------------------
    # 1. Encrypted Token Storage & Refresh Expiry Tests
    # -----------------------------------------------------------------
    def test_token_encryption_at_rest_and_expiry(self):
        raw_access = "ya29.real_access_token_xyz"
        raw_refresh = "1//0g_real_refresh_token_secret"
        raw_secret = "GOCSPX-secret-client-value"

        creds_obj = SimpleNamespace(
            token=raw_access,
            refresh_token=raw_refresh,
            token_uri="https://oauth2.googleapis.com/token",
            client_id="client-id.apps.googleusercontent.com",
            client_secret=raw_secret,
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            expiry=datetime.utcnow() - timedelta(minutes=10),
        )

        conn = GmailService.save_connection(
            self.existing_user.id, creds_obj, "vikasnhce@gmail.com", history_id="9901"
        )

        # Verify encrypted on database columns (never stored in plaintext)
        self.assertTrue(conn.access_token.startswith(ENC_PREFIX))
        self.assertTrue(conn.refresh_token.startswith(ENC_PREFIX))
        self.assertTrue(conn.client_secret.startswith(ENC_PREFIX))
        self.assertNotIn(raw_refresh, conn.refresh_token)
        self.assertNotIn(raw_access, conn.access_token)

        # Verify decryption via to_credentials() and expired flag recognition
        loaded_creds = conn.to_credentials()
        self.assertEqual(loaded_creds.token, raw_access)
        self.assertEqual(loaded_creds.refresh_token, raw_refresh)
        self.assertEqual(loaded_creds.client_secret, raw_secret)
        self.assertTrue(loaded_creds.expired)

        # Verify legacy plaintext pass-through on decrypt
        self.assertEqual(TokenCipher.decrypt_token("legacy_plain"), "legacy_plain")
        storage = FlaskSessionStorage()
        storage.set_item("k", "v")
        self.assertEqual(storage.get_item("k"), "v")
        storage.remove_item("k")
        self.assertIsNone(storage.get_item("k"))

    # -----------------------------------------------------------------
    # 2. Supabase Sign in with Google Tests
    # -----------------------------------------------------------------
    def test_supabase_unconfigured_shows_setup_guide(self):
        self.app.config["SUPABASE_URL"] = ""
        self.app.config["SUPABASE_ANON_KEY"] = ""
        self.assertFalse(SupabaseAuthService.is_configured())

        res = self.client.get("/auth/supabase/google")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Supabase", res.data)

        # Placeholder key detection (e.g. YOUR_SUPABASE_PUBLISHABLE_KEY)
        self.app.config["SUPABASE_URL"] = "https://lczbmjjxkqctidcddbbv.supabase.co"
        self.app.config["SUPABASE_ANON_KEY"] = "YOUR_SUPABASE_PUBLISHABLE_KEY"
        ready, reason = SupabaseAuthService.get_configuration_status()
        self.assertFalse(ready)
        self.assertIn("YOUR_SUPABASE_PUBLISHABLE_KEY", reason)
        res_ph = self.client.get("/auth/supabase/google")
        self.assertEqual(res_ph.status_code, 200)
        self.assertIn(b"YOUR_SUPABASE_PUBLISHABLE_KEY", res_ph.data)

    @patch("app.services.supabase_auth_service.create_client")
    def test_supabase_google_login_pkce_separates_permissions(self, mock_create_client):
        self.app.config["SUPABASE_URL"] = "https://xyzcompany.supabase.co"
        self.app.config["SUPABASE_ANON_KEY"] = "anon-public-test-key"

        mock_sb = MagicMock()
        mock_sb.auth.sign_in_with_oauth.return_value = SimpleNamespace(
            provider="google",
            url="https://xyzcompany.supabase.co/auth/v1/authorize?provider=google&prompt=select_account&code_challenge=abc",
        )
        mock_sb.auth.exchange_code_for_session.return_value = SimpleNamespace(
            user=SimpleNamespace(
                id="sb-uuid-alice-001",
                email="alice.student@gmail.com",
                email_confirmed_at="2026-11-28T10:00:00Z",
                confirmed_at="2026-11-28T10:00:00Z",
                user_metadata={
                    "full_name": "Alice Student",
                    "email_verified": True,
                },
                app_metadata={"provider": "google"},
            ),
            session=SimpleNamespace(access_token="sb-jwt-token"),
        )
        mock_create_client.return_value = mock_sb

        # 1. Initiate Sign in with Google via Supabase Auth
        res = self.client.get("/auth/supabase/google", follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertIn("authorize?provider=google", res.location)
        self.assertIn("prompt=select_account", res.location)

        # Verify Supabase OAuth forces account selection and does NOT request Gmail mailbox scope
        oauth_call_args = mock_sb.auth.sign_in_with_oauth.call_args[0][0]
        self.assertEqual(oauth_call_args["provider"], "google")
        self.assertNotIn("scopes", oauth_call_args.get("options", {}))
        self.assertEqual(
            oauth_call_args["options"]["query_params"]["prompt"], "select_account"
        )

        # 2. Complete PKCE callback
        cb_res = self.client.get(
            "/auth/supabase/callback?code=pkce_auth_code_123",
            follow_redirects=False,
        )
        self.assertEqual(cb_res.status_code, 302)
        self.assertIn("/", cb_res.location)

        # Verify isolated user created and authenticated, WITHOUT Gmail mailbox authorization
        alice = User.query.filter_by(email="alice.student@gmail.com").first()
        self.assertIsNotNone(alice)
        self.assertEqual(alice.supabase_uid, "sb-uuid-alice-001")
        self.assertEqual(alice.auth_provider, "supabase_google")
        self.assertIsNotNone(alice.profile)
        self.assertIsNotNone(alice.settings)
        self.assertIsNone(alice.gmail_connection)  # Strict 2-permission separation!

        # 3. Verify Dashboard renders showing separate "Connect Gmail Account" button
        dash_res = self.client.get("/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn(b"Connect Gmail Account", dash_res.data)

    def test_supabase_reconciles_verified_existing_account_without_data_loss(self):
        # Seed pre-existing email on vikas's account
        pre_email = Email(
            user_id=self.existing_user.id,
            subject="Existing Important Notice",
            sender="dean@college.edu",
            body="Do not delete me.",
        )
        db.session.add(pre_email)
        db.session.commit()

        sb_info = {
            "supabase_uid": "sb-uuid-vikas-999",
            "email": "vikasnhce@gmail.com",
            "email_verified": True,
            "full_name": "Vikas N",
        }
        mapped_user = SupabaseAuthService.find_or_create_local_user(sb_info)
        self.assertEqual(mapped_user.id, self.existing_user.id)
        self.assertEqual(mapped_user.supabase_uid, "sb-uuid-vikas-999")
        self.assertEqual(mapped_user.auth_provider, "both")
        # Existing emails untouched
        self.assertEqual(Email.query.filter_by(user_id=mapped_user.id).count(), 1)

    @patch("app.services.supabase_auth_service.create_client")
    def test_supabase_implicit_session_jwt_verification(self, mock_create_client):
        jwt_secret = "super-secret-supabase-jwt-signing-key-32bytes"
        self.app.config["SUPABASE_URL"] = "https://xyzcompany.supabase.co"
        self.app.config["SUPABASE_ANON_KEY"] = "anon-public-test-key"
        self.app.config["SUPABASE_JWT_SECRET"] = jwt_secret

        signed_jwt = jwt.encode(
            {"sub": "sb-uuid-jwt-1", "aud": "authenticated", "email": "bob@gmail.com"},
            jwt_secret,
            algorithm="HS256",
        )

        mock_sb = MagicMock()
        mock_sb.auth.get_user.return_value = SimpleNamespace(
            user=SimpleNamespace(
                id="sb-uuid-jwt-1",
                email="bob@gmail.com",
                email_confirmed_at="2026-11-28T10:00:00Z",
                user_metadata={"full_name": "Bob Builder", "email_verified": True},
                app_metadata={"provider": "google"},
            )
        )
        mock_create_client.return_value = mock_sb

        res = self.client.post(
            "/auth/supabase/session",
            json={"access_token": signed_jwt},
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertIsNotNone(User.query.filter_by(supabase_uid="sb-uuid-jwt-1").first())

    # -----------------------------------------------------------------
    # 3. Full Pagination, Label Coverage, Deduplication & Resumability
    # -----------------------------------------------------------------
    @patch("app.services.gmail_service.build")
    def test_full_paginated_sync_across_inbox_sent_archived_and_dedup(self, mock_build):
        creds_obj = SimpleNamespace(
            token="tok",
            refresh_token="ref",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid",
            client_secret="csec",
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        GmailService.save_connection(
            self.existing_user.id, creds_obj, "vikasnhce@gmail.com", history_id=None
        )

        # Prepare 25 messages across 2 pages: Inbox, Sent, Archived, Custom Label, plus 1 Trash
        page1_refs = [{"id": f"m_{i}"} for i in range(1, 16)]  # 15 items
        page2_refs = [{"id": f"m_{i}"} for i in range(16, 26)] + [
            {"id": "m_trash"}
        ]  # 10 valid + 1 trash

        messages_db = {}
        for i in range(1, 26):
            if i <= 10:
                lbls = ["INBOX", "IMPORTANT"]
            elif i <= 18:
                lbls = ["SENT"]
            else:
                lbls = ["CATEGORY_UPDATES", "Label_College"]  # Archived (no INBOX/SENT)
            messages_db[f"m_{i}"] = _make_gmail_message(
                msg_id=f"m_{i}",
                subject=f"Assignment Update #{i}",
                sender="prof@college.edu" if i > 18 or i <= 10 else "vikasnhce@gmail.com",
                body=f"Message body {i}. Deadline is Dec 10, 2026.",
                label_ids=lbls,
            )
        messages_db["m_trash"] = _make_gmail_message(
            "m_trash", "Spammy Trash", "spam@x.com", "Ignore", ["TRASH"]
        )

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.getProfile.return_value.execute.return_value = {
            "emailAddress": "vikasnhce@gmail.com",
            "historyId": "5000",
        }
        mock_users.labels.return_value.list.return_value.execute.return_value = {
            "labels": [
                {"id": "INBOX", "name": "INBOX"},
                {"id": "SENT", "name": "SENT"},
                {"id": "Label_College", "name": "College Notices"},
            ]
        }

        def list_side_effect(**kwargs):
            m = MagicMock()
            if kwargs.get("pageToken") == "page2_token":
                m.execute.return_value = {
                    "messages": page2_refs,
                    "resultSizeEstimate": 26,
                }
            else:
                m.execute.return_value = {
                    "messages": page1_refs,
                    "nextPageToken": "page2_token",
                    "resultSizeEstimate": 26,
                }
            return m

        mock_users.messages.return_value.list.side_effect = list_side_effect

        def get_side_effect(**kwargs):
            m = MagicMock()
            m.execute.return_value = messages_db[kwargs["id"]]
            return m

        mock_users.messages.return_value.get.side_effect = get_side_effect
        mock_build.return_value = mock_service

        # Execute Full Sync synchronously
        job = GmailService.start_sync_job(
            self.app, self.existing_user.id, sync_mode="full", run_async=False
        )

        self.assertEqual(job.status, "completed")
        self.assertEqual(job.pages_processed, 2)
        self.assertEqual(job.imported_count, 25)  # All 25 (> 20!), Trash skipped
        self.assertEqual(job.skipped_count, 1)

        all_imported = Email.query.filter_by(user_id=self.existing_user.id).all()
        self.assertEqual(len(all_imported), 25)

        folders = {e.get_gmail_folder() for e in all_imported}
        self.assertEqual(folders, {"Inbox", "Sent", "Archived"})

        # Verify custom label name resolution
        m19 = Email.query.filter_by(
            user_id=self.existing_user.id, gmail_message_id="m_19"
        ).first()
        self.assertIn("College Notices", m19.get_gmail_labels_list())
        self.assertIn("ARCHIVED", m19.get_gmail_labels_list())

        # Verify historyId saved for incremental sync
        conn = GmailConnection.query.filter_by(user_id=self.existing_user.id).first()
        self.assertEqual(conn.history_id, "5000")

        # Re-run Full Sync -> verify 100% deduplication on all 25 imported emails (zero messages.get calls for them)
        mock_users.messages.return_value.get.reset_mock()
        job2 = GmailService.start_sync_job(
            self.app, self.existing_user.id, sync_mode="full", run_async=False
        )
        self.assertEqual(job2.imported_count, 0)
        self.assertEqual(job2.skipped_count, 26)
        refetched_ids = [
            call.kwargs.get("id")
            for call in mock_users.messages.return_value.get.call_args_list
        ]
        for i in range(1, 26):
            self.assertNotIn(f"m_{i}", refetched_ids)

    @patch("app.services.gmail_service.build")
    def test_resumable_pause_and_checkpoint_recovery(self, mock_build):
        creds_obj = SimpleNamespace(
            token="tok",
            refresh_token="ref",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid",
            client_secret="csec",
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        GmailService.save_connection(
            self.existing_user.id, creds_obj, "vikasnhce@gmail.com", history_id="100"
        )

        # Create a paused job saved mid-pagination with checkpoint next_page_token="tok_p2"
        paused_job = GmailSyncJob(
            user_id=self.existing_user.id,
            status="paused",
            sync_mode="full",
            next_page_token="tok_p2",
            pages_processed=1,
            fetched_count=5,
            imported_count=5,
        )
        db.session.add(paused_job)
        db.session.commit()

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.getProfile.return_value.execute.return_value = {
            "emailAddress": "vikasnhce@gmail.com",
            "historyId": "250",
        }
        mock_users.labels.return_value.list.return_value.execute.return_value = {
            "labels": []
        }

        def list_side_effect(**kwargs):
            # MUST start at checkpoint tok_p2!
            self.assertEqual(kwargs.get("pageToken"), "tok_p2")
            m = MagicMock()
            m.execute.return_value = {"messages": [{"id": "resumed_msg_1"}]}
            return m

        mock_users.messages.return_value.list.side_effect = list_side_effect
        mock_users.messages.return_value.get.return_value.execute.return_value = (
            _make_gmail_message(
                "resumed_msg_1",
                "Resumed Exam Alert",
                "examcell@college.edu",
                "Final exam on Dec 15, 2026.",
                ["INBOX"],
            )
        )
        mock_build.return_value = mock_service

        resumed = GmailService.resume_sync_job(
            self.app, self.existing_user.id, job_id=paused_job.id, run_async=False
        )
        self.assertEqual(resumed.status, "completed")
        self.assertEqual(resumed.pages_processed, 2)
        self.assertEqual(resumed.imported_count, 6)
        self.assertIsNone(resumed.next_page_token)
        self.assertIsNotNone(
            Email.query.filter_by(
                user_id=self.existing_user.id, gmail_message_id="resumed_msg_1"
            ).first()
        )

    @patch("app.services.gmail_service.build")
    def test_incremental_sync_history_and_404_fallback(self, mock_build):
        creds_obj = SimpleNamespace(
            token="tok",
            refresh_token="ref",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid",
            client_secret="csec",
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
            expiry=datetime.utcnow() + timedelta(hours=1),
        )
        GmailService.save_connection(
            self.existing_user.id, creds_obj, "vikasnhce@gmail.com", history_id="500"
        )

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.getProfile.return_value.execute.return_value = {
            "emailAddress": "vikasnhce@gmail.com",
            "historyId": "520",
        }
        mock_users.labels.return_value.list.return_value.execute.return_value = {
            "labels": []
        }

        # History API returns 1 newly added message
        mock_users.history.return_value.list.return_value.execute.return_value = {
            "historyId": "520",
            "history": [
                {
                    "messagesAdded": [
                        {"message": {"id": "delta_1", "labelIds": ["SENT"]}}
                    ]
                }
            ],
        }
        mock_users.messages.return_value.get.return_value.execute.return_value = (
            _make_gmail_message(
                "delta_1",
                "Sent Internship Followup",
                "vikasnhce@gmail.com",
                "Following up on internship application.",
                ["SENT"],
            )
        )
        mock_build.return_value = mock_service

        job = GmailService.start_sync_job(
            self.app, self.existing_user.id, sync_mode="incremental", run_async=False
        )
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.imported_count, 1)
        conn = GmailConnection.query.filter_by(user_id=self.existing_user.id).first()
        self.assertEqual(conn.history_id, "520")

        # Now simulate expired historyId returning 404 -> falls back seamlessly to full sync
        resp_404 = SimpleNamespace(status=404, reason="Not Found")
        mock_users.history.return_value.list.return_value.execute.side_effect = (
            HttpError(resp_404, b'{"error": {"message": "Start history id too old"}}')
        )
        mock_users.messages.return_value.list.return_value.execute.return_value = {
            "messages": [{"id": "delta_1"}, {"id": "fallback_new_2"}],
            "resultSizeEstimate": 2,
        }
        mock_users.messages.return_value.get.return_value.execute.return_value = (
            _make_gmail_message(
                "fallback_new_2",
                "Recovered Circular",
                "hod@college.edu",
                "Submit project report.",
                ["INBOX"],
            )
        )

        job_fb = GmailService.start_sync_job(
            self.app, self.existing_user.id, sync_mode="incremental", run_async=False
        )
        self.assertEqual(job_fb.status, "completed")
        self.assertEqual(job_fb.imported_count, 1)
        self.assertEqual(job_fb.skipped_count, 1)  # delta_1 deduplicated!

    def test_email_folder_filter_and_user_isolation(self):
        # Seed second user
        other = User(username="other", email="other@gmail.com")
        other.set_password("pass1234")
        db.session.add(other)
        db.session.flush()

        # Email belonging strictly to vikas
        e_sent = Email(
            user_id=self.existing_user.id,
            sender="vikasnhce@gmail.com",
            subject="Sent Resume",
            body="Attached resume.",
            source="gmail_api",
            gmail_message_id="g_sent_1",
            gmail_labels=json.dumps(["SENT"]),
        )
        e_arch = Email(
            user_id=self.existing_user.id,
            sender="alumni@college.edu",
            subject="Archived Talk",
            body="Old webinar link.",
            source="gmail_api",
            gmail_message_id="g_arch_1",
            gmail_labels=json.dumps(["ARCHIVED"]),
        )
        # Private email belonging strictly to other user
        e_other = Email(
            user_id=other.id,
            sender="secret@other.edu",
            subject="Other User Secret",
            body="Private",
            source="gmail_api",
            gmail_message_id="g_other_1",
            gmail_labels=json.dumps(["INBOX"]),
        )
        db.session.add_all([e_sent, e_arch, e_other])
        db.session.commit()

        # Login as vikas
        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.existing_user.id)
            sess["_fresh"] = True

        # Check folder filter and privacy isolation
        res_sent = self.client.get("/emails/?folder=gmail_sent")
        self.assertEqual(res_sent.status_code, 200)
        self.assertIn(b"Sent Resume", res_sent.data)
        self.assertNotIn(b"Archived Talk", res_sent.data)
        self.assertNotIn(b"Other User Secret", res_sent.data)

        res_arch = self.client.get("/emails/?folder=gmail_archived")
        self.assertEqual(res_arch.status_code, 200)
        self.assertIn(b"Archived Talk", res_arch.data)
        self.assertNotIn(b"Sent Resume", res_arch.data)
        self.assertNotIn(b"Other User Secret", res_arch.data)

    def test_emails_infinite_scroll_and_more_endpoint_isolation(self):
        """My Emails renders infinite-scroll container and serves isolated JSON batches on /emails/more."""
        other = User(username="other2", email="other2@gmail.com")
        other.set_password("pass")
        db.session.add(other)
        db.session.commit()

        from datetime import datetime, timedelta

        base_dt = datetime(2026, 11, 1, 10, 0, 0)
        batch = []
        for idx in range(15):
            batch.append(
                Email(
                    user_id=self.existing_user.id,
                    sender=f"prof{idx}@college.edu",
                    subject=f"Notice #{idx}",
                    body=f"Details for notice #{idx}.",
                    priority="High" if idx % 2 == 0 else "Medium",
                    category="Academic",
                    source="gmail_api",
                    gmail_message_id=f"scroll_msg_{idx}",
                    gmail_labels=json.dumps(["INBOX"]),
                    received_date=base_dt + timedelta(hours=idx),
                )
            )
        batch.append(
            Email(
                user_id=other.id,
                sender="private@other.edu",
                subject="Isolated Other Email",
                body="Should never appear in existing_user stream.",
                received_date=base_dt + timedelta(days=5),
            )
        )
        db.session.add_all(batch)
        db.session.commit()

        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.existing_user.id)
            sess["_fresh"] = True

        page1_res = self.client.get("/emails/")
        self.assertEqual(page1_res.status_code, 200)
        self.assertIn(b"emailsScrollSentinel", page1_res.data)
        self.assertIn(b"/emails/more", page1_res.data)
        self.assertNotIn(b'aria-label="Page navigation"', page1_res.data)
        self.assertNotIn(b"Isolated Other Email", page1_res.data)

        more_res = self.client.get("/emails/more?page=2")
        self.assertEqual(more_res.status_code, 200)
        data = more_res.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["page"], 2)
        self.assertEqual(data["total"], 15)
        self.assertFalse(data["has_next"])
        self.assertIsNone(data["next_page"])
        self.assertEqual(len(data["emails"]), 3)
        returned_subjects = [item["subject"] for item in data["emails"]]
        self.assertNotIn("Isolated Other Email", returned_subjects)


if __name__ == "__main__":
    unittest.main()
