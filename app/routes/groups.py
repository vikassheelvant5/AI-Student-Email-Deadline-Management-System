from datetime import datetime

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload, load_only

from app.config import is_cloudflare_worker
from app.models import BackgroundJob, Email, EmailGroup, EmailGroupMember, db
from app.services.ai_nlp_service import ai_engine
from app.services.background_jobs import BackgroundJobService

groups_bp = Blueprint("groups", __name__)


def _group_metrics(group_ids: list[int]) -> tuple[dict[int, int], dict[int, datetime | None]]:
    """Computes email count and latest activity timestamp per group in 1 SQL query."""
    if not group_ids:
        return {}, {}
    rows = (
        db.session.query(
            EmailGroupMember.group_id,
            func.count(EmailGroupMember.id),
            func.max(Email.received_date),
        )
        .join(Email, Email.id == EmailGroupMember.email_id)
        .filter(EmailGroupMember.group_id.in_(group_ids))
        .group_by(EmailGroupMember.group_id)
        .all()
    )
    counts = {gid: cnt for gid, cnt, _latest in rows}
    latest_map = {gid: latest for gid, _cnt, latest in rows}
    return counts, latest_map


@groups_bp.route("/")
@login_required
def index():
    uid = current_user.id
    page = max(1, request.args.get("page", 1, type=int) or 1)
    pagination = (
        EmailGroup.query.filter_by(user_id=uid)
        .order_by(EmailGroup.created_at.desc())
        .paginate(page=page, per_page=12, error_out=False)
    )
    groups = pagination.items
    grp_ids = [g.id for g in groups]
    member_counts, latest_activity = _group_metrics(grp_ids)

    track_job_id = request.args.get("job_id", type=int)
    tracked_job = (
        BackgroundJobService.get_job(track_job_id, uid)
        if track_job_id
        else BackgroundJob.query.filter(
            BackgroundJob.user_id == uid,
            BackgroundJob.job_type == "auto_group",
            BackgroundJob.status.in_(["pending", "running"]),
        )
        .order_by(BackgroundJob.id.desc())
        .first()
    )

    return render_template(
        "groups/index.html",
        groups=groups,
        pagination=pagination,
        member_counts=member_counts,
        latest_activity=latest_activity,
        tracked_job=tracked_job.to_dict() if tracked_job else None,
    )


@groups_bp.route("/more")
@login_required
def list_groups_more():
    """Returns paginated EmailGroup JSON entries with count & latest activity."""
    uid = current_user.id
    page = max(1, request.args.get("page", 1, type=int) or 1)
    pagination = (
        EmailGroup.query.filter_by(user_id=uid)
        .order_by(EmailGroup.created_at.desc())
        .paginate(page=page, per_page=12, error_out=False)
    )
    grp_ids = [g.id for g in pagination.items]
    member_counts, latest_activity = _group_metrics(grp_ids)

    items = []
    for g in pagination.items:
        latest_dt = latest_activity.get(g.id) or g.created_at
        items.append(
            {
                "id": g.id,
                "title": g.title,
                "category": g.category,
                "summary": g.summary or g.description or "",
                "member_count": member_counts.get(g.id, 0),
                "latest_activity": latest_dt.strftime("%b %d, %Y %I:%M %p") if latest_dt else "",
                "created_at": g.created_at.strftime("%b %d, %Y") if g.created_at else "",
                "detail_url": url_for("groups.detail", group_id=g.id),
            }
        )
    return jsonify(
        {
            "status": "ok",
            "groups": items,
            "has_next": pagination.has_next,
            "next_page": pagination.next_num if pagination.has_next else None,
            "total": pagination.total,
        }
    )


@groups_bp.route("/auto-group", methods=["POST"])
@login_required
def auto_group():
    uid = current_user.id
    email_total = Email.query.filter_by(user_id=uid, is_archived=False).count()

    if email_total < 2:
        flash("You need at least 2 emails to discover related groups.", "info")
        return redirect(url_for("groups.index"))

    if (
        email_total > 15
        and not is_cloudflare_worker()
        and ":memory:" not in str(db.engine.url)
    ):
        job = BackgroundJobService.start_auto_group_job(
            app=current_app._get_current_object(),
            user_id=uid,
            run_async=True,
        )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"status": "queued", "job": job.to_dict()})
        flash(
            f"Semantic clustering started in the background across {email_total} email(s).",
            "info",
        )
        return redirect(url_for("groups.index", job_id=job.id))

    user_emails = (
        Email.query.filter_by(user_id=uid, is_archived=False)
        .options(
            load_only(
                Email.id,
                Email.user_id,
                Email.subject,
                Email.sender,
                Email.category,
                Email.body,
                Email.received_date,
                Email.gmail_thread_id,
                Email.content_hash,
                Email.embedding_vector,
            )
        )
        .order_by(Email.received_date.desc())
        .all()
    )

    clusters = ai_engine.group_emails(user_emails, db_session=db.session)

    if not clusters:
        flash(
            "No strongly related email groups discovered yet. Try uploading more related correspondence.",
            "info",
        )
        return redirect(url_for("groups.index"))

    existing_by_title = {
        g.title: g for g in EmailGroup.query.filter_by(user_id=uid).all()
    }
    created_groups_count = 0
    updated_groups_count = 0

    for c in clusters:
        existing_grp = existing_by_title.get(c["title"])
        if not existing_grp:
            grp = EmailGroup(
                user_id=uid,
                title=c["title"],
                category=c["category"],
                description=(
                    f"Grouped {len(c['emails'])} related emails via subject, "
                    "sender, thread ID, and semantic similarity."
                ),
                summary=c["summary"],
            )
            db.session.add(grp)
            db.session.flush()
            existing_by_title[c["title"]] = grp
            db.session.add_all(
                [
                    EmailGroupMember(group_id=grp.id, email_id=email_item.id)
                    for email_item in c["emails"]
                ]
            )
            created_groups_count += 1
        else:
            cur_ids = {
                row[0]
                for row in db.session.query(EmailGroupMember.email_id)
                .filter_by(group_id=existing_grp.id)
                .all()
            }
            new_rows = [
                EmailGroupMember(group_id=existing_grp.id, email_id=email_item.id)
                for email_item in c["emails"]
                if email_item.id not in cur_ids
            ]
            if new_rows:
                db.session.add_all(new_rows)
                existing_grp.summary = c["summary"]
                updated_groups_count += 1

    db.session.commit()
    flash(
        f"Organized {created_groups_count} new and {updated_groups_count} updated email group(s)!",
        "success",
    )
    return redirect(url_for("groups.index"))


@groups_bp.route("/<int:group_id>")
@login_required
def detail(group_id):
    group = EmailGroup.query.filter_by(
        id=group_id, user_id=current_user.id
    ).first_or_404()

    # Eagerly load member emails + summaries in 1 query (zero N+1)
    members = (
        EmailGroupMember.query.filter_by(group_id=group.id)
        .options(
            joinedload(EmailGroupMember.email).joinedload(Email.summaries),
            joinedload(EmailGroupMember.email).defer(Email.embedding_vector),
        )
        .all()
    )
    member_emails = [m.email for m in members if m.email]
    member_emails.sort(key=lambda e: e.received_date or datetime.min)

    latest_dt = max(
        (e.received_date for e in member_emails if e.received_date),
        default=group.created_at,
    )

    # Aggregate deadlines and action items across all group emails
    combined_deadlines = []
    combined_actions = []
    for e in member_emails:
        for dl in e.get_deadlines_list():
            if isinstance(dl, dict):
                combined_deadlines.append(
                    {
                        "type": dl.get("type") or "Deadline",
                        "label": dl.get("formatted_date")
                        or dl.get("text")
                        or dl.get("parsed_date")
                        or "",
                        "context": (dl.get("context") or dl.get("raw_text") or "")[:90],
                        "email_id": e.id,
                    }
                )
        combined_actions.extend(e.get_action_items_list())

    return render_template(
        "groups/detail.html",
        group=group,
        emails=member_emails,
        latest_activity=latest_dt,
        deadlines=combined_deadlines,
        action_items=combined_actions,
    )


@groups_bp.route("/<int:group_id>/rename", methods=["POST"])
@login_required
def rename_group(group_id):
    group = EmailGroup.query.filter_by(
        id=group_id, user_id=current_user.id
    ).first_or_404()
    new_title = request.form.get("title", "").strip()
    new_summary = request.form.get("summary", "").strip()

    if new_title:
        group.title = new_title
    if new_summary:
        group.summary = new_summary

    db.session.commit()
    flash("Group details updated.", "success")
    return redirect(url_for("groups.detail", group_id=group.id))


@groups_bp.route("/<int:group_id>/delete", methods=["POST"])
@login_required
def delete_group(group_id):
    group = EmailGroup.query.filter_by(
        id=group_id, user_id=current_user.id
    ).first_or_404()
    db.session.delete(group)
    db.session.commit()
    flash("Email group removed.", "info")
    return redirect(url_for("groups.index"))
