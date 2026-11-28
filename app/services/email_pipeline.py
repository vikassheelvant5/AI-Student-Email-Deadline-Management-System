"""
Shared AI Email Processing Pipeline.
Processes normalized email payloads through NLP classification, deadline/action
extraction, summarization, and automated Task / Calendar / Placement persistence.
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

logger = logging.getLogger(__name__)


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
):
    """
    Runs an email through the full AI pipeline and adds Email, EmailSummary, Task,
    CalendarEvent, and PlacementRequirement records to the current DB session.
    Returns (email_record, task_created_bool).
    """
    clean_subject = (subject or "No Subject").strip()[:300]
    clean_sender = (sender or "unknown@college.edu").strip()[:150]
    clean_body = (body or "").strip() or "No message content."
    rec_dt = received_date or datetime.utcnow()

    # Run AI pipeline
    category = ai_engine.classify_email(clean_body, clean_subject)
    deadlines = ai_engine.extract_deadlines(clean_body, clean_subject)
    priority, reason = ai_engine.detect_priority(
        clean_body, clean_subject, category, deadlines
    )
    action_items = ai_engine.extract_action_items(clean_body)
    summary_dict = ai_engine.summarize_email(clean_body, clean_subject, clean_sender)

    email_record = Email(
        user_id=user_id,
        sender=clean_sender,
        sender_name=sender_name[:120] if sender_name else None,
        subject=clean_subject,
        body=clean_body,
        received_date=rec_dt,
        category=category,
        priority=priority,
        priority_reason=reason,
        action_items=json.dumps(action_items),
        deadlines=json.dumps(deadlines),
        processing_status="completed",
        source=source,
        gmail_message_id=gmail_message_id,
        gmail_thread_id=gmail_thread_id,
        gmail_labels=json.dumps(gmail_labels) if gmail_labels is not None else None,
    )
    db.session.add(email_record)
    db.session.flush()

    summary_record = EmailSummary(
        email_id=email_record.id,
        short_summary=summary_dict["short_summary"],
        detailed_summary=summary_dict["detailed_summary"],
        key_points=json.dumps(summary_dict["key_points"]),
        action_items=json.dumps(summary_dict["action_items"]),
        model_used=summary_dict["model_used"],
    )
    db.session.add(summary_record)

    if auto_extract_tasks is None:
        settings = UserSettings.query.filter_by(user_id=user_id).first()
        auto_extract_tasks = (not settings) or bool(settings.auto_extract_tasks)

    task_created = False
    if auto_extract_tasks and (deadlines or action_items):
        due_dt = _parse_first_deadline(deadlines)
        prefix = task_prefix or "Action"
        action_txt = (
            action_items[0] if action_items else "Review important instructions."
        )
        task = Task(
            user_id=user_id,
            email_id=email_record.id,
            title=f"{prefix}: {clean_subject[:75]}",
            description=f"{action_txt}\n{summary_dict['short_summary']}",
            due_date=due_dt,
            priority=priority,
            category=category,
            status="Pending",
        )
        db.session.add(task)
        db.session.flush()
        task_created = True

        if due_dt:
            cal_event = CalendarEvent(
                user_id=user_id,
                task_id=task.id,
                email_id=email_record.id,
                title=task.title,
                start_time=due_dt,
                category=category,
                event_type="deadline",
            )
            db.session.add(cal_event)

    if category == "Placements":
        req_data = ai_engine.parse_placement_requirements(clean_body, clean_subject)
        p_due_dt = _parse_first_deadline(deadlines)
        placement_req = PlacementRequirement(
            email_id=email_record.id,
            company_name=req_data["company_name"],
            job_role=req_data["job_role"],
            min_cgpa=req_data["min_cgpa"],
            eligible_branches=req_data["eligible_branches"],
            max_backlogs=req_data["max_backlogs"],
            graduation_years=req_data["graduation_years"],
            package_details=req_data["package_details"],
            deadline=p_due_dt,
        )
        db.session.add(placement_req)

    return email_record, task_created


def _parse_first_deadline(deadlines):
    """Safely extracts a datetime from the first parsed deadline entry."""
    if not deadlines:
        return None
    p_date = deadlines[0].get("parsed_date")
    if isinstance(p_date, str):
        try:
            return datetime.fromisoformat(p_date)
        except (ValueError, TypeError):
            return None
    return None
