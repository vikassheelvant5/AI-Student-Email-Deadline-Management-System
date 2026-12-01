import json
from datetime import datetime

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload, load_only

from app.models import EMAIL_CATEGORIES, CalendarEvent, Email, Task, db
from app.services.email_parser import _lazy_parse_date
from app.services.task_maintenance import is_duplicate_task, sync_overdue_tasks

tasks_bp = Blueprint("tasks", __name__)


def _parse_json_list(raw) -> list:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def _extract_first_deadline(deadlines_raw) -> tuple[datetime | None, str | None]:
    """Extracts (parsed_datetime, display_label) from Email.deadlines JSON."""
    items = _parse_json_list(deadlines_raw)
    if not items:
        return None, None
    first = items[0]
    if isinstance(first, dict):
        p_date = first.get("parsed_date")
        dt = None
        if isinstance(p_date, str) and p_date:
            try:
                dt = datetime.fromisoformat(p_date)
            except (ValueError, TypeError):
                dt = _lazy_parse_date(p_date)
        raw_text = first.get("text") or first.get("date") or p_date
        if dt is None and isinstance(raw_text, str) and raw_text:
            dt = _lazy_parse_date(raw_text)
        label = (
            dt.strftime("%b %d, %Y %I:%M %p")
            if dt
            else (str(raw_text) if raw_text else None)
        )
        return dt, label
    if isinstance(first, str) and first.strip():
        dt = _lazy_parse_date(first.strip())
        label = dt.strftime("%b %d, %Y %I:%M %p") if dt else first.strip()
        return dt, label
    return None, None


def _build_task_query(user_id: int, status_filter: str, category_filter: str):
    q = Task.query.filter_by(user_id=user_id)
    if status_filter != "all":
        q = q.filter_by(status=status_filter)
    if category_filter != "all":
        q = q.filter_by(category=category_filter)
    return q.order_by(
        db.case(
            (Task.priority == "Critical", 1),
            (Task.priority == "High", 2),
            (Task.priority == "Medium", 3),
            else_=4,
        ),
        Task.due_date.asc().nullslast(),
    )


def _get_suggested_tasks(user_id: int) -> list:
    """Returns up to 8 emails that have action_items but no linked task."""
    subq = db.select(Task.email_id).filter(
        Task.user_id == user_id, Task.email_id.isnot(None)
    )
    emails = (
        Email.query.filter(
            Email.user_id == user_id,
            Email.action_items.isnot(None),
            Email.action_items != "[]",
            Email.action_items != "null",
            ~Email.id.in_(subq),
        )
        .options(
            load_only(
                Email.id,
                Email.subject,
                Email.sender,
                Email.received_date,
                Email.category,
                Email.priority,
                Email.action_items,
                Email.deadlines,
            )
        )
        .order_by(Email.received_date.desc())
        .limit(8)
        .all()
    )
    return emails


@tasks_bp.route("/")
@login_required
def index():
    uid = current_user.id
    status_filter = request.args.get("status", "all")
    category_filter = request.args.get("category", "all")
    default_view = (
        current_user.settings.default_view if current_user.settings else "kanban"
    ) or "kanban"
    view_mode = request.args.get("view") or default_view
    page = max(1, request.args.get("page", 1, type=int) or 1)

    sync_overdue_tasks(uid)

    task_opts = (
        load_only(
            Task.id,
            Task.title,
            Task.description,
            Task.due_date,
            Task.priority,
            Task.category,
            Task.status,
            Task.estimated_hours,
            Task.email_id,
            Task.created_at,
        ),
        joinedload(Task.email).load_only(Email.id, Email.subject),
    )

    if view_mode == "list":
        pagination = (
            _build_task_query(uid, status_filter, category_filter)
            .options(*task_opts)
            .paginate(page=page, per_page=20, error_out=False)
        )
        tasks = pagination.items
        kanban_tasks = {"Pending": [], "In Progress": [], "Completed": [], "Overdue": []}
        kanban_totals = {}
    else:
        pagination = None
        tasks = []
        count_q = db.session.query(Task.status, func.count(Task.id)).filter(
            Task.user_id == uid
        )
        if category_filter != "all":
            count_q = count_q.filter(Task.category == category_filter)
        if status_filter != "all":
            count_q = count_q.filter(Task.status == status_filter)
        kanban_totals = {st: cnt for st, cnt in count_q.group_by(Task.status).all()}

        kanban_tasks = {}
        for col_status in ("Pending", "In Progress", "Completed", "Overdue"):
            if status_filter != "all" and status_filter != col_status:
                kanban_tasks[col_status] = []
                continue
            if kanban_totals.get(col_status, 0) == 0:
                kanban_tasks[col_status] = []
                continue
            kanban_tasks[col_status] = (
                _build_task_query(uid, col_status, category_filter)
                .options(*task_opts)
                .limit(15)
                .all()
            )

    suggested_emails = _get_suggested_tasks(uid)
    suggested_items = []
    for em in suggested_emails:
        ai_list = _parse_json_list(em.action_items)
        if not ai_list:
            continue
        _dt, dl_label = _extract_first_deadline(em.deadlines)
        suggested_items.append(
            {
                "email": em,
                "action_items": ai_list[:3],
                "deadline_label": dl_label,
            }
        )

    return render_template(
        "tasks/index.html",
        tasks=tasks,
        pagination=pagination,
        kanban_tasks=kanban_tasks,
        kanban_totals=kanban_totals,
        view_mode=view_mode,
        status_filter=status_filter,
        category_filter=category_filter,
        categories=EMAIL_CATEGORIES,
        suggested_emails=suggested_emails,
        suggested_items=suggested_items,
    )


@tasks_bp.route("/more")
@login_required
def list_tasks_more():
    """Returns paginated tasks JSON (by column status or list view) to avoid large page loads."""
    uid = current_user.id
    status_filter = request.args.get("status", "all")
    category_filter = request.args.get("category", "all")
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = min(max(request.args.get("per_page", 15, type=int) or 15, 5), 50)

    pagination = (
        _build_task_query(uid, status_filter, category_filter)
        .options(joinedload(Task.email).load_only(Email.id, Email.subject))
        .paginate(page=page, per_page=per_page, error_out=False)
    )
    items = [
        {
            "id": t.id,
            "title": t.title,
            "description": t.description or "",
            "due_date": t.due_date.strftime("%b %d") if t.due_date else None,
            "due_date_full": t.due_date.strftime("%b %d, %I:%M %p") if t.due_date else None,
            "priority": t.priority,
            "category": t.category,
            "status": t.status,
            "estimated_hours": t.estimated_hours,
            "email_id": t.email_id,
            "email_subject": t.email.subject if t.email else None,
            "created_at": t.created_at.strftime("%b %d, %Y") if t.created_at else None,
        }
        for t in pagination.items
    ]
    return jsonify(
        {
            "status": "ok",
            "tasks": items,
            "page": pagination.page,
            "total": pagination.total,
            "has_next": pagination.has_next,
            "next_page": pagination.next_num if pagination.has_next else None,
        }
    )


@tasks_bp.route("/suggestions")
@login_required
def suggestions():
    """Returns JSON list of emails with action items but no linked task."""
    uid = current_user.id
    emails = _get_suggested_tasks(uid)
    result = []
    for em in emails:
        action_items = _parse_json_list(em.action_items)
        if not action_items:
            continue
        _dt, deadline_label = _extract_first_deadline(em.deadlines)
        result.append(
            {
                "email_id": em.id,
                "subject": em.subject or "(no subject)",
                "sender": em.sender or "",
                "received_date": (
                    em.received_date.strftime("%b %d, %Y") if em.received_date else ""
                ),
                "category": em.category or "",
                "priority": em.priority or "Medium",
                "action_items": action_items[:5],
                "deadline": deadline_label,
            }
        )
    return jsonify({"status": "ok", "suggestions": result})


@tasks_bp.route("/suggest-accept/<int:email_id>", methods=["POST"])
@login_required
def suggest_accept(email_id):
    """Create a task from a suggested email's action items."""
    uid = current_user.id
    em = Email.query.filter_by(id=email_id, user_id=uid).first_or_404()

    action_items = _parse_json_list(em.action_items)
    title = (str(action_items[0]) if action_items else em.subject or "Task")[:200]

    # Prevent duplicate (by email_id or normalized title)
    if is_duplicate_task(uid, title, email_id=email_id):
        return jsonify(
            {"status": "duplicate", "message": "Task already exists for this email."}
        )

    email_summary = (
        em.summaries[0].short_summary if em.summaries else (em.body or "")[:180]
    )
    description = (
        "; ".join(str(x) for x in action_items[:5])
        if len(action_items) > 1
        else email_summary
    )
    due_dt, _ = _extract_first_deadline(em.deadlines)
    status = "Overdue" if due_dt and due_dt < datetime.utcnow() else "Pending"

    task = Task(
        user_id=uid,
        email_id=email_id,
        title=title,
        description=description,
        due_date=due_dt,
        priority=em.priority or "Medium",
        category=em.category or "General Notifications",
        estimated_hours=2.0,
        status=status,
    )
    db.session.add(task)
    db.session.flush()

    if due_dt:
        existing_cal = CalendarEvent.query.filter_by(
            user_id=uid, email_id=email_id, start_time=due_dt
        ).first()
        if existing_cal:
            if not existing_cal.task_id:
                existing_cal.task_id = task.id
        else:
            cal_event = CalendarEvent(
                user_id=uid,
                task_id=task.id,
                email_id=email_id,
                title=title,
                start_time=due_dt,
                category=em.category or "General Notifications",
                event_type="deadline",
            )
            db.session.add(cal_event)

    db.session.commit()
    return jsonify({"status": "created", "task_id": task.id, "title": task.title})


@tasks_bp.route("/create", methods=["POST"])
@login_required
def create():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    due_date_str = request.form.get("due_date", "").strip()
    priority = request.form.get("priority", "Medium")
    category = request.form.get("category", "Assignments")
    estimated_hours = request.form.get("estimated_hours", 2.0)

    if not title:
        flash("Task title is required.", "warning")
        return redirect(url_for("tasks.index"))

    if is_duplicate_task(current_user.id, title):
        flash(
            f"A task named '{title[:60]}' already exists. Edit the existing one instead.",
            "warning",
        )
        return redirect(url_for("tasks.index"))

    due_dt = _lazy_parse_date(due_date_str) if due_date_str else None
    status = "Overdue" if due_dt and due_dt < datetime.utcnow() else "Pending"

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
        status=status,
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

    if request.is_json:
        data = request.get_json()
        new_status = data.get("status")
    else:
        new_status = request.form.get("status")

    if new_status in ["Pending", "In Progress", "Completed", "Overdue"]:
        task.status = new_status
        task.completed_at = datetime.utcnow() if new_status == "Completed" else None
        db.session.commit()

        if request.is_json:
            return jsonify({"status": "success", "new_status": task.status})
        flash(f"Task moved to {new_status}.", "success")

    return redirect(url_for("tasks.index"))


@tasks_bp.route("/<int:task_id>/edit", methods=["POST"])
@login_required
def edit(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()

    new_title = request.form.get("title", task.title).strip()
    if new_title:
        task.title = new_title
    task.description = request.form.get("description", task.description or "").strip()
    task.priority = request.form.get("priority", task.priority)
    task.category = request.form.get("category", task.category)

    new_status = request.form.get("status", "").strip()
    if new_status in ["Pending", "In Progress", "Completed", "Overdue"]:
        task.status = new_status
        task.completed_at = datetime.utcnow() if new_status == "Completed" else None

    due_date_str = request.form.get("due_date", "").strip()
    if due_date_str:
        parsed_dt = _lazy_parse_date(due_date_str)
        if parsed_dt:
            task.due_date = parsed_dt
            if task.status == "Overdue" and parsed_dt >= datetime.utcnow():
                task.status = "Pending"
    elif "due_date" in request.form and due_date_str == "":
        task.due_date = None

    try:
        task.estimated_hours = float(
            request.form.get("estimated_hours", task.estimated_hours)
        )
    except (ValueError, TypeError):
        pass

    # Sync or create calendar event
    if task.calendar_event:
        if task.due_date:
            task.calendar_event.title = task.title
            task.calendar_event.category = task.category
            task.calendar_event.start_time = task.due_date
        else:
            db.session.delete(task.calendar_event)
    elif task.due_date:
        db.session.add(
            CalendarEvent(
                user_id=current_user.id,
                task_id=task.id,
                email_id=task.email_id,
                title=task.title,
                start_time=task.due_date,
                category=task.category,
                event_type="deadline",
            )
        )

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
