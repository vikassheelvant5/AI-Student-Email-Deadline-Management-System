"""Comprehensive tests for My Tasks, Deadline Calendar, and Reminders modules.

Covers:
- Auto task creation from emails with action items & pipeline dedup
- Suggestions when auto_extract_tasks=False or unlinked action items exist
- Manual task CRUD (create, edit, status change incl. Completed/In Progress/Overdue, delete)
- Duplicate task prevention (both manual and email-linked)
- Task cards/list rendering source email subject, created date, due date, priority, status
- Calendar events covering Assignments, Examinations, Registration, Placements,
  Scholarships, Internships with source email links & category filtering
- Scheduler upcoming deadline reminders (task & standalone calendar deadlines),
  configurable reminder timings, overdue alerts, no duplicates, dismissal persistence,
  and respecting browser_notifications / overdue_alerts / same_day_hours settings
- User isolation across all three modules
"""

import json
import unittest
from datetime import datetime, timedelta

from app import create_app, db
from app.models import (
    CalendarEvent,
    Email,
    Notification,
    Task,
    User,
    UserSettings,
)
from app.services.email_pipeline import analyze_existing_email, process_and_stage_email
from app.services.scheduler_service import ReminderScheduler
from app.services.task_maintenance import is_duplicate_task, sync_overdue_tasks


class TasksCalendarRemindersTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            self.user1 = User(
                username="alice_test",
                full_name="Alice",
                email="alice@test.com",
                password_hash="hashed",
            )
            self.user2 = User(
                username="bob_test",
                full_name="Bob",
                email="bob@test.com",
                password_hash="hashed",
            )
            db.session.add_all([self.user1, self.user2])
            db.session.flush()

            self.settings1 = UserSettings(
                user_id=self.user1.id,
                browser_notifications=True,
                email_notifications=False,
                reminder_days="7,3,1,0",
                same_day_hours=12,
                overdue_alerts=True,
                auto_extract_tasks=True,
            )
            db.session.add(self.settings1)
            db.session.commit()
            self.uid1 = self.user1.id
            self.uid2 = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, user_id: int):
        """Force Flask-Login to log in as a user."""
        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(user_id)
            sess["_fresh"] = True

    def _make_email(
        self,
        user_id,
        subject="Test Email",
        action_items=None,
        deadlines=None,
        category="Assignments",
        priority="High",
        received_date=None,
    ):
        """Helper to create a minimal Email row."""
        em = Email(
            user_id=user_id,
            subject=subject,
            sender="prof@college.edu",
            body="Test body content.",
            received_date=received_date or datetime.utcnow(),
            category=category,
            priority=priority,
            action_items=json.dumps(
                action_items if action_items is not None else ["Submit assignment", "Upload PDF"]
            ),
            deadlines=json.dumps(deadlines or []),
        )
        db.session.add(em)
        db.session.commit()
        return em

    # ------------------------------------------------------------------ #
    # Task Maintenance & Pipeline Dedup
    # ------------------------------------------------------------------ #

    def test_sync_overdue_tasks_marks_past_due(self):
        """Past-due Pending tasks should become Overdue."""
        with self.app.app_context():
            past = datetime.utcnow() - timedelta(hours=2)
            task = Task(
                user_id=self.uid1,
                title="Old Task",
                status="Pending",
                due_date=past,
                priority="Medium",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            tid = task.id

            count = sync_overdue_tasks(self.uid1)
            self.assertEqual(count, 1)
            self.assertEqual(Task.query.get(tid).status, "Overdue")

    def test_sync_overdue_does_not_affect_completed(self):
        """Completed tasks must NOT be marked Overdue."""
        with self.app.app_context():
            past = datetime.utcnow() - timedelta(hours=2)
            task = Task(
                user_id=self.uid1,
                title="Done Task",
                status="Completed",
                due_date=past,
                priority="Low",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            sync_overdue_tasks(self.uid1)
            self.assertEqual(Task.query.get(task.id).status, "Completed")

    def test_is_duplicate_by_email_id(self):
        """is_duplicate_task returns True when email_id already has a task."""
        with self.app.app_context():
            em = self._make_email(self.uid1, "Assign 1")
            task = Task(
                user_id=self.uid1,
                email_id=em.id,
                title="Assign 1 task",
                priority="High",
                category="Assignments",
                status="Pending",
            )
            db.session.add(task)
            db.session.commit()

            self.assertTrue(is_duplicate_task(self.uid1, "Any title", email_id=em.id))

    def test_is_duplicate_by_normalized_title(self):
        """is_duplicate_task returns True when normalized title matches."""
        with self.app.app_context():
            task = Task(
                user_id=self.uid1,
                title="Submit Python Assignment",
                priority="High",
                category="Assignments",
                status="Pending",
            )
            db.session.add(task)
            db.session.commit()

            self.assertTrue(is_duplicate_task(self.uid1, "  submit python assignment  "))
            self.assertFalse(is_duplicate_task(self.uid2, "Submit Python Assignment"))

    def test_pipeline_reprocess_does_not_duplicate_task_or_calendar_event(self):
        """Force-reanalyzing an email must not create duplicate tasks or calendar events."""
        with self.app.app_context():
            em, created = process_and_stage_email(
                user_id=self.uid1,
                sender="prof@college.edu",
                subject="Python Assignment Submission",
                body="Submit your Python assignment before 5 December 2027 at 11:59 PM.",
                auto_extract_tasks=True,
            )
            db.session.commit()
            self.assertTrue(created)
            eid = em.id

            # Force re-analysis of the same email
            analyze_existing_email(em, force=True, auto_extract_tasks=True)
            db.session.commit()

            self.assertEqual(Task.query.filter_by(user_id=self.uid1, email_id=eid).count(), 1)
            self.assertEqual(
                CalendarEvent.query.filter_by(user_id=self.uid1, email_id=eid).count(), 1
            )

    def test_pipeline_stages_calendar_even_when_auto_tasks_off(self):
        """Extracted deadlines should still appear on Calendar when auto_extract_tasks=False."""
        with self.app.app_context():
            em, created = process_and_stage_email(
                user_id=self.uid1,
                sender="exam@college.edu",
                subject="Midterm Examination Schedule",
                body="Your Midterm Examination is scheduled on 15 December 2027 at 10:00 AM.",
                auto_extract_tasks=False,
            )
            db.session.commit()
            self.assertFalse(created)
            cal = CalendarEvent.query.filter_by(user_id=self.uid1, email_id=em.id).first()
            self.assertIsNotNone(cal)

    # ------------------------------------------------------------------ #
    # Task Routes
    # ------------------------------------------------------------------ #

    def test_tasks_index_displays_all_task_fields(self):
        """Tasks page should display title, description, source email, created/due date, priority, status."""
        with self.app.app_context():
            em = self._make_email(self.uid1, "Compiler Lab Report Email")
            due = datetime.utcnow() + timedelta(days=3)
            task = Task(
                user_id=self.uid1,
                email_id=em.id,
                title="Write Compiler Lab Report",
                description="Include lexer and parser benchmarks",
                due_date=due,
                priority="High",
                category="Assignments",
                status="In Progress",
            )
            db.session.add(task)
            db.session.commit()

        self._login(self.uid1)
        resp = self.client.get("/tasks/?view=list")
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode()
        self.assertIn("Write Compiler Lab Report", body)
        self.assertIn("Include lexer and parser benchmarks", body)
        self.assertIn("Compiler Lab Report Email", body)
        self.assertIn("High", body)
        self.assertIn("In Progress", body)

    def test_create_task_success(self):
        self._login(self.uid1)
        resp = self.client.post(
            "/tasks/create",
            data={
                "title": "New Test Task",
                "priority": "High",
                "category": "Assignments",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            t = Task.query.filter_by(user_id=self.uid1, title="New Test Task").first()
            self.assertIsNotNone(t)
            self.assertEqual(t.status, "Pending")

    def test_create_task_duplicate_prevented(self):
        """Creating a task with the same title should not create a duplicate."""
        self._login(self.uid1)
        self.client.post(
            "/tasks/create",
            data={"title": "Unique Task Title ABC", "priority": "Medium", "category": "Assignments"},
            follow_redirects=True,
        )
        resp = self.client.post(
            "/tasks/create",
            data={"title": "Unique Task Title ABC", "priority": "High", "category": "Assignments"},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            count = Task.query.filter_by(user_id=self.uid1, title="Unique Task Title ABC").count()
            self.assertEqual(count, 1)

    def test_edit_task_updates_fields_status_and_calendar(self):
        self._login(self.uid1)
        with self.app.app_context():
            task = Task(
                user_id=self.uid1,
                title="Edit Me",
                status="Pending",
                priority="Low",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            tid = task.id

        resp = self.client.post(
            f"/tasks/{tid}/edit",
            data={
                "title": "Edited Title",
                "priority": "High",
                "category": "Assignments",
                "status": "In Progress",
                "due_date": "2027-03-10T17:00",
                "description": "New description",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            t = Task.query.get(tid)
            self.assertEqual(t.title, "Edited Title")
            self.assertEqual(t.priority, "High")
            self.assertEqual(t.status, "In Progress")
            self.assertEqual(t.description, "New description")
            self.assertIsNotNone(t.calendar_event)

    def test_update_status_to_completed(self):
        self._login(self.uid1)
        with self.app.app_context():
            task = Task(
                user_id=self.uid1,
                title="To Complete",
                status="Pending",
                priority="Medium",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            tid = task.id

        resp = self.client.post(f"/tasks/{tid}/update-status", json={"status": "Completed"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "success")
        with self.app.app_context():
            t = Task.query.get(tid)
            self.assertEqual(t.status, "Completed")
            self.assertIsNotNone(t.completed_at)

    def test_delete_task(self):
        self._login(self.uid1)
        with self.app.app_context():
            task = Task(
                user_id=self.uid1,
                title="Delete Me",
                status="Pending",
                priority="Low",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            tid = task.id

        resp = self.client.post(f"/tasks/{tid}/delete", follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            self.assertIsNone(Task.query.get(tid))

    def test_user_cannot_access_other_users_tasks(self):
        """User 2 cannot delete User 1's task — should get 404."""
        self._login(self.uid2)
        with self.app.app_context():
            task = Task(
                user_id=self.uid1,
                title="Private Task",
                status="Pending",
                priority="Medium",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()
            tid = task.id

        resp = self.client.post(f"/tasks/{tid}/delete")
        self.assertEqual(resp.status_code, 404)

    def test_suggestions_endpoint_returns_unlinked_emails_with_parsed_deadline(self):
        """GET /tasks/suggestions returns emails with action_items and properly parsed deadline."""
        self._login(self.uid1)
        with self.app.app_context():
            em = self._make_email(
                self.uid1,
                "Assignment Email",
                action_items=["Do homework"],
                deadlines=[{"parsed_date": "2027-02-01T23:59:00", "text": "2027-02-01"}],
            )
            em2 = Email(
                user_id=self.uid1,
                subject="Just news",
                sender="x@y.com",
                body="nothing",
                received_date=datetime.utcnow(),
                action_items="[]",
            )
            db.session.add(em2)
            db.session.commit()
            eid = em.id

        resp = self.client.get("/tasks/suggestions")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        match = [s for s in data["suggestions"] if s["email_id"] == eid]
        self.assertEqual(len(match), 1)
        self.assertIn("Feb 01, 2027", match[0]["deadline"])

    def test_suggest_accept_creates_task_once(self):
        """POST /tasks/suggest-accept/<id> creates a task with parsed deadline and prevents duplication."""
        self._login(self.uid1)
        with self.app.app_context():
            em = self._make_email(
                self.uid1,
                "Project deadline email",
                action_items=["Submit project report"],
                deadlines=[{"parsed_date": "2027-05-10T23:59:00", "type": "Assignment"}],
            )
            eid = em.id

        resp = self.client.post(f"/tasks/suggest-accept/{eid}")
        data = resp.get_json()
        self.assertEqual(data["status"], "created")

        resp2 = self.client.post(f"/tasks/suggest-accept/{eid}")
        self.assertEqual(resp2.get_json()["status"], "duplicate")

        with self.app.app_context():
            tasks = Task.query.filter_by(user_id=self.uid1, email_id=eid).all()
            self.assertEqual(len(tasks), 1)
            self.assertIsNotNone(tasks[0].due_date)
            self.assertEqual(tasks[0].due_date.year, 2027)

    # ------------------------------------------------------------------ #
    # Calendar Routes
    # ------------------------------------------------------------------ #

    def test_calendar_index_loads(self):
        self._login(self.uid1)
        resp = self.client.get("/calendar/")
        self.assertEqual(resp.status_code, 200)

    def test_calendar_all_six_deadline_types_and_links(self):
        """Calendar should expose Assignment, Exam, Registration, Placement, Scholarship, Internship deadlines with email links."""
        cases = [
            ("Assignments", "deadline", "Assignment 1", "Assignment Deadline"),
            ("Examinations", "exam", "OS Midterm", "Examination Date"),
            ("Events", "registration", "Hackathon Registration", "Registration Deadline"),
            ("Placements", "deadline", "TCS Placement Drive", "Placement Deadline"),
            ("Scholarships", "deadline", "Merit Scholarship", "Scholarship Deadline"),
            ("Internships", "deadline", "Summer Internship", "Internship Deadline"),
        ]
        with self.app.app_context():
            for idx, (cat, ev_type, title, _expected) in enumerate(cases, start=1):
                em = self._make_email(self.uid1, f"{title} Email", category=cat)
                db.session.add(
                    CalendarEvent(
                        user_id=self.uid1,
                        email_id=em.id,
                        title=title,
                        category=cat,
                        event_type=ev_type,
                        start_time=datetime.utcnow() + timedelta(days=idx),
                    )
                )
            db.session.commit()

        self._login(self.uid1)
        resp = self.client.get("/calendar/events")
        self.assertEqual(resp.status_code, 200)
        events = resp.get_json()
        by_title = {e["title"]: e["extendedProps"] for e in events}
        for _cat, _ev_type, title, expected_label in cases:
            self.assertIn(title, by_title)
            self.assertEqual(by_title[title]["deadlineType"], expected_label)
            self.assertTrue(by_title[title]["emailUrl"].startswith("/emails/"))
            self.assertEqual(by_title[title]["emailSubject"], f"{title} Email")

    def test_calendar_events_registration_and_category_filters(self):
        """GET /calendar/events?category=Registration and Examinations filter accurately."""
        with self.app.app_context():
            db.session.add_all(
                [
                    CalendarEvent(
                        user_id=self.uid1,
                        title="Exam",
                        category="Examinations",
                        event_type="exam",
                        start_time=datetime.utcnow() + timedelta(days=1),
                    ),
                    CalendarEvent(
                        user_id=self.uid1,
                        title="Workshop Register Now",
                        category="College Announcements",
                        event_type="registration",
                        start_time=datetime.utcnow() + timedelta(days=2),
                    ),
                ]
            )
            db.session.commit()

        self._login(self.uid1)
        reg_events = self.client.get("/calendar/events?category=Registration").get_json()
        self.assertEqual(len(reg_events), 1)
        self.assertEqual(reg_events[0]["title"], "Workshop Register Now")

        exam_events = self.client.get("/calendar/events?category=Examinations").get_json()
        self.assertEqual(len(exam_events), 1)
        self.assertEqual(exam_events[0]["title"], "Exam")

    def test_calendar_event_detail_endpoint(self):
        """GET /calendar/events/<id>/detail returns rich event JSON with source email URL and summary."""
        with self.app.app_context():
            em = self._make_email(self.uid1, "Assignment Deadline", category="Assignments")
            event = CalendarEvent(
                user_id=self.uid1,
                email_id=em.id,
                title="Submit Assignment",
                category="Assignments",
                event_type="deadline",
                start_time=datetime.utcnow() + timedelta(days=3),
            )
            db.session.add(event)
            db.session.commit()
            eid = event.id
            em_id = em.id

        self._login(self.uid1)
        resp = self.client.get(f"/calendar/events/{eid}/detail")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["emailSubject"], "Assignment Deadline")
        self.assertEqual(data["emailUrl"], f"/emails/{em_id}")
        self.assertEqual(data["extendedProps"]["deadlineType"], "Assignment Deadline")

    def test_calendar_isolates_users(self):
        """User 2 cannot see User 1's calendar events."""
        with self.app.app_context():
            db.session.add(
                CalendarEvent(
                    user_id=self.uid1,
                    title="Private Event",
                    category="Assignments",
                    event_type="deadline",
                    start_time=datetime.utcnow() + timedelta(days=5),
                )
            )
            db.session.commit()

        self._login(self.uid2)
        events = self.client.get("/calendar/events").get_json()
        self.assertEqual(len(events), 0)

    def test_calendar_add_and_delete_event(self):
        self._login(self.uid1)
        resp = self.client.post(
            "/calendar/events/add",
            data={
                "title": "Test Event",
                "start_time": "2027-01-15T10:00",
                "category": "Assignments",
                "event_type": "deadline",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            ev = CalendarEvent.query.filter_by(user_id=self.uid1, title="Test Event").first()
            self.assertIsNotNone(ev)
            eid = ev.id

        resp2 = self.client.post(f"/calendar/events/{eid}/delete", follow_redirects=True)
        self.assertEqual(resp2.status_code, 200)
        with self.app.app_context():
            self.assertIsNone(CalendarEvent.query.get(eid))

    # ------------------------------------------------------------------ #
    # Reminders Routes
    # ------------------------------------------------------------------ #

    def test_reminders_index_loads(self):
        self._login(self.uid1)
        resp = self.client.get("/reminders/")
        self.assertEqual(resp.status_code, 200)

    def test_mark_single_notification_read(self):
        self._login(self.uid1)
        with self.app.app_context():
            notif = Notification(
                user_id=self.uid1,
                title="Test",
                message="Msg",
                notif_type="7-day",
                is_read=False,
                is_dismissed=False,
                sent_at=datetime.utcnow(),
            )
            db.session.add(notif)
            db.session.commit()
            nid = notif.id

        resp = self.client.post(f"/reminders/mark-read/{nid}")
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            self.assertTrue(Notification.query.get(nid).is_read)

    def test_dismiss_notification_hides_and_prevents_recreation(self):
        """Dismiss marks is_dismissed=True; default view excludes it and scheduler won't recreate it."""
        self._login(self.uid1)
        with self.app.app_context():
            due = datetime.utcnow() + timedelta(days=7)
            task = Task(
                user_id=self.uid1,
                title="Dismissable Task",
                status="Pending",
                due_date=due,
                priority="Medium",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()

            sched = ReminderScheduler(self.app)
            sched.check_deadlines()
            notif = Notification.query.filter_by(
                user_id=self.uid1, task_id=task.id, notif_type="7-day"
            ).first()
            self.assertIsNotNone(notif)
            nid = notif.id

        resp = self.client.post(
            f"/reminders/dismiss/{nid}",
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "success")

        # Default reminders view excludes dismissed item
        body = self.client.get("/reminders/").data.decode()
        self.assertNotIn("Dismissable Task", body)

        # Re-running scheduler must NOT recreate dismissed notification
        with self.app.app_context():
            sched = ReminderScheduler(self.app)
            sched.check_deadlines()
            total = Notification.query.filter_by(
                user_id=self.uid1, notif_type="7-day"
            ).count()
            self.assertEqual(total, 1)

    def test_dismiss_all_notifications(self):
        self._login(self.uid1)
        with self.app.app_context():
            for i in range(3):
                db.session.add(
                    Notification(
                        user_id=self.uid1,
                        title=f"Alert {i}",
                        message="m",
                        notif_type="1-day",
                        is_read=False,
                        is_dismissed=False,
                        sent_at=datetime.utcnow(),
                    )
                )
            db.session.commit()

        resp = self.client.post("/reminders/dismiss-all", follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            undismissed = Notification.query.filter_by(
                user_id=self.uid1, is_dismissed=False
            ).count()
            self.assertEqual(undismissed, 0)

    def test_update_reminder_settings_saves_new_fields(self):
        """POST /reminders/settings saves reminder_days, same_day_hours, overdue_alerts."""
        self._login(self.uid1)
        resp = self.client.post(
            "/reminders/settings",
            data={
                "reminder_days": ["14", "5", "1"],
                "same_day_hours": "6",
                "browser_notifications": "on",
                "auto_extract_tasks": "on",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            s = UserSettings.query.filter_by(user_id=self.uid1).first()
            self.assertEqual(s.same_day_hours, 6)
            self.assertFalse(s.overdue_alerts)
            days = s.get_reminder_days_list()
            self.assertEqual(days, [14, 5, 1])

    def test_reminder_isolation_between_users(self):
        """User 2 cannot access User 1's notifications."""
        with self.app.app_context():
            notif = Notification(
                user_id=self.uid1,
                title="Private Notif",
                message="p",
                notif_type="7-day",
                is_read=False,
                is_dismissed=False,
                sent_at=datetime.utcnow(),
            )
            db.session.add(notif)
            db.session.commit()
            nid = notif.id

        self._login(self.uid2)
        resp = self.client.post(f"/reminders/mark-read/{nid}")
        self.assertEqual(resp.status_code, 404)

    # ------------------------------------------------------------------ #
    # Scheduler Logic
    # ------------------------------------------------------------------ #

    def test_scheduler_respects_browser_notifications_false(self):
        """When browser_notifications=False, no in-app notifications are created."""
        with self.app.app_context():
            s = UserSettings.query.filter_by(user_id=self.uid1).first()
            s.browser_notifications = False
            db.session.commit()

            db.session.add(
                Task(
                    user_id=self.uid1,
                    title="Silent Task",
                    status="Pending",
                    due_date=datetime.utcnow() + timedelta(days=3),
                    priority="High",
                    category="Assignments",
                )
            )
            db.session.commit()

            ReminderScheduler(self.app).check_deadlines()
            self.assertEqual(Notification.query.filter_by(user_id=self.uid1).count(), 0)

    def test_scheduler_respects_overdue_alerts_false(self):
        """When overdue_alerts=False, overdue tasks should NOT generate notifications."""
        with self.app.app_context():
            s = UserSettings.query.filter_by(user_id=self.uid1).first()
            s.overdue_alerts = False
            db.session.commit()

            past = datetime.utcnow() - timedelta(hours=5)
            db.session.add(
                Task(
                    user_id=self.uid1,
                    title="Overdue Thing",
                    status="Overdue",
                    due_date=past,
                    priority="High",
                    category="Assignments",
                )
            )
            db.session.commit()

            ReminderScheduler(self.app).check_deadlines()
            count = Notification.query.filter_by(
                user_id=self.uid1, notif_type="overdue"
            ).count()
            self.assertEqual(count, 0)

    def test_scheduler_notifies_overdue_tasks_when_enabled(self):
        """Overdue tasks trigger an overdue alert linked to source email when overdue_alerts=True."""
        with self.app.app_context():
            em = self._make_email(self.uid1, "Urgent Assignment")
            past = datetime.utcnow() - timedelta(hours=3)
            task = Task(
                user_id=self.uid1,
                email_id=em.id,
                title="Late Report",
                status="Pending",
                due_date=past,
                priority="High",
                category="Assignments",
            )
            db.session.add(task)
            db.session.commit()

            ReminderScheduler(self.app).check_deadlines()
            notif = Notification.query.filter_by(
                user_id=self.uid1, notif_type="overdue"
            ).first()
            self.assertIsNotNone(notif)
            self.assertEqual(notif.email_id, em.id)

    def test_scheduler_uses_same_day_hours_and_custom_days(self):
        """Scheduler respects configured same_day_hours and custom reminder day offsets (e.g. 5-day)."""
        with self.app.app_context():
            s = UserSettings.query.filter_by(user_id=self.uid1).first()
            s.same_day_hours = 6
            s.reminder_days = "5,0"
            s.overdue_alerts = False
            db.session.commit()

            db.session.add_all(
                [
                    Task(
                        user_id=self.uid1,
                        title="Upcoming 4h",
                        status="Pending",
                        due_date=datetime.utcnow() + timedelta(hours=4),
                        priority="High",
                        category="Assignments",
                    ),
                    Task(
                        user_id=self.uid1,
                        title="Upcoming 8h",
                        status="Pending",
                        due_date=datetime.utcnow() + timedelta(hours=8),
                        priority="Medium",
                        category="Assignments",
                    ),
                    Task(
                        user_id=self.uid1,
                        title="Upcoming 5d",
                        status="Pending",
                        due_date=datetime.utcnow() + timedelta(days=4, hours=20),
                        priority="Medium",
                        category="Assignments",
                    ),
                ]
            )
            db.session.commit()

            ReminderScheduler(self.app).check_deadlines()
            same_day_titles = [
                n.title
                for n in Notification.query.filter_by(
                    user_id=self.uid1, notif_type="same-day"
                ).all()
            ]
            self.assertTrue(any("Upcoming 4h" in t for t in same_day_titles))
            self.assertFalse(any("Upcoming 8h" in t for t in same_day_titles))

            five_day_titles = [
                n.title
                for n in Notification.query.filter_by(
                    user_id=self.uid1, notif_type="5-day"
                ).all()
            ]
            self.assertTrue(any("Upcoming 5d" in t for t in five_day_titles))

    def test_scheduler_notifies_standalone_calendar_deadlines_without_duplicates(self):
        """Standalone CalendarEvent deadlines (e.g. Exam dates without a Task) also generate reminders once."""
        with self.app.app_context():
            em = self._make_email(self.uid1, "Final Exam Schedule", category="Examinations")
            db.session.add(
                CalendarEvent(
                    user_id=self.uid1,
                    task_id=None,
                    email_id=em.id,
                    title="DBMS Final Exam",
                    category="Examinations",
                    event_type="exam",
                    start_time=datetime.utcnow() + timedelta(days=3),
                )
            )
            db.session.commit()

            sched = ReminderScheduler(self.app)
            sched.check_deadlines()
            sched.check_deadlines()

            notifs = Notification.query.filter_by(
                user_id=self.uid1, email_id=em.id, notif_type="3-day"
            ).all()
            self.assertEqual(len(notifs), 1)
            self.assertIn("DBMS Final Exam", notifs[0].title)

    # ------------------------------------------------------------------ #
    # End-to-End Integration: Email -> Task -> Calendar -> Reminder
    # ------------------------------------------------------------------ #

    def test_full_pipeline_email_to_task_to_calendar_to_reminder(self):
        """
        Accepting a suggested task creates a Task linked to email, creates a CalendarEvent,
        and generates an upcoming reminder via the scheduler.
        """
        self._login(self.uid1)
        with self.app.app_context():
            due_3d = datetime.utcnow() + timedelta(days=2, hours=22)
            em = Email(
                user_id=self.uid1,
                subject="Submit Lab 3 by Friday",
                sender="ta@university.edu",
                body="Submit Lab 3 before deadline.",
                received_date=datetime.utcnow(),
                category="Assignments",
                priority="High",
                action_items=json.dumps(["Submit Lab 3 report"]),
                deadlines=json.dumps([{"parsed_date": due_3d.isoformat()}]),
            )
            db.session.add(em)
            db.session.commit()
            eid = em.id

        resp = self.client.post(f"/tasks/suggest-accept/{eid}")
        data = resp.get_json()
        self.assertEqual(data["status"], "created")
        tid = data["task_id"]

        with self.app.app_context():
            task = Task.query.get(tid)
            self.assertIsNotNone(task)
            self.assertEqual(task.email_id, eid)

            cal = CalendarEvent.query.filter_by(task_id=tid).first()
            self.assertIsNotNone(cal)
            self.assertEqual(cal.email_id, eid)

            ReminderScheduler(self.app).check_deadlines()
            notif = Notification.query.filter_by(
                user_id=self.uid1, task_id=tid, notif_type="3-day"
            ).first()
            self.assertIsNotNone(notif)


if __name__ == "__main__":
    unittest.main()
