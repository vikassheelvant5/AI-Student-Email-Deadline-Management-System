"""
Background Job Engine for long-running email ingestion, IMAP fetches,
semantic email clustering, and embedding backfill with live DB progress updates.
"""

import logging
import threading
from datetime import datetime

from app.models import BackgroundJob, Email, EmailGroup, EmailGroupMember, Notification, db
from app.services.ai_nlp_service import ai_engine
from app.services.email_parser import EmailParser
from app.services.email_pipeline import stage_email_if_new

logger = logging.getLogger(__name__)


class BackgroundJobService:
    """Manages non-blocking background workers with live progress reporting."""

    @staticmethod
    def get_job(job_id: int, user_id: int) -> BackgroundJob | None:
        return BackgroundJob.query.filter_by(id=job_id, user_id=user_id).first()

    @staticmethod
    def get_latest_job(user_id: int, job_types: tuple[str, ...] | None = None) -> BackgroundJob | None:
        q = BackgroundJob.query.filter_by(user_id=user_id)
        if job_types:
            q = q.filter(BackgroundJob.job_type.in_(job_types))
        return q.order_by(BackgroundJob.id.desc()).first()

    @classmethod
    def _spawn(cls, app, job_id: int, fn, *args, run_async: bool = True):
        if not run_async:
            fn(app, job_id, *args)
            return db.session.get(BackgroundJob, job_id)

        def _runner():
            try:
                with app.app_context():
                    fn(app, job_id, *args)
            except Exception as err:
                logger.exception("Unhandled background job failure (job_id=%s)", job_id)
                try:
                    db.session.rollback()
                    job = db.session.get(BackgroundJob, job_id)
                    if job and job.status not in ("completed", "failed"):
                        job.status = "failed"
                        job.stage_text = "Failed"
                        job.error_message = str(err)[:400]
                        job.updated_at = datetime.utcnow()
                        db.session.commit()
                except Exception:
                    pass

        thread = threading.Thread(
            target=_runner, name=f"bg-job-{job_id}", daemon=True
        )
        thread.start()
        return db.session.get(BackgroundJob, job_id)

    @classmethod
    def start_bulk_upload_job(
        cls,
        app,
        user_id: int,
        parsed_emails: list[dict],
        source: str = "file",
        auto_extract: bool = True,
        run_async: bool = True,
    ) -> BackgroundJob:
        job = BackgroundJob(
            user_id=user_id,
            job_type="bulk_upload",
            status="pending",
            total_items=len(parsed_emails),
            processed_items=0,
            stage_text=f"Queued {len(parsed_emails)} email(s) for AI analysis...",
        )
        db.session.add(job)
        db.session.commit()
        return cls._spawn(
            app,
            job.id,
            cls._run_bulk_upload,
            parsed_emails,
            source,
            auto_extract,
            run_async=run_async,
        )

    @staticmethod
    def _run_bulk_upload(
        _app,
        job_id: int,
        parsed_emails: list[dict],
        source: str,
        auto_extract: bool,
    ):
        job = db.session.get(BackgroundJob, job_id)
        if not job:
            return
        job.status = "running"
        job.stage_text = "Analyzing emails with AI pipeline..."
        job.updated_at = datetime.utcnow()
        db.session.commit()

        created_tasks = 0
        processed = 0
        skipped = 0
        batch_size = 10
        try:
            for idx, item in enumerate(parsed_emails, start=1):
                _email_rec, created_new, task_created = stage_email_if_new(
                    user_id=job.user_id,
                    sender=item.get("sender", "admin@college.edu"),
                    subject=item.get("subject", "Notification"),
                    body=item.get("body", ""),
                    received_date=item.get("received_date") or datetime.utcnow(),
                    source=source,
                    auto_extract_tasks=auto_extract,
                    skip_if_already_processed=True,
                )
                if created_new:
                    processed += 1
                else:
                    skipped += 1
                if task_created:
                    created_tasks += 1

                if idx % batch_size == 0 or idx == len(parsed_emails):
                    job.processed_items = processed + skipped
                    job.skipped_items = skipped
                    job.created_tasks = created_tasks
                    job.stage_text = f"Processed {processed} new ({skipped} duplicate skipped) of {job.total_items} email(s)..."
                    job.updated_at = datetime.utcnow()
                    db.session.commit()

            job.status = "completed"
            job.processed_items = processed + skipped
            job.skipped_items = skipped
            job.created_tasks = created_tasks
            job.completed_at = datetime.utcnow()
            job.updated_at = datetime.utcnow()
            job.stage_text = f"Completed: {processed} new, {skipped} duplicate(s) skipped."
            job.result_summary = (
                f"Analyzed {processed} new email(s) ({skipped} duplicate(s) skipped) "
                f"and created {created_tasks} task(s)."
            )
            db.session.add(
                Notification(
                    user_id=job.user_id,
                    title=f"Bulk Import Complete ({processed} emails)",
                    message=job.result_summary,
                    notif_type="system",
                    is_read=False,
                    sent_at=datetime.utcnow(),
                )
            )
            db.session.commit()
        except Exception as err:
            db.session.rollback()
            job = db.session.get(BackgroundJob, job_id)
            if job:
                job.status = "failed"
                job.stage_text = "Import failed"
                job.error_message = str(err)[:400]
                job.updated_at = datetime.utcnow()
                db.session.commit()

    @classmethod
    def start_imap_import_job(
        cls,
        app,
        user_id: int,
        gmail_address: str,
        app_password: str,
        fetch_limit: int = 10,
        auto_extract: bool = True,
        run_async: bool = True,
    ) -> BackgroundJob:
        """Queues IMAP fetch + AI NLP processing without blocking HTTP request."""
        job = BackgroundJob(
            user_id=user_id,
            job_type="imap_import",
            status="pending",
            total_items=fetch_limit,
            processed_items=0,
            stage_text="Connecting to Gmail IMAP over SSL...",
        )
        db.session.add(job)
        db.session.commit()
        return cls._spawn(
            app,
            job.id,
            cls._run_imap_import,
            gmail_address,
            app_password,
            fetch_limit,
            auto_extract,
            run_async=run_async,
        )

    @staticmethod
    def _run_imap_import(
        _app,
        job_id: int,
        gmail_address: str,
        app_password: str,
        fetch_limit: int,
        auto_extract: bool,
    ):
        job = db.session.get(BackgroundJob, job_id)
        if not job:
            return
        job.status = "running"
        job.stage_text = "Fetching messages from Gmail INBOX..."
        job.updated_at = datetime.utcnow()
        db.session.commit()

        try:
            parsed_emails = EmailParser.fetch_from_gmail(
                gmail_address, app_password, limit=fetch_limit
            )
            app_password = ""  # Clear secret from local frame promptly
            if not parsed_emails:
                job.status = "completed"
                job.total_items = 0
                job.processed_items = 0
                job.completed_at = datetime.utcnow()
                job.stage_text = "No new messages found in INBOX."
                job.result_summary = "Connected successfully, 0 messages found."
                db.session.commit()
                return

            job.total_items = len(parsed_emails)
            job.stage_text = f"Analyzing {len(parsed_emails)} IMAP email(s) with AI..."
            db.session.commit()

            created_tasks = 0
            processed = 0
            skipped = 0
            for idx, item in enumerate(parsed_emails, start=1):
                _, created_new, task_created = stage_email_if_new(
                    user_id=job.user_id,
                    sender=item["sender"],
                    subject=item["subject"],
                    body=item["body"],
                    received_date=item.get("received_date", datetime.utcnow()),
                    source="gmail_imap",
                    auto_extract_tasks=auto_extract,
                    skip_if_already_processed=True,
                )
                if created_new:
                    processed += 1
                else:
                    skipped += 1
                if task_created:
                    created_tasks += 1
                if idx % 5 == 0 or idx == len(parsed_emails):
                    job.processed_items = processed + skipped
                    job.skipped_items = skipped
                    job.created_tasks = created_tasks
                    job.stage_text = f"Processed {processed} new ({skipped} skipped) of {job.total_items} IMAP email(s)..."
                    job.updated_at = datetime.utcnow()
                    db.session.commit()

            job.status = "completed"
            job.skipped_items = skipped
            job.completed_at = datetime.utcnow()
            job.stage_text = f"Completed importing {processed} new IMAP email(s) ({skipped} skipped)."
            job.result_summary = (
                f"Imported {processed} email(s) via IMAP ({skipped} duplicate(s) skipped) "
                f"and created {created_tasks} task(s)."
            )
            db.session.add(
                Notification(
                    user_id=job.user_id,
                    title=f"IMAP Fetch Complete ({processed} emails)",
                    message=job.result_summary,
                    notif_type="system",
                    is_read=False,
                    sent_at=datetime.utcnow(),
                )
            )
            db.session.commit()
        except Exception as err:
            db.session.rollback()
            job = db.session.get(BackgroundJob, job_id)
            if job:
                job.status = "failed"
                job.stage_text = "IMAP fetch failed"
                job.error_message = str(err)[:400]
                job.updated_at = datetime.utcnow()
                db.session.commit()

    @classmethod
    def start_auto_group_job(cls, app, user_id: int, run_async: bool = True) -> BackgroundJob:
        total = Email.query.filter_by(user_id=user_id, is_archived=False).count()
        job = BackgroundJob(
            user_id=user_id,
            job_type="auto_group",
            status="pending",
            total_items=total,
            processed_items=0,
            stage_text=f"Queued semantic clustering across {total} email(s)...",
        )
        db.session.add(job)
        db.session.commit()
        return cls._spawn(app, job.id, cls._run_auto_group, run_async=run_async)

    @staticmethod
    def _run_auto_group(_app, job_id: int):
        from sqlalchemy.orm import load_only

        job = db.session.get(BackgroundJob, job_id)
        if not job:
            return
        job.status = "running"
        job.stage_text = "Computing semantic clusters..."
        db.session.commit()

        try:
            user_emails = (
                Email.query.filter_by(user_id=job.user_id, is_archived=False)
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
                .limit(200)
                .all()
            )
            clusters = ai_engine.group_emails(user_emails, db_session=db.session)
            created_groups = 0
            updated_groups = 0
            existing_by_title = {
                g.title: g
                for g in EmailGroup.query.filter_by(user_id=job.user_id).all()
            }
            for c in clusters:
                existing_grp = existing_by_title.get(c["title"])
                if not existing_grp:
                    grp = EmailGroup(
                        user_id=job.user_id,
                        title=c["title"],
                        category=c["category"],
                        description=f"Grouped {len(c['emails'])} related emails via subject, sender, thread ID, and semantic similarity.",
                        summary=c["summary"],
                    )
                    db.session.add(grp)
                    db.session.flush()
                    existing_by_title[c["title"]] = grp
                    db.session.add_all(
                        [
                            EmailGroupMember(group_id=grp.id, email_id=e.id)
                            for e in c["emails"]
                        ]
                    )
                    created_groups += 1
                else:
                    cur_member_ids = {
                        row[0]
                        for row in db.session.query(EmailGroupMember.email_id)
                        .filter_by(group_id=existing_grp.id)
                        .all()
                    }
                    new_members = [
                        EmailGroupMember(group_id=existing_grp.id, email_id=e.id)
                        for e in c["emails"]
                        if e.id not in cur_member_ids
                    ]
                    if new_members:
                        db.session.add_all(new_members)
                        existing_grp.summary = c["summary"]
                        updated_groups += 1

            job.status = "completed"
            job.processed_items = len(user_emails)
            job.created_tasks = created_groups
            job.completed_at = datetime.utcnow()
            job.stage_text = (
                f"Organized {created_groups} new and {updated_groups} updated email group(s)."
            )
            job.result_summary = (
                f"Created {created_groups} and updated {updated_groups} email group(s)."
            )
            db.session.commit()
        except Exception as err:
            db.session.rollback()
            job = db.session.get(BackgroundJob, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(err)[:400]
                db.session.commit()

    @classmethod
    def start_gmail_selective_import_job(
        cls, app, user_id: int, message_ids: list[str], run_async: bool = True
    ) -> BackgroundJob:
        """Runs large checked Gmail selection import in background with live progress."""
        job = BackgroundJob(
            user_id=user_id,
            job_type="gmail_selective",
            status="pending",
            total_items=len(message_ids),
            processed_items=0,
            stage_text=f"Queued {len(message_ids)} Gmail message(s) for AI import...",
        )
        db.session.add(job)
        db.session.commit()
        return cls._spawn(
            app, job.id, cls._run_gmail_selective_import, message_ids, run_async=run_async
        )

    @staticmethod
    def _run_gmail_selective_import(_app, job_id: int, message_ids: list[str]):
        from app.services.gmail_service import GmailService

        job = db.session.get(BackgroundJob, job_id)
        if not job:
            return
        job.status = "running"
        job.stage_text = f"Importing {len(message_ids)} selected Gmail email(s)..."
        db.session.commit()

        try:
            stats = GmailService.import_and_process_emails(job.user_id, message_ids, batch_size=5)
            job.status = "completed"
            job.processed_items = len(message_ids)
            job.created_tasks = stats.get("tasks_created", 0)
            job.skipped_items = stats.get("skipped_count", 0)
            job.completed_at = datetime.utcnow()
            job.stage_text = f"Imported {stats.get('imported_count', 0)} email(s)."
            job.result_summary = (
                f"Imported {stats.get('imported_count', 0)} email(s) "
                f"({stats.get('skipped_count', 0)} skipped) and created "
                f"{stats.get('tasks_created', 0)} task(s)."
            )
            db.session.commit()
        except Exception as err:
            db.session.rollback()
            job = db.session.get(BackgroundJob, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(err)[:400]
                db.session.commit()

    @classmethod
    def start_embedding_backfill_job(
        cls, app, user_id: int | None = None, run_async: bool = True
    ) -> BackgroundJob:
        """Backfills missing Email.embedding_vector & content_hash without duplicating existing hashes."""
        target_uid = user_id or 1
        q = Email.query.filter(Email.embedding_vector.is_(None))
        if user_id is not None:
            q = q.filter(Email.user_id == user_id)
        total_missing = q.count()

        job = BackgroundJob(
            user_id=target_uid,
            job_type="backfill_embeddings",
            status="pending",
            total_items=total_missing,
            processed_items=0,
            stage_text=f"Backfilling {total_missing} missing embedding(s)...",
        )
        db.session.add(job)
        db.session.commit()
        return cls._spawn(
            app, job.id, cls._run_embedding_backfill, user_id, run_async=run_async
        )

    @staticmethod
    def _run_embedding_backfill(_app, job_id: int, scope_user_id: int | None):
        from sqlalchemy.orm import load_only

        job = db.session.get(BackgroundJob, job_id)
        if not job:
            return
        job.status = "running"
        db.session.commit()

        processed = 0
        try:
            while True:
                q = Email.query.filter(Email.embedding_vector.is_(None)).options(
                    load_only(
                        Email.id,
                        Email.user_id,
                        Email.subject,
                        Email.sender,
                        Email.body,
                        Email.content_hash,
                        Email.embedding_vector,
                    )
                )
                if scope_user_id is not None:
                    q = q.filter(Email.user_id == scope_user_id)
                batch = q.limit(25).all()
                if not batch:
                    break
                for email_obj in batch:
                    ai_engine.get_or_compute_email_embedding(
                        email_obj, db_session=db.session
                    )
                    processed += 1
                job.processed_items = processed
                job.stage_text = f"Indexed {processed} of {job.total_items} email embedding(s)..."
                job.updated_at = datetime.utcnow()
                db.session.commit()

            job.status = "completed"
            job.completed_at = datetime.utcnow()
            job.stage_text = f"Indexed {processed} email embedding(s)."
            job.result_summary = f"Successfully cached {processed} semantic embedding(s)."
            db.session.commit()
        except Exception as err:
            db.session.rollback()
            job = db.session.get(BackgroundJob, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(err)[:400]
                db.session.commit()
