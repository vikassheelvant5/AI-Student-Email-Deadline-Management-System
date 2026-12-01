"""Final phase integration tests for Dashboard, Analytics, Profile, Settings, and all 13 modules."""

import unittest
from datetime import datetime, timedelta

from app import create_app, db
from app.models import (
    CalendarEvent,
    Email,
    Notification,
    PlacementRequirement,
    Task,
    User,
    UserProfile,
    UserSettings,
)


class FinalPhaseIntegrationTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            self.u1 = User(
                username="final_u1",
                full_name="Final User One",
                email="final1@college.edu",
                password_hash="x",
            )
            self.u1.set_password("secret123")
            self.u2 = User(
                username="final_u2",
                full_name="Final User Two",
                email="final2@college.edu",
                password_hash="x",
            )
            self.u2.set_password("secret123")
            db.session.add_all([self.u1, self.u2])
            db.session.flush()

            db.session.add(
                UserProfile(
                    user_id=self.u1.id,
                    degree="B.Tech",
                    branch="Computer Science and Engineering",
                    cgpa=8.7,
                    backlogs=0,
                    current_semester=6,
                    graduation_year=2028,
                )
            )
            db.session.add(UserSettings(user_id=self.u1.id))
            db.session.commit()
            self.uid1 = self.u1.id
            self.uid2 = self.u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, username: str):
        resp = self.client.post(
            "/login",
            data={"login_id": username, "password": "secret123"},
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)

    def _seed_user1_data(self):
        now = datetime.utcnow()
        e_imp = Email(
            user_id=self.uid1,
            sender="placements@college.edu",
            subject="Infosys Placement Drive 2028",
            body="Hiring Infosys - Role: SDE. Min CGPA 7.5, CSE eligible, 0 backlogs, 2028 batch.",
            category="Placements",
            priority="High",
            is_read=False,
            is_important=True,
            received_date=now - timedelta(days=1),
        )
        e_sch = Email(
            user_id=self.uid1,
            sender="aid@college.edu",
            subject="Merit Scholarship Alert",
            body="Apply for National Merit Scholarship before next week.",
            category="Scholarships",
            priority="High",
            is_read=False,
            is_important=False,
            received_date=now - timedelta(days=8),
        )
        e_int = Email(
            user_id=self.uid1,
            sender="intern@college.edu",
            subject="Summer Internship Program",
            body="Summer internship applications open.",
            category="Internships",
            priority="Medium",
            is_read=True,
            is_important=False,
            received_date=now - timedelta(days=2),
        )
        db.session.add_all([e_imp, e_sch, e_int])
        db.session.flush()

        db.session.add(
            PlacementRequirement(
                email_id=e_imp.id,
                company_name="Infosys",
                job_role="SDE",
                min_cgpa=7.5,
                eligible_branches="CSE",
                max_backlogs=0,
                graduation_years="2028",
            )
        )
        db.session.add_all(
            [
                Task(
                    user_id=self.uid1,
                    email_id=e_imp.id,
                    title="Register for Infosys Drive",
                    category="Placements",
                    priority="High",
                    status="Pending",
                    due_date=now + timedelta(days=2),
                ),
                Task(
                    user_id=self.uid1,
                    title="Completed Lab Work",
                    category="Assignments",
                    priority="Medium",
                    status="Completed",
                    completed_at=now - timedelta(days=1),
                ),
                Task(
                    user_id=self.uid1,
                    title="Missed Quiz",
                    category="Examinations",
                    priority="High",
                    status="Overdue",
                    due_date=now - timedelta(days=2),
                ),
            ]
        )
        db.session.add(
            CalendarEvent(
                user_id=self.uid1,
                email_id=e_sch.id,
                title="Scholarship Deadline",
                category="Scholarships",
                event_type="deadline",
                start_time=now + timedelta(days=5),
            )
        )
        db.session.add(
            Notification(
                user_id=self.uid1,
                title="Upcoming Placement Deadline",
                message="Infosys registration closes in 2 days.",
                notif_type="3-day",
                is_read=False,
                is_dismissed=False,
                sent_at=now,
            )
        )
        db.session.commit()

    def test_all_13_sidebar_modules_accessible_and_protected(self):
        """Every sidebar route requires login and returns 200 when authenticated."""
        sidebar_routes = [
            "/dashboard",
            "/emails/",
            "/gmail/inbox",
            "/chat/",
            "/tasks/",
            "/calendar/",
            "/reminders/",
            "/groups/",
            "/placement/",
            "/planner/",
            "/analytics/",
            "/profile",
            "/settings/",
        ]
        # Unauthenticated requests must redirect to login
        for route in sidebar_routes:
            res = self.client.get(route)
            self.assertIn(res.status_code, (302, 401), f"{route} did not protect auth")

        with self.app.app_context():
            self._seed_user1_data()

        self._login("final_u1")
        for route in sidebar_routes:
            res = self.client.get(route, follow_redirects=True)
            self.assertEqual(res.status_code, 200, f"Sidebar module {route} failed")
            self.assertIn(b"pageLoadBar", res.data)

    def test_dashboard_displays_all_real_metrics_and_3d_core(self):
        """Dashboard renders real DB counts, important emails, recent notifications, and 3D neural core."""
        with self.app.app_context():
            self._seed_user1_data()

        self._login("final_u1")
        res = self.client.get("/dashboard")
        self.assertEqual(res.status_code, 200)
        body = res.data.decode()

        # 3D neural core UI preserved
        self.assertIn("data-ai-brain-stage", body)
        self.assertIn("ai-brain-3d.js", body)

        # Real DB metrics & notifications rendered
        self.assertIn("1 Important", body)
        self.assertIn("2 Unread", body)
        self.assertIn("1 Overdue", body)
        self.assertIn("1 completed to date", body)
        self.assertIn("Register for Infosys Drive", body)
        self.assertIn("Recent Notifications", body)
        self.assertIn("Upcoming Placement Deadline", body)

    def test_analytics_renders_all_seven_charts_with_real_data(self):
        """Analytics page includes all 7 required charts backed by real DB queries."""
        with self.app.app_context():
            self._seed_user1_data()

        self._login("final_u1")
        res = self.client.get("/analytics/")
        self.assertEqual(res.status_code, 200)
        body = res.data.decode()

        for canvas_id in (
            "analyticsCategoryChart",
            "analyticsPriorityChart",
            "analyticsWeeklyChart",
            "analyticsTasksChart",
            "analyticsDeadlinesChart",
            "analyticsPlacementChart",
            "analyticsScholarshipChart",
        ):
            self.assertIn(canvas_id, body)

        self.assertIn("Placement Emails", body)
        self.assertIn("Internship Emails", body)
        self.assertIn("Total Notifications", body)

    def test_profile_and_settings_crud_and_user_isolation(self):
        """Profile and Settings update DB cleanly and remain isolated per user."""
        with self.app.app_context():
            self._seed_user1_data()

        self._login("final_u1")

        # Update Profile & Academic including optional fields & semester
        prof_res = self.client.post(
            "/profile",
            data={
                "full_name": "Alice Updated",
                "college_name": "MIT Engineering",
                "phone": "+91 9876543210",
                "degree": "B.Tech",
                "branch": "CSE",
                "graduation_year": "2028",
                "current_semester": "7",
                "cgpa": "9.1",
                "backlogs": "0",
                "skills": "Python, Flask, SQL",
                "bio": "ML Researcher",
            },
            follow_redirects=True,
        )
        self.assertEqual(prof_res.status_code, 200)
        self.assertIn("Alice Updated", prof_res.data.decode())

        # Settings: Account, Notifications, Application
        self.client.post(
            "/settings/account",
            data={"full_name": "Alice Settings Name"},
            follow_redirects=True,
        )
        self.client.post(
            "/settings/notifications",
            data={
                "browser_notifications": "on",
                "overdue_alerts": "on",
                "reminder_days": ["7", "1"],
                "same_day_hours": "8",
            },
            follow_redirects=True,
        )
        self.client.post(
            "/settings/application",
            data={
                "theme": "dark",
                "default_view": "list",
                "auto_extract_tasks": "on",
            },
            follow_redirects=True,
        )

        with self.app.app_context():
            u1 = db.session.get(User, self.uid1)
            self.assertEqual(u1.full_name, "Alice Settings Name")
            self.assertEqual(u1.profile.current_semester, 7)
            self.assertEqual(u1.profile.cgpa, 9.1)
            self.assertEqual(u1.settings.theme, "dark")
            self.assertEqual(u1.settings.default_view, "list")
            self.assertEqual(u1.settings.same_day_hours, 8)
            self.assertEqual(u1.settings.get_reminder_days_list(), [7, 1])

        # Verify User 2 sees zero of User 1's data on Dashboard & Analytics
        self.client.get("/logout", follow_redirects=True)
        self._login("final_u2")
        u2_dash = self.client.get("/dashboard").data.decode()
        self.assertNotIn("Infosys Placement Drive 2028", u2_dash)
        self.assertNotIn("Upcoming Placement Deadline", u2_dash)
        u2_analytics = self.client.get("/analytics/").data.decode()
        self.assertNotIn("Infosys", u2_analytics)

    def test_login_open_redirect_prevented(self):
        """Malicious external ?next= URL on login must redirect locally to dashboard."""
        res = self.client.post(
            "/login?next=https://evil.example/phish",
            data={"login_id": "final_u1", "password": "secret123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 302)
        self.assertNotIn("evil.example", res.headers.get("Location", ""))
        self.assertTrue(res.headers.get("Location", "").endswith("/dashboard"))


if __name__ == "__main__":
    unittest.main()
