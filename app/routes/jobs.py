from flask import Blueprint, jsonify
from flask_login import current_user, login_required

from app.models import BackgroundJob
from app.services.background_jobs import BackgroundJobService

jobs_bp = Blueprint("jobs", __name__)


@jobs_bp.route("/<int:job_id>/status")
@login_required
def job_status(job_id):
    job = BackgroundJobService.get_job(job_id, current_user.id)
    if not job:
        return jsonify({"status": "error", "message": "Job not found"}), 404
    return jsonify({"status": "ok", "job": job.to_dict()})


@jobs_bp.route("/active")
@login_required
def active_jobs():
    latest = (
        BackgroundJob.query.filter_by(user_id=current_user.id)
        .order_by(BackgroundJob.id.desc())
        .first()
    )
    return jsonify(
        {
            "status": "ok",
            "job": latest.to_dict() if latest else None,
        }
    )
