from datetime import datetime

import dateparser
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import EMAIL_CATEGORIES, CalendarEvent, db

calendar_bp = Blueprint("calendar", __name__)


@calendar_bp.route("/")
@login_required
def index():
    return render_template("calendar/index.html", categories=EMAIL_CATEGORIES)


@calendar_bp.route("/events")
@login_required
def get_events():
    events = CalendarEvent.query.filter_by(user_id=current_user.id).all()
    events_json = [e.to_calendar_dict() for e in events]
    return jsonify(events_json)


@calendar_bp.route("/events/add", methods=["POST"])
@login_required
def add_event():
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Academics")
    event_type = request.form.get("event_type", "deadline")
    start_time_str = request.form.get("start_time", "").strip()
    end_time_str = request.form.get("end_time", "").strip()
    is_all_day = bool(request.form.get("is_all_day"))

    if not title or not start_time_str:
        flash("Title and date are required.", "warning")
        return redirect(url_for("calendar.index"))

    start_dt = dateparser.parse(start_time_str) or datetime.utcnow()
    end_dt = dateparser.parse(end_time_str) if end_time_str else None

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
