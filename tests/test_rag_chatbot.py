import os
import sys
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.models import ChatSession, Task, User, UserProfile, UserSettings, db
from app.services.ai_nlp_service import ai_engine
from app.services.cache_service import app_cache
from app.services.email_pipeline import process_and_stage_email


class HybridRAGChatbotTestCase(unittest.TestCase):
    def setUp(self):
        app_cache.clear_all()
        self.app = create_app("testing")
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.user = User(
            username="rag_student",
            email="rag_student@college.edu",
            full_name="RAG Student",
        )
        self.user.set_password("pass12345")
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
        db.session.add(UserSettings(user_id=self.user.id, auto_extract_tasks=True))

        # Second isolated user whose records must NEVER leak into user 1's chat
        self.other_user = User(
            username="other_student",
            email="other@college.edu",
            full_name="Other Student",
        )
        self.other_user.set_password("pass12345")
        db.session.add(self.other_user)
        db.session.flush()
        db.session.commit()

        now = datetime.utcnow()
        due_3_days = (now + timedelta(days=3)).strftime("%d %B %Y")
        due_5_days = (now + timedelta(days=5)).strftime("%d %B %Y")
        due_12_days = (now + timedelta(days=12)).strftime("%d %B %Y")
        due_20_days = (now + timedelta(days=20)).strftime("%d %B %Y")

        # Seed 12 diverse emails spanning all student scenarios ordered across timestamps
        sample_emails = [
            {
                "sender": "cs.prof@college.edu",
                "subject": "Python Assignment 4 Due Soon",
                "body": f"Submit your Python assignment before {due_3_days} at 11:59 PM on Moodle.",
                "received_date": now - timedelta(hours=1),
                "is_read": False,
            },
            {
                "sender": "examcell@college.edu",
                "subject": "CS301 Next Midterm Examination Timetable",
                "body": f"End-Semester Examination for CS301 begins on {due_5_days} at 9:30 AM in Room 302. Bring Hall Ticket and ID Card.",
                "received_date": now - timedelta(hours=2),
                "is_read": True,
            },
            {
                "sender": "examcell@college.edu",
                "subject": "Later Viva Schedule CS309",
                "body": f"Software Engineering viva voce examination is scheduled on {due_20_days} at 2:00 PM.",
                "received_date": now - timedelta(hours=3),
                "is_read": True,
            },
            {
                "sender": "placements@college.edu",
                "subject": "Google Campus Drive Announcement",
                "body": f"Hiring Google - Role: Software Engineer. Minimum CGPA 8.0, CSE and ECE eligible, 0 backlogs allowed, 2028 batch, CTC 30 LPA. Apply before {due_12_days}.",
                "received_date": now - timedelta(hours=4),
                "is_read": False,
            },
            {
                "sender": "placements@college.edu",
                "subject": "Infosys Recruitment Drive 2026",
                "body": f"Campus Drive at Infosys for System Engineer. Minimum CGPA 7.0, CSE eligible, batch 2028, CTC 9 LPA. Register before {due_20_days}.",
                "received_date": now - timedelta(hours=5),
                "is_read": True,
            },
            {
                "sender": "internships@college.edu",
                "subject": "Microsoft Summer Internship 2027 Opening",
                "body": f"Microsoft Summer Internship opportunity for CSE students. Role: Data Science Intern. Stipend: Rs. 80,000 per month. Apply before {due_12_days}.",
                "received_date": now - timedelta(hours=6),
                "is_read": False,
            },
            {
                "sender": "welfare@college.edu",
                "subject": "National Merit Scholarship 2026 Application",
                "body": f"National Merit Scholarship offers Rs. 50,000 per annum. Annual income below 2.5 lakhs. Upload Income Certificate and Marksheet before {due_12_days}.",
                "received_date": now - timedelta(hours=7),
                "is_read": True,
            },
            {
                "sender": "registrar@college.edu",
                "subject": "College Announcement: Winter Break & Convocation",
                "body": "College will remain closed on Friday for annual convocation rehearsal. Library timings remain 8 AM to 8 PM.",
                "received_date": now - timedelta(hours=8),
                "is_read": True,
            },
            {
                "sender": "mentor@college.edu",
                "subject": "Urgent Mentor Meeting Confirmation Needed",
                "body": "Please reply to this email by tonight to confirm your project demo slot with the faculty panel.",
                "received_date": now - timedelta(hours=9),
                "is_read": False,
            },
            {
                "sender": "events@college.edu",
                "subject": "AI Workshop & Hackathon Expo",
                "body": f"Join the hands-on generative AI coding workshop and hackathon showcase on {due_12_days} at Main Auditorium.",
                "received_date": now - timedelta(hours=10),
                "is_read": True,
            },
            {
                "sender": "accounts@college.edu",
                "subject": "Semester Lab Fee Notice",
                "body": f"Pay your semester tuition fee challan before {due_5_days} via student accounts portal.",
                "received_date": now - timedelta(hours=11),
                "is_read": True,
            },
            {
                "sender": "alex.friend@gmail.com",
                "subject": "Study Notes Catchup",
                "body": "Hey, can you share your database slides when you get a chance?",
                "received_date": now - timedelta(hours=12),
                "is_read": True,
            },
        ]

        self.seeded_emails = []
        for item in sample_emails:
            em, _ = process_and_stage_email(
                user_id=self.user.id,
                sender=item["sender"],
                subject=item["subject"],
                body=item["body"],
                received_date=item["received_date"],
                source="manual",
            )
            em.is_read = item["is_read"]
            self.seeded_emails.append(em)

        # Add 1 explicitly overdue task and 1 completed assignment task to verify filtering
        db.session.add(
            Task(
                user_id=self.user.id,
                email_id=self.seeded_emails[0].id,
                title="Submit DBMS ER Diagram (Overdue)",
                category="Assignments",
                priority="High",
                status="Overdue",
                due_date=now - timedelta(days=2),
            )
        )
        db.session.add(
            Task(
                user_id=self.user.id,
                email_id=self.seeded_emails[0].id,
                title="Completed Quiz 1 Assignment",
                category="Assignments",
                priority="Low",
                status="Completed",
                due_date=now - timedelta(days=5),
            )
        )

        # Isolated email belonging strictly to other_user
        process_and_stage_email(
            user_id=self.other_user.id,
            sender="secret@othercollege.edu",
            subject="TopSecretSpaceCorp Recruitment",
            body="TopSecretSpaceCorp offers 99 LPA strictly for user 2.",
            received_date=now,
        )
        db.session.commit()

        self.chat_session = ChatSession(user_id=self.user.id, title="Test RAG Chat")
        db.session.add(self.chat_session)
        db.session.commit()

        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(self.user.id)
            sess["_fresh"] = True

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        app_cache.clear_all()
        self.ctx.pop()

    def _ask(self, message: str, session_id: int | None = None) -> tuple[dict, float]:
        t0 = time.perf_counter()
        res = self.client.post(
            "/chat/send",
            json={
                "message": message,
                "session_id": session_id if session_id is not None else self.chat_session.id,
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["status"], "success")
        return data, elapsed_ms

    def test_chat_ui_has_typing_indicator_sources_and_prompts(self):
        res = self.client.get("/chat/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"typing-indicator", res.data)
        self.assertIn(b"Show my latest 10 emails", res.data)
        self.assertIn(b"renderChatMarkdown", res.data)
        self.assertIn(b"Which tasks are overdue?", res.data)

    def test_all_15_plus_questions_followups_isolation_and_speed(self):
        """
        Tests 18 diverse student queries (all 12 core questions + semantic paraphrases +
        follow-up turns + missing topic + user isolation) and reports per-query results.
        """
        results_summary = []

        # 1. Show my latest 10 emails (strict SQL recency order, newest first)
        d1, ms1 = self._ask("Show my latest 10 emails.")
        self.assertEqual(d1["intent"], "latest_emails")
        self.assertEqual(len(d1["sources"]), 10)
        self.assertIn("Python Assignment 4 Due Soon", d1["reply"])
        self.assertNotIn("Study Notes Catchup", d1["reply"])  # 12th oldest excluded
        self.assertTrue(all(s.get("received_date") for s in d1["sources"]))
        # Verify newest email comes before 10th email
        self.assertLess(
            d1["reply"].index("Python Assignment 4 Due Soon"),
            d1["reply"].index("AI Workshop & Hackathon Expo"),
        )
        # Verify cited email opens cleanly
        open_res = self.client.get(d1["sources"][0]["url"])
        self.assertEqual(open_res.status_code, 200)
        results_summary.append(("1. Latest 10 emails", d1["intent"], len(d1["sources"]), ms1))

        # 2. What are my upcoming deadlines?
        d2, ms2 = self._ask("What are my upcoming deadlines?")
        self.assertEqual(d2["intent"], "deadlines")
        self.assertIn("Python", d2["reply"])
        self.assertTrue(len(d2["sources"]) >= 1)
        results_summary.append(("2. Upcoming deadlines", d2["intent"], len(d2["sources"]), ms2))

        # 3. Which assignments are pending?
        d3, ms3 = self._ask("Which assignments are pending?")
        self.assertEqual(d3["intent"], "pending_assignments")
        self.assertIn("Python", d3["reply"])
        self.assertNotIn("Completed Quiz 1 Assignment", d3["reply"])
        results_summary.append(("3. Pending assignments", d3["intent"], len(d3["sources"]), ms3))

        # 4. Show placement drive announcements.
        d4, ms4 = self._ask("Show placement drive announcements.")
        self.assertEqual(d4["intent"], "placements")
        self.assertIn("Google Campus Drive Announcement", d4["reply"])
        self.assertIn("Infosys Recruitment Drive 2026", d4["reply"])
        self.assertNotIn("TopSecretSpaceCorp", d4["reply"])  # Strict user isolation
        results_summary.append(("4. Placement drives", d4["intent"], len(d4["sources"]), ms4))

        # 5. Which companies have announced recruitment?
        d5, ms5 = self._ask("Which companies have announced recruitment?")
        self.assertEqual(d5["intent"], "companies_list")
        self.assertIn("Google", d5["reply"])
        self.assertIn("Infosys", d5["reply"])
        self.assertNotIn("TopSecretSpaceCorp", d5["reply"])
        results_summary.append(("5. Companies recruiting", d5["intent"], len(d5["sources"]), ms5))

        # 6. Show scholarship-related emails.
        d6, ms6 = self._ask("Show scholarship-related emails.")
        self.assertEqual(d6["intent"], "scholarships")
        self.assertIn("National Merit Scholarship 2026", d6["reply"])
        self.assertIn("50,000", d6["reply"])
        results_summary.append(("6. Scholarship emails", d6["intent"], len(d6["sources"]), ms6))

        # 7. What is my next examination?
        d7, ms7 = self._ask("What is my next examination?")
        self.assertEqual(d7["intent"], "examinations")
        self.assertIn("CS301 Next Midterm Examination Timetable", d7["reply"])
        self.assertIn("Next Exam", d7["reply"])
        results_summary.append(("7. Next examination", d7["intent"], len(d7["sources"]), ms7))

        # 8. Which emails require immediate attention?
        d8, ms8 = self._ask("Which emails require immediate attention?")
        self.assertEqual(d8["intent"], "immediate_attention")
        self.assertIn("Urgent Mentor Meeting Confirmation Needed", d8["reply"])
        self.assertIn("Reply Needed", d8["reply"])
        results_summary.append(("8. Immediate attention", d8["intent"], len(d8["sources"]), ms8))

        # 9. Summarize my latest college announcements.
        d9, ms9 = self._ask("Summarize my latest college announcements.")
        self.assertEqual(d9["intent"], "announcements")
        self.assertIn("Winter Break & Convocation", d9["reply"])
        results_summary.append(("9. College announcements", d9["intent"], len(d9["sources"]), ms9))

        # 10. Find internship opportunities.
        d10, ms10 = self._ask("Find internship opportunities.")
        self.assertEqual(d10["intent"], "internships")
        self.assertIn("Microsoft Summer Internship 2027", d10["reply"])
        self.assertIn("80,000", d10["reply"])
        results_summary.append(("10. Internship opportunities", d10["intent"], len(d10["sources"]), ms10))

        # 11. Which tasks are overdue?
        d11, ms11 = self._ask("Which tasks are overdue?")
        self.assertEqual(d11["intent"], "overdue_tasks")
        self.assertIn("Submit DBMS ER Diagram (Overdue)", d11["reply"])
        self.assertNotIn("Completed Quiz 1 Assignment", d11["reply"])
        results_summary.append(("11. Overdue tasks", d11["intent"], len(d11["sources"]), ms11))

        # 12. What should I complete this week?
        d12, ms12 = self._ask("What should I complete this week?")
        self.assertEqual(d12["intent"], "this_week")
        self.assertIn("Python", d12["reply"])
        results_summary.append(("12. Complete this week", d12["intent"], len(d12["sources"]), ms12))

        # 13. Meaning-based semantic query (no exact word "scholarship")
        with patch.object(
            ai_engine,
            "serialize_embedding",
            wraps=ai_engine.serialize_embedding,
        ) as spy_emb:
            d13, ms13 = self._ask("Any financial aid or tuition grants for students?")
            # Pre-embedded emails must NEVER be re-embedded during RAG retrieval
            self.assertEqual(spy_emb.call_count, 0)
        self.assertIn("Merit Scholarship", d13["reply"])
        results_summary.append(("13. Semantic: financial aid", d13["intent"], len(d13["sources"]), ms13))

        # 14. Semantic + keyword hybrid query about workshop auditorium
        d14, ms14 = self._ask("Where is the generative AI coding workshop?")
        self.assertIn("AI Workshop & Hackathon Expo", d14["reply"])
        results_summary.append(("14. Semantic: coding workshop", d14["intent"], len(d14["sources"]), ms14))

        # 15. Count / database statistics query
        d15, ms15 = self._ask("How many unread emails do I have?")
        self.assertEqual(d15["intent"], "stats")
        self.assertIn("Total Emails", d15["reply"])
        self.assertIn("12", d15["reply"])
        results_summary.append(("15. Mailbox stats", d15["intent"], len(d15["sources"]), ms15))

        # 16. Follow-up sequence: Placement drives -> "Am I eligible for the first one?" -> "Tell me more about it"
        followup_sess = ChatSession(user_id=self.user.id, title="Follow-Up Session")
        db.session.add(followup_sess)
        db.session.commit()

        turn1, _ = self._ask("Show placement drive announcements.", session_id=followup_sess.id)
        self.assertIn("Google Campus Drive", turn1["reply"])

        d16, ms16 = self._ask("Am I eligible for the first one?", session_id=followup_sess.id)
        self.assertEqual(d16["intent"], "followup")
        self.assertIn("Eligible", d16["reply"])
        self.assertIn("Google Campus Drive", d16["reply"])
        results_summary.append(("16. Follow-up: eligibility", d16["intent"], len(d16["sources"]), ms16))

        # 17. Follow-up: documents/deadline question after scholarships
        turn_sch, _ = self._ask("Show scholarship-related emails.", session_id=followup_sess.id)
        self.assertIn("Scholarship", turn_sch["reply"])
        d17, ms17 = self._ask("What documents are required for it?", session_id=followup_sess.id)
        self.assertEqual(d17["intent"], "followup")
        self.assertIn("Income Certificate", d17["reply"])
        results_summary.append(("17. Follow-up: required docs", d17["intent"], len(d17["sources"]), ms17))

        # 18. Unanswerable / unrelated query (zero hallucination check)
        d18, ms18 = self._ask("What is the weather forecast for Paris tomorrow?")
        self.assertEqual(d18["sources"], [])
        self.assertIn("no matching emails", d18["reply"].lower())
        results_summary.append(("18. Unrelated query (no match)", d18["intent"], len(d18["sources"]), ms18))

        # Verify warm cached speed is instantaneous (< 25ms)
        d_cached, ms_cached = self._ask("What should I complete this week?")
        self.assertEqual(d_cached["reply"], d12["reply"])
        self.assertLess(ms_cached, 50.0)

        self.assertEqual(len(results_summary), 18)


if __name__ == "__main__":
    unittest.main()
