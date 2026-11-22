import json
from datetime import datetime

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.models import (
    EMAIL_CATEGORIES,
    CalendarEvent,
    Email,
    EmailSummary,
    PlacementRequirement,
    Task,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.email_parser import EmailParser

emails_bp = Blueprint("emails", __name__)


@emails_bp.route("/")
@login_required
def list_emails():
    search_query = request.args.get("q", "").strip()
    category_filter = request.args.get("category", "").strip()
    priority_filter = request.args.get("priority", "").strip()
    sort_by = request.args.get("sort", "date_desc")
    page = request.args.get("page", 1, type=int)

    query = Email.query.filter_by(user_id=current_user.id, is_archived=False)

    if search_query:
        query = query.filter(
            (Email.subject.ilike(f"%{search_query}%"))
            | (Email.sender.ilike(f"%{search_query}%"))
            | (Email.body.ilike(f"%{search_query}%"))
        )

    if category_filter and category_filter != "All":
        query = query.filter_by(category=category_filter)

    if priority_filter and priority_filter != "All":
        query = query.filter_by(priority=priority_filter)

    if sort_by == "date_asc":
        query = query.order_by(Email.received_date.asc())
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
        )
    else:
        query = query.order_by(Email.received_date.desc())

    pagination = query.paginate(page=page, per_page=12, error_out=False)
    emails = pagination.items

    return render_template(
        "emails/list.html",
        emails=emails,
        pagination=pagination,
        search_query=search_query,
        category_filter=category_filter,
        priority_filter=priority_filter,
        sort_by=sort_by,
        categories=EMAIL_CATEGORIES,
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
                fetch_limit = min(int(request.form.get("fetch_limit", "10")), 25)
            except ValueError:
                fetch_limit = 10

            if not gmail_address or not app_password:
                flash(
                    "Please provide your Gmail address and 16-character Google App Password.",
                    "warning",
                )
                return render_template(
                    "emails/upload.html", categories=EMAIL_CATEGORIES
                )

            try:
                parsed_emails = EmailParser.fetch_from_gmail(
                    gmail_address, app_password, limit=fetch_limit
                )
                if not parsed_emails:
                    flash(
                        "Connected to Gmail successfully, but no emails were found in your INBOX.",
                        "info",
                    )
                    return render_template(
                        "emails/upload.html", categories=EMAIL_CATEGORIES
                    )
            except Exception as err:
                flash(str(err), "danger")
                return render_template(
                    "emails/upload.html", categories=EMAIL_CATEGORIES
                )

        if not parsed_emails:
            flash("No valid emails were found to process.", "danger")
            return render_template("emails/upload.html", categories=EMAIL_CATEGORIES)

        # Process each email through the AI & NLP pipeline
        created_count = 0
        for item in parsed_emails:
            # 1. Classification
            category = ai_engine.classify_email(item["body"], item["subject"])

            # 2. Deadlines
            deadlines = ai_engine.extract_deadlines(item["body"], item["subject"])

            # 3. Priority detection with explainability
            priority, reason = ai_engine.detect_priority(
                item["body"], item["subject"], category, deadlines
            )

            # 4. Action items
            action_items = ai_engine.extract_action_items(item["body"])

            # 5. Summarization (4 formats)
            summary_dict = ai_engine.summarize_email(
                item["body"], item["subject"], item["sender"]
            )

            # Save Email
            email_record = Email(
                user_id=current_user.id,
                sender=item["sender"],
                subject=item["subject"],
                body=item["body"],
                received_date=item.get("received_date", datetime.utcnow()),
                category=category,
                priority=priority,
                priority_reason=reason,
                action_items=json.dumps(action_items),
                deadlines=json.dumps(deadlines),
                processing_status="completed",
            )
            db.session.add(email_record)
            db.session.flush()

            # Save Email Summary
            summary_record = EmailSummary(
                email_id=email_record.id,
                short_summary=summary_dict["short_summary"],
                detailed_summary=summary_dict["detailed_summary"],
                key_points=json.dumps(summary_dict["key_points"]),
                action_items=json.dumps(summary_dict["action_items"]),
                model_used=summary_dict["model_used"],
            )
            db.session.add(summary_record)

            # Auto-create task if enabled and deadlines or action items exist
            settings = current_user.settings
            if (not settings or settings.auto_extract_tasks) and (
                deadlines or action_items
            ):
                task_title = f"{category}: {item['subject'][:80]}"
                due_dt = None
                if deadlines and deadlines[0].get("parsed_date"):
                    try:
                        due_dt = datetime.fromisoformat(deadlines[0]["parsed_date"])
                    except Exception:
                        pass

                task = Task(
                    user_id=current_user.id,
                    email_id=email_record.id,
                    title=task_title,
                    description=f"Action: {action_items[0] if action_items else 'Review instructions.'}\nSummary: {summary_dict['short_summary']}",
                    due_date=due_dt,
                    priority=priority,
                    category=category,
                    status="Pending",
                )
                db.session.add(task)
                db.session.flush()

                # Add to Calendar
                if due_dt:
                    cal_event = CalendarEvent(
                        user_id=current_user.id,
                        task_id=task.id,
                        email_id=email_record.id,
                        title=task.title,
                        start_time=due_dt,
                        category=category,
                        event_type="deadline",
                    )
                    db.session.add(cal_event)

            # Check if this email is placement related
            if category == "Placements":
                req_data = ai_engine.parse_placement_requirements(
                    item["body"], item["subject"]
                )
                due_dt = None
                if deadlines and deadlines[0].get("parsed_date"):
                    try:
                        due_dt = datetime.fromisoformat(deadlines[0]["parsed_date"])
                    except Exception:
                        pass

                placement_req = PlacementRequirement(
                    email_id=email_record.id,
                    company_name=req_data["company_name"],
                    job_role=req_data["job_role"],
                    min_cgpa=req_data["min_cgpa"],
                    eligible_branches=req_data["eligible_branches"],
                    max_backlogs=req_data["max_backlogs"],
                    graduation_years=req_data["graduation_years"],
                    package_details=req_data["package_details"],
                    deadline=due_dt,
                )
                db.session.add(placement_req)

            created_count += 1

        db.session.commit()
        flash(
            f"Successfully analyzed and processed {created_count} email(s) with AI!",
            "success",
        )
        return redirect(url_for("emails.list_emails"))

    return render_template("emails/upload.html", categories=EMAIL_CATEGORIES)


@emails_bp.route("/<int:email_id>")
@login_required
def detail(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()

    # Mark as read
    if not email.is_read:
        email.is_read = True
        db.session.commit()

    summary = email.summaries[0] if email.summaries else None
    action_items = email.get_action_items_list()
    deadlines = email.get_deadlines_list()

    return render_template(
        "emails/detail.html",
        email=email,
        summary=summary,
        action_items=action_items,
        deadlines=deadlines,
        categories=EMAIL_CATEGORIES,
    )


@emails_bp.route("/<int:email_id>/update-category", methods=["POST"])
@login_required
def update_category(email_id):
    email = Email.query.filter_by(id=email_id, user_id=current_user.id).first_or_404()
    new_category = request.form.get("category")
    if new_category in EMAIL_CATEGORIES:
        email.category = new_category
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
    if new_priority in ["Critical", "High", "Medium", "Low"]:
        email.priority = new_priority
        email.priority_reason = f"Manually adjusted to {new_priority} by student."
        for task in email.tasks:
            task.priority = new_priority
        db.session.commit()
        flash(f"Priority adjusted to {new_priority}.", "success")
    return redirect(url_for("emails.detail", email_id=email_id))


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
            import dateparser

            due_dt = dateparser.parse(due_date_str)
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
