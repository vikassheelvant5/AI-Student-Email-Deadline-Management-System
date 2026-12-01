from datetime import datetime, timedelta

from flask import Blueprint, render_template
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import defer, joinedload, load_only

from app import get_engine_cache_id
from app.models import Email, Notification, Task, db
from app.services.cache_service import app_cache
from app.services.task_maintenance import sync_overdue_tasks

dashboard_bp = Blueprint("dashboard", __name__)


def _serialize_dashboard_email(em: Email) -> dict:
    summary_text = (
        em.summaries[0].short_summary
        if em.summaries
        else f"{(em.body or '')[:80]}..."
    )
    return {
        "id": em.id,
        "subject": em.subject,
        "sender": em.sender,
        "category": em.category,
        "priority": em.priority,
        "short_summary": summary_text,
    }


@dashboard_bp.route("/")
@dashboard_bp.route("/dashboard")
@login_required
def index():
    uid = current_user.id
    eng_id = get_engine_cache_id()
    rev = app_cache.get_revision(eng_id, uid, "all")
    cache_key = (eng_id, uid, rev, "dashboard")

    ctx = app_cache.route_cache.get(cache_key)
    if ctx is None:
        now = datetime.utcnow()
        one_week_later = now + timedelta(days=7)

        # Single bulk SQL overdue sync (zero commit if nothing expired)
        if sync_overdue_tasks(uid):
            rev = app_cache.get_revision(eng_id, uid, "all")
            cache_key = (eng_id, uid, rev, "dashboard")

        # 1. Single grouped query for ALL email counters & chart breakdowns
        email_aggs = (
            db.session.query(
                Email.category,
                Email.priority,
                Email.is_read,
                Email.is_important,
                func.count(Email.id),
            )
            .filter(Email.user_id == uid)
            .group_by(Email.category, Email.priority, Email.is_read, Email.is_important)
            .all()
        )
        total_emails = 0
        unread_emails = 0
        important_emails = 0
        high_priority_emails = 0
        placement_count = 0
        scholarship_count = 0
        category_counts: dict[str, int] = {}
        priority_counts = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}

        for cat, prio, is_read, is_important, cnt in email_aggs:
            total_emails += cnt
            if not is_read:
                unread_emails += cnt
            if is_important:
                important_emails += cnt
            if prio in ("Critical", "High"):
                high_priority_emails += cnt
            if cat == "Placements":
                placement_count += cnt
            elif cat == "Scholarships":
                scholarship_count += cnt
            if cat:
                category_counts[cat] = category_counts.get(cat, 0) + cnt
            if prio in priority_counts:
                priority_counts[prio] += cnt

        # 2. Single grouped query for task status totals
        task_aggs = (
            db.session.query(Task.status, func.count(Task.id))
            .filter(Task.user_id == uid)
            .group_by(Task.status)
            .all()
        )
        status_map = {st: cnt for st, cnt in task_aggs}
        pending_tasks = status_map.get("Pending", 0) + status_map.get("In Progress", 0)
        completed_tasks = status_map.get("Completed", 0)
        overdue_tasks = status_map.get("Overdue", 0)
        total_task_count = sum(status_map.values())
        completion_rate = (
            round((completed_tasks / total_task_count * 100), 1)
            if total_task_count > 0
            else 100.0
        )

        # 3. Indexed upcoming 7-day deadline tasks (count + top 5)
        upcoming_base = Task.query.filter(
            Task.user_id == uid,
            Task.due_date.isnot(None),
            Task.due_date >= now,
            Task.due_date <= one_week_later,
            Task.status != "Completed",
        )
        upcoming_deadlines_count = upcoming_base.count()
        upcoming_deadlines_tasks = [
            {
                "id": t.id,
                "title": t.title,
                "priority": t.priority,
                "category": t.category,
                "due_date_fmt": t.due_date.strftime("%b %d, %I:%M %p"),
            }
            for t in upcoming_base.options(
                load_only(Task.id, Task.title, Task.priority, Task.category, Task.due_date)
            )
            .order_by(Task.due_date.asc())
            .limit(5)
            .all()
        ]

        # 4. Limited placement & scholarship previews (never load entire table!)
        placement_emails = [
            {
                "id": e.id,
                "subject": e.subject,
                "sender": e.sender,
                "priority": e.priority,
            }
            for e in Email.query.filter_by(user_id=uid, category="Placements")
            .options(load_only(Email.id, Email.subject, Email.sender, Email.priority))
            .order_by(Email.received_date.desc())
            .limit(3)
            .all()
        ]
        scholarship_emails = [
            {
                "id": e.id,
                "subject": e.subject,
                "sender": e.sender,
                "category": e.category,
            }
            for e in Email.query.filter_by(user_id=uid, category="Scholarships")
            .options(load_only(Email.id, Email.subject, Email.sender, Email.category))
            .order_by(Email.received_date.desc())
            .limit(3)
            .all()
        ]

        # 5. Recent 6 emails with eager-loaded summaries (zero N+1)
        recent_emails = [
            _serialize_dashboard_email(e)
            for e in Email.query.filter_by(user_id=uid)
            .options(
                joinedload(Email.summaries),
                defer(Email.embedding_vector),
            )
            .order_by(Email.received_date.desc())
            .limit(6)
            .all()
        ]

        # 6. Recent 5 active (non-dismissed) notifications
        recent_notifications = [
            {
                "id": n.id,
                "title": n.title,
                "message": n.message,
                "notif_type": n.notif_type,
                "is_read": bool(n.is_read),
                "sent_at_fmt": n.sent_at.strftime("%b %d, %I:%M %p") if n.sent_at else "",
                "email_id": n.email_id,
                "task_id": n.task_id,
            }
            for n in Notification.query.filter_by(user_id=uid, is_dismissed=False)
            .order_by(Notification.sent_at.desc())
            .limit(5)
            .all()
        ]

        ctx = {
            "total_emails": total_emails,
            "unread_emails": unread_emails,
            "important_emails": important_emails,
            "high_priority_emails": high_priority_emails,
            "pending_tasks": pending_tasks,
            "completed_tasks": completed_tasks,
            "overdue_tasks": overdue_tasks,
            "upcoming_deadlines_count": upcoming_deadlines_count,
            "upcoming_deadlines_tasks": upcoming_deadlines_tasks,
            "placement_count": placement_count,
            "scholarship_count": scholarship_count,
            "placement_emails": placement_emails,
            "scholarship_emails": scholarship_emails,
            "recent_emails": recent_emails,
            "recent_notifications": recent_notifications,
            "category_counts": category_counts,
            "priority_counts": priority_counts,
            "completion_rate": completion_rate,
        }
        app_cache.route_cache.set(cache_key, ctx, ttl=20.0)

    return render_template("dashboard/index.html", **ctx)
