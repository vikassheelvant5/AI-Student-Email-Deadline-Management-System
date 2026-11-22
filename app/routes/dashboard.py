from datetime import datetime, timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required

from app.models import Email, Notification, Task, db

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/")
@dashboard_bp.route("/dashboard")
@login_required
def index():
    now = datetime.utcnow()
    one_week_later = now + timedelta(days=7)

    # Email metrics
    total_emails = Email.query.filter_by(user_id=current_user.id).count()
    unread_emails = Email.query.filter_by(
        user_id=current_user.id, is_read=False
    ).count()
    high_priority_emails = (
        Email.query.filter_by(user_id=current_user.id)
        .filter(Email.priority.in_(["Critical", "High"]))
        .count()
    )

    # Task metrics
    all_tasks = Task.query.filter_by(user_id=current_user.id).all()
    # Update overdue statuses
    for t in all_tasks:
        t.check_and_update_overdue()
    db.session.commit()

    pending_tasks = sum(1 for t in all_tasks if t.status in ["Pending", "In Progress"])
    completed_tasks = sum(1 for t in all_tasks if t.status == "Completed")
    overdue_tasks = sum(1 for t in all_tasks if t.status == "Overdue")

    # Upcoming deadlines within next 7 days
    upcoming_deadlines_tasks = [
        t
        for t in all_tasks
        if t.due_date
        and now <= t.due_date <= one_week_later
        and t.status != "Completed"
    ]
    upcoming_deadlines_count = len(upcoming_deadlines_tasks)

    # Placement and Scholarship opportunities
    placement_emails = (
        Email.query.filter_by(user_id=current_user.id, category="Placements")
        .order_by(Email.received_date.desc())
        .all()
    )
    scholarship_emails = (
        Email.query.filter_by(user_id=current_user.id, category="Scholarships")
        .order_by(Email.received_date.desc())
        .all()
    )

    # Recent summaries
    recent_emails = (
        Email.query.filter_by(user_id=current_user.id)
        .order_by(Email.received_date.desc())
        .limit(6)
        .all()
    )

    # Recent notifications
    recent_notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.sent_at.desc())
        .limit(5)
        .all()
    )

    # Category counts for Chart.js
    categories = [
        "Academics",
        "Assignments",
        "Examinations",
        "Placements",
        "Internships",
        "Scholarships",
        "Workshops",
        "Hackathons",
        "College Events",
        "Certifications",
        "General Announcements",
        "Others",
    ]
    category_counts = {}
    for cat in categories:
        count = Email.query.filter_by(user_id=current_user.id, category=cat).count()
        if count > 0:
            category_counts[cat] = count

    # Priority counts for Chart.js
    priority_counts = {
        "Critical": Email.query.filter_by(
            user_id=current_user.id, priority="Critical"
        ).count(),
        "High": Email.query.filter_by(user_id=current_user.id, priority="High").count(),
        "Medium": Email.query.filter_by(
            user_id=current_user.id, priority="Medium"
        ).count(),
        "Low": Email.query.filter_by(user_id=current_user.id, priority="Low").count(),
    }

    # Weekly Productivity Rate
    total_task_count = len(all_tasks)
    completion_rate = (
        round((completed_tasks / total_task_count * 100), 1)
        if total_task_count > 0
        else 100.0
    )

    return render_template(
        "dashboard/index.html",
        total_emails=total_emails,
        unread_emails=unread_emails,
        high_priority_emails=high_priority_emails,
        pending_tasks=pending_tasks,
        completed_tasks=completed_tasks,
        overdue_tasks=overdue_tasks,
        upcoming_deadlines_count=upcoming_deadlines_count,
        upcoming_deadlines_tasks=upcoming_deadlines_tasks[:5],
        placement_count=len(placement_emails),
        scholarship_count=len(scholarship_emails),
        placement_emails=placement_emails[:3],
        scholarship_emails=scholarship_emails[:3],
        recent_emails=recent_emails,
        recent_notifications=recent_notifications,
        category_counts=category_counts,
        priority_counts=priority_counts,
        completion_rate=completion_rate,
    )
