from datetime import datetime, timedelta, timezone

import dateparser
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from app.models import EMAIL_CATEGORIES, CalendarEvent, Email, Task, db

calendar_bp = Blueprint("calendar", __name__)


def _parse_iso_naive(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val)
    except ValueError:
        dt = dateparser.parse(val)
    if dt is not None and dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@calendar_bp.route("/")
@login_required
def index():
    return render_template("calendar/index.html", categories=EMAIL_CATEGORIES)


@calendar_bp.route("/events")
@login_required
def get_events():
    mode = request.args.get("mode", "")
    start_dt = _parse_iso_naive(request.args.get("start"))
    end_dt = _parse_iso_naive(request.args.get("end"))
    category_filter = request.args.get("category", "").strip()

    q = CalendarEvent.query.filter_by(user_id=current_user.id).options(
        joinedload(CalendarEvent.email).load_only(
            Email.id, Email.subject, Email.sender, Email.priority
        ),
        joinedload(CalendarEvent.task).load_only(Task.id, Task.status),
    )

    if category_filter and category_filter != "all":
        if category_filter == "Registration":
            q = q.filter(
                or_(
                    CalendarEvent.event_type == "registration",
                    CalendarEvent.category.in_(["Events", "Hackathons", "Workshops"]),
                    CalendarEvent.title.ilike("%register%"),
                    CalendarEvent.title.ilike("%registration%"),
                )
            )
        else:
            q = q.filter(CalendarEvent.category == category_filter)

    if mode == "upcoming":
        since = datetime.utcnow() - timedelta(days=1)
        events = (
            q.filter(CalendarEvent.start_time >= since)
            .order_by(CalendarEvent.start_time.asc())
            .limit(8)
            .all()
        )
    else:
        if start_dt:
            q = q.filter(CalendarEvent.start_time >= start_dt)
        if end_dt:
            q = q.filter(CalendarEvent.start_time <= end_dt)
        events = q.order_by(CalendarEvent.start_time.asc()).limit(300).all()

    return jsonify([e.to_calendar_dict() for e in events])


@calendar_bp.route("/events/<int:event_id>/detail")
@login_required
def event_detail(event_id):
    """Return full event detail JSON including source email info."""
    event = (
        CalendarEvent.query.filter_by(id=event_id, user_id=current_user.id)
        .options(
            joinedload(CalendarEvent.email),
            joinedload(CalendarEvent.task),
        )
        .first_or_404()
    )
    data = event.to_calendar_dict()
    if event.email:
        summary_text = (
            event.email.summaries[0].short_summary
            if event.email.summaries
            else (event.email.body or "")[:200]
        )
        data["emailBody"] = (event.email.body or "")[:500]
        data["emailSender"] = event.email.sender or ""
        data["emailSummary"] = summary_text
        data["emailSubject"] = event.email.subject or ""
        data["emailUrl"] = url_for("emails.detail", email_id=event.email.id)
    if event.task:
        data["taskTitle"] = event.task.title
        data["taskStatus"] = event.task.status
        data["taskPriority"] = event.task.priority
        data["taskDescription"] = event.task.description or ""
    return jsonify(data)


@calendar_bp.route("/events/add", methods=["POST"])
@login_required
def add_event():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Assignments")
    event_type = request.form.get("event_type", "deadline")
    start_time_str = request.form.get("start_time", "").strip()
    end_time_str = request.form.get("end_time", "").strip()
    is_all_day = bool(request.form.get("is_all_day"))

    if not title or not start_time_str:
        flash("Title and date are required.", "warning")
        return redirect(url_for("calendar.index"))

    start_dt = _parse_iso_naive(start_time_str) or datetime.utcnow()
    end_dt = _parse_iso_naive(end_time_str) if end_time_str else None

    event = CalendarEvent(
        user_id=current_user.id,
        title=title,
        category=category,
        event_type=event_type,
        start_time=start_dt,
        end_time=end_dt,
        is_all_day=is_all_day,
    )
    db.session.add(event)
    db.session.commit()

    flash("Event added to calendar.", "success")
    return redirect(url_for("calendar.index"))


@calendar_bp.route("/events/<int:event_id>/delete", methods=["POST"])
@login_required
def delete_event(event_id):
    event = CalendarEvent.query.filter_by(
        id=event_id, user_id=current_user.id
    ).first_or_404()
    db.session.delete(event)
    db.session.commit()
    flash("Event removed from calendar.", "info")
    return redirect(url_for("calendar.index"))
