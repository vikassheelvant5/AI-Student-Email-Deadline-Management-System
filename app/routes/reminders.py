from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Notification, UserSettings, db

reminders_bp = Blueprint("reminders", __name__)


@reminders_bp.route("/")
@login_required
def index():
    filter_type = request.args.get("filter", "all")
    query = Notification.query.filter_by(user_id=current_user.id)

    if filter_type == "unread":
        query = query.filter_by(is_read=False)

    notifications = query.order_by(Notification.sent_at.desc()).all()
    settings = current_user.settings or UserSettings(user_id=current_user.id)

    return render_template(
        "reminders/index.html",
        notifications=notifications,
        filter_type=filter_type,
        settings=settings,
    )


@reminders_bp.route("/mark-read/<int:notif_id>", methods=["POST"])
@login_required
def mark_read(notif_id):
    notif = Notification.query.filter_by(
        id=notif_id, user_id=current_user.id
    ).first_or_404()
    notif.is_read = True
    db.session.commit()
    return {"status": "success"}


@reminders_bp.route("/mark-all-read", methods=["POST"])
@login_required
def mark_all_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True}
    )
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("reminders.index"))


@reminders_bp.route("/settings", methods=["POST"])
@login_required
def update_settings():
    settings = current_user.settings
    if not settings:
        settings = UserSettings(user_id=current_user.id)
        db.session.add(settings)

    settings.email_notifications = bool(request.form.get("email_notifications"))
    settings.browser_notifications = bool(request.form.get("browser_notifications"))
    settings.auto_extract_tasks = bool(request.form.get("auto_extract_tasks"))

    # Save reminder day preferences
    reminder_days = request.form.getlist("reminder_days")
    if reminder_days:
        settings.reminder_days = ",".join(reminder_days)

    db.session.commit()
    flash("Notification preferences saved.", "success")
    return redirect(url_for("reminders.index"))
