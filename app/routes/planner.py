from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Task, db
from app.services.ai_nlp_service import ai_engine

planner_bp = Blueprint("planner", __name__)


@planner_bp.route("/")
@login_required
def index():
    tasks = Task.query.filter_by(user_id=current_user.id).all()
    # Update overdue status
    for t in tasks:
        t.check_and_update_overdue()
    db.session.commit()

    # Generate or fetch latest study plan
    plan_result = ai_engine.plan_study_schedule(tasks)

    # Active tasks count
    active_count = sum(1 for t in tasks if t.status != "Completed")
    urgent_count = sum(
        1
        for t in tasks
        if t.status in ["Pending", "In Progress"] and t.priority in ["Critical", "High"]
    )

    return render_template(
        "planner/index.html",
        tasks=tasks,
        schedule=plan_result["schedule"],
        plan_summary=plan_result["summary"],
        active_count=active_count,
        urgent_count=urgent_count,
    )


@planner_bp.route("/update-hours/<int:task_id>", methods=["POST"])
@login_required
def update_hours(task_id):
    task = Task.query.filter_by(id=task_id, user_id=current_user.id).first_or_404()
    try:
        task.estimated_hours = float(
            request.form.get("estimated_hours", task.estimated_hours)
        )
        db.session.commit()
        flash(f'Estimated duration updated for "{task.title}".', "success")
    except (ValueError, TypeError):
        flash("Invalid duration entered.", "warning")

    return redirect(url_for("planner.index"))
