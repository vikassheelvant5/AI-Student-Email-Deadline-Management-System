from datetime import datetime, timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required

from app.models import EMAIL_CATEGORIES, Email, Task, db

analytics_bp = Blueprint("analytics", __name__)


@analytics_bp.route("/")
@login_required
def index():
    now = datetime.utcnow()
    one_week_later = now + timedelta(days=7)

    # Email metrics
    total_emails = Email.query.filter_by(user_id=current_user.id).count()

    # Category Breakdown
    category_data = {}
    for cat in EMAIL_CATEGORIES:
        count = Email.query.filter_by(user_id=current_user.id, category=cat).count()
        if count > 0:
            category_data[cat] = count

    # Priority Breakdown
    priority_data = {
        "Critical": Email.query.filter_by(
            user_id=current_user.id, priority="Critical"
        ).count(),
        "High": Email.query.filter_by(user_id=current_user.id, priority="High").count(),
        "Medium": Email.query.filter_by(
            user_id=current_user.id, priority="Medium"
        ).count(),
        "Low": Email.query.filter_by(user_id=current_user.id, priority="Low").count(),
    }

    # Tasks metrics
    all_tasks = Task.query.filter_by(user_id=current_user.id).all()
    for t in all_tasks:
        t.check_and_update_overdue()
    db.session.commit()

    total_tasks = len(all_tasks)
    completed_tasks = sum(1 for t in all_tasks if t.status == "Completed")
    pending_tasks = sum(1 for t in all_tasks if t.status in ["Pending", "In Progress"])
    overdue_tasks = sum(1 for t in all_tasks if t.status == "Overdue")

    # Completion percentage
    completion_rate = (
        round((completed_tasks / total_tasks * 100), 1) if total_tasks > 0 else 100.0
    )

    # Approaching deadlines (next 3 days and next 7 days)
    deadlines_next_3_days = [
        t
        for t in all_tasks
        if t.due_date
        and now <= t.due_date <= (now + timedelta(days=3))
        and t.status != "Completed"
    ]
    deadlines_next_7_days = [
        t
        for t in all_tasks
        if t.due_date
        and now <= t.due_date <= one_week_later
        and t.status != "Completed"
    ]

    # Dynamic Genuine Productivity Insights
    insights = []

    # 1. Pending tasks insight
    if pending_tasks > 0:
        insights.append(
            f"You have {pending_tasks} pending task(s) requiring your attention this week."
        )
    else:
        insights.append("Great job! You have cleared all pending tasks.")

    # 2. Top email category insight
    if category_data:
        top_category = max(category_data, key=category_data.get)
        top_count = category_data[top_category]
        insights.append(
            f"Your highest volume of correspondence ({top_count} emails) belongs to the '{top_category}' category."
        )

    # 3. Approaching deadlines insight
    if len(deadlines_next_3_days) > 0:
        insights.append(
            f"⚠️ {len(deadlines_next_3_days)} deadline(s) are approaching within the next 72 hours!"
        )
    elif len(deadlines_next_7_days) > 0:
        insights.append(
            f"You have {len(deadlines_next_7_days)} deadline(s) scheduled over the next 7 days."
        )
    else:
        insights.append("No urgent deadlines looming in the next 3 days.")

    # 4. Overdue alert insight
    if overdue_tasks > 0:
        insights.append(
            f"🚨 Notice: {overdue_tasks} task(s) are currently overdue. Please submit or update them."
        )

    # 5. On-time performance insight
    if completion_rate >= 80.0:
        insights.append(
            f"🌟 Excellent on-time completion rate of {completion_rate}%. Keep up the momentum!"
        )
    elif total_tasks > 0:
        insights.append(
            f"Your task completion rate is {completion_rate}%. Focus on high-priority items first."
        )

    return render_template(
        "analytics/index.html",
        total_emails=total_emails,
        category_data=category_data,
        priority_data=priority_data,
        total_tasks=total_tasks,
        completed_tasks=completed_tasks,
        pending_tasks=pending_tasks,
        overdue_tasks=overdue_tasks,
        completion_rate=completion_rate,
        upcoming_3_days_count=len(deadlines_next_3_days),
        upcoming_7_days_count=len(deadlines_next_7_days),
        insights=insights,
    )
