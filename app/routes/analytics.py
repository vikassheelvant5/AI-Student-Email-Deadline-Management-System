from datetime import datetime, timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required
from sqlalchemy import func

from app import get_engine_cache_id
from app.models import (
    CalendarEvent,
    EligibilityResult,
    Email,
    PlacementRequirement,
    Task,
    db,
)
from app.services.cache_service import app_cache
from app.services.task_maintenance import sync_overdue_tasks

analytics_bp = Blueprint("analytics", __name__)


@analytics_bp.route("/")
@login_required
def index():
    uid = current_user.id
    eng_id = get_engine_cache_id()
    rev = app_cache.get_revision(eng_id, uid, "all")
    cache_key = (eng_id, uid, rev, "analytics")

    ctx = app_cache.route_cache.get(cache_key)
    if ctx is None:
        now = datetime.utcnow()
        three_days_later = now + timedelta(days=3)
        one_week_later = now + timedelta(days=7)

        if sync_overdue_tasks(uid):
            rev = app_cache.get_revision(eng_id, uid, "all")
            cache_key = (eng_id, uid, rev, "analytics")

        # 1. Single grouped Email aggregation (Category, Priority, Read)
        email_aggs = (
            db.session.query(
                Email.category, Email.priority, Email.is_read, func.count(Email.id)
            )
            .filter(Email.user_id == uid)
            .group_by(Email.category, Email.priority, Email.is_read)
            .all()
        )
        total_emails = 0
        category_data: dict[str, int] = {}
        priority_data = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}
        placement_emails_count = 0
        internship_emails_count = 0
        scholarship_total = 0
        scholarship_unread = 0
        scholarship_high = 0

        for cat, prio, is_read, cnt in email_aggs:
            total_emails += cnt
            if cat:
                category_data[cat] = category_data.get(cat, 0) + cnt
            if prio in priority_data:
                priority_data[prio] += cnt
            if cat == "Placements":
                placement_emails_count += cnt
            elif cat == "Internships":
                internship_emails_count += cnt
            elif cat == "Scholarships":
                scholarship_total += cnt
                if not is_read:
                    scholarship_unread += cnt
                if prio in ("Critical", "High"):
                    scholarship_high += cnt

        # 2. Weekly Email Activity (last 6 calendar weeks grouped by week start)
        six_weeks_ago = (now - timedelta(days=35)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        recent_dates = (
            db.session.query(Email.received_date)
            .filter(
                Email.user_id == uid,
                Email.received_date.isnot(None),
                Email.received_date >= six_weeks_ago,
            )
            .all()
        )
        today_d = now.date()
        this_monday = today_d - timedelta(days=today_d.weekday())
        week_starts = [this_monday - timedelta(days=7 * offset) for offset in range(5, -1, -1)]
        weekly_counts = {ws: 0 for ws in week_starts}
        for (recv_dt,) in recent_dates:
            d = recv_dt.date()
            w_start = d - timedelta(days=d.weekday())
            if w_start in weekly_counts:
                weekly_counts[w_start] += 1
        weekly_labels = [ws.strftime("%b %d") for ws in week_starts]
        weekly_values = [weekly_counts[ws] for ws in week_starts]

        # 3. Single grouped Task status aggregation (Completed vs Pending vs Overdue)
        task_aggs = (
            db.session.query(Task.status, func.count(Task.id))
            .filter(Task.user_id == uid)
            .group_by(Task.status)
            .all()
        )
        status_map = {st: cnt for st, cnt in task_aggs}
        completed_tasks = status_map.get("Completed", 0)
        pending_only = status_map.get("Pending", 0)
        in_progress_tasks = status_map.get("In Progress", 0)
        pending_tasks = pending_only + in_progress_tasks
        overdue_tasks = status_map.get("Overdue", 0)
        total_tasks = sum(status_map.values())
        completion_rate = (
            round((completed_tasks / total_tasks * 100), 1)
            if total_tasks > 0
            else 100.0
        )

        # 4. Upcoming vs Overdue Deadlines (real Task due_dates + CalendarEvent deadlines)
        upcoming_rows = (
            db.session.query(Task.due_date)
            .filter(
                Task.user_id == uid,
                Task.status != "Completed",
                Task.due_date.isnot(None),
                Task.due_date >= now,
            )
            .all()
        )
        upcoming_3_days_count = sum(1 for (d,) in upcoming_rows if d <= three_days_later)
        upcoming_7_days_count = sum(1 for (d,) in upcoming_rows if d <= one_week_later)
        later_upcoming_count = sum(1 for (d,) in upcoming_rows if d > one_week_later)
        standalone_cal_upcoming = CalendarEvent.query.filter(
            CalendarEvent.user_id == uid,
            CalendarEvent.task_id.is_(None),
            CalendarEvent.start_time >= now,
        ).count()
        total_upcoming_deadlines = len(upcoming_rows) + standalone_cal_upcoming

        # 5. Placement & Internship Opportunities Breakdown
        elig_aggs = (
            db.session.query(EligibilityResult.status, func.count(EligibilityResult.id))
            .join(
                PlacementRequirement,
                PlacementRequirement.id == EligibilityResult.requirement_id,
            )
            .join(Email, Email.id == PlacementRequirement.email_id)
            .filter(EligibilityResult.user_id == uid, Email.user_id == uid)
            .group_by(EligibilityResult.status)
            .all()
        )
        elig_map = {st: cnt for st, cnt in elig_aggs}
        placement_internship_data = {
            "Placement Emails": placement_emails_count,
            "Internship Emails": internship_emails_count,
            "Eligible Drives": elig_map.get("Eligible", 0),
            "Not Eligible": elig_map.get("Not Eligible", 0),
            "Needs Verification": elig_map.get("Needs Verification", 0),
        }

        # 6. Scholarship Notifications Breakdown
        scholarship_deadlines = CalendarEvent.query.filter(
            CalendarEvent.user_id == uid,
            CalendarEvent.category == "Scholarships",
            CalendarEvent.start_time >= now,
        ).count()
        scholarship_data = {
            "Total Notifications": scholarship_total,
            "Unread Alerts": scholarship_unread,
            "High Priority": scholarship_high,
            "Active Deadlines": scholarship_deadlines,
        }

        insights = []
        if pending_tasks > 0:
            insights.append(
                f"You have {pending_tasks} pending task(s) requiring your attention this week."
            )
        else:
            insights.append("Great job! You have cleared all pending tasks.")

        if category_data:
            top_category = max(category_data, key=category_data.get)
            top_count = category_data[top_category]
            insights.append(
                f"Your highest volume of correspondence ({top_count} emails) belongs to '{top_category}'."
            )

        if upcoming_3_days_count > 0:
            insights.append(
                f"⚠️ {upcoming_3_days_count} deadline(s) are approaching within the next 72 hours!"
            )
        elif upcoming_7_days_count > 0:
            insights.append(
                f"You have {upcoming_7_days_count} deadline(s) scheduled over the next 7 days."
            )
        else:
            insights.append("No urgent deadlines looming in the next 3 days.")

        if overdue_tasks > 0:
            insights.append(
                f"🚨 Notice: {overdue_tasks} task(s) are currently overdue. Please submit or update them."
            )

        if placement_emails_count or internship_emails_count:
            insights.append(
                f"💼 {placement_emails_count} placement and {internship_emails_count} internship opportunity email(s) tracked."
            )

        if completion_rate >= 80.0:
            insights.append(
                f"🌟 Strong completion rate of {completion_rate}%. Keep up the momentum!"
            )
        elif total_tasks > 0:
            insights.append(
                f"Your task completion rate is {completion_rate}%. Focus on high-priority items first."
            )

        ctx = {
            "total_emails": total_emails,
            "category_data": category_data,
            "priority_data": priority_data,
            "weekly_labels": weekly_labels,
            "weekly_values": weekly_values,
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "pending_only": pending_only,
            "in_progress_tasks": in_progress_tasks,
            "pending_tasks": pending_tasks,
            "overdue_tasks": overdue_tasks,
            "completion_rate": completion_rate,
            "upcoming_3_days_count": upcoming_3_days_count,
            "upcoming_7_days_count": upcoming_7_days_count,
            "later_upcoming_count": later_upcoming_count + standalone_cal_upcoming,
            "total_upcoming_deadlines": total_upcoming_deadlines,
            "placement_internship_data": placement_internship_data,
            "scholarship_data": scholarship_data,
            "insights": insights,
        }
        app_cache.route_cache.set(cache_key, ctx, ttl=20.0)

    return render_template("analytics/index.html", **ctx)
