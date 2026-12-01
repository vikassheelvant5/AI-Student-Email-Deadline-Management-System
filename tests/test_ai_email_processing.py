import json
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import (
    EMAIL_CATEGORIES,
    CalendarEvent,
    Email,
    PlacementRequirement,
    Task,
    User,
    UserProfile,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.cache_service import app_cache
from app.services.email_pipeline import analyze_existing_email, process_and_stage_email


class AIEmailProcessingSystemTestCase(unittest.TestCase):
    def setUp(self):
        app_cache.clear_all()
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(
            username="ai_student",
            email="ai_student@college.edu",
            full_name="AI Test Student",
        )
        self.user.set_password("pass12345")
        db.session.add(self.user)
        db.session.flush()
        db.session.add(
            UserProfile(
                user_id=self.user.id,
                cgpa=8.4,
                backlogs=0,
                branch="CSE",
                graduation_year=2028,
            )
        )
        db.session.add(UserSettings(user_id=self.user.id, auto_extract_tasks=True))
        db.session.commit()

        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.user.id)
            sess["_fresh"] = True

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        app_cache.clear_all()
        self.ctx.pop()

    def test_example_assignment_email_exact_analysis_and_task_storage(self):
        """Matches expected output for 'Submit your Python assignment before 5 December 2026 at 11:59 PM.'"""
        body = "Submit your Python assignment before 5 December 2026 at 11:59 PM."
        email_rec, task_created = process_and_stage_email(
            user_id=self.user.id,
            sender="python.prof@college.edu",
            subject="Python Coursework Notice",
            body=body,
            source="manual",
        )
        db.session.commit()

        self.assertTrue(task_created)
        self.assertEqual(email_rec.category, "Assignments")
        self.assertEqual(email_rec.priority, "High")
        self.assertEqual(email_rec.body, body)  # Original email preserved verbatim

        deadlines = email_rec.get_deadlines_list()
        self.assertTrue(len(deadlines) >= 1)
        first_dl = deadlines[0]
        self.assertEqual(first_dl["date_str"], "5 December 2026")
        self.assertEqual(first_dl["time_str"], "11:59 PM")
        self.assertEqual(first_dl["email_id"], email_rec.id)

        insights = email_rec.get_ai_insights_dict()
        self.assertIsNotNone(insights.get("exam_assignment_info"))
        self.assertEqual(insights["exam_assignment_info"]["assessment_type"], "Assignment")
        self.assertIn("Python", insights["exam_assignment_info"]["course_or_subject"] or "")

        task = Task.query.filter_by(user_id=self.user.id, email_id=email_rec.id).first()
        self.assertIsNotNone(task)
        self.assertEqual(task.title, "Submit Python assignment")
        self.assertEqual(task.status, "Pending")
        self.assertEqual(task.priority, "High")
        self.assertEqual(task.category, "Assignments")
        self.assertEqual(task.due_date.strftime("%Y-%m-%d %H:%M"), "2026-12-05 23:59")

        cal = CalendarEvent.query.filter_by(user_id=self.user.id, email_id=email_rec.id).first()
        self.assertIsNotNone(cal)
        self.assertEqual(cal.email_id, email_rec.id)

    def test_diverse_student_emails_across_all_10_categories_and_extractors(self):
        """Tests Examinations, Placements, Internships, Scholarships, Fees, Events, Announcements, Notifications, Personal."""
        samples = [
            {
                "sender": "examcell@college.edu",
                "subject": "End-Semester Examination Timetable CS301",
                "body": "Final End-Semester Examination for CS301 begins on 12 December 2026 at 9:30 AM in Room 302. Bring Hall Ticket and ID Card.",
                "expected_cat": "Examinations",
                "expected_prio": "High",
            },
            {
                "sender": "placements@college.edu",
                "subject": "Campus Drive at Google",
                "body": "Hiring Google SWE - Role: Software Engineer. Minimum CGPA 8.0, CSE and ECE eligible, no active backlogs, 2028 batch, CTC 28 LPA. Apply before 15 December 2026.",
                "expected_cat": "Placements",
                "expected_prio": "High",
            },
            {
                "sender": "internships@college.edu",
                "subject": "Microsoft Summer Internship 2027",
                "body": "Microsoft Summer Internship opportunity for pre-final students. Role: Data Science Intern. Stipend: Rs. 75,000 per month. Register before 20 December 2026.",
                "expected_cat": "Internships",
                "expected_prio": "High",
            },
            {
                "sender": "welfare@college.edu",
                "subject": "National Merit Scholarship 2026",
                "body": "National Merit Scholarship scheme offers Rs. 50,000 per annum. Annual income below 2.5 lakhs. Upload Income Certificate and Marksheet on https://scholarships.gov.in before 18 December 2026.",
                "expected_cat": "Scholarships",
                "expected_prio": "High",
            },
            {
                "sender": "accounts@college.edu",
                "subject": "Semester Tuition Fee Payment Due",
                "body": "Pay your semester tuition fee via finance challan portal before 10 December 2026 to avoid late fee.",
                "expected_cat": "Fees",
                "expected_prio": "High",
            },
            {
                "sender": "events@college.edu",
                "subject": "AI Workshop & Hackathon Expo",
                "body": "Join the hands-on generative AI workshop and hackathon showcase on 22 December 2026 at the Auditorium.",
                "expected_cat": "Events",
                "expected_prio": "Medium",
            },
            {
                "sender": "registrar@college.edu",
                "subject": "Public Holiday Circular",
                "body": "College will remain closed tomorrow on account of the annual public holiday circular.",
                "expected_cat": "College Announcements",
                "expected_prio": "Low",
            },
            {
                "sender": "no-reply@college.edu",
                "subject": "Portal Security Alert Notification",
                "body": "Your student portal notification preferences were updated. This is an automated message, do not reply.",
                "expected_cat": "General Notifications",
                "expected_prio": "Low",
            },
            {
                "sender": "alex.friend@gmail.com",
                "subject": "Quick catch up",
                "body": "Hey, how are you? Are you free for coffee after class tomorrow? Please reply to this email and confirm your attendance.",
                "expected_cat": "Personal",
                "expected_prio": "Medium",
            },
        ]

        by_cat = {}
        for sample in samples:
            em, _ = process_and_stage_email(
                user_id=self.user.id,
                sender=sample["sender"],
                subject=sample["subject"],
                body=sample["body"],
            )
            db.session.commit()
            self.assertIn(em.category, EMAIL_CATEGORIES)
            self.assertIn(em.priority, ["High", "Medium", "Low"])
            self.assertEqual(em.category, sample["expected_cat"], f"Subject: {sample['subject']}")
            self.assertEqual(em.priority, sample["expected_prio"], f"Subject: {sample['subject']}")
            by_cat[sample["expected_cat"]] = em

        # Explicit extractor checks per domain
        exam_ins = by_cat["Examinations"].get_ai_insights_dict()
        self.assertEqual(exam_ins["exam_assignment_info"]["assessment_type"], "Examination")
        self.assertIn("Hall Ticket", exam_ins["exam_assignment_info"]["requirements"])

        plc_em = by_cat["Placements"]
        plc_ins = plc_em.get_ai_insights_dict()
        self.assertEqual(plc_ins["placement_internship_info"]["company"], "Google")
        self.assertEqual(plc_ins["placement_internship_info"]["min_cgpa"], 8.0)
        self.assertIsNotNone(PlacementRequirement.query.filter_by(email_id=plc_em.id).first())

        int_ins = by_cat["Internships"].get_ai_insights_dict()
        self.assertEqual(int_ins["placement_internship_info"]["opportunity_type"], "Internship")
        self.assertIn("75,000", int_ins["placement_internship_info"]["compensation"] or "")

        sch_ins = by_cat["Scholarships"].get_ai_insights_dict()
        self.assertIn("50,000", sch_ins["scholarship_info"]["benefit_amount"] or "")
        self.assertIn("Income Certificate", sch_ins["scholarship_info"]["required_documents"])

        self.assertTrue(len(by_cat["Fees"].get_deadlines_list()) >= 1)
        self.assertTrue(len(by_cat["Events"].get_ai_insights_dict()["important_dates"]) >= 1)
        self.assertFalse(by_cat["College Announcements"].response_required)
        self.assertFalse(by_cat["General Notifications"].response_required)
        self.assertTrue(by_cat["Personal"].response_required)

    def test_never_invents_dates_times_or_placement_cutoffs(self):
        """Missing dates, times, or placement criteria must stay None/empty rather than fabricated."""
        # Placement email mentioning only company, NO CGPA/branches/batch/dates
        req = ai_engine.parse_placement_requirements(
            "Startup Expo hiring developers. Stay tuned for future details.",
            subject="Hiring Info",
        )
        self.assertIsNone(req["min_cgpa"])
        self.assertIsNone(req["eligible_branches"])
        self.assertIsNone(req["graduation_years"])
        self.assertIsNone(req["max_backlogs"])
        self.assertIsNone(req["package_details"])

        # Email with date only (NO time mentioned) -> time_str MUST be None
        dls = ai_engine.extract_deadlines(
            "Submit the lab report on 14 December 2026.", subject="Lab Report"
        )
        self.assertEqual(len(dls), 1)
        self.assertEqual(dls[0]["date_str"], "14 December 2026")
        self.assertIsNone(dls[0]["time_str"])
        self.assertFalse(dls[0]["has_explicit_time"])

        # Email with NO dates at all -> deadlines MUST be empty
        no_dls = ai_engine.extract_deadlines(
            "Welcome to the new semester! Let us have a productive year.", subject="Welcome"
        )
        self.assertEqual(no_dls, [])

    def test_avoid_repeated_processing_and_allow_user_edits_preserving_original_email(self):
        """Duplicate uploads skip re-processing, edits persist cleanly, and original text never changes."""
        original_subject = "Database Project Guidelines"
        original_body = "Submit your ER diagram report before 8 December 2026 at 5:00 PM."

        # Upload once via real /emails/upload POST
        res1 = self.client.post(
            "/emails/upload",
            data={
                "upload_mode": "paste",
                "sender": "dbms@college.edu",
                "subject": original_subject,
                "body": original_body,
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1.get_json()["created_count"], 1)
        self.assertEqual(Email.query.filter_by(user_id=self.user.id).count(), 1)

        # Re-submitting identical email skips repeated AI processing and avoids duplicate row/task
        res2 = self.client.post(
            "/emails/upload",
            data={
                "upload_mode": "paste",
                "sender": "dbms@college.edu",
                "subject": original_subject,
                "body": original_body,
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.get_json()["created_count"], 0)
        self.assertEqual(res2.get_json()["skipped_count"], 1)
        self.assertEqual(Email.query.filter_by(user_id=self.user.id).count(), 1)
        self.assertEqual(Task.query.filter_by(user_id=self.user.id).count(), 1)

        em = Email.query.filter_by(user_id=self.user.id).first()
        self.assertFalse(analyze_existing_email(em, force=False))

        # Edit AI results via UI endpoint -> preserves original subject/sender/body verbatim
        edit_res = self.client.post(
            f"/emails/{em.id}/update-ai-results",
            data={
                "category": "Examinations",
                "priority": "Low",
                "short_summary": "Corrected summary verified by student.",
                "deadline_text": "9 December 2026",
                "deadline_time": "6:00 PM",
                "action_items_text": "Prepare final ER slides\nUpload PDF",
                "response_required": "true",
                "response_reason": "Confirm group members.",
            },
            follow_redirects=True,
        )
        self.assertEqual(edit_res.status_code, 200)
        db.session.refresh(em)

        self.assertEqual(em.subject, original_subject)
        self.assertEqual(em.body, original_body)
        self.assertEqual(em.category, "Examinations")
        self.assertEqual(em.priority, "Low")
        self.assertTrue(em.response_required)
        self.assertTrue(em.ai_edited_by_user)
        self.assertEqual(em.summaries[0].short_summary, "Corrected summary verified by student.")
        self.assertEqual(json.loads(em.action_items), ["Prepare final ER slides", "Upload PDF"])
        self.assertEqual(em.get_deadlines_list()[0]["date_str"], "9 December 2026")
        self.assertEqual(em.get_deadlines_list()[0]["time_str"], "6:00 PM")

        # Linked task reflects corrected category/priority while keeping original email reference
        linked_task = Task.query.filter_by(email_id=em.id).first()
        self.assertEqual(linked_task.category, "Examinations")
        self.assertEqual(linked_task.priority, "Low")

        # Subsequent reanalyze call does not overwrite user edits
        reanalyze_res = self.client.post(
            f"/emails/{em.id}/reanalyze", follow_redirects=True
        )
        self.assertEqual(reanalyze_res.status_code, 200)
        db.session.refresh(em)
        self.assertEqual(em.category, "Examinations")
        self.assertEqual(em.priority, "Low")


if __name__ == "__main__":
    unittest.main()
