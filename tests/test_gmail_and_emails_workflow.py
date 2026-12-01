import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from googleapiclient.errors import HttpError

from app import create_app
from app.models import Email, EmailSummary, GmailConnection, GmailSyncJob, User, db
from app.services.cache_service import app_cache
from app.services.gmail_service import GmailService


def _encode_b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("utf-8")


def _make_gmail_full(msg_id: str, thread_id: str, subject: str, sender: str, body: str, labels=None):
    return {
        "id": msg_id,
        "threadId": thread_id,
        "labelIds": labels or ["INBOX"],
        "snippet": body[:100],
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "Date", "value": "Thu, 26 Nov 2026 09:30:00 +0000"},
            ],
            "body": {"data": _encode_b64(body)},
        },
    }


def _make_gmail_meta(msg_id: str, thread_id: str, subject: str, sender: str, labels=None):
    return {
        "id": msg_id,
        "threadId": thread_id,
        "labelIds": labels or ["INBOX"],
        "snippet": f"Snippet for {subject}",
        "payload": {
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "Date", "value": "Thu, 26 Nov 2026 09:30:00 +0000"},
            ]
        },
    }


class GmailAndEmailsWorkflowTestCase(unittest.TestCase):
    def setUp(self):
        app_cache.clear_all()
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(
            username="student_workflow",
            email="student@gmail.com",
            full_name="Workflow Student",
        )
        self.user.set_password("strongpass123")
        self.other_user = User(
            username="other_workflow",
            email="other@gmail.com",
            full_name="Other Student",
        )
        self.other_user.set_password("strongpass123")
        db.session.add_all([self.user, self.other_user])
        db.session.commit()

        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.user.id)
            sess["_fresh"] = True

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        app_cache.clear_all()
        self.ctx.pop()

    def _seed_gmail_conn(self, expired: bool = False, refresh_token: str | None = "1//valid_refresh"):
        expiry = (
            datetime.utcnow() - timedelta(minutes=15)
            if expired
            else datetime.utcnow() + timedelta(hours=1)
        )
        creds = SimpleNamespace(
            token="ya29.valid_access",
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id="cid.apps.googleusercontent.com",
            client_secret="csec-secret",
            scopes=[GmailService.REQUIRED_GMAIL_SCOPE],
            expiry=expiry,
        )
        return GmailService.save_connection(
            self.user.id, creds, "student@gmail.com", history_id="1000"
        )

    @patch("app.services.gmail_service.build")
    def test_unrestricted_next_page_token_import_over_50_and_deduplication(self, mock_build):
        """Sync supports >50 imports across nextPageToken pages, stores thread IDs, and deduplicates."""
        self._seed_gmail_conn()

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.getProfile.return_value.execute.return_value = {
            "emailAddress": "student@gmail.com",
            "historyId": "2050",
        }
        mock_users.labels.return_value.list.return_value.execute.return_value = {"labels": []}

        pages = {
            None: (
                [{"id": f"gm_{i}", "threadId": f"th_{i // 2}"} for i in range(1, 26)],
                "tok_page_2",
            ),
            "tok_page_2": (
                [{"id": f"gm_{i}", "threadId": f"th_{i // 2}"} for i in range(26, 56)],
                "tok_page_3",
            ),
            "tok_page_3": (
                [{"id": f"gm_{i}", "threadId": f"th_{i // 2}"} for i in range(56, 66)],
                None,
            ),
        }

        def list_side_effect(**kwargs):
            tok = kwargs.get("pageToken")
            msgs, nxt = pages[tok]
            res = {"messages": msgs, "resultSizeEstimate": 65}
            if nxt:
                res["nextPageToken"] = nxt
            m = MagicMock()
            m.execute.return_value = res
            return m

        def get_side_effect(**kwargs):
            m_id = kwargs["id"]
            num = int(m_id.split("_")[1])
            m = MagicMock()
            m.execute.return_value = _make_gmail_full(
                msg_id=m_id,
                thread_id=f"th_{num // 2}",
                subject=f"Assignment Notice #{num}",
                sender="faculty@college.edu",
                body=f"Assignment #{num} update and coursework info.",
                labels=["INBOX"],
            )
            return m

        mock_users.messages.return_value.list.side_effect = list_side_effect
        mock_users.messages.return_value.get.side_effect = get_side_effect
        mock_build.return_value = mock_service

        # 1. Requested import >50 (e.g. 60 emails across 3 pages via nextPageToken)
        res_60 = self.client.post(
            "/gmail/sync/start",
            json={"sync_mode": "full", "max_items": 60},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(res_60.status_code, 200)
        job_60 = res_60.get_json()["job"]
        self.assertEqual(job_60["status"], "completed")
        self.assertEqual(job_60["max_items"], 60)
        self.assertEqual(job_60["imported_count"], 60)
        self.assertEqual(job_60["pages_processed"], 3)
        self.assertEqual(Email.query.filter_by(user_id=self.user.id).count(), 60)

        # Thread ID and Message ID stored and strictly owned by authenticated user
        sample_email = Email.query.filter_by(user_id=self.user.id, gmail_message_id="gm_55").first()
        self.assertIsNotNone(sample_email)
        self.assertEqual(sample_email.gmail_thread_id, "th_27")
        self.assertEqual(Email.query.filter_by(user_id=self.other_user.id).count(), 0)

        # 2. Full unlimited sync imports only remaining 5 emails and deduplicates the first 60
        res_all = self.client.post(
            "/gmail/sync/start",
            json={"sync_mode": "full", "max_items": ""},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(res_all.status_code, 200)
        job_all = res_all.get_json()["job"]
        self.assertEqual(job_all["status"], "completed")
        self.assertEqual(job_all["imported_count"], 5)
        self.assertEqual(job_all["skipped_count"], 60)
        self.assertEqual(Email.query.filter_by(user_id=self.user.id).count(), 65)

    @patch("app.services.gmail_service.build")
    def test_inbox_lightweight_load_and_expired_token_preserves_data(self, mock_build):
        """Opening /gmail/inbox fetches 1 metadata page (never full bodies) & handles expired tokens safely."""
        self._seed_gmail_conn()
        # Existing imported email must never be deleted on expired token
        existing = Email(
            user_id=self.user.id,
            sender="hod@college.edu",
            subject="Preserved Existing Email",
            body="Important coursework info.",
            source="gmail_api",
            gmail_message_id="existing_gm_1",
            gmail_thread_id="th_existing",
        )
        db.session.add(existing)
        db.session.commit()

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.labels.return_value.list.return_value.execute.return_value = {"labels": []}
        mock_users.messages.return_value.list.return_value.execute.return_value = {
            "messages": [{"id": "meta_1", "threadId": "th_meta_1"}],
            "nextPageToken": "next_p2",
            "resultSizeEstimate": 250,
        }
        mock_users.messages.return_value.get.return_value.execute.return_value = _make_gmail_meta(
            "meta_1", "th_meta_1", "Header Only Preview", "dean@college.edu"
        )
        mock_build.return_value = mock_service

        inbox_res = self.client.get("/gmail/inbox")
        self.assertEqual(inbox_res.status_code, 200)
        self.assertIn(b"Header Only Preview", inbox_res.data)
        self.assertEqual(mock_users.messages.return_value.list.call_count, 1)
        get_kwargs = mock_users.messages.return_value.get.call_args.kwargs
        self.assertEqual(get_kwargs.get("format"), "metadata")

        # Now expire access token AND clear refresh token -> simulate unrefreshable expired token
        app_cache.clear_all()
        conn = GmailConnection.query.filter_by(user_id=self.user.id).first()
        conn.expiry = datetime.utcnow() - timedelta(hours=2)
        conn.refresh_token = None
        db.session.commit()

        expired_inbox = self.client.get("/gmail/inbox")
        self.assertEqual(expired_inbox.status_code, 200)
        self.assertIn(b"Reconnect Gmail", expired_inbox.data)
        # Verify credentials row and imported email remain preserved
        self.assertIsNotNone(GmailConnection.query.filter_by(user_id=self.user.id).first())
        self.assertIsNotNone(Email.query.filter_by(user_id=self.user.id, gmail_message_id="existing_gm_1").first())

        more_res = self.client.get("/gmail/inbox/messages?page_token=next_p2")
        self.assertEqual(more_res.status_code, 401)
        payload = more_res.get_json()
        self.assertTrue(payload["auth_expired"])
        self.assertIn("/gmail/connect", payload["reconnect_url"])

        # Simulate live HTTP 401 when refresh_token exists -> auto-refresh succeeds cleanly!
        app_cache.clear_all()
        self._seed_gmail_conn(expired=False, refresh_token="1//live_ref")
        resp_401 = SimpleNamespace(status=401, reason="Invalid Credentials")
        err_401 = HttpError(resp_401, b'{"error": {"message": "Invalid Credentials"}}')

        calls = {"n": 0}

        def list_401_then_ok(**_kwargs):
            calls["n"] += 1
            m = MagicMock()
            if calls["n"] == 1:
                m.execute.side_effect = err_401
            else:
                m.execute.return_value = {
                    "messages": [{"id": "meta_1", "threadId": "th_meta_1"}],
                    "resultSizeEstimate": 1,
                }
            return m

        mock_users.messages.return_value.list.side_effect = list_401_then_ok
        with patch.object(
            GmailService,
            "force_refresh_credentials",
            return_value=SimpleNamespace(token="ya29.refreshed_access"),
        ) as mock_force:
            recovered_res = self.client.get("/gmail/inbox")
            self.assertEqual(recovered_res.status_code, 200)
            mock_force.assert_called_once_with(self.user.id)
            self.assertIn(b"Header Only Preview", recovered_res.data)

    @patch("app.services.gmail_service.build")
    def test_resumable_sync_progress_and_incremental_route(self, mock_build):
        """Sync status exposes progress/checkpoint and resume completes pending pageToken."""
        self._seed_gmail_conn()
        paused = GmailSyncJob(
            user_id=self.user.id,
            status="paused",
            sync_mode="full",
            max_items=200,
            next_page_token="resume_tok_2",
            pages_processed=2,
            fetched_count=100,
            imported_count=95,
            skipped_count=5,
        )
        db.session.add(paused)
        db.session.commit()

        status_res = self.client.get("/gmail/sync/status")
        self.assertEqual(status_res.status_code, 200)
        st = status_res.get_json()
        self.assertTrue(st["connected"])
        self.assertTrue(st["job"]["has_checkpoint"])
        self.assertEqual(st["job"]["max_items"], 200)

        mock_service = MagicMock()
        mock_users = mock_service.users.return_value
        mock_users.getProfile.return_value.execute.return_value = {
            "emailAddress": "student@gmail.com",
            "historyId": "3000",
        }
        mock_users.labels.return_value.list.return_value.execute.return_value = {"labels": []}

        def resume_list(**kwargs):
            self.assertEqual(kwargs.get("pageToken"), "resume_tok_2")
            m = MagicMock()
            m.execute.return_value = {"messages": [{"id": "res_final_1"}]}
            return m

        mock_users.messages.return_value.list.side_effect = resume_list
        mock_users.messages.return_value.get.return_value.execute.return_value = _make_gmail_full(
            "res_final_1", "th_final", "Final Resumed Notice", "dean@college.edu", "Submit project on Dec 30."
        )
        mock_build.return_value = mock_service

        res = self.client.post("/gmail/sync/resume", headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertEqual(res.status_code, 200)
        resumed_job = res.get_json()["job"]
        self.assertEqual(resumed_job["status"], "completed")
        self.assertEqual(resumed_job["imported_count"], 96)

    def test_my_emails_display_filters_sort_pagination_detail_and_toggles(self):
        """My Emails supports filters, sorting, pagination, detail threads, Mark Important & Read/Unread."""
        now = datetime(2026, 11, 20, 12, 0, 0)
        seeded = []
        for idx in range(16):
            is_thread_pair = idx in (0, 1)
            em = Email(
                user_id=self.user.id,
                sender=f"prof{idx}@college.edu",
                subject=f"{'Urgent Exam' if idx == 0 else 'Course Circular'} #{idx}",
                body=f"Detailed instructions for circular #{idx}.",
                received_date=now + timedelta(hours=idx),
                category="Examinations" if idx % 2 == 0 else "Assignments",
                priority="Critical" if idx == 0 else ("High" if idx % 3 == 0 else "Medium"),
                is_read=(idx >= 5),
                is_important=(idx == 2),
                source="gmail_api" if is_thread_pair else "manual",
                gmail_message_id=f"my_gm_{idx}" if is_thread_pair else None,
                gmail_thread_id="shared_thread_99" if is_thread_pair else None,
                gmail_labels=json.dumps(["INBOX"]) if is_thread_pair else None,
            )
            seeded.append(em)

        other_email = Email(
            user_id=self.other_user.id,
            sender="private@other.edu",
            subject="Other Private Email",
            body="Do not expose.",
            received_date=now + timedelta(days=2),
        )
        db.session.add_all(seeded + [other_email])
        db.session.flush()
        for em in seeded:
            db.session.add(
                EmailSummary(
                    email_id=em.id,
                    short_summary=f"AI Summary for {em.subject}",
                    model_used="Extractive",
                )
            )
        db.session.commit()

        # Page 1 displays required metadata, Read/Unread badges, Important controls, and pagination nav
        p1 = self.client.get("/emails/")
        self.assertEqual(p1.status_code, 200)
        self.assertIn(b"Emails Pagination", p1.data)
        self.assertIn(b"AI Summary for Course Circular #15", p1.data)
        self.assertIn(b"Unread", p1.data)
        self.assertIn(b"Read", p1.data)

        # Page 2 returns oldest 4 items
        p2 = self.client.get("/emails/?page=2")
        self.assertEqual(p2.status_code, 200)
        self.assertIn(b"Urgent Exam #0", p2.data)

        # Status filters: unread / important
        f_imp = self.client.get("/emails/?status=important")
        self.assertEqual(f_imp.status_code, 200)
        self.assertIn(b"Course Circular #2", f_imp.data)
        self.assertNotIn(b"Course Circular #15", f_imp.data)

        f_unread = self.client.get("/emails/?status=unread")
        self.assertEqual(f_unread.status_code, 200)
        self.assertIn(b"Course Circular #4", f_unread.data)
        self.assertNotIn(b"Course Circular #15", f_unread.data)

        # Oldest-first sort places #0 at the top
        s_asc = self.client.get("/emails/?sort=date_asc")
        self.assertEqual(s_asc.status_code, 200)
        self.assertIn(b"Urgent Exam #0", s_asc.data)

        # Priority + category + search combined filter
        f_combo = self.client.get("/emails/?q=Urgent&category=Examinations&priority=Critical")
        self.assertEqual(f_combo.status_code, 200)
        self.assertIn(b"Urgent Exam #0", f_combo.data)
        self.assertNotIn(b"Course Circular #1", f_combo.data)

        # Toggle Important & Read/Unread via AJAX
        target = seeded[4]
        imp_res = self.client.post(
            f"/emails/{target.id}/toggle-important",
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(imp_res.status_code, 200)
        self.assertTrue(imp_res.get_json()["is_important"])

        read_res = self.client.post(
            f"/emails/{target.id}/toggle-read",
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(read_res.status_code, 200)
        self.assertTrue(read_res.get_json()["is_read"])

        # Toggle Read back to Unread via standard form POST redirect
        unread_res = self.client.post(
            f"/emails/{target.id}/toggle-read",
            data={"state": "unread"},
            follow_redirects=True,
        )
        self.assertEqual(unread_res.status_code, 200)
        db.session.refresh(target)
        self.assertFalse(target.is_read)

        # Other user's email cannot be toggled (404 isolation)
        iso_res = self.client.post(f"/emails/{other_email.id}/toggle-important")
        self.assertEqual(iso_res.status_code, 404)

        # Detail view renders Gmail thread siblings, IDs, Read & Important badges/buttons
        thread_head = seeded[0]
        detail_res = self.client.get(f"/emails/{thread_head.id}")
        self.assertEqual(detail_res.status_code, 200)
        self.assertIn(b"shared_thread_99", detail_res.data)
        self.assertIn(b"Course Circular #1", detail_res.data)
        self.assertIn(b"Mark as Unread", detail_res.data)
        self.assertIn(b"Mark Important", detail_res.data)


if __name__ == "__main__":
    unittest.main()
