# pyrefly: ignore-errors[unexpected-keyword,bad-argument-type,bad-index,missing-attribute]
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

# Add parent directory to path
base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if base_dir not in sys.path:
    sys.path.insert(0, base_dir)

from app import create_app  # noqa: E402
from app.models import (  # noqa: E402
    CalendarEvent,
    Email,
    EmailGroup,
    EmailGroupMember,
    EmailSummary,
    Notification,
    PlacementRequirement,
    Task,
    User,
    UserProfile,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine  # noqa: E402

logger = logging.getLogger(__name__)


def seed_demo_data():
    app = create_app("development")
    with app.app_context():
        print("🌱 Initializing Database and Demo Data...")
        db.create_all()

        # 1. Create Demo Student Account
        demo_user = User.query.filter_by(username="student").first()
        if not demo_user:
            demo_user = User(
                username="student",
                email="student@college.edu",
                full_name="Aarav Mehta",
            )
            demo_user.set_password("student123")
            db.session.add(demo_user)
            db.session.flush()

            # Profile for placement matching
            profile = UserProfile(
                user_id=demo_user.id,
                degree="B.Tech",
                branch="Computer Science and Engineering",
                cgpa=8.65,
                backlogs=0,
                graduation_year=2028,
                college_name="Apex Institute of Science and Technology",
                phone="+91 98765 43210",
                skills="Python, Machine Learning, Flask, PyTorch, SQL",
                bio="Pre-final year CSE student in applied AI.",
            )
            settings = UserSettings(
                user_id=demo_user.id,
                theme="light",
                email_notifications=True,
                browser_notifications=True,
                auto_extract_tasks=True,
            )
            db.session.add(profile)
            db.session.add(settings)
            db.session.commit()
            print("👤 Created demo student user: 'student'")
        else:
            print("👤 Existing demo user found. Appending demo emails.")

        # Synthetic Emails across all academic categories
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        sample_emails = [
            # 1. Assignments
            {
                "subject": "CS301 DBMS - Assignment 3 Due Date",
                "sender": "prof.kulkarni@apex.edu",
                "received_date": now - timedelta(days=2),
                "body": (
                    "Dear Students,\n\n"
                    "Assignment 3 covering Relational Algebra and SQL Joins "
                    "is now available on Moodle. The submission deadline is "
                    "this Friday, November 28th at 11:59 PM.\n\n"
                    "Please submit your SQL queries with plan screenshots. "
                    "Late submissions will attract a 10% penalty per day. "
                    "Ensure code adheres to SQL standards.\n\n"
                    "Regards,\n"
                    "Prof. V. Kulkarni\n"
                    "Department of Computer Science"
                ),
            },
            # 2. Examinations
            {
                "subject": "End-Semester Examination Timetable & Hall Ticket",
                "sender": "controller.exams@apex.edu",
                "received_date": now - timedelta(days=1),
                "body": (
                    "URGENT CIRCULAR - ALL STUDENTS\n\n"
                    "The final timetable for 5th Semester End-Semester Exams "
                    "(Dec 2026) has been finalized. Examinations will begin "
                    "from December 10, 2026.\n\n"
                    "Students must download and print their Hall Tickets "
                    "from the student portal before December 5, 2026. "
                    "Strict instruction: No student will be allowed to enter "
                    "without their physical ID card and signed hall ticket. "
                    "Smartwatches are prohibited.\n\n"
                    "Office of Controller of Examinations"
                ),
            },
            # 3. Placements: Drive 1 (TCS)
            {
                "subject": "TCS Campus Recruitment Drive 2028 - Registration",
                "sender": "placements@apex.edu",
                "received_date": now - timedelta(days=3),
                "body": (
                    "Dear Batch of 2028,\n\n"
                    "TCS is visiting our campus for hiring Engineers. "
                    "Role: Systems Engineer & Digital Specialist\n"
                    "Package Details: 7.5 LPA to 9.0 LPA CTC\n\n"
                    "Eligibility Criteria:\n"
                    "- Minimum CGPA: 7.0 throughout academics\n"
                    "- Eligible Branches: CSE, ISE, ECE, IT, CSBS\n"
                    "- Maximum Active Backlogs: 0\n"
                    "- Graduation Year: 2028\n\n"
                    "Mandatory Action: Interested candidates must register on "
                    "TCS NextStep portal before November 27, 2026 at 5:00 PM. "
                    "The aptitude test is on November 30, 2026.\n\n"
                    "Placement & Training Cell"
                ),
            },
            # 4. Placements: Drive 1 Follow-up
            {
                "subject": "TCS Campus Drive 2028 - Aptitude Test Link",
                "sender": "placements@apex.edu",
                "received_date": now - timedelta(hours=14),
                "body": (
                    "Dear Registered Candidates,\n\n"
                    "Following up on our earlier TCS announcement, the "
                    "proctored test is on November 30, 2026 at 10:00 AM. "
                    "Duration: 120 minutes covering Cognitive sections.\n\n"
                    "Prerequisites: Ensure you have installed Assessment "
                    "Browser and verify webcam by November 29, 2026. "
                    "Check registered email for login credentials.\n\n"
                    "Placement Officer\n"
                    "Apex Institute"
                ),
            },
            # 5. Placements: Drive 2 (Google)
            {
                "subject": "Google Campus Drive - Software Engineer 2028",
                "sender": "placements@apex.edu",
                "received_date": now - timedelta(hours=8),
                "body": (
                    "Dear Eligible Students,\n\n"
                    "We are thrilled to announce that Google is initiating "
                    "campus hiring for Software Engineer roles (Batch 2028).\n"
                    "CTC: 32 LPA + Relocation and Equity\n\n"
                    "Eligibility Criteria:\n"
                    "- Minimum CGPA: 8.0\n"
                    "- Branches: CSE and ISE only\n"
                    "- Backlogs: 0 backlogs allowed\n"
                    "- Graduation Year: 2028\n\n"
                    "Students must submit their updated resume and GitHub "
                    "profile link on the placement portal before "
                    "December 2, 2026 11:59 PM.\n\n"
                    "Head, Corporate Relations"
                ),
            },
            # 6. Internships
            {
                "subject": "Microsoft Summer Research Internship 2027",
                "sender": "careers@apex.edu",
                "received_date": now - timedelta(days=4),
                "body": (
                    "Dear Students,\n\n"
                    "Applications are invited for Microsoft Summer Research "
                    "Internship 2027 at Bangalore. Selected students receive "
                    "a monthly stipend of 80,000 INR with housing support.\n\n"
                    "Eligibility: 2nd and 3rd year students with strong "
                    "foundations in Data Structures or Systems. "
                    "Apply through the careers portal before "
                    "December 15, 2026.\n\n"
                    "Internship Coordinator"
                ),
            },
            # 7. Scholarships
            {
                "subject": "National Merit Scholarship Renewal 2026-27",
                "sender": "scholarships@apex.edu",
                "received_date": now - timedelta(days=5),
                "body": (
                    "URGENT - ALL SCHOLARSHIP RECIPIENTS\n\n"
                    "The National Scholarship Portal is open for renewal "
                    "verification for the academic session 2026-27. "
                    "Students availing merit scholarships must submit their "
                    "latest grade sheet and income affidavit to Counter 4 "
                    "on or before December 3, 2026.\n\n"
                    "Failure to submit will cancel the scholarship grant.\n\n"
                    "Registrar (Scholarship Section)"
                ),
            },
            # 8. Hackathons
            {
                "subject": "Smart India Hackathon 2026 - Internal Round",
                "sender": "innovation.cell@apex.edu",
                "received_date": now - timedelta(days=6),
                "body": (
                    "Greetings Innovators,\n\n"
                    "Nominations for Smart India Hackathon (SIH 2026) are "
                    "officially underway. Teams must consist of 6 members "
                    "with at least one female teammate.\n\n"
                    "Internal hackathon is on December 8, 2026. "
                    "Cash prizes worth 75,000 INR for top 3 teams. "
                    "Registration deadline: November 29, 2026 6:00 PM "
                    "on the Innovation portal.\n\n"
                    "Convener, Innovation Cell"
                ),
            },
            # 9. Workshops
            {
                "subject": "Workshop: Agentic AI & Large Language Models",
                "sender": "ieee.studentbranch@apex.edu",
                "received_date": now - timedelta(days=2),
                "body": (
                    "Dear Tech Enthusiasts,\n\n"
                    "IEEE Student Branch is hosting a 2-day hands-on "
                    "workshop on Generative AI and Autonomous Agent Systems. "
                    "Dates: December 6-7, 2026 in Computing Lab 5.\n\n"
                    "Students will build real-world AI pipelines using "
                    "Hugging Face Transformers. Seats are limited to 60. "
                    "Register before December 4, 2026.\n\n"
                    "Faculty Advisor, IEEE"
                ),
            },
            # 10. Certifications
            {
                "subject": "NPTEL Swayam Semester Exam Registration Reminder",
                "sender": "nptel.coordinator@apex.edu",
                "received_date": now - timedelta(days=7),
                "body": (
                    "Dear Registered Students,\n\n"
                    "This is a gentle reminder that the exam registration "
                    "and payment portal for NPTEL Swayam courses closes on "
                    "December 1, 2026 at 5:00 PM strictly.\n\n"
                    "Ensure your college roll number and degree details "
                    "match university records for credit transfer.\n\n"
                    "SPOC, NPTEL Local Chapter"
                ),
            },
            # 11. College Events
            {
                "subject": "Annual Cultural Fest 'Aura 2026' - Auditions",
                "sender": "cultural.committee@apex.edu",
                "received_date": now - timedelta(days=3),
                "body": (
                    "Hello Everyone!\n\n"
                    "The annual cultural fest 'Aura 2026' is approaching. "
                    "Auditions for Western Music band and Dance troupe "
                    "will be held this Wednesday, November 26, 2026 at "
                    "4:30 PM in the Main Auditorium.\n\n"
                    "Come showcase your talent!\n\n"
                    "Student Cultural Secretary"
                ),
            },
            # 12. General Announcements
            {
                "subject": "Public Holiday Circular - Campus Closed on Friday",
                "sender": "registrar@apex.edu",
                "received_date": now - timedelta(days=1),
                "body": (
                    "CIRCULAR / NOTIFICATION\n\n"
                    "This is to notify all students that the college "
                    "campus and library will remain closed on Friday, "
                    "November 27, 2026 for the state public holiday.\n\n"
                    "All scheduled regular lectures stand cancelled. "
                    "Campus will resume operations on Saturday.\n\n"
                    "Registrar\n"
                    "Apex Institute"
                ),
            },
        ]

        # Insert and process through AI engine
        for item in sample_emails:
            existing_email = Email.query.filter_by(
                user_id=demo_user.id, subject=item["subject"]
            ).first()
            if existing_email:
                continue

            # Run full AI pipeline
            category = ai_engine.classify_email(item["body"], item["subject"])
            deadlines = ai_engine.extract_deadlines(
                item["body"], item["subject"]
            )
            priority, reason = ai_engine.detect_priority(
                item["body"], item["subject"], category, deadlines
            )
            action_items = ai_engine.extract_action_items(item["body"])
            summary_dict = ai_engine.summarize_email(
                item["body"], item["subject"], item["sender"]
            )

            email_record = Email(
                user_id=demo_user.id,
                sender=item["sender"],
                subject=item["subject"],
                body=item["body"],
                received_date=item["received_date"],
                category=category,
                priority=priority,
                priority_reason=reason,
                action_items=json.dumps(action_items),
                deadlines=json.dumps(deadlines),
                processing_status="completed",
            )
            db.session.add(email_record)
            db.session.flush()

            # Summary
            summary_record = EmailSummary(
                email_id=email_record.id,
                short_summary=summary_dict["short_summary"],
                detailed_summary=summary_dict["detailed_summary"],
                key_points=json.dumps(summary_dict["key_points"]),
                action_items=json.dumps(summary_dict["action_items"]),
                model_used=summary_dict["model_used"],
            )
            db.session.add(summary_record)

            # Auto-create task if deadline or action exists
            if deadlines or action_items:
                due_dt = None
                p_date = (
                    deadlines[0].get("parsed_date")
                    if deadlines
                    else None
                )
                if isinstance(p_date, str):
                    try:
                        due_dt = datetime.fromisoformat(p_date)
                    except (ValueError, TypeError) as err:
                        logger.debug("Date parse error: %s", err)

                subj_str = str(item.get("subject", ""))
                summary_snippet = summary_dict["short_summary"]
                action_txt = action_items[0] if action_items else "Review."
                task = Task(
                    user_id=demo_user.id,
                    email_id=email_record.id,
                    title=f"Action: {subj_str[:75]}",
                    description=f"{action_txt}\n{summary_snippet}",
                    due_date=due_dt,
                    priority=priority,
                    category=category,
                    status="Pending",
                )
                db.session.add(task)
                db.session.flush()

                if due_dt:
                    cal_event = CalendarEvent(
                        user_id=demo_user.id,
                        task_id=task.id,
                        email_id=email_record.id,
                        title=task.title,
                        start_time=due_dt,
                        category=category,
                        event_type="deadline",
                    )
                    db.session.add(cal_event)

            # Placement Requirement
            if category == "Placements":
                req_data = ai_engine.parse_placement_requirements(
                    str(item["body"]), str(item["subject"])
                )
                due_dt = None
                p_date = (
                    deadlines[0].get("parsed_date")
                    if deadlines
                    else None
                )
                if isinstance(p_date, str):
                    try:
                        due_dt = datetime.fromisoformat(p_date)
                    except (ValueError, TypeError) as err:
                        logger.debug("Placement date parse error: %s", err)

                placement_req = PlacementRequirement(
                    email_id=email_record.id,
                    company_name=req_data["company_name"],
                    job_role=req_data["job_role"],
                    min_cgpa=req_data["min_cgpa"],
                    eligible_branches=req_data["eligible_branches"],
                    max_backlogs=req_data["max_backlogs"],
                    graduation_years=req_data["graduation_years"],
                    package_details=req_data["package_details"],
                    deadline=due_dt,
                )
                db.session.add(placement_req)

        db.session.commit()
        print(f"✅ Seeded {len(sample_emails)} emails with AI extractions!")

        # 3. Create Demo Notification Alerts
        all_tasks = Task.query.filter_by(user_id=demo_user.id).all()
        for t in all_tasks[:3]:
            due_str = (
                t.due_date.strftime("%b %d") if t.due_date else "this week"
            )
            notif = Notification(
                user_id=demo_user.id,
                task_id=t.id,
                title=f"⏳ Upcoming Deadline: {t.title}",
                message=f"Reminder for {t.title}. Due date: {due_str}.",
                notif_type="3-day",
                is_read=False,
                sent_at=now - timedelta(hours=2),
            )
            db.session.add(notif)
        db.session.commit()
        print("🔔 Seeded demo deadline notifications.")

        # 4. Auto-group related emails (e.g. TCS drive thread)
        user_emails = Email.query.filter_by(user_id=demo_user.id).all()
        groups = ai_engine.group_emails(user_emails)
        for g in groups:
            grp_title = str(g.get("title", ""))
            existing = EmailGroup.query.filter_by(
                user_id=demo_user.id, title=grp_title
            ).first()
            if not existing:
                email_items = g.get("emails", [])
                grp = EmailGroup(
                    user_id=demo_user.id,
                    title=grp_title,
                    category=str(g.get("category", "General")),
                    description=f"Cluster with {len(email_items)} emails.",
                    summary=str(g.get("summary", "")),
                )
                db.session.add(grp)
                db.session.flush()
                if isinstance(email_items, list):
                    for e_item in email_items:
                        email_id = getattr(e_item, "id", None)
                        if email_id:
                            db.session.add(
                                EmailGroupMember(
                                    group_id=grp.id, email_id=email_id
                                )
                            )
        db.session.commit()
        print("📁 Auto-grouped related email threads.")


if __name__ == "__main__":
    seed_demo_data()
