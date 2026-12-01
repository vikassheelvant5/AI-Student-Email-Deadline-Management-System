import io
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import event

from app import create_app
from app.models import (
    CalendarEvent,
    Email,
    EmailGroup,
    EmailSummary,
    Notification,
    PlacementRequirement,
    StudyPlan,
    Task,
    User,
    UserProfile,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.cache_service import app_cache
from app.services.email_pipeline import process_and_stage_email


class PerformanceOptimizationsTestCase(unittest.TestCase):
    def setUp(self):
        app_cache.clear_all()
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(
            username="perfstudent",
            email="perf@student.edu",
            full_name="Perf Student",
        )
        self.user.set_password("perfpass123")
        db.session.add(self.user)
        db.session.flush()
        db.session.add(
            UserProfile(
                user_id=self.user.id,
                cgpa=8.5,
                backlogs=0,
                branch="CSE",
                graduation_year=2028,
            )
        )
        db.session.add(UserSettings(user_id=self.user.id))
        db.session.commit()

        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.user.id)
            sess["_fresh"] = True

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        app_cache.clear_all()
        self.ctx.pop()

    def test_duplicate_embedding_avoidance(self):
        """Identical normalized content reuses persisted embedding without recomputing."""
        with patch.object(
            ai_engine,
            "serialize_embedding",
            wraps=ai_engine.serialize_embedding,
        ) as spy_ser:
            e1, _ = process_and_stage_email(
                user_id=self.user.id,
                sender="dean@college.edu",
                subject="Important Hackathon Circular",
                body="Register your team before Dec 15, 2026 on portal.",
                auto_extract_tasks=False,
            )
            db.session.commit()
            self.assertEqual(spy_ser.call_count, 1)
            self.assertIsNotNone(e1.embedding_vector)
            self.assertIsNotNone(e1.content_hash)

            # Second identical email reuses cached/DB embedding without calling serialize_embedding
            e2, _ = process_and_stage_email(
                user_id=self.user.id,
                sender="dean@college.edu",
                subject="Important Hackathon Circular",
                body="Register your team before Dec 15, 2026 on portal.",
                auto_extract_tasks=False,
            )
            db.session.commit()
            self.assertEqual(spy_ser.call_count, 1)
            self.assertEqual(e1.embedding_vector, e2.embedding_vector)

    def test_chat_rag_does_not_load_all_email_bodies_and_caches_replies(self):
        """Chatbot uses indexed candidate projection + response cache instead of scanning full DB."""
        base = datetime.utcnow()
        emails = []
        for idx in range(35):
            e = Email(
                user_id=self.user.id,
                sender=f"prof{idx}@college.edu",
                subject=f"Course Notice #{idx}",
                body=f"Detailed lecture notes and unique_token_{idx} guidelines for semester.",
                category="Academics",
                priority="Medium",
                received_date=base - timedelta(hours=idx),
            )
            emails.append(e)
        db.session.add_all(emails)
        db.session.commit()

        # First call resolves grounded answer and caches index + reply
        res1 = self.client.post(
            "/chat/send",
            json={"message": "What does unique_token_2 mention?"},
        )
        self.assertEqual(res1.status_code, 200)
        d1 = res1.get_json()
        self.assertEqual(d1["status"], "success")
        self.assertTrue(len(d1["sources"]) >= 1)

        # Second identical question must serve cached answer with zero vector re-fit
        sql_count = {"n": 0}

        @event.listens_for(db.engine, "before_cursor_execute")
        def _count(_conn, _cur, stmt, _params, _ctx, _exec):
            if "FROM emails" in stmt:
                sql_count["n"] += 1

        res2 = self.client.post(
            "/chat/send",
            json={"message": "What does unique_token_2 mention?"},
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(sql_count["n"], 0)

    def test_dashboard_and_analytics_use_grouped_queries_and_cache(self):
        """Dashboard & Analytics avoid 17+ per-category COUNT loops and honor cache hits."""
        for idx in range(6):
            db.session.add(
                Email(
                    user_id=self.user.id,
                    sender="admin@college.edu",
                    subject=f"Update {idx}",
                    body="General info",
                    category="Assignments" if idx % 2 == 0 else "Placements",
                    priority="High",
                )
            )
        db.session.commit()

        sql_stmts = []

        @event.listens_for(db.engine, "before_cursor_execute")
        def _capture(_conn, _cur, stmt, _params, _ctx, _exec):
            sql_stmts.append(stmt)

        res1 = self.client.get("/dashboard")
        self.assertEqual(res1.status_code, 200)
        first_count = len(sql_stmts)
        # No 12-query category loop! Must stay bounded regardless of category count
        self.assertLessEqual(first_count, 16)

        sql_stmts.clear()
        res2 = self.client.get("/dashboard")
        self.assertEqual(res2.status_code, 200)
        # Warm cache avoids repeated heavy Email/Task aggregations
        self.assertLess(len(sql_stmts), first_count)

    def test_pagination_across_tasks_reminders_groups_placement_and_emails_fix(self):
        """All large lists paginate cleanly and My Emails infinite-scroll JS has valid Jinja syntax."""
        now = datetime.utcnow()
        for idx in range(25):
            e = Email(
                user_id=self.user.id,
                sender="x@college.edu",
                subject=f"Paged Mail {idx}",
                body="Content body",
                category="Assignments" if idx % 2 == 0 else "Placements",
                priority="High",
                received_date=now - timedelta(minutes=idx),
            )
            db.session.add(e)
            db.session.flush()
            db.session.add(EmailSummary(email_id=e.id, short_summary=f"Summary {idx}"))
            db.session.add(
                Task(
                    user_id=self.user.id,
                    email_id=e.id,
                    title=f"Paged Task {idx}",
                    category="Assignments" if idx % 2 == 0 else "Placements",
                    status="Pending",
                    due_date=now + timedelta(days=idx + 1),
                )
            )
            db.session.add(
                Notification(
                    user_id=self.user.id,
                    title=f"Notif {idx}",
                    message="Body",
                    sent_at=now - timedelta(minutes=idx),
                )
            )
            if idx < 15:
                db.session.add(
                    EmailGroup(
                        user_id=self.user.id,
                        title=f"Group {idx}",
                        category="Placements",
                    )
                )
                db.session.add(
                    PlacementRequirement(
                        email_id=e.id,
                        company_name=f"Comp_{idx}",
                        min_cgpa=7.0,
                        eligible_branches="CSE",
                        max_backlogs=0,
                        graduation_years="2028",
                    )
                )
        db.session.commit()

        # Verify My Emails infinite scroll script has zero broken `{ {` syntax
        em_res = self.client.get("/emails/")
        self.assertEqual(em_res.status_code, 200)
        self.assertNotIn(b"{ {", em_res.data)
        self.assertNotIn(b"next_page|tojson", em_res.data)

        # Tasks list & Kanban filtering + /tasks/more JSON
        t_list = self.client.get("/tasks/?view=list&page=1")
        self.assertEqual(t_list.status_code, 200)
        t_more = self.client.get("/tasks/more?page=2&per_page=10")
        self.assertEqual(t_more.status_code, 200)
        self.assertEqual(len(t_more.get_json()["tasks"]), 10)

        t_kanban_filtered = self.client.get("/tasks/?view=kanban&category=Placements")
        self.assertEqual(t_kanban_filtered.status_code, 200)

        # Reminders pagination
        rem_more = self.client.get("/reminders/more?page=2")
        self.assertEqual(rem_more.status_code, 200)
        self.assertEqual(len(rem_more.get_json()["notifications"]), 5)

        # Groups pagination
        grp_more = self.client.get("/groups/more?page=2")
        self.assertEqual(grp_more.status_code, 200)
        self.assertEqual(len(grp_more.get_json()["groups"]), 3)

        # Placement pagination
        pl_res = self.client.get("/placement/?page=2")
        self.assertEqual(pl_res.status_code, 200)
        self.assertIn(b"Page 2 of 2", pl_res.data)

        # Calendar date-range / upcoming filter
        db.session.add(
            CalendarEvent(
                user_id=self.user.id,
                title="Future Exam",
                start_time=now + timedelta(days=3),
            )
        )
        db.session.commit()
        up_res = self.client.get("/calendar/events?mode=upcoming")
        self.assertEqual(up_res.status_code, 200)
        self.assertTrue(len(up_res.get_json()) >= 1)

        # Planner StudyPlan persistence check
        plan_res = self.client.get("/planner/")
        self.assertEqual(plan_res.status_code, 200)
        self.assertEqual(StudyPlan.query.filter_by(user_id=self.user.id).count(), 1)

    def test_bulk_upload_creates_background_job_and_progress_status(self):
        """Multi-row CSV creates a tracked BackgroundJob reporting progress at /jobs/<id>/status."""
        lines = ["subject,sender,body,date"]
        for i in range(6):
            lines.append(
                f'"CSV Item {i}",prof@college.edu,"Submit lab #{i} before Dec 25, 2026.",2026-11-28'
            )
        csv_bytes = "\n".join(lines).encode("utf-8")

        res = self.client.post(
            "/emails/upload",
            data={
                "upload_mode": "file",
                "email_files": (io.BytesIO(csv_bytes), "bulk.csv"),
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
            content_type="multipart/form-data",
        )
        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        self.assertEqual(payload["status"], "queued")
        job_id = payload["job"]["id"]

        status_res = self.client.get(f"/jobs/{job_id}/status")
        self.assertEqual(status_res.status_code, 200)
        job_data = status_res.get_json()["job"]
        self.assertEqual(job_data["status"], "completed")
        self.assertEqual(job_data["processed_items"], 6)
        self.assertEqual(job_data["percent"], 100)
        self.assertEqual(Email.query.filter_by(user_id=self.user.id).count(), 6)

    def test_frontend_duplicate_request_guards_present(self):
        """main.js exports guardedFetch, createVisibilityPoller, and initBackgroundJobTracker."""
        res = self.client.get("/static/js/main.js")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"guardedFetch", res.data)
        self.assertIn(b"createVisibilityPoller", res.data)
        self.assertIn(b"initBackgroundJobTracker", res.data)


if __name__ == "__main__":
    unittest.main()
