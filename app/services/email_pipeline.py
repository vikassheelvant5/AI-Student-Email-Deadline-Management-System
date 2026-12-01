"""
Shared AI Email Processing Pipeline.
Processes normalized email payloads through all 10 AI/NLP extractors, stores
grounded insights & summaries in the database, creates linked tasks/calendar events,
and prevents repeated processing or duplicate imports of already-analyzed emails.
"""

import json
import logging
from datetime import datetime

from app.models import (
    CalendarEvent,
    Email,
    EmailSummary,
    PlacementRequirement,
    Task,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.cache_service import app_cache
from app.services.task_maintenance import is_duplicate_task

logger = logging.getLogger(__name__)


def _find_existing_processed_email(
    user_id: int, content_hash: str, gmail_message_id: str | None = None
) -> Email | None:
    """Returns existing processed Email for the user if already analyzed/imported."""
    if gmail_message_id:
        existing_gm = Email.query.filter_by(
            user_id=user_id, gmail_message_id=gmail_message_id
        ).first()
        if existing_gm:
            return existing_gm
    return (
        Email.query.filter(
            Email.user_id == user_id,
            Email.content_hash == content_hash,
            Email.processing_status == "completed",
            Email.ai_processed_at.isnot(None),
        )
        .order_by(Email.id.desc())
        .first()
    )


def _lookup_or_compute_embedding(
    clean_subject: str, clean_sender: str, clean_body: str, c_hash: str
) -> str:
    """Reuses cached/DB embedding payload via content_hash before serializing."""
    cached_emb = app_cache.embedding_hash_cache.get(("emb", c_hash))
    if isinstance(cached_emb, tuple) and len(cached_emb) == 2:
        return cached_emb[0]

    existing_row = (
        db.session.query(Email.embedding_vector)
        .filter(
            Email.content_hash == c_hash,
            Email.embedding_vector.isnot(None),
        )
        .first()
    )
    if existing_row and existing_row[0]:
        embedding_payload = existing_row[0]
        vec = ai_engine.deserialize_embedding(embedding_payload, expected_hash=c_hash)
        if vec is not None:
            app_cache.embedding_hash_cache.set(("emb", c_hash), (embedding_payload, vec))
        return embedding_payload

    _, embedding_payload = ai_engine.serialize_embedding(
        clean_subject, clean_sender, clean_body, content_hash=c_hash
    )
    vec = ai_engine.deserialize_embedding(embedding_payload, expected_hash=c_hash)
    if vec is not None:
        app_cache.embedding_hash_cache.set(("emb", c_hash), (embedding_payload, vec))
    return embedding_payload


def _persist_analysis_artifacts(
    email_record: Email,
    analysis: dict,
    auto_extract_tasks: bool | None,
    task_prefix: str | None,
) -> bool:
    """
    Applies AI outputs onto Email (never modifying original sender/subject/body/received_date)
    and stages EmailSummary, linked Task, CalendarEvent, and PlacementRequirement rows.
    """
    deadlines = analysis["deadlines"]
    for d in deadlines:
        d["email_id"] = email_record.id
    insights = analysis["ai_insights"]
    for imp_d in insights.get("important_dates") or []:
        imp_d["email_id"] = email_record.id

    email_record.category = analysis["category"]
    email_record.priority = analysis["priority"]
    email_record.priority_reason = analysis["priority_reason"]
    email_record.action_items = json.dumps(analysis["action_items"])
    email_record.deadlines = json.dumps(deadlines)
    email_record.response_required = bool(analysis["response_required"])
    email_record.response_reason = analysis["response_reason"]
    email_record.ai_insights = json.dumps(insights)
    email_record.processing_status = "completed"
    email_record.ai_processed_at = datetime.utcnow()

    summary_dict = analysis["summary"]
    existing_sum = EmailSummary.query.filter_by(email_id=email_record.id).first()
    if existing_sum:
        existing_sum.short_summary = summary_dict["short_summary"]
        existing_sum.detailed_summary = summary_dict["detailed_summary"]
        existing_sum.key_points = json.dumps(summary_dict["key_points"])
        existing_sum.action_items = json.dumps(summary_dict["action_items"])
        existing_sum.model_used = summary_dict["model_used"]
    else:
        db.session.add(
            EmailSummary(
                email_id=email_record.id,
                short_summary=summary_dict["short_summary"],
                detailed_summary=summary_dict["detailed_summary"],
                key_points=json.dumps(summary_dict["key_points"]),
                action_items=json.dumps(summary_dict["action_items"]),
                model_used=summary_dict["model_used"],
            )
        )

    if auto_extract_tasks is None:
        settings = UserSettings.query.filter_by(user_id=email_record.user_id).first()
        auto_extract_tasks = (not settings) or bool(settings.auto_extract_tasks)

    task_created = False
    created_task_id = None
    action_items = analysis["action_items"]
    due_dt = _parse_first_deadline(deadlines)

    def _infer_event_type(deadline_item: dict | None) -> str:
        cat_lc = (analysis.get("category") or "").lower()
        d_type = ((deadline_item or {}).get("type") or "").lower()
        subj_lc = (email_record.subject or "").lower()
        if cat_lc == "examinations" or "exam" in d_type or "exam" in subj_lc:
            return "exam"
        if "registration" in d_type or "register" in subj_lc or "registration" in subj_lc:
            return "registration"
        if cat_lc in ("placements", "internships") or "interview" in d_type:
            return "interview"
        return "deadline"

    if auto_extract_tasks and (deadlines or action_items or analysis["response_required"]):
        raw_title = analysis["task_title"]
        task_title = (
            f"{task_prefix}: {email_record.subject[:75]}"
            if task_prefix
            else raw_title[:120]
        )
        if not is_duplicate_task(
            email_record.user_id, task_title, email_id=email_record.id
        ):
            action_txt = (
                action_items[0]
                if action_items
                else (
                    analysis["response_reason"]
                    if analysis["response_required"]
                    else "Review email details."
                )
            )
            task = Task(
                user_id=email_record.user_id,
                email_id=email_record.id,
                title=task_title,
                description=f"{action_txt}\n{summary_dict['short_summary']}",
                due_date=due_dt,
                priority=analysis["priority"],
                category=analysis["category"],
                status="Pending",
            )
            db.session.add(task)
            db.session.flush()
            task_created = True
            created_task_id = task.id

    # Always stage extracted calendar deadlines (even if auto_extract_tasks is False),
    # while preventing duplicate CalendarEvent rows for the same user/email/time.
    if deadlines:
        existing_cal_times = {
            ev.start_time.isoformat()
            for ev in CalendarEvent.query.filter_by(
                user_id=email_record.user_id, email_id=email_record.id
            ).all()
            if ev.start_time
        }
        seen_cal_times = set(existing_cal_times)
        for idx, d in enumerate(deadlines[:4]):
            dt_val = _parse_deadline_dt(d)
            if not dt_val or dt_val.isoformat() in seen_cal_times:
                continue
            seen_cal_times.add(dt_val.isoformat())
            ev_title = (
                analysis["task_title"][:120]
                if idx == 0
                else f"{d.get('type', 'Important Date')}: {email_record.subject[:65]}"
            )
            db.session.add(
                CalendarEvent(
                    user_id=email_record.user_id,
                    task_id=created_task_id if idx == 0 else None,
                    email_id=email_record.id,
                    title=ev_title,
                    start_time=dt_val,
                    category=analysis["category"],
                    event_type=_infer_event_type(d),
                )
            )

    if analysis["category"] in ("Placements", "Internships"):
        req_data = ai_engine.parse_placement_requirements(
            email_record.body, email_record.subject
        )
        has_structured = any(
            req_data.get(k) is not None
            for k in ("company_name", "job_role", "min_cgpa", "eligible_branches", "package_details")
        )
        if analysis["category"] == "Placements" or has_structured:
            existing_req = PlacementRequirement.query.filter_by(
                email_id=email_record.id
            ).first()
            p_due_dt = _parse_first_deadline(deadlines)
            if not existing_req:
                db.session.add(
                    PlacementRequirement(
                        email_id=email_record.id,
                        company_name=req_data.get("company_name")
                        or email_record.subject[:120],
                        job_role=req_data.get("job_role"),
                        min_cgpa=req_data.get("min_cgpa"),
                        eligible_branches=req_data.get("eligible_branches"),
                        max_backlogs=req_data.get("max_backlogs"),
                        graduation_years=req_data.get("graduation_years"),
                        eligible_semesters=req_data.get("eligible_semesters"),
                        package_details=req_data.get("package_details"),
                        deadline=p_due_dt,
                    )
                )

    return task_created


def stage_email_if_new(
    user_id: int,
    sender: str,
    subject: str,
    body: str,
    received_date: datetime | None = None,
    sender_name: str | None = None,
    source: str = "manual",
    gmail_message_id: str | None = None,
    gmail_thread_id: str | None = None,
    gmail_labels: list[str] | None = None,
    auto_extract_tasks: bool | None = None,
    task_prefix: str | None = None,
    skip_if_already_processed: bool = True,
):
    """
    Runs email ingestion & AI analysis while optionally skipping duplicate/already-processed
    messages for the same user.
    Returns (email_record, created_new_bool, task_created_bool).
    """
    clean_subject = (subject or "No Subject").strip()[:300]
    clean_sender = (sender or "unknown@college.edu").strip()[:150]
    clean_body = (body or "").strip() or "No message content."
    rec_dt = received_date or datetime.utcnow()

    c_hash = ai_engine.compute_content_hash(clean_subject, clean_sender, clean_body)
    if skip_if_already_processed:
        existing = _find_existing_processed_email(
            user_id, c_hash, gmail_message_id=gmail_message_id
        )
        if existing is not None:
            return existing, False, False

    embedding_payload = _lookup_or_compute_embedding(
        clean_subject, clean_sender, clean_body, c_hash
    )
    analysis = ai_engine.analyze_email(
        clean_body, clean_subject, sender=clean_sender
    )

    email_record = Email(
        user_id=user_id,
        sender=clean_sender,
        sender_name=sender_name[:120] if sender_name else None,
        subject=clean_subject,
        body=clean_body,
        received_date=rec_dt,
        content_hash=c_hash,
        embedding_vector=embedding_payload,
        processing_status="pending",
        source=source,
        gmail_message_id=gmail_message_id,
        gmail_thread_id=gmail_thread_id,
        gmail_labels=json.dumps(gmail_labels) if gmail_labels is not None else None,
        ai_edited_by_user=False,
    )
    db.session.add(email_record)
    db.session.flush()

    task_created = _persist_analysis_artifacts(
        email_record, analysis, auto_extract_tasks, task_prefix
    )
    return email_record, True, task_created


def process_and_stage_email(
    user_id: int,
    sender: str,
    subject: str,
    body: str,
    received_date: datetime | None = None,
    sender_name: str | None = None,
    source: str = "manual",
    gmail_message_id: str | None = None,
    gmail_thread_id: str | None = None,
    gmail_labels: list[str] | None = None,
    auto_extract_tasks: bool | None = None,
    task_prefix: str | None = None,
    skip_if_already_processed: bool = False,
):
    """Backward-compatible wrapper returning (email_record, task_created_bool)."""
    email_record, _created_new, task_created = stage_email_if_new(
        user_id=user_id,
        sender=sender,
        subject=subject,
        body=body,
        received_date=received_date,
        sender_name=sender_name,
        source=source,
        gmail_message_id=gmail_message_id,
        gmail_thread_id=gmail_thread_id,
        gmail_labels=gmail_labels,
        auto_extract_tasks=auto_extract_tasks,
        task_prefix=task_prefix,
        skip_if_already_processed=skip_if_already_processed,
    )
    return email_record, task_created


def analyze_existing_email(
    email_record: Email, force: bool = False, auto_extract_tasks: bool | None = None
) -> bool:
    """
    Safely runs AI analysis on an already-stored Email once without overwriting manual
    user edits or re-processing unchanged emails repeatedly.
    Returns True if newly processed, False if skipped.
    """
    if email_record.ai_edited_by_user and not force:
        return False
    c_hash = ai_engine.compute_content_hash(
        email_record.subject, email_record.sender, email_record.body
    )
    if (
        not force
        and email_record.processing_status == "completed"
        and email_record.ai_processed_at is not None
        and email_record.content_hash == c_hash
    ):
        return False

    email_record.content_hash = c_hash
    if not email_record.embedding_vector:
        email_record.embedding_vector = _lookup_or_compute_embedding(
            email_record.subject, email_record.sender, email_record.body, c_hash
        )
    analysis = ai_engine.analyze_email(
        email_record.body, email_record.subject, sender=email_record.sender
    )
    _persist_analysis_artifacts(
        email_record, analysis, auto_extract_tasks=auto_extract_tasks, task_prefix=None
    )
    return True


def _parse_deadline_dt(deadline_item):
    """Safely extracts a naive UTC datetime from a deadline entry."""
    if not deadline_item:
        return None
    p_date = deadline_item.get("parsed_date")
    if isinstance(p_date, str):
        try:
            return datetime.fromisoformat(p_date)
        except (ValueError, TypeError):
            return None
    return None


def _parse_first_deadline(deadlines):
    """Safely extracts a datetime from the first parsed deadline entry."""
    if not deadlines:
        return None
    return _parse_deadline_dt(deadlines[0])
