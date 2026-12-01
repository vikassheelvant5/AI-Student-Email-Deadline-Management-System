import json

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.models import EligibilityResult, Email, PlacementRequirement, UserProfile, db
from app.services.ai_nlp_service import ai_engine
from app.services.email_pipeline import _parse_deadline_dt

placement_bp = Blueprint("placement", __name__)


def _sync_missing_placement_requirements(user_id: int) -> int:
    """Extracts PlacementRequirement rows for user's placement emails that don't have one yet."""
    subq = db.select(PlacementRequirement.email_id)
    missing_emails = (
        Email.query.filter(
            Email.user_id == user_id,
            Email.category == "Placements",
            ~Email.id.in_(subq),
        )
        .order_by(Email.received_date.desc())
        .limit(50)
        .all()
    )
    created = 0
    for em in missing_emails:
        req_data = ai_engine.parse_placement_requirements(em.body, em.subject)
        deadlines = em.get_deadlines_list()
        due_dt = _parse_deadline_dt(deadlines[0]) if deadlines else None
        db.session.add(
            PlacementRequirement(
                email_id=em.id,
                company_name=req_data.get("company_name") or (em.subject or "Company Drive")[:120],
                job_role=req_data.get("job_role"),
                min_cgpa=req_data.get("min_cgpa"),
                eligible_branches=req_data.get("eligible_branches"),
                max_backlogs=req_data.get("max_backlogs"),
                graduation_years=req_data.get("graduation_years"),
                eligible_semesters=req_data.get("eligible_semesters"),
                package_details=req_data.get("package_details"),
                deadline=due_dt,
            )
        )
        created += 1
    if created:
        db.session.commit()
    return created


def _recompute_user_eligibility(
    profile: UserProfile, user_id: int, target_req_id: int | None = None
):
    """Evaluates eligibility only for missing/requested drives via SQL join."""
    req_q = (
        PlacementRequirement.query.join(Email, Email.id == PlacementRequirement.email_id)
        .filter(Email.user_id == user_id)
    )
    if target_req_id is not None:
        req_q = req_q.filter(PlacementRequirement.id == target_req_id)

    requirements = req_q.all()
    if not requirements:
        return

    req_ids = [r.id for r in requirements]
    existing_map = {
        res.requirement_id: res
        for res in EligibilityResult.query.filter(
            EligibilityResult.user_id == user_id,
            EligibilityResult.requirement_id.in_(req_ids),
        ).all()
    }

    dirty = False
    for req in requirements:
        eval_res = ai_engine.check_placement_eligibility(profile, req)
        res_record = existing_map.get(req.id)
        if not res_record:
            res_record = EligibilityResult(
                user_id=user_id,
                requirement_id=req.id,
                status=eval_res["status"],
                reason=eval_res["reason"],
                matched_criteria=json.dumps(eval_res.get("matched", {})),
            )
            db.session.add(res_record)
            dirty = True
        else:
            res_record.status = eval_res["status"]
            res_record.reason = eval_res["reason"]
            res_record.matched_criteria = json.dumps(eval_res.get("matched", {}))
            dirty = True

    if dirty:
        db.session.commit()


@placement_bp.route("/")
@login_required
def index():
    uid = current_user.id
    page = max(1, request.args.get("page", 1, type=int) or 1)
    status_filter = request.args.get("status", "all")
    profile = current_user.profile
    if not profile:
        profile = UserProfile(user_id=uid)
        db.session.add(profile)
        db.session.commit()

    _sync_missing_placement_requirements(uid)

    # Ensure every drive has a stored EligibilityResult if filtering by status
    all_reqs_q = PlacementRequirement.query.join(
        Email, Email.id == PlacementRequirement.email_id
    ).filter(Email.user_id == uid)
    total_drives = all_reqs_q.count()

    # Check if any requirement lacks an EligibilityResult and compute missing ones lazily
    existing_req_ids = {
        row[0]
        for row in db.session.query(EligibilityResult.requirement_id)
        .filter(EligibilityResult.user_id == uid)
        .all()
    }
    missing_reqs = [
        r for r in all_reqs_q.all() if r.id not in existing_req_ids
    ]
    if missing_reqs:
        for req in missing_reqs:
            eval_res = ai_engine.check_placement_eligibility(profile, req)
            db.session.add(
                EligibilityResult(
                    user_id=uid,
                    requirement_id=req.id,
                    status=eval_res["status"],
                    reason=eval_res["reason"],
                    matched_criteria=json.dumps(eval_res.get("matched", {})),
                )
            )
        db.session.commit()

    # Build filtered paginated query joined with Email and EligibilityResult
    req_base = (
        PlacementRequirement.query.join(Email, Email.id == PlacementRequirement.email_id)
        .join(
            EligibilityResult,
            db.and_(
                EligibilityResult.requirement_id == PlacementRequirement.id,
                EligibilityResult.user_id == uid,
            ),
        )
        .options(joinedload(PlacementRequirement.email))
        .filter(Email.user_id == uid)
    )
    if status_filter in ("Eligible", "Not Eligible", "Needs Verification"):
        req_base = req_base.filter(EligibilityResult.status == status_filter)

    pagination = req_base.order_by(PlacementRequirement.id.desc()).paginate(
        page=page, per_page=10, error_out=False
    )
    page_reqs = pagination.items

    page_results = {}
    if page_reqs:
        page_ids = [r.id for r in page_reqs]
        for res in EligibilityResult.query.filter(
            EligibilityResult.user_id == uid,
            EligibilityResult.requirement_id.in_(page_ids),
        ).all():
            page_results[res.requirement_id] = res

    evaluations = []
    for req in page_reqs:
        res_record = page_results.get(req.id)
        if not res_record:
            eval_res = ai_engine.check_placement_eligibility(profile, req)
            matched = eval_res.get("matched", {})
            st = eval_res["status"]
            rsn = eval_res["reason"]
        else:
            st = res_record.status
            rsn = res_record.reason
            try:
                matched = json.loads(res_record.matched_criteria or "{}")
            except Exception:
                matched = {}
        evaluations.append(
            {
                "requirement": req,
                "status": st,
                "reason": rsn,
                "matched": matched,
            }
        )

    elig_aggs = (
        db.session.query(EligibilityResult.status, func.count(EligibilityResult.id))
        .join(
            PlacementRequirement,
            PlacementRequirement.id == EligibilityResult.requirement_id,
        )
        .join(Email, Email.id == PlacementRequirement.email_id)
        .filter(EligibilityResult.user_id == uid, Email.user_id == uid)
        .group_by(EligibilityResult.status)
        .all()
    )
    agg_map = {st: cnt for st, cnt in elig_aggs}

    return render_template(
        "placement/index.html",
        profile=profile,
        evaluations=evaluations,
        pagination=pagination,
        status_filter=status_filter,
        eligible_count=agg_map.get("Eligible", 0),
        not_eligible_count=agg_map.get("Not Eligible", 0),
        needs_verification_count=agg_map.get("Needs Verification", 0),
        total_drives=total_drives,
    )


@placement_bp.route("/update-profile", methods=["POST"])
@login_required
def update_profile():
    profile = current_user.profile
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.session.add(profile)

    profile.degree = request.form.get("degree", profile.degree or "B.Tech").strip()
    profile.branch = request.form.get("branch", profile.branch or "").strip()

    cgpa_raw = request.form.get("cgpa", "").strip()
    if cgpa_raw == "":
        profile.cgpa = None
    else:
        try:
            profile.cgpa = float(cgpa_raw)
        except (ValueError, TypeError):
            pass

    backlogs_raw = request.form.get("backlogs", "").strip()
    if backlogs_raw == "":
        profile.backlogs = None
    else:
        try:
            profile.backlogs = max(0, int(backlogs_raw))
        except (ValueError, TypeError):
            pass

    sem_raw = request.form.get("current_semester", "").strip()
    if sem_raw == "":
        profile.current_semester = None
    else:
        try:
            sem_val = int(sem_raw)
            if 1 <= sem_val <= 10:
                profile.current_semester = sem_val
        except (ValueError, TypeError):
            pass

    year_raw = request.form.get("graduation_year", "").strip()
    if year_raw != "":
        try:
            profile.graduation_year = int(year_raw)
        except (ValueError, TypeError):
            pass

    db.session.commit()
    _recompute_user_eligibility(profile, current_user.id)
    flash("Placement profile updated! Company eligibility re-evaluated.", "success")
    return redirect(url_for("placement.index"))


@placement_bp.route("/requirement/<int:req_id>/edit", methods=["POST"])
@login_required
def edit_requirement(req_id):
    req = PlacementRequirement.query.get_or_404(req_id)

    if req.email.user_id != current_user.id:
        flash("Unauthorized access.", "danger")
        return redirect(url_for("placement.index"))

    req.company_name = (
        request.form.get("company_name", req.company_name).strip() or req.company_name
    )
    job_role_raw = request.form.get("job_role", "").strip()
    req.job_role = job_role_raw or None

    min_cgpa_raw = request.form.get("min_cgpa", "").strip()
    if min_cgpa_raw == "":
        req.min_cgpa = None
    else:
        try:
            req.min_cgpa = float(min_cgpa_raw)
        except (ValueError, TypeError):
            pass

    max_bl_raw = request.form.get("max_backlogs", "").strip()
    if max_bl_raw == "":
        req.max_backlogs = None
    else:
        try:
            req.max_backlogs = int(max_bl_raw)
        except (ValueError, TypeError):
            pass

    req.eligible_branches = (
        request.form.get("eligible_branches", "").strip() or None
    )
    req.graduation_years = (
        request.form.get("graduation_years", "").strip() or None
    )
    req.eligible_semesters = (
        request.form.get("eligible_semesters", "").strip() or None
    )
    req.package_details = (
        request.form.get("package_details", "").strip() or None
    )

    db.session.commit()
    if current_user.profile:
        _recompute_user_eligibility(
            current_user.profile, current_user.id, target_req_id=req.id
        )
    flash("Company criteria updated and re-verified.", "success")
    return redirect(url_for("placement.index"))
