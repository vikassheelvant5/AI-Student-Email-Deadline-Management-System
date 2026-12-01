"""Comprehensive tests for Email Groups, Placement Checker, and Study Planner."""

import unittest
from datetime import datetime, timedelta

from app import create_app, db
from app.models import (
    CalendarEvent,
    Email,
    EmailGroup,
    EmailGroupMember,
    PlacementRequirement,
    StudyPlan,
    StudySubject,
    StudyTopic,
    Task,
    User,
    UserProfile,
)
from app.services.ai_nlp_service import ai_engine
from app.services.email_pipeline import process_and_stage_email


class GroupsPlacementPlannerTestCase(unittest.TestCase):
    def setUp(self):
        self.app = create_app("testing")
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()
            self.u1 = User(
                username="student_one",
                full_name="Student One",
                email="one@college.edu",
                password_hash="hashed",
            )
            self.u2 = User(
                username="student_two",
                full_name="Student Two",
                email="two@college.edu",
                password_hash="hashed",
            )
            db.session.add_all([self.u1, self.u2])
            db.session.flush()

            self.profile1 = UserProfile(
                user_id=self.u1.id,
                degree="B.Tech",
                branch="Computer Science and Engineering",
                cgpa=8.4,
                backlogs=0,
                current_semester=6,
                graduation_year=2028,
            )
            db.session.add(self.profile1)
            db.session.commit()
            self.uid1 = self.u1.id
            self.uid2 = self.u2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, uid: int):
        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(uid)
            sess["_fresh"] = True

    # ------------------------------------------------------------------ #
    # 1. EMAIL GROUPS
    # ------------------------------------------------------------------ #

    def test_group_emails_multi_signal_and_descriptive_names(self):
        """
        group_emails should group by Gmail thread ID, subject similarity, sender,
        and semantic similarity into clean domain-specific group names.
        """
        with self.app.app_context():
            now = datetime.utcnow()
            # Thread ID pair: Infosys Placement Drive
            e1 = Email(
                user_id=self.uid1,
                sender="placements@college.edu",
                subject="Infosys Placement Drive Registration",
                body="Infosys Campus Drive for Systems Engineer role. Min CGPA 7.0.",
                category="Placements",
                gmail_thread_id="thr_infosys_1",
                received_date=now - timedelta(days=2),
            )
            e2 = Email(
                user_id=self.uid1,
                sender="placements@college.edu",
                subject="Re: Infosys Placement Drive Shortlist",
                body="Shortlisted candidates for Infosys drive interview round.",
                category="Placements",
                gmail_thread_id="thr_infosys_1",
                received_date=now - timedelta(hours=3),
            )
            # Subject similarity pair: Python Assignments
            e3 = Email(
                user_id=self.uid1,
                sender="cs_faculty@college.edu",
                subject="Python Assignment 1 Released",
                body="Submit Python Assignment 1 before Friday.",
                category="Assignments",
                received_date=now - timedelta(days=4),
            )
            e4 = Email(
                user_id=self.uid1,
                sender="ta_python@college.edu",
                subject="Fwd: Python Assignment 2 Submission Guidelines",
                body="Python Assignment 2 submission portal is now open.",
                category="Assignments",
                received_date=now - timedelta(hours=5),
            )
            # Sender + Category pair: Scholarship Notifications
            e5 = Email(
                user_id=self.uid1,
                sender="scholarships@college.edu",
                subject="Merit Scholarship Form Open",
                body="Apply for National Merit Scholarship before Dec 20.",
                category="Scholarships",
                received_date=now - timedelta(days=1),
            )
            e6 = Email(
                user_id=self.uid1,
                sender="scholarships@college.edu",
                subject="Scholarship Document Verification",
                body="Submit income certificate for scholarship verification.",
                category="Scholarships",
                received_date=now,
            )
            db.session.add_all([e1, e2, e3, e4, e5, e6])
            db.session.commit()

            clusters = ai_engine.group_emails([e1, e2, e3, e4, e5, e6], db_session=db.session)
            titles = [c["title"] for c in clusters]
            self.assertTrue(any("Infosys" in t and "Placement" in t for t in titles), titles)
            self.assertTrue(any("Python" in t and "Assignments" in t for t in titles), titles)
            self.assertTrue(any("Scholarship" in t for t in titles), titles)

    def test_auto_group_route_displays_counts_latest_activity_and_open_all(self):
        """
        POST /groups/auto-group persists groups; /groups/ shows names, counts, latest
        activity; /groups/<id> opens all member emails and avoids duplicates on re-run.
        """
        self._login(self.uid1)
        now = datetime.utcnow()
        with self.app.app_context():
            e1 = Email(
                user_id=self.uid1,
                sender="exam@college.edu",
                subject="Semester Examination Timetable",
                body="Midterm and final semester examination dates announced.",
                category="Examinations",
                received_date=now - timedelta(days=1),
            )
            e2 = Email(
                user_id=self.uid1,
                sender="exam@college.edu",
                subject="Re: Semester Examination Hall Tickets",
                body="Download semester examination hall ticket from student portal.",
                category="Examinations",
                received_date=now,
            )
            db.session.add_all([e1, e2])
            db.session.commit()

        resp = self.client.post("/groups/auto-group", follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode()
        self.assertIn("2 emails", body)
        self.assertIn("Latest:", body)
        self.assertIn("Open All (2)", body)

        with self.app.app_context():
            grp = EmailGroup.query.filter_by(user_id=self.uid1).first()
            self.assertIsNotNone(grp)
            gid = grp.id
            self.assertEqual(EmailGroupMember.query.filter_by(group_id=gid).count(), 2)

        # Open all emails in group detail
        detail_resp = self.client.get(f"/groups/{gid}")
        self.assertEqual(detail_resp.status_code, 200)
        d_body = detail_resp.data.decode()
        self.assertIn("Semester Examination Timetable", d_body)
        self.assertIn("Re: Semester Examination Hall Tickets", d_body)
        self.assertIn("Expand All Emails", d_body)

        # Add a 3rd related email and re-run auto-group -> merges cleanly without duplicates
        with self.app.app_context():
            db.session.add(
                Email(
                    user_id=self.uid1,
                    sender="exam@college.edu",
                    subject="Semester Examination Seating Plan",
                    body="Seating arrangement for semester examination room 204.",
                    category="Examinations",
                    received_date=now + timedelta(hours=1),
                )
            )
            db.session.commit()

        self.client.post("/groups/auto-group", follow_redirects=True)
        with self.app.app_context():
            self.assertEqual(EmailGroupMember.query.filter_by(group_id=gid).count(), 3)

        # User isolation
        self._login(self.uid2)
        self.assertEqual(self.client.get(f"/groups/{gid}").status_code, 404)

    # ------------------------------------------------------------------ #
    # 2. PLACEMENT CHECKER
    # ------------------------------------------------------------------ #

    def test_placement_checker_statuses_and_no_invented_criteria(self):
        """
        Tests Eligible, Not Eligible, Needs Verification using CGPA, Branch,
        Graduation Year, Current Semester, and Active Backlogs, never inventing missing criteria.
        """
        with self.app.app_context():
            # Email 1: Eligible (meets CGPA 8.0, CSE, 0 backlogs, 2028, Sem 6)
            em_ok, _ = process_and_stage_email(
                user_id=self.uid1,
                sender="tpo@college.edu",
                subject="Campus Drive at Infosys",
                body=(
                    "Hiring Infosys - Role: Systems Engineer. Minimum CGPA 7.5, "
                    "CSE and ECE eligible, no active backlogs, 2028 batch, 6th semester. CTC: 9 LPA."
                ),
                auto_extract_tasks=False,
            )
            # Email 2: Not Eligible (requires CGPA 9.0, student has 8.4)
            em_fail, _ = process_and_stage_email(
                user_id=self.uid1,
                sender="tpo@college.edu",
                subject="Campus Drive at Google",
                body=(
                    "Hiring Google - Role: SWE. Minimum CGPA 9.0, CSE eligible, "
                    "no active backlogs, 2028 batch. CTC: 32 LPA."
                ),
                auto_extract_tasks=False,
            )
            # Email 3: Needs Verification (missing CGPA and branches -> must stay None)
            em_verify, _ = process_and_stage_email(
                user_id=self.uid1,
                sender="tpo@college.edu",
                subject="Campus Drive at FinTech Startup",
                body="FinTech Startup recruitment notice. Details will be shared shortly.",
                auto_extract_tasks=False,
            )
            db.session.commit()

            req_ok = PlacementRequirement.query.filter_by(email_id=em_ok.id).first()
            req_fail = PlacementRequirement.query.filter_by(email_id=em_fail.id).first()
            req_ver = PlacementRequirement.query.filter_by(email_id=em_verify.id).first()

            self.assertEqual(req_ok.eligible_semesters, "6")
            self.assertIsNone(req_ver.min_cgpa)
            self.assertIsNone(req_ver.eligible_branches)
            self.assertIsNone(req_ver.graduation_years)

            profile1 = UserProfile.query.filter_by(user_id=self.uid1).first()
            res_ok = ai_engine.check_placement_eligibility(profile1, req_ok)
            res_fail = ai_engine.check_placement_eligibility(profile1, req_fail)
            res_ver = ai_engine.check_placement_eligibility(profile1, req_ver)

            self.assertEqual(res_ok["status"], "Eligible")
            self.assertEqual(res_fail["status"], "Not Eligible")
            self.assertIn("8.4", res_fail["reason"])
            self.assertIn("9.0", res_fail["reason"])
            self.assertEqual(res_ver["status"], "Needs Verification")
            self.assertIn("not specified", res_ver["reason"].lower())

        # Verify page rendering, filtering, and profile update including semester & backlogs
        self._login(self.uid1)
        resp = self.client.get("/placement/")
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode()
        self.assertIn("Needs Verification", body)
        self.assertIn("Not specified", body)
        self.assertIn("Current Semester", body)

        # Update profile to semester 5 -> Infosys (requires sem 6) becomes Not Eligible
        upd = self.client.post(
            "/placement/update-profile",
            data={
                "cgpa": "9.2",
                "branch": "Computer Science and Engineering",
                "graduation_year": "2028",
                "current_semester": "5",
                "backlogs": "0",
                "degree": "B.Tech",
            },
            follow_redirects=True,
        )
        self.assertEqual(upd.status_code, 200)
        elig_page = self.client.get("/placement/?status=Eligible").data.decode()
        self.assertIn("Google", elig_page)
        not_elig_page = self.client.get("/placement/?status=Not%20Eligible").data.decode()
        self.assertIn("Infosys", not_elig_page)

    # ------------------------------------------------------------------ #
    # 3. STUDY PLANNER
    # ------------------------------------------------------------------ #

    def test_study_planner_subjects_topics_deadlines_and_editable_ai_plan(self):
        """
        Tests adding subjects, adding & toggling topics, viewing real exam/assignment
        deadlines, generating a realistic AI plan within daily hours, and editing slots.
        """
        self._login(self.uid1)
        now = datetime.utcnow()
        with self.app.app_context():
            # Real examination & assignment records in DB
            exam_ev = CalendarEvent(
                user_id=self.uid1,
                title="Operating Systems Final Exam",
                category="Examinations",
                event_type="exam",
                start_time=now + timedelta(days=4),
            )
            assign_task = Task(
                user_id=self.uid1,
                title="Submit Python Assignment 3",
                category="Assignments",
                priority="High",
                status="Pending",
                estimated_hours=3.0,
                due_date=now + timedelta(days=2),
            )
            db.session.add_all([exam_ev, assign_task])
            db.session.commit()

        # 1. Add Subject & Topics
        self.client.post(
            "/planner/subjects/add",
            data={
                "name": "Operating Systems",
                "code": "CS301",
                "target_hours": "12",
                "daily_target_hours": "2",
                "exam_date": (now + timedelta(days=4)).strftime("%Y-%m-%d"),
            },
            follow_redirects=True,
        )
        with self.app.app_context():
            subj = StudySubject.query.filter_by(user_id=self.uid1, name="Operating Systems").first()
            self.assertIsNotNone(subj)
            sid = subj.id

        self.client.post(
            "/planner/topics/add",
            data={"subject_id": str(sid), "title": "Deadlocks & Banker Algorithm", "estimated_hours": "2.0"},
            follow_redirects=True,
        )
        self.client.post(
            "/planner/topics/add",
            data={"subject_id": str(sid), "title": "Virtual Memory Paging", "estimated_hours": "1.5"},
            follow_redirects=True,
        )
        with self.app.app_context():
            topics = StudyTopic.query.filter_by(user_id=self.uid1, subject_id=sid).all()
            self.assertEqual(len(topics), 2)
            t1_id = topics[0].id

        # 2. Toggle topic completion
        self.client.post(f"/planner/topics/{t1_id}/toggle", follow_redirects=True)
        with self.app.app_context():
            self.assertTrue(StudyTopic.query.get(t1_id).is_completed)

        # 3. Generate realistic AI schedule with 3.0 hrs/day budget
        gen_resp = self.client.post(
            "/planner/generate",
            data={"daily_available_hours": "3.0", "target_hours": "3.0"},
            follow_redirects=True,
        )
        self.assertEqual(gen_resp.status_code, 200)
        g_body = gen_resp.data.decode()
        self.assertIn("Operating Systems Final Exam", g_body)
        self.assertIn("Submit Python Assignment 3", g_body)
        self.assertIn("1 / 2 topics completed", g_body)

        with self.app.app_context():
            plan = StudyPlan.query.filter_by(user_id=self.uid1).first()
            self.assertIsNotNone(plan)
            sched = plan.get_schedule()
            self.assertTrue(len(sched) >= 2)
            # Check daily cap respected (no single day exceeds 3.0h)
            per_day = {}
            for s in sched:
                per_day[s["day_iso"]] = per_day.get(s["day_iso"], 0.0) + float(s["estimated_hours"])
            for day_hrs in per_day.values():
                self.assertLessEqual(day_hrs, 3.01)

        # 4. Edit AI suggestion slot and ensure edit persists on reload
        self.client.post(
            "/planner/slot/0/edit",
            data={
                "task_title": "Custom Edited Python Lab Session",
                "day": "Today",
                "time_slot": "08:00 PM - 09:30 PM",
                "session_name": "Focused Sprint",
                "estimated_hours": "1.5",
                "notes": "Solve Q1-Q4 first",
                "completed": "on",
            },
            follow_redirects=True,
        )
        # Add a custom daily plan slot
        self.client.post(
            "/planner/slot/add",
            data={"task_title": "Mock Test Review", "estimated_hours": "1.0"},
            follow_redirects=True,
        )

        reload_body = self.client.get("/planner/").data.decode()
        self.assertIn("Custom Edited Python Lab Session", reload_body)
        self.assertIn("Solve Q1-Q4 first", reload_body)
        self.assertIn("Mock Test Review", reload_body)

        # User isolation on topic toggle
        self._login(self.uid2)
        self.assertEqual(self.client.post(f"/planner/topics/{t1_id}/toggle").status_code, 404)


if __name__ == "__main__":
    unittest.main()
