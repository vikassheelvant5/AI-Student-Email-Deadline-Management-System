from datetime import datetime

from flask import Blueprint, jsonify
from flask_login import current_user, login_required

from app.models import Email, Notification, Task, db

api_bp = Blueprint("api", __name__)


@api_bp.route("/stats")
@login_required
def get_stats():
    total_emails = Email.query.filter_by(user_id=current_user.id).count()
    unread_emails = Email.query.filter_by(
        user_id=current_user.id, is_read=False
    ).count()
    pending_tasks = (
        Task.query.filter_by(user_id=current_user.id)
        .filter(Task.status.in_(["Pending", "In Progress"]))
        .count()
    )
    unread_notifications = Notification.query.filter_by(
        user_id=current_user.id, is_read=False, is_dismissed=False
    ).count()

    return jsonify(
        {
            "total_emails": total_emails,
            "unread_emails": unread_emails,
            "pending_tasks": pending_tasks,
            "unread_notifications": unread_notifications,
        }
    )


@api_bp.route("/notifications/poll")
@login_required
def poll_notifications():
    unread_notifs = (
        Notification.query.filter_by(
            user_id=current_user.id, is_read=False, is_dismissed=False
        )
        .order_by(Notification.sent_at.desc())
        .limit(6)
        .all()
    )

    return jsonify(
        {
            "count": len(unread_notifs),
            "notifications": [n.to_dict() for n in unread_notifs],
        }
    )


@api_bp.route("/tasks/<int:task_id>/toggle", methods=["POST"])
@login_required
def toggle_task(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()
    if task.status == "Completed":
        task.status = "Pending"
        task.completed_at = None
    else:
        task.status = "Completed"
        task.completed_at = datetime.utcnow()
    db.session.commit()

    return jsonify({"status": "success", "task_status": task.status})
