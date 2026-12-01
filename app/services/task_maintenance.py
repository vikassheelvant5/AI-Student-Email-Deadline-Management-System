"""Shared lightweight SQL maintenance helpers to avoid ORM N+1 loops on GET routes."""

import re
from datetime import datetime

from app.models import Task, db


def sync_overdue_tasks(user_id: int) -> int:
    """
    Marks past-due active tasks as Overdue using a single indexed SQL UPDATE.
    Commits only if at least one row actually transitioned.
    """
    now = datetime.utcnow()
    updated = Task.query.filter(
        Task.user_id == user_id,
        Task.status.in_(["Pending", "In Progress"]),
        Task.due_date.isnot(None),
        Task.due_date < now,
    ).update({"status": "Overdue"}, synchronize_session=False)
    if updated:
        db.session.commit()
    return updated


def _normalize_title(title: str) -> str:
    """Lowercase, collapse whitespace, truncate to 80 chars for fuzzy dedup."""
    return re.sub(r"\s+", " ", title.lower().strip())[:80]


def is_duplicate_task(user_id: int, title: str, email_id: int | None = None) -> bool:
    """
    Returns True if a task already exists that is equivalent to the proposed one.

    Checks:
    - If email_id given: any existing task linked to that email_id for this user.
    - Otherwise: normalized title match within the user's task list.
    """
    if email_id is not None and Task.query.filter_by(user_id=user_id, email_id=email_id).count() > 0:
        return True

    norm = _normalize_title(title)
    existing = (
        db.session.query(Task.title)
        .filter(Task.user_id == user_id)
        .all()
    )
    for (t_title,) in existing:
        if _normalize_title(t_title) == norm:
            return True
    return False
