from datetime import datetime

import dateparser
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import EMAIL_CATEGORIES, CalendarEvent, Task, db

tasks_bp = Blueprint("tasks", __name__)


@tasks_bp.route("/")
@login_required
def index():
    status_filter = request.args.get("status", "all")
    category_filter = request.args.get("category", "all")
    view_mode = request.args.get("view", "kanban")  # 'kanban' or 'list'

    query = Task.query.filter_by(user_id=current_user.id)

    # Check and update overdue
    all_user_tasks = query.all()
    for t in all_user_tasks:
        t.check_and_update_overdue()
    db.session.commit()

    if status_filter != "all":
        query = query.filter_by(status=status_filter)
    if category_filter != "all":
        query = query.filter_by(category=category_filter)

    tasks = query.order_by(
        db.case(
            (Task.priority == "Critical", 1),
            (Task.priority == "High", 2),
            (Task.priority == "Medium", 3),
            else_=4,
        ),
        Task.due_date.asc().nullslast(),
    ).all()

    # Split for Kanban columns
    kanban_tasks = {
        "Pending": [t for t in all_user_tasks if t.status == "Pending"],
        "In Progress": [t for t in all_user_tasks if t.status == "In Progress"],
        "Completed": [t for t in all_user_tasks if t.status == "Completed"],
        "Overdue": [t for t in all_user_tasks if t.status == "Overdue"],
    }

    return render_template(
        "tasks/index.html",
        tasks=tasks,
        kanban_tasks=kanban_tasks,
        view_mode=view_mode,
        status_filter=status_filter,
        category_filter=category_filter,
        categories=EMAIL_CATEGORIES,
    )


@tasks_bp.route("/create", methods=["POST"])
@login_required
def create():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    due_date_str = request.form.get("due_date", "").strip()
    priority = request.form.get("priority", "Medium")
    category = request.form.get("category", "Academics")
    estimated_hours = request.form.get("estimated_hours", 2.0)

    if not title:
        flash("Task title is required.", "warning")
        return redirect(url_for("tasks.index"))

    due_dt = None
    if due_date_str:
        due_dt = dateparser.parse(due_date_str)

    try:
        hours = float(estimated_hours)
    except (ValueError, TypeError):
        hours = 2.0

    task = Task(
        user_id=current_user.id,
        title=title,
        description=description,
        due_date=due_dt,
        priority=priority,
        category=category,
        estimated_hours=hours,
        status="Pending",
    )
    db.session.add(task)
    db.session.flush()

    if due_dt:
        cal_event = CalendarEvent(
            user_id=current_user.id,
            task_id=task.id,
            title=title,
            start_time=due_dt,
            category=category,
            event_type="deadline",
        )
        db.session.add(cal_event)

    db.session.commit()
    flash("New task created successfully.", "success")
    return redirect(url_for("tasks.index"))


@tasks_bp.route("/<int:task_id>/update-status", methods=["POST"])
@login_required
def update_status(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()

    # Check if JSON or Form
    if request.is_json:
        data = request.get_json()
        new_status = data.get("status")
    else:
        new_status = request.form.get("status")

    if new_status in ["Pending", "In Progress", "Completed", "Overdue"]:
        task.status = new_status
        if new_status == "Completed":
            task.completed_at = datetime.utcnow()
        else:
            task.completed_at = None
        db.session.commit()

        if request.is_json:
            return jsonify({"status": "success", "new_status": task.status})
        flash(f"Task moved to {new_status}.", "success")

    return redirect(url_for("tasks.index"))


@tasks_bp.route("/<int:task_id>/edit", methods=["POST"])
@login_required
def edit(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()

    task.title = request.form.get("title", task.title).strip()
    task.description = request.form.get("description", task.description).strip()
    task.priority = request.form.get("priority", task.priority)
    task.category = request.form.get("category", task.category)

    due_date_str = request.form.get("due_date", "").strip()
    if due_date_str:
        task.due_date = dateparser.parse(due_date_str)

    try:
        task.estimated_hours = float(
            request.form.get("estimated_hours", task.estimated_hours)
        )
    except (ValueError, TypeError):
        pass

    # Update calendar event
    if task.calendar_event:
        task.calendar_event.title = task.title
        task.calendar_event.category = task.category
        if task.due_date:
            task.calendar_event.start_time = task.due_date

    db.session.commit()
    flash("Task details updated.", "success")
    return redirect(url_for("tasks.index"))


@tasks_bp.route("/<int:task_id>/delete", methods=["POST"])
@login_required
def delete(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()
    db.session.delete(task)
    db.session.commit()
    flash("Task deleted.", "info")
    return redirect(url_for("tasks.index"))
