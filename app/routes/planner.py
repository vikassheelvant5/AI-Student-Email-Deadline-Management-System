import json
from datetime import datetime

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload, load_only

from app.models import (
    CalendarEvent,
    Email,
    StudyPlan,
    StudySubject,
    StudyTopic,
    Task,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.email_parser import _lazy_parse_date
from app.services.task_maintenance import sync_overdue_tasks

planner_bp = Blueprint("planner", __name__)


def _collect_upcoming_exams_and_assignments(uid: int):
    """Collects real upcoming examinations and assignment deadlines from DB."""
    now = datetime.utcnow()

    exam_events = (
        CalendarEvent.query.filter(
            CalendarEvent.user_id == uid,
            CalendarEvent.start_time >= now,
            or_(
                CalendarEvent.event_type == "exam",
                CalendarEvent.category == "Examinations",
            ),
        )
        .options(joinedload(CalendarEvent.email).load_only(Email.id, Email.subject))
        .order_by(CalendarEvent.start_time.asc())
        .limit(10)
        .all()
    )
    upcoming_exams = [
        {
            "title": ev.title,
            "date_dt": ev.start_time,
            "date_str": ev.start_time.strftime("%b %d, %Y %I:%M %p"),
            "email_id": ev.email_id,
            "email_subject": ev.email.subject if ev.email else None,
            "source": "Calendar",
        }
        for ev in exam_events
    ]

    # Also include active Examination tasks not already matched by CalendarEvent
    seen_exam_titles = {ex["title"].lower()[:30] for ex in upcoming_exams}
    exam_tasks = (
        Task.query.filter(
            Task.user_id == uid,
            Task.category == "Examinations",
            Task.status != "Completed",
        )
        .order_by(Task.due_date.asc().nullslast())
        .limit(8)
        .all()
    )
    for t in exam_tasks:
        if t.title.lower()[:30] not in seen_exam_titles:
            upcoming_exams.append(
                {
                    "title": t.title,
                    "date_dt": t.due_date,
                    "date_str": (
                        t.due_date.strftime("%b %d, %Y %I:%M %p")
                        if t.due_date
                        else "Date TBD"
                    ),
                    "email_id": t.email_id,
                    "email_subject": None,
                    "source": "Task",
                }
            )

    assignment_tasks = (
        Task.query.filter(
            Task.user_id == uid,
            Task.category == "Assignments",
            Task.status != "Completed",
        )
        .options(joinedload(Task.email).load_only(Email.id, Email.subject))
        .order_by(Task.due_date.asc().nullslast())
        .limit(10)
        .all()
    )
    assignment_deadlines = [
        {
            "id": t.id,
            "title": t.title,
            "due_str": (
                t.due_date.strftime("%b %d, %Y %I:%M %p")
                if t.due_date
                else "No due date"
            ),
            "priority": t.priority,
            "status": t.status,
            "email_id": t.email_id,
            "email_subject": t.email.subject if t.email else None,
        }
        for t in assignment_tasks
    ]

    return upcoming_exams, assignment_deadlines


def _get_or_create_today_plan(
    uid: int,
    active_tasks: list,
    subjects: list,
    topics: list,
    upcoming_exams: list,
    force_regenerate: bool = False,
    daily_hours: float | None = None,
    target_hours: float | None = None,
) -> StudyPlan:
    today_d = datetime.utcnow().date()
    existing_plan = (
        StudyPlan.query.filter_by(user_id=uid, plan_date=today_d)
        .order_by(StudyPlan.id.desc())
        .first()
    )

    # Preserve student's manually edited plan unless explicitly regenerated
    if existing_plan and existing_plan.is_edited and not force_regenerate:
        return existing_plan

    latest_task_ts = (
        db.session.query(func.max(Task.updated_at)).filter(Task.user_id == uid).scalar()
    )
    latest_topic_ts = (
        db.session.query(func.max(StudyTopic.created_at))
        .filter(StudyTopic.user_id == uid)
        .scalar()
    )
    latest_change_ts = max(
        [ts for ts in (latest_task_ts, latest_topic_ts) if ts is not None],
        default=None,
    )

    plan_fresh = (
        not force_regenerate
        and existing_plan is not None
        and (
            latest_change_ts is None
            or (existing_plan.created_at and existing_plan.created_at >= latest_change_ts)
        )
    )
    if plan_fresh:
        return existing_plan

    avail_hrs = (
        daily_hours
        if daily_hours is not None
        else (existing_plan.daily_available_hours if existing_plan else 4.0)
    ) or 4.0
    tgt_hrs = (
        target_hours
        if target_hours is not None
        else (existing_plan.target_hours if existing_plan else avail_hrs)
    ) or avail_hrs

    plan_result = ai_engine.plan_study_schedule(
        active_tasks,
        subjects=subjects,
        topics=topics,
        upcoming_exams=upcoming_exams,
        daily_available_hours=avail_hrs,
    )
    schedule = plan_result["schedule"]
    plan_summary = plan_result["summary"]

    if existing_plan:
        existing_plan.tasks_schedule = json.dumps(schedule)
        existing_plan.summary = plan_summary
        existing_plan.daily_available_hours = avail_hrs
        existing_plan.target_hours = tgt_hrs
        existing_plan.is_edited = False
        existing_plan.created_at = datetime.utcnow()
        plan_obj = existing_plan
    else:
        plan_obj = StudyPlan(
            user_id=uid,
            title="Daily & Exam Study Plan",
            plan_date=today_d,
            daily_available_hours=avail_hrs,
            target_hours=tgt_hrs,
            is_edited=False,
            tasks_schedule=json.dumps(schedule),
            summary=plan_summary,
        )
        db.session.add(plan_obj)
    db.session.commit()
    return plan_obj


@planner_bp.route("/")
@login_required
def index():
    uid = current_user.id
    sync_overdue_tasks(uid)

    active_query = Task.query.filter(
        Task.user_id == uid,
        Task.status != "Completed",
    )
    active_count = active_query.count()
    urgent_count = Task.query.filter(
        Task.user_id == uid,
        Task.status.in_(["Pending", "In Progress"]),
        Task.priority.in_(["Critical", "High"]),
    ).count()

    active_tasks = (
        active_query.options(
            load_only(
                Task.id,
                Task.title,
                Task.priority,
                Task.category,
                Task.due_date,
                Task.estimated_hours,
                Task.status,
                Task.updated_at,
                Task.email_id,
            )
        )
        .order_by(
            db.case(
                (Task.priority == "Critical", 1),
                (Task.priority == "High", 2),
                (Task.priority == "Medium", 3),
                else_=4,
            ),
            Task.due_date.asc().nullslast(),
        )
        .limit(25)
        .all()
    )

    subjects = (
        StudySubject.query.filter_by(user_id=uid)
        .options(joinedload(StudySubject.topics))
        .order_by(StudySubject.exam_date.asc().nullslast(), StudySubject.created_at.desc())
        .all()
    )
    all_topics = (
        StudyTopic.query.filter_by(user_id=uid)
        .order_by(StudyTopic.is_completed.asc(), StudyTopic.created_at.desc())
        .all()
    )
    total_topics = len(all_topics)
    completed_topics = sum(1 for tp in all_topics if tp.is_completed)

    upcoming_exams, assignment_deadlines = _collect_upcoming_exams_and_assignments(uid)

    plan_obj = _get_or_create_today_plan(
        uid=uid,
        active_tasks=active_tasks,
        subjects=subjects,
        topics=all_topics,
        upcoming_exams=upcoming_exams,
    )
    schedule = plan_obj.get_schedule()
    planned_hours_today = round(
        sum(float(s.get("estimated_hours", 0) or 0) for s in schedule if not s.get("completed")),
        1,
    )

    return render_template(
        "planner/index.html",
        tasks=active_tasks,
        subjects=subjects,
        total_topics=total_topics,
        completed_topics=completed_topics,
        upcoming_exams=upcoming_exams,
        assignment_deadlines=assignment_deadlines,
        plan=plan_obj,
        schedule=schedule,
        plan_summary=plan_obj.summary or "",
        planned_hours_today=planned_hours_today,
        active_count=active_count,
        urgent_count=urgent_count,
    )


@planner_bp.route("/subjects/add", methods=["POST"])
@login_required
def add_subject():
    name = request.form.get("name", "").strip()
    code = request.form.get("code", "").strip() or None
    exam_date_str = request.form.get("exam_date", "").strip()
    if not name:
        flash("Subject name is required.", "warning")
        return redirect(url_for("planner.index"))

    try:
        target_hours = max(1.0, float(request.form.get("target_hours", 10.0) or 10.0))
    except (ValueError, TypeError):
        target_hours = 10.0
    try:
        daily_target_hours = max(
            0.5, min(12.0, float(request.form.get("daily_target_hours", 2.0) or 2.0))
        )
    except (ValueError, TypeError):
        daily_target_hours = 2.0

    exam_dt = _lazy_parse_date(exam_date_str) if exam_date_str else None
    subj = StudySubject(
        user_id=current_user.id,
        name=name[:120],
        code=code[:30] if code else None,
        target_hours=target_hours,
        daily_target_hours=daily_target_hours,
        exam_date=exam_dt,
    )
    db.session.add(subj)
    db.session.commit()
    flash(f'Added subject "{subj.name}".', "success")
    return redirect(url_for("planner.index"))


@planner_bp.route("/subjects/<int:subject_id>/delete", methods=["POST"])
@login_required
def delete_subject(subject_id):
    subj = StudySubject.query.filter_by(
        id=subject_id, user_id=current_user.id
    ).first_or_404()
    db.session.delete(subj)
    db.session.commit()
    flash("Subject and its topics removed.", "info")
    return redirect(url_for("planner.index"))


@planner_bp.route("/topics/add", methods=["POST"])
@login_required
def add_topic():
    subject_id = request.form.get("subject_id", type=int)
    title = request.form.get("title", "").strip()
    priority = request.form.get("priority", "Medium")
    notes = request.form.get("notes", "").strip() or None
    if not subject_id or not title:
        flash("Subject and topic title are required.", "warning")
        return redirect(url_for("planner.index"))

    subj = StudySubject.query.filter_by(
        id=subject_id, user_id=current_user.id
    ).first_or_404()
    try:
        est_hrs = max(0.5, float(request.form.get("estimated_hours", 1.5) or 1.5))
    except (ValueError, TypeError):
        est_hrs = 1.5

    topic = StudyTopic(
        subject_id=subj.id,
        user_id=current_user.id,
        title=title[:200],
        estimated_hours=est_hrs,
        priority=priority if priority in ("High", "Medium", "Low") else "Medium",
        notes=notes,
    )
    db.session.add(topic)
    db.session.commit()
    flash(f'Topic "{topic.title}" added under {subj.name}.', "success")
    return redirect(url_for("planner.index"))


@planner_bp.route("/topics/<int:topic_id>/toggle", methods=["POST"])
@login_required
def toggle_topic(topic_id):
    topic = StudyTopic.query.filter_by(
        id=topic_id, user_id=current_user.id
    ).first_or_404()
    topic.is_completed = not bool(topic.is_completed)
    topic.completed_at = datetime.utcnow() if topic.is_completed else None
    db.session.commit()
    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"status": "ok", "is_completed": topic.is_completed})
    return redirect(url_for("planner.index"))


@planner_bp.route("/topics/<int:topic_id>/delete", methods=["POST"])
@login_required
def delete_topic(topic_id):
    topic = StudyTopic.query.filter_by(
        id=topic_id, user_id=current_user.id
    ).first_or_404()
    db.session.delete(topic)
    db.session.commit()
    flash("Topic deleted.", "info")
    return redirect(url_for("planner.index"))


@planner_bp.route("/generate", methods=["POST"])
@login_required
def generate_plan():
    """Regenerates a realistic AI study schedule using configured daily hours & targets."""
    uid = current_user.id
    try:
        daily_hours = max(
            1.0, min(14.0, float(request.form.get("daily_available_hours", 4.0) or 4.0))
        )
    except (ValueError, TypeError):
        daily_hours = 4.0
    try:
        target_hours = max(
            0.5, min(16.0, float(request.form.get("target_hours", daily_hours) or daily_hours))
        )
    except (ValueError, TypeError):
        target_hours = daily_hours

    active_tasks = Task.query.filter(Task.user_id == uid, Task.status != "Completed").all()
    subjects = (
        StudySubject.query.filter_by(user_id=uid)
        .options(joinedload(StudySubject.topics))
        .all()
    )
    topics = StudyTopic.query.filter_by(user_id=uid).all()
    upcoming_exams, _ = _collect_upcoming_exams_and_assignments(uid)

    _get_or_create_today_plan(
        uid=uid,
        active_tasks=active_tasks,
        subjects=subjects,
        topics=topics,
        upcoming_exams=upcoming_exams,
        force_regenerate=True,
        daily_hours=daily_hours,
        target_hours=target_hours,
    )
    flash(
        f"Study schedule generated for {daily_hours:.1f} hrs/day (Target: {target_hours:.1f} hrs/day).",
        "success",
    )
    return redirect(url_for("planner.index"))


@planner_bp.route("/slot/add", methods=["POST"])
@login_required
def add_slot():
    """Allows students to add a custom daily study plan slot."""
    uid = current_user.id
    today_d = datetime.utcnow().date()
    plan = (
        StudyPlan.query.filter_by(user_id=uid, plan_date=today_d)
        .order_by(StudyPlan.id.desc())
        .first()
    )
    if not plan:
        plan = StudyPlan(
            user_id=uid,
            plan_date=today_d,
            tasks_schedule="[]",
            summary="Custom daily study plan.",
        )
        db.session.add(plan)
        db.session.flush()

    schedule = plan.get_schedule()
    next_id = max((int(s.get("slot_id", 0) or 0) for s in schedule), default=0) + 1
    title = request.form.get("task_title", "").strip()
    if not title:
        flash("Study block title is required.", "warning")
        return redirect(url_for("planner.index"))

    try:
        hrs = max(0.5, float(request.form.get("estimated_hours", 1.5) or 1.5))
    except (ValueError, TypeError):
        hrs = 1.5

    schedule.append(
        {
            "slot_id": next_id,
            "day": request.form.get("day", "").strip() or today_d.strftime("%A, %b %d"),
            "day_iso": today_d.isoformat(),
            "time_slot": request.form.get("time_slot", "").strip() or "07:00 PM - 08:30 PM",
            "session_name": request.form.get("session_name", "").strip() or "Custom Study Block",
            "task_id": None,
            "topic_id": None,
            "task_title": title,
            "category": request.form.get("category", "").strip() or "Self Study",
            "priority": request.form.get("priority", "Medium"),
            "estimated_hours": hrs,
            "due_date": "Custom",
            "recommendation_reason": request.form.get("notes", "").strip() or "Student-added daily study session.",
            "completed": False,
            "notes": request.form.get("notes", "").strip(),
        }
    )
    plan.tasks_schedule = json.dumps(schedule)
    plan.is_edited = True
    db.session.commit()
    flash("Added custom study block to your plan.", "success")
    return redirect(url_for("planner.index"))


@planner_bp.route("/slot/<int:slot_index>/edit", methods=["POST"])
@login_required
def edit_slot(slot_index):
    """Allows students to edit any AI-suggested study schedule slot."""
    uid = current_user.id
    today_d = datetime.utcnow().date()
    plan = (
        StudyPlan.query.filter_by(user_id=uid, plan_date=today_d)
        .order_by(StudyPlan.id.desc())
        .first_or_404()
    )
    schedule = plan.get_schedule()
    if not (0 <= slot_index < len(schedule)):
        flash("Schedule slot not found.", "warning")
        return redirect(url_for("planner.index"))

    slot = schedule[slot_index]
    slot["day"] = request.form.get("day", slot.get("day", "")).strip() or slot.get("day", "")
    slot["time_slot"] = (
        request.form.get("time_slot", slot.get("time_slot", "")).strip()
        or slot.get("time_slot", "")
    )
    slot["session_name"] = (
        request.form.get("session_name", slot.get("session_name", "")).strip()
        or slot.get("session_name", "")
    )
    slot["task_title"] = (
        request.form.get("task_title", slot.get("task_title", "")).strip()
        or slot.get("task_title", "")
    )
    slot["notes"] = request.form.get("notes", slot.get("notes", "")).strip()
    slot["completed"] = bool(request.form.get("completed"))
    try:
        slot["estimated_hours"] = max(
            0.5, float(request.form.get("estimated_hours", slot.get("estimated_hours", 1.5)))
        )
    except (ValueError, TypeError):
        pass

    plan.tasks_schedule = json.dumps(schedule)
    plan.is_edited = True
    db.session.commit()
    flash("Study slot updated.", "success")
    return redirect(url_for("planner.index"))


@planner_bp.route("/slot/<int:slot_index>/delete", methods=["POST"])
@login_required
def delete_slot(slot_index):
    uid = current_user.id
    today_d = datetime.utcnow().date()
    plan = (
        StudyPlan.query.filter_by(user_id=uid, plan_date=today_d)
        .order_by(StudyPlan.id.desc())
        .first_or_404()
    )
    schedule = plan.get_schedule()
    if 0 <= slot_index < len(schedule):
        schedule.pop(slot_index)
        plan.tasks_schedule = json.dumps(schedule)
        plan.is_edited = True
        db.session.commit()
        flash("Study block removed.", "info")
    return redirect(url_for("planner.index"))


@planner_bp.route("/update-hours/<int:task_id>", methods=["POST"])
@login_required
def update_hours(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()
    try:
        task.estimated_hours = float(
            request.form.get("estimated_hours", task.estimated_hours)
        )
        task.updated_at = datetime.utcnow()
        db.session.commit()
        flash(f'Estimated duration updated for "{task.title}".', "success")
    except (ValueError, TypeError):
        flash("Invalid duration entered.", "warning")

    return redirect(url_for("planner.index"))
