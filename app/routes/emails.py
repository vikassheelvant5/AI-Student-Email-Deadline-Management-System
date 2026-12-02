import json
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
from sqlalchemy.orm import defer, joinedload
from werkzeug.utils import secure_filename

from app.config import is_cloudflare_worker
from app.models import (
    EMAIL_CATEGORIES,
    BackgroundJob,
    CalendarEvent,
    Email,
    EmailSummary,
    Task,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.background_jobs import BackgroundJobService
from app.services.email_parser import EmailParser, _lazy_parse_date
from app.services.email_pipeline import analyze_existing_email, stage_email_if_new

emails_bp = Blueprint("emails", __name__)


def _build_email_list_query(user_id):
    """Builds the filtered, sorted Email query for the current request parameters."""
    search_query = request.args.get("q", "").strip()
    category_filter = request.args.get("category", "").strip()
    priority_filter = request.args.get("priority", "").strip()
    folder_filter = request.args.get("folder", "").strip()
    status_filter = request.args.get("status", "").strip()
    thread_filter = request.args.get("thread_id", "").strip()
    sort_by = request.args.get("sort", "date_desc")

    query = Email.query.filter_by(user_id=user_id, is_archived=False)

    if search_query:
        pat = f"%{search_query}%"
        query = query.filter(
            (Email.subject.ilike(pat))
            | (Email.sender.ilike(pat))
            | (Email.sender_name.ilike(pat))
            | (Email.body.ilike(pat))
        )

    if category_filter and category_filter != "All":
        query = query.filter_by(category=category_filter)

    if priority_filter and priority_filter != "All":
        query = query.filter_by(priority=priority_filter)

    if status_filter == "unread":
        query = query.filter(Email.is_read.is_(False))
    elif status_filter == "read":
        query = query.filter(Email.is_read.is_(True))
    elif status_filter == "important":
        query = query.filter(Email.is_important.is_(True))

    if thread_filter:
        query = query.filter(Email.gmail_thread_id == thread_filter)

    if folder_filter == "gmail_all":
        query = query.filter(Email.source == "gmail_api")
    elif folder_filter == "gmail_inbox":
        query = query.filter(Email.gmail_labels.ilike('%"INBOX"%'))
    elif folder_filter == "gmail_sent":
        query = query.filter(Email.gmail_labels.ilike('%"SENT"%'))
    elif folder_filter == "gmail_archived":
        query = query.filter(Email.gmail_labels.ilike('%"ARCHIVED"%'))
    elif folder_filter == "manual":
        query = query.filter((Email.source != "gmail_api") | (Email.source.is_(None)))

    if sort_by == "date_asc":
        query = query.order_by(Email.received_date.asc(), Email.id.asc())
    elif sort_by == "priority_desc":
        # Critical, High, Medium, Low ordering
        query = query.order_by(
            db.case(
                (Email.priority == "Critical", 1),
                (Email.priority == "High", 2),
                (Email.priority == "Medium", 3),
                else_=4,
            ),
            Email.received_date.desc(),
            Email.id.desc(),
        )
    elif sort_by == "important_first":
        query = query.order_by(
            Email.is_important.desc(),
            Email.received_date.desc(),
            Email.id.desc(),
        )
    else:
        query = query.order_by(Email.received_date.desc(), Email.id.desc())

    filters = {
        "search_query": search_query,
        "category_filter": category_filter,
        "priority_filter": priority_filter,
        "folder_filter": folder_filter,
        "status_filter": status_filter,
        "thread_filter": thread_filter,
        "sort_by": sort_by,
    }
    return query, filters


@emails_bp.route("/")
@login_required
def list_emails():
    page = max(1, request.args.get("page", 1, type=int) or 1)
    query, filters = _build_email_list_query(current_user.id)

    pagination = query.options(
        joinedload(Email.summaries), defer(Email.embedding_vector)
    ).paginate(page=page, per_page=12, error_out=False)
    emails = pagination.items

    track_job_id = request.args.get("job_id", type=int)
    tracked_job = (
        BackgroundJobService.get_job(track_job_id, current_user.id)
        if track_job_id
        else BackgroundJob.query.filter(
            BackgroundJob.user_id == current_user.id,
            BackgroundJob.job_type.in_(["bulk_upload", "imap_import", "gmail_selective"]),
            BackgroundJob.status.in_(["pending", "running"]),
        )
        .order_by(BackgroundJob.id.desc())
        .first()
    )

    return render_template(
        "emails/list.html",
        emails=emails,
        pagination=pagination,
        search_query=filters["search_query"],
        category_filter=filters["category_filter"],
        priority_filter=filters["priority_filter"],
        folder_filter=filters["folder_filter"],
        status_filter=filters["status_filter"],
        thread_filter=filters["thread_filter"],
        sort_by=filters["sort_by"],
        categories=EMAIL_CATEGORIES,
        tracked_job=tracked_job.to_dict() if tracked_job else None,
    )


@emails_bp.route("/more")
@login_required
def list_emails_more():
    """Returns paginated imported emails as JSON for infinite scroll (no N+1)."""
    page = max(1, request.args.get("page", 1, type=int) or 1)
    query, _ = _build_email_list_query(current_user.id)
    pagination = query.options(
        joinedload(Email.summaries), defer(Email.embedding_vector)
    ).paginate(page=page, per_page=12, error_out=False)

    serialized = []
    for em in pagination.items:
        summary_text = (
            em.summaries[0].short_summary
            if em.summaries
            else f"{(em.body or '')[:220]}..."
        )
        serialized.append(
            {
                "id": em.id,
                "subject": em.subject,
                "sender": em.sender,
                "received_date": (
                    em.received_date.strftime("%b %d, %Y %I:%M %p")
                    if em.received_date
                    else ""
                ),
                "category": em.category or "General",
                "priority": em.priority or "Low",
                "is_read": bool(em.is_read),
                "is_important": bool(em.is_important),
                "response_required": bool(em.response_required),
                "gmail_folder": em.get_gmail_folder(),
                "gmail_thread_id": em.gmail_thread_id,
                "summary": summary_text,
                "deadlines_count": len(em.get_deadlines_list()),
                "action_items_count": len(em.get_action_items_list()),
                "detail_url": url_for("emails.detail", email_id=em.id),
                "toggle_read_url": url_for("emails.toggle_read", email_id=em.id),
                "toggle_important_url": url_for("emails.toggle_important", email_id=em.id),
            }
        )

    return jsonify(
        {
            "status": "ok",
            "emails": serialized,
            "page": pagination.page,
            "pages": pagination.pages,
            "total": pagination.total,
            "has_next": pagination.has_next,
            "next_page": pagination.next_num if pagination.has_next else None,
        }
    )


def _should_run_bg_async() -> bool:
    """Return False under TESTING, Cloudflare Workers, or in-memory SQLite."""
    return not (
        bool(current_app.config.get("TESTING"))
        or is_cloudflare_worker()
        or db.engine.url.database == ":memory:"
        or ":memory:" in str(current_app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    )


@emails_bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        upload_mode = request.form.get("upload_mode", "paste")
        parsed_emails = []

        if upload_mode == "paste":
            subject = request.form.get("subject", "").strip()
            sender = request.form.get("sender", "").strip() or "faculty@college.edu"
            body = request.form.get("body", "").strip()

            if not body:
                flash("Please paste the email content before submitting.", "warning")
                return render_template(
                    "emails/upload.html", categories=EMAIL_CATEGORIES
                )

            parsed_emails = EmailParser.parse_pasted_text(
                body, default_subject=subject, default_sender=sender
            )

        elif upload_mode == "file":
            uploaded_files = request.files.getlist("email_files")
            if not uploaded_files or uploaded_files[0].filename == "":
                flash("No files selected for upload.", "warning")
                return render_template(
                    "emails/upload.html", categories=EMAIL_CATEGORIES
                )

            for file in uploaded_files:
                if file and EmailParser.allowed_file(file.filename):
                    filename = secure_filename(file.filename)
                    ext = filename.rsplit(".", 1)[1].lower()

                    if ext == "txt":
                        content = file.read().decode("utf-8", errors="replace")
                        parsed_emails.extend(
                            EmailParser.parse_txt_file(content, filename)
                        )
                    elif ext == "eml":
                        file_bytes = file.read()
                        parsed_emails.extend(EmailParser.parse_eml_file(file_bytes))
                    elif ext == "csv":
                        csv_content = file.read().decode("utf-8", errors="replace")
                        parsed_emails.extend(EmailParser.parse_csv_file(csv_content))
                else:
                    flash(
                        f"File {file.filename} has unsupported format. Allowed: .txt, .eml, .csv",
                        "warning",
                    )

        elif upload_mode == "gmail":
            gmail_address = request.form.get("gmail_address", "").strip()
            app_password = request.form.get("app_password", "").strip()
            try:
                fetch_limit = max(1, min(int(request.form.get("fetch_limit", "50")), 1000))
            except ValueError:
                fetch_limit = 50

            if not gmail_address or not app_password:
                flash(
                    "Please provide your Gmail address and 16-character Google App Password.",
                    "warning",
                )
                return render_template(
                    "emails/upload.html", categories=EMAIL_CATEGORIES
                )

            settings = current_user.settings
            auto_extract = (not settings) or bool(settings.auto_extract_tasks)
            job = BackgroundJobService.start_imap_import_job(
                app=current_app._get_current_object(),
                user_id=current_user.id,
                gmail_address=gmail_address,
                app_password=app_password,
                fetch_limit=fetch_limit,
                auto_extract=auto_extract,
                run_async=_should_run_bg_async(),
            )
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"status": "queued", "job": job.to_dict()})
            flash(
                "Started fetching and analyzing your Gmail INBOX in the background. Live progress appears below.",
                "info",
            )
            return redirect(url_for("emails.list_emails", job_id=job.id))

        if not parsed_emails:
            flash("No valid emails were found to process.", "danger")
            return render_template("emails/upload.html", categories=EMAIL_CATEGORIES)

        source_map = {"paste": "manual", "file": "file", "gmail": "gmail_imap"}
        email_source = source_map.get(upload_mode, "manual")
        settings = current_user.settings
        auto_extract = (not settings) or bool(settings.auto_extract_tasks)

        # Offload bulk CSV / multi-file batches (> 3 items) to background worker with progress indicator
        if len(parsed_emails) > 3:
            job = BackgroundJobService.start_bulk_upload_job(
                app=current_app._get_current_object(),
                user_id=current_user.id,
                parsed_emails=parsed_emails,
                source=email_source,
                auto_extract=auto_extract,
                run_async=_should_run_bg_async(),
            )
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"status": "queued", "job": job.to_dict()})
            flash(
                f"Queued {len(parsed_emails)} email(s) for background AI analysis. Progress bar active!",
                "info",
            )
            return redirect(url_for("emails.list_emails", job_id=job.id))

        created_count = 0
        skipped_count = 0
        for item in parsed_emails:
            _em, created_new, _task_created = stage_email_if_new(
                user_id=current_user.id,
                sender=item["sender"],
                subject=item["subject"],
                body=item["body"],
                received_date=item.get("received_date", datetime.utcnow()),
                source=email_source,
                auto_extract_tasks=auto_extract,
                skip_if_already_processed=True,
            )
            if created_new:
                created_count += 1
            else:
                skipped_count += 1

        db.session.commit()
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify(
                {
                    "status": "completed",
                    "created_count": created_count,
                    "skipped_count": skipped_count,
                    "redirect": url_for("emails.list_emails"),
                }
            )
        msg = f"Successfully analyzed and processed {created_count} new email(s) with AI!"
        if skipped_count:
            msg += f" ({skipped_count} duplicate email(s) already analyzed were skipped.)"
        flash(msg, "success" if created_count else "info")
        return redirect(url_for("emails.list_emails"))

    return render_template("emails/upload.html", categories=EMAIL_CATEGORIES)


@emails_bp.route("/<int:email_id>")
@login_required
def detail(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()

    # Mark as read on open unless caller requested preserving unread state
    if not email.is_read and request.args.get("preserve_unread") != "1":
        email.is_read = True
        db.session.commit()

    summary = email.summaries[0] if email.summaries else None
    action_items = email.get_action_items_list()
    deadlines = email.get_deadlines_list()
    thread_emails = []
    if email.gmail_thread_id:
        thread_emails = (
            Email.query.filter(
                Email.user_id == current_user.id,
                Email.gmail_thread_id == email.gmail_thread_id,
                Email.id != email.id,
            )
            .with_entities(Email.id, Email.subject, Email.sender, Email.received_date, Email.is_read)
            .order_by(Email.received_date.asc(), Email.id.asc())
            .limit(10)
            .all()
        )

    return render_template(
        "emails/detail.html",
        email=email,
        summary=summary,
        action_items=action_items,
        deadlines=deadlines,
        ai_insights=email.get_ai_insights_dict(),
        thread_emails=thread_emails,
        categories=EMAIL_CATEGORIES,
    )


@emails_bp.route("/<int:email_id>/update-category", methods=["POST"])
@login_required
def update_category(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    new_category = request.form.get("category")
    if new_category in EMAIL_CATEGORIES:
        email.category = new_category
        email.ai_edited_by_user = True
        # Also update associated tasks and calendar events
        for task in email.tasks:
            task.category = new_category
            if task.calendar_event:
                task.calendar_event.category = new_category
        db.session.commit()
        flash(f"Email category updated to {new_category}.", "success")
    return redirect(url_for("emails.detail", email_id=email_id))


@emails_bp.route("/<int:email_id>/update-priority", methods=["POST"])
@login_required
def update_priority(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    new_priority = request.form.get("priority")
    if new_priority in ["High", "Medium", "Low", "Critical"]:
        email.priority = new_priority
        email.priority_reason = f"Manually adjusted to {new_priority} by student."
        email.ai_edited_by_user = True
        for task in email.tasks:
            task.priority = new_priority
        db.session.commit()
        flash(f"Priority adjusted to {new_priority}.", "success")
    return redirect(url_for("emails.detail", email_id=email_id))


@emails_bp.route("/<int:email_id>/update-ai-results", methods=["POST"])
@login_required
def update_ai_results(email_id):
    """Allows the student to edit AI classification, priority, summary, deadlines, action items, or response flag."""
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()

    new_category = request.form.get("category", "").strip()
    if new_category in EMAIL_CATEGORIES:
        email.category = new_category
        for task in email.tasks:
            task.category = new_category
            if task.calendar_event:
                task.calendar_event.category = new_category

    new_priority = request.form.get("priority", "").strip()
    if new_priority in ["High", "Medium", "Low", "Critical"]:
        email.priority = new_priority
        email.priority_reason = f"Manually verified as {new_priority} by student."
        for task in email.tasks:
            task.priority = new_priority

    short_summary = request.form.get("short_summary")
    if short_summary is not None:
        clean_sum = short_summary.strip()
        summary_rec = EmailSummary.query.filter_by(email_id=email.id).first()
        if summary_rec:
            if clean_sum:
                summary_rec.short_summary = clean_sum
        elif clean_sum:
            db.session.add(
                EmailSummary(
                    email_id=email.id,
                    short_summary=clean_sum,
                    detailed_summary=clean_sum,
                    model_used="User Verified",
                )
            )

    action_items_raw = request.form.get("action_items_text")
    if action_items_raw is not None:
        cleaned_actions = [
            line.strip() for line in action_items_raw.splitlines() if line.strip()
        ]
        email.action_items = json.dumps(cleaned_actions)

    # Optional explicit deadline correction or clearing
    if request.form.get("clear_deadlines") == "1":
        email.deadlines = json.dumps([])
    else:
        deadline_input = request.form.get("deadline_text", "").strip()
        deadline_time_input = request.form.get("deadline_time", "").strip()
        if deadline_input:
            parsed_dl = _lazy_parse_date(
                f"{deadline_input} {deadline_time_input}".strip()
            )
            current_dl = email.get_deadlines_list()
            updated_entry = {
                "raw_text": f"{deadline_input} {deadline_time_input}".strip(),
                "context": "Manually corrected by student.",
                "date_str": (
                    f"{parsed_dl.day} {parsed_dl.strftime('%B %Y')}"
                    if parsed_dl
                    else deadline_input
                ),
                "time_str": deadline_time_input or None,
                "has_explicit_time": bool(deadline_time_input),
                "parsed_date": parsed_dl.isoformat() if parsed_dl else None,
                "formatted_date": (
                    f"{deadline_input} at {deadline_time_input}"
                    if deadline_time_input
                    else deadline_input
                ),
                "type": current_dl[0].get("type", "Submission Deadline")
                if current_dl
                else "Submission Deadline",
                "is_ambiguous": False,
                "email_id": email.id,
            }
            email.deadlines = json.dumps([updated_entry] + current_dl[1:])

    resp_flag = request.form.get("response_required")
    if resp_flag is not None:
        email.response_required = str(resp_flag).lower() in ("1", "true", "on", "yes")
        custom_resp_reason = request.form.get("response_reason", "").strip()
        if custom_resp_reason:
            email.response_reason = custom_resp_reason

    email.ai_edited_by_user = True
    db.session.commit()
    flash("AI analysis results updated and preserved (original email unchanged).", "success")
    return redirect(url_for("emails.detail", email_id=email.id))


@emails_bp.route("/<int:email_id>/reanalyze", methods=["POST"])
@login_required
def reanalyze(email_id):
    """Analyzes an un-analyzed email cleanly without duplicating work or clobbering edits."""
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    force = request.form.get("force") == "1"
    ran = analyze_existing_email(email, force=force)
    if ran:
        db.session.commit()
        flash("AI analysis completed and saved.", "success")
    else:
        flash(
            "Skipped re-processing: this email already has verified AI analysis results.",
            "info",
        )
    return redirect(url_for("emails.detail", email_id=email.id))


@emails_bp.route("/<int:email_id>/create-task", methods=["POST"])
@login_required
def create_task_from_email(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    title = request.form.get("title", "").strip() or f"Task: {email.subject[:80]}"
    description = request.form.get("description", "").strip()
    due_date_str = request.form.get("due_date", "")
    priority = request.form.get("priority", email.priority)
    category = request.form.get("category", email.category)

    due_dt = None
    if due_date_str:
        try:
            due_dt = _lazy_parse_date(due_date_str)
        except Exception:
            pass

    task = Task(
        user_id=current_user.id,
        email_id=email.id,
        title=title,
        description=description,
        due_date=due_dt,
        priority=priority,
        category=category,
        status="Pending",
    )
    db.session.add(task)
    db.session.flush()

    if due_dt:
        cal_event = CalendarEvent(
            user_id=current_user.id,
            task_id=task.id,
            email_id=email.id,
            title=title,
            start_time=due_dt,
            category=category,
            event_type="deadline",
        )
        db.session.add(cal_event)

    db.session.commit()
    flash("Action item successfully converted into an active task!", "success")
    return redirect(url_for("tasks.index"))


@emails_bp.route("/<int:email_id>/generate-reply", methods=["POST"])
@login_required
def generate_reply(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    tone = request.form.get("tone", "Formal")
    intent = request.form.get("intent", "faculty")

    draft = ai_engine.generate_reply_draft(
        email_subject=email.subject, email_body=email.body, tone=tone, intent=intent
    )
    return jsonify({"status": "success", "draft": draft})


@emails_bp.route("/<int:email_id>/delete", methods=["POST"])
@login_required
def delete(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    db.session.delete(email)
    db.session.commit()
    flash("Email deleted successfully.", "info")
    return redirect(url_for("emails.list_emails"))


@emails_bp.route("/<int:email_id>/toggle-archive", methods=["POST"])
@login_required
def toggle_archive(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    email.is_archived = not email.is_archived
    db.session.commit()
    status_str = "archived" if email.is_archived else "restored"
    flash(f"Email {status_str} successfully.", "info")
    return redirect(url_for("emails.list_emails"))


def _update_email_boolean_flag(email_id: int, field_name: str, true_val: str, false_val: str):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    payload = request.get_json(silent=True) or {}
    desired = (request.form.get("state") or payload.get("state") or "").strip().lower()
    if desired == true_val:
        new_state = True
    elif desired == false_val:
        new_state = False
    else:
        new_state = not bool(getattr(email, field_name))
    setattr(email, field_name, new_state)
    db.session.commit()
    return email, new_state


@emails_bp.route("/<int:email_id>/toggle-read", methods=["POST"])
@login_required
def toggle_read(email_id):
    email, new_state = _update_email_boolean_flag(email_id, "is_read", "read", "unread")
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        return jsonify({"status": "ok", "email_id": email.id, "is_read": new_state})
    flash(f"Email marked as {'Read' if new_state else 'Unread'}.", "info")
    return redirect(request.referrer or url_for("emails.list_emails"))


@emails_bp.route("/<int:email_id>/toggle-important", methods=["POST"])
@login_required
def toggle_important(email_id):
    email, new_state = _update_email_boolean_flag(
        email_id, "is_important", "important", "normal"
    )
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        return jsonify({"status": "ok", "email_id": email.id, "is_important": new_state})
    flash(
        "Email marked as Important." if new_state else "Removed Important mark from email.",
        "info",
    )
    return redirect(request.referrer or url_for("emails.list_emails"))
