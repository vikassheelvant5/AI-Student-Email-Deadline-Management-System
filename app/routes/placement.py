import json

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import EligibilityResult, PlacementRequirement, UserProfile, db
from app.services.ai_nlp_service import ai_engine

placement_bp = Blueprint("placement", __name__)


@placement_bp.route("/")
@login_required
def index():
    profile = current_user.profile
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.session.add(profile)
        db.session.commit()

    # Get all placement requirements from user's emails
    user_email_ids = [e.id for e in current_user.emails]
    requirements = (
        PlacementRequirement.query.filter(
            PlacementRequirement.email_id.in_(user_email_ids)
        ).all()
        if user_email_ids
        else []
    )

    # Get results mapped by requirement_id
    results_map = {}
    existing_results = EligibilityResult.query.filter_by(user_id=current_user.id).all()
    for res in existing_results:
        results_map[res.requirement_id] = res

    # Compute or refresh results for all requirements
    evaluations = []
    for req in requirements:
        eval_res = ai_engine.check_placement_eligibility(profile, req)

        # Save or update result
        res_record = results_map.get(req.id)
        if not res_record:
            res_record = EligibilityResult(
                user_id=current_user.id,
                requirement_id=req.id,
                status=eval_res["status"],
                reason=eval_res["reason"],
                matched_criteria=json.dumps(eval_res.get("matched", {})),
            )
            db.session.add(res_record)
        else:
            res_record.status = eval_res["status"]
            res_record.reason = eval_res["reason"]
            res_record.matched_criteria = json.dumps(eval_res.get("matched", {}))

        evaluations.append(
            {
                "requirement": req,
                "status": eval_res["status"],
                "reason": eval_res["reason"],
                "matched": eval_res.get("matched", {}),
            }
        )

    db.session.commit()

    # Summary counts
    eligible_count = sum(1 for e in evaluations if e["status"] == "Eligible")
    not_eligible_count = sum(1 for e in evaluations if e["status"] == "Not Eligible")

    return render_template(
        "placement/index.html",
        profile=profile,
        evaluations=evaluations,
        eligible_count=eligible_count,
        not_eligible_count=not_eligible_count,
        total_drives=len(evaluations),
    )


@placement_bp.route("/update-profile", methods=["POST"])
@login_required
def update_profile():
    profile = current_user.profile
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.session.add(profile)

    profile.degree = request.form.get("degree", profile.degree).strip()
    profile.branch = request.form.get("branch", profile.branch).strip()

    try:
        profile.cgpa = float(request.form.get("cgpa", profile.cgpa))
    except (ValueError, TypeError):
        pass

    try:
        profile.backlogs = int(request.form.get("backlogs", profile.backlogs))
    except (ValueError, TypeError):
        pass

    try:
        profile.graduation_year = int(
            request.form.get("graduation_year", profile.graduation_year)
        )
    except (ValueError, TypeError):
        pass

    db.session.commit()
    flash("Placement profile updated! Re-evaluating company eligibility...", "success")
    return redirect(url_for("placement.index"))


@placement_bp.route("/requirement/<int:req_id>/edit", methods=["POST"])
@login_required
def edit_requirement(req_id):
    req = PlacementRequirement.query.get_or_404(req_id)

    # Security check: must belong to user's email
    if req.email.user_id != current_user.id:
        flash("Unauthorized access.", "danger")
        return redirect(url_for("placement.index"))

    req.company_name = request.form.get("company_name", req.company_name).strip()
    req.job_role = request.form.get("job_role", req.job_role).strip()

    try:
        req.min_cgpa = float(request.form.get("min_cgpa", req.min_cgpa))
    except (ValueError, TypeError):
        pass

    try:
        req.max_backlogs = int(request.form.get("max_backlogs", req.max_backlogs))
    except (ValueError, TypeError):
        pass

    req.eligible_branches = request.form.get(
        "eligible_branches", req.eligible_branches
    ).strip()
    req.graduation_years = request.form.get(
        "graduation_years", req.graduation_years
    ).strip()
    req.package_details = request.form.get(
        "package_details", req.package_details
    ).strip()

    db.session.commit()
    flash("Company criteria updated and re-verified.", "success")
    return redirect(url_for("placement.index"))
