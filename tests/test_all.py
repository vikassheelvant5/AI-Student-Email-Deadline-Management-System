import json
import os
import sys
import unittest
from datetime import datetime, timedelta

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import (
    Email,
    PlacementRequirement,
    Task,
    User,
    UserProfile,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.email_parser import EmailParser


class StudentAITestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        # Seed test user
        self.user = User(
            username="teststudent", email="test@student.edu", full_name="Test Student"
        )
        self.user.set_password("testpass123")
        db.session.add(self.user)
        db.session.flush()

        self.profile = UserProfile(
            user_id=self.user.id,
            cgpa=8.5,
            backlogs=0,
            branch="Computer Science and Engineering",
            graduation_year=2028,
        )
        self.settings = UserSettings(user_id=self.user.id)
        db.session.add(self.profile)
        db.session.add(self.settings)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    # 1. User Authentication Tests
    def test_user_registration_and_login(self):
        # Register new student
        res = self.client.post(
            "/register",
            data={
                "username": "newstudent",
                "email": "new@student.edu",
                "full_name": "New Student",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Student Command Dashboard", res.data)

        # Logout
        res = self.client.get("/logout", follow_redirects=True)
        self.assertIn(b"Sign In to Dashboard", res.data)

        # Login with correct password
        res = self.client.post(
            "/login",
            data={"login_id": "newstudent", "password": "password123"},
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Student Command Dashboard", res.data)

        # Login with wrong password
        self.client.get("/logout")
        res = self.client.post(
            "/login",
            data={"login_id": "newstudent", "password": "wrongpassword"},
            follow_redirects=True,
        )
        self.assertIn(b"Invalid username or password", res.data)

    # 2. Email Parser Tests
    def test_email_parsing_formats(self):
        # Test manual text paste parser
        sample_text = (
            "Subject: Operating Systems Lab Assignment 2\n"
            "From: os.prof@college.edu\n\n"
            "Dear class, submit your memory management simulation by Friday at 5 PM."
        )
        parsed = EmailParser.parse_pasted_text(sample_text)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["subject"], "Operating Systems Lab Assignment 2")
        self.assertEqual(parsed[0]["sender"], "os.prof@college.edu")

        # Test CSV parser
        csv_sample = "subject,sender,body,date\nMath Quiz,math@univ.edu,Quiz on Monday,2026-11-30\n"
        csv_parsed = EmailParser.parse_csv_file(csv_sample)
        self.assertEqual(len(csv_parsed), 1)
        self.assertEqual(csv_parsed[0]["subject"], "Math Quiz")

    # 3. AI Summarization Tests
    def test_ai_summarization_formats(self):
        text = (
            "Dear Students, please be informed that Assignment 4 for Cloud Computing is due on November 30, 2026. "
            "You are required to deploy a microservice on Docker and submit the container registry link. "
            "Late submissions will not be evaluated without prior medical clearance. Ensure all tests pass."
        )
        res = ai_engine.summarize_email(text, subject="Cloud Computing Assignment 4")
        self.assertTrue("short_summary" in res and len(res["short_summary"]) > 0)
        self.assertTrue("detailed_summary" in res)
        self.assertTrue("key_points" in res and isinstance(res["key_points"], list))
        self.assertTrue("action_items" in res and isinstance(res["action_items"], list))
        self.assertTrue("model_used" in res)

    # 4. Classification Tests
    def test_category_classification(self):
        test_cases = [
            (
                "Assignment 3 database SQL queries must be submitted on LMS",
                "Assignments",
            ),
            (
                "Final semester examination timetable released. Collect hall tickets.",
                "Examinations",
            ),
            (
                "Google campus recruitment drive for Software Engineer CTC 30 LPA",
                "Placements",
            ),
            (
                "National merit scholarship renewal form submission deadline",
                "Scholarships",
            ),
            ("Smart India Hackathon internal round team registrations", "Hackathons"),
        ]
        for text, expected in test_cases:
            pred = ai_engine.classify_email(text, subject=text[:30])
            self.assertEqual(
                pred,
                expected,
                f"Failed for '{text}': predicted {pred}, expected {expected}",
            )

    # 5. Priority Detection Tests
    def test_priority_detection_with_explainability(self):
        # Immediate critical deadline test
        now = datetime.utcnow()
        deadlines = [{"parsed_date": (now + timedelta(hours=24)).isoformat()}]
        prio, reason = ai_engine.detect_priority(
            "URGENT: Mandatory placement test registration closing tomorrow!",
            subject="TCS Drive Urgent Registration",
            category="Placements",
            deadlines=deadlines,
        )
        self.assertIn(prio, ["Critical", "High"])
        self.assertIn("Placements", reason)

        # Informational low priority test
        prio_low, _reason_low = ai_engine.detect_priority(
            "Auditions for annual cultural festival dance team this week.",
            subject="Dance Auditions",
            category="College Events",
        )
        self.assertEqual(prio_low, "Low")

    # 6. Deadline Extraction Tests
    def test_deadline_and_action_item_extraction(self):
        email_text = (
            "Please submit your project documentation on or before November 29, 2026 11:59 PM. "
            "Also attend the project viva voce on December 5, 2026."
        )
        deadlines = ai_engine.extract_deadlines(
            email_text, subject="Project Submission"
        )
        self.assertTrue(len(deadlines) >= 1)
        self.assertIn("2026", deadlines[0]["parsed_date"])

        actions = ai_engine.extract_action_items(email_text)
        self.assertTrue(len(actions) >= 1)

    # 7. Task Management and Status Lifecycle
    def test_task_lifecycle(self):
        task = Task(
            user_id=self.user.id,
            title="Complete Lab Report",
            due_date=datetime.utcnow() + timedelta(days=2),
            priority="High",
            category="Assignments",
            status="Pending",
        )
        db.session.add(task)
        db.session.commit()

        # Update status to In Progress
        task.status = "In Progress"
        db.session.commit()
        self.assertEqual(Task.query.get(task.id).status, "In Progress")

        # Mark completed
        task.status = "Completed"
        task.completed_at = datetime.utcnow()
        db.session.commit()
        self.assertEqual(Task.query.get(task.id).status, "Completed")
        self.assertIsNotNone(task.completed_at)

    # 8. Placement Eligibility Checker
    def test_placement_eligibility_logic(self):
        req = PlacementRequirement(
            email_id=1,
            company_name="Microsoft",
            min_cgpa=8.0,
            eligible_branches="CSE, ISE, IT",
            max_backlogs=0,
            graduation_years="2028",
        )
        # Student has CGPA 8.5, CSE, 0 backlogs, 2028 batch -> Should be Eligible
        eval_res = ai_engine.check_placement_eligibility(self.profile, req)
        self.assertEqual(eval_res["status"], "Eligible")

        # Test ineligible (student with CGPA 7.0 for 8.0 cutoff)
        self.profile.cgpa = 7.2
        eval_ineligible = ai_engine.check_placement_eligibility(self.profile, req)
        self.assertEqual(eval_ineligible["status"], "Not Eligible")

    # 9. RAG Assistant Querying
    def test_rag_query_engine(self):
        email = Email(
            user_id=self.user.id,
            subject="Hackathon Registration SIH 2026",
            sender="hackathon@apex.edu",
            body="Team registration for Smart India Hackathon closes on Nov 29, 2026.",
            category="Hackathons",
            priority="High",
            deadlines=json.dumps(
                [{"raw_text": "Nov 29, 2026", "formatted_date": "Nov 29, 2026"}]
            ),
        )
        db.session.add(email)
        db.session.commit()

        response = ai_engine.answer_email_query(
            "When does the hackathon registration close?", user_emails=[email]
        )
        self.assertIn("Hackathon", response["answer"])
        self.assertTrue(len(response["sources"]) >= 1)


if __name__ == "__main__":
    unittest.main()
