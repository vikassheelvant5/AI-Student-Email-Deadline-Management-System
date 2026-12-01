from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload

from app.models import Email, Notification, Task, UserSettings, db

reminders_bp = Blueprint("reminders", __name__)


@reminders_bp.route("/")
@login_required
def index():
    filter_type = request.args.get("filter", "all")
    show_dismissed = request.args.get("show_dismissed", "0") == "1"
    page = max(1, request.args.get("page", 1, type=int) or 1)

    query = Notification.query.filter_by(user_id=current_user.id).options(
        joinedload(Notification.email).load_only(Email.id, Email.subject),
        joinedload(Notification.task).load_only(Task.id, Task.email_id),
    )

    if show_dismissed:
        query = query.filter_by(is_dismissed=True)
    else:
        query = query.filter_by(is_dismissed=False)

    if filter_type == "unread":
        query = query.filter_by(is_read=False)

    pagination = query.order_by(Notification.sent_at.desc()).paginate(
        page=page, per_page=20, error_out=False
    )
    notifications = pagination.items
    settings = current_user.settings or UserSettings(user_id=current_user.id)

    return render_template(
        "reminders/index.html",
        notifications=notifications,
        pagination=pagination,
        filter_type=filter_type,
        show_dismissed=show_dismissed,
        settings=settings,
    )


@reminders_bp.route("/more")
@login_required
def list_reminders_more():
    """Returns paginated Notification JSON rows for single-page infinite scroll."""
    filter_type = request.args.get("filter", "all")
    show_dismissed = request.args.get("show_dismissed", "0") == "1"
    page = max(1, request.args.get("page", 1, type=int) or 1)
    query = Notification.query.filter_by(user_id=current_user.id).options(
        joinedload(Notification.email).load_only(Email.id, Email.subject)
    )

    if show_dismissed:
        query = query.filter_by(is_dismissed=True)
    else:
        query = query.filter_by(is_dismissed=False)
    if filter_type == "unread":
        query = query.filter_by(is_read=False)

    pagination = query.order_by(Notification.sent_at.desc()).paginate(
        page=page, per_page=20, error_out=False
    )
    items = [n.to_dict() for n in pagination.items]
    return jsonify(
        {
            "status": "ok",
            "notifications": items,
            "has_next": pagination.has_next,
            "next_page": pagination.next_num if pagination.has_next else None,
            "total": pagination.total,
        }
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
    Notification.query.filter_by(
        user_id=current_user.id, is_read=False, is_dismissed=False
    ).update({"is_read": True})
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("reminders.index"))


@reminders_bp.route("/dismiss/<int:notif_id>", methods=["POST"])
@login_required
def dismiss(notif_id):
    """Dismiss (hide) a single notification."""
    notif = Notification.query.filter_by(
        id=notif_id, user_id=current_user.id
    ).first_or_404()
    notif.is_dismissed = True
    notif.is_read = True
    db.session.commit()
    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"status": "success"})
    return redirect(url_for("reminders.index"))


@reminders_bp.route("/dismiss-all", methods=["POST"])
@login_required
def dismiss_all():
    """Dismiss all active (non-dismissed) notifications."""
    Notification.query.filter_by(
        user_id=current_user.id, is_dismissed=False
    ).update({"is_dismissed": True, "is_read": True})
    db.session.commit()
    flash("All notifications dismissed.", "success")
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
    settings.overdue_alerts = bool(request.form.get("overdue_alerts"))

    # Sanitize and deduplicate configured reminder day offsets
    valid_days = []
    for raw_d in request.form.getlist("reminder_days"):
        raw_d = raw_d.strip()
        if raw_d.isdigit():
            val = int(raw_d)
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
    flash("Notification preferences saved.", "success")
    return redirect(url_for("reminders.index"))
