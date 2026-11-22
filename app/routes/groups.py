from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Email, EmailGroup, EmailGroupMember, db
from app.services.ai_nlp_service import ai_engine

groups_bp = Blueprint("groups", __name__)


@groups_bp.route("/")
@login_required
def index():
    groups = (
        EmailGroup.query.filter_by(user_id=current_user.id)
        .order_by(EmailGroup.created_at.desc())
        .all()
    )
    return render_template("groups/index.html", groups=groups)


@groups_bp.route("/auto-group", methods=["POST"])
@login_required
def auto_group():
    user_emails = Email.query.filter_by(
        user_id=current_user.id, is_archived=False
    ).all()

    if len(user_emails) < 2:
        flash("You need at least 2 emails to discover related groups.", "info")
        return redirect(url_for("groups.index"))

    # Run AI semantic clustering
    clusters = ai_engine.group_emails(user_emails)

    if not clusters:
        flash(
            "No strongly related email groups discovered yet. Try uploading more related correspondence.",
            "info",
        )
        return redirect(url_for("groups.index"))

    created_groups_count = 0
    for c in clusters:
        # Check if group with same title exists
        existing = EmailGroup.query.filter_by(
            user_id=current_user.id, title=c["title"]
        ).first()
        if not existing:
            grp = EmailGroup(
                user_id=current_user.id,
                title=c["title"],
                category=c["category"],
                description=f"Automated semantic cluster with {len(c['emails'])} related emails.",
                summary=c["summary"],
            )
            db.session.add(grp)
            db.session.flush()

            for email_item in c["emails"]:
                member = EmailGroupMember(group_id=grp.id, email_id=email_item.id)
                db.session.add(member)
            created_groups_count += 1

    db.session.commit()
    flash(
        f"Discovered and organized {created_groups_count} related email thread(s)!",
        "success",
    )
    return redirect(url_for("groups.index"))


@groups_bp.route("/<int:group_id>")
@login_required
def detail(group_id):
    group = EmailGroup.query.filter_by(
        id=group_id, user_id=current_user.id
    ).first_or_404()

    # Extract chronological member emails
    member_emails = [m.email for m in group.members if m.email]
    member_emails.sort(key=lambda e: e.received_date or datetime.min)

    # Aggregate deadlines and action items across all group emails
    combined_deadlines = []
    combined_actions = []
    for e in member_emails:
        combined_deadlines.extend(e.get_deadlines_list())
        combined_actions.extend(e.get_action_items_list())

    return render_template(
        "groups/detail.html",
        group=group,
        emails=member_emails,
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
