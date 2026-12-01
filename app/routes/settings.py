from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import UserSettings, db

settings_bp = Blueprint("settings", __name__)


def _get_or_create_settings(user_id: int) -> UserSettings:
    settings = UserSettings.query.filter_by(user_id=user_id).first()
    if not settings:
        settings = UserSettings(user_id=user_id)
        db.session.add(settings)
        db.session.commit()
    return settings


@settings_bp.route("/")
@login_required
def index():
    settings = _get_or_create_settings(current_user.id)
    return render_template(
        "settings/index.html",
        settings=settings,
        gmail_conn=current_user.gmail_connection,
    )


@settings_bp.route("/account", methods=["POST"])
@login_required
def update_account():
    full_name = (request.form.get("full_name") or "").strip()
    if full_name:
        current_user.full_name = full_name[:120]
        db.session.commit()
        flash("Account display name updated.", "success")
    else:
        flash("Display name cannot be empty.", "warning")
    return redirect(url_for("settings.index"))


@settings_bp.route("/notifications", methods=["POST"])
@login_required
def update_notifications():
    settings = _get_or_create_settings(current_user.id)
    settings.browser_notifications = bool(request.form.get("browser_notifications"))
    settings.email_notifications = bool(request.form.get("email_notifications"))
    settings.overdue_alerts = bool(request.form.get("overdue_alerts"))

    valid_days = []
    for raw_d in request.form.getlist("reminder_days"):
        tok = raw_d.strip()
        if tok.isdigit():
            val = int(tok)
            if 0 <= val <= 30 and val not in valid_days:
                valid_days.append(val)
    valid_days.sort(reverse=True)
    settings.reminder_days = ",".join(str(d) for d in valid_days)

    try:
        settings.same_day_hours = max(
            1, min(24, int(request.form.get("same_day_hours", 12)))
        )
    except (ValueError, TypeError):
        settings.same_day_hours = 12

    db.session.commit()
    flash("Notification & reminder settings saved.", "success")
    return redirect(url_for("settings.index"))


@settings_bp.route("/application", methods=["POST"])
@login_required
def update_application():
    settings = _get_or_create_settings(current_user.id)

    theme = (request.form.get("theme") or "light").strip().lower()
    if theme in ("light", "dark"):
        settings.theme = theme

    default_view = (request.form.get("default_view") or "kanban").strip().lower()
    if default_view in ("kanban", "list"):
        settings.default_view = default_view

    settings.auto_extract_tasks = bool(request.form.get("auto_extract_tasks"))

    db.session.commit()
    flash("Application & AI workspace settings saved.", "success")
    return redirect(url_for("settings.index"))
