import base64
import email.utils
import json
import logging
import os
import random
import re
import threading
import time
from datetime import datetime, timezone
from email.header import decode_header

import dateparser
import requests
from flask import current_app
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from sqlalchemy.exc import IntegrityError

from app.models import (
    Email,
    EmailGroup,
    EmailGroupMember,
    GmailConnection,
    GmailSyncJob,
    Notification,
    UserSettings,
    db,
)
from app.services.ai_nlp_service import ai_engine
from app.services.crypto_service import TokenCipher
from app.services.email_pipeline import process_and_stage_email

logger = logging.getLogger(__name__)

# Development: Allow HTTP for local testing if not in production
if os.environ.get("FLASK_ENV") != "production":
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"

# Registry of live background worker threads keyed by GmailSyncJob.id
_sync_lock = threading.Lock()
_active_sync_threads: dict[int, threading.Thread] = {}


class GmailService:
    """Service class for Google OAuth 2.0, encrypted token storage, and resumable Gmail API sync."""

    REQUIRED_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

    @staticmethod
    def is_configured():
        """Checks if Google OAuth credentials are provided via env or JSON file."""
        client_id = current_app.config.get("GOOGLE_CLIENT_ID")
        client_secret = current_app.config.get("GOOGLE_CLIENT_SECRET")
        json_file = current_app.config.get("GOOGLE_CLIENT_SECRETS_FILE")

        if (
            client_id
            and client_secret
            and "your_google_client_id" not in client_id
            and "your_google_client_secret" not in client_secret
        ):
            return True
        return bool(json_file and os.path.exists(json_file))

    @classmethod
    def get_flow(cls, redirect_uri=None, state=None):
        """Builds a Google OAuth Flow object."""
        scopes = current_app.config.get(
            "GMAIL_SCOPES",
            [
                cls.REQUIRED_GMAIL_SCOPE,
                "https://www.googleapis.com/auth/userinfo.email",
                "openid",
            ],
        )
        json_file = current_app.config.get("GOOGLE_CLIENT_SECRETS_FILE")

        if json_file and os.path.exists(json_file):
            flow = Flow.from_client_secrets_file(json_file, scopes=scopes, state=state)
        else:
            client_id = current_app.config.get("GOOGLE_CLIENT_ID", "")
            client_secret = current_app.config.get("GOOGLE_CLIENT_SECRET", "")
            if not client_id or not client_secret:
                raise ValueError(
                    "Google OAuth credentials missing. Set GOOGLE_CLIENT_ID and "
                    "GOOGLE_CLIENT_SECRET in .env or provide client_secret.json."
                )

            client_config = {
                "web": {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [
                        redirect_uri or current_app.config.get("GOOGLE_REDIRECT_URI")
                    ],
                }
            }
            flow = Flow.from_client_config(client_config, scopes=scopes, state=state)

        flow.redirect_uri = redirect_uri or current_app.config.get(
            "GOOGLE_REDIRECT_URI"
        )
        return flow

    @classmethod
    def get_authorization_url(cls, redirect_uri=None, login_hint=None):
        """
        Generates Google OAuth consent screen URL for Gmail read-only access
        and CSRF state token (strictly separate from Supabase Auth login).
        """
        flow = cls.get_flow(redirect_uri=redirect_uri)
        kwargs = {
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
        }
        if login_hint:
            kwargs["login_hint"] = login_hint
        auth_url, state = flow.authorization_url(**kwargs)
        return auth_url, state

    @classmethod
    def exchange_code_for_credentials(
        cls, authorization_response_url, state, redirect_uri=None
    ):
        """Exchanges callback authorization code for OAuth tokens and fetches profile info."""
        flow = cls.get_flow(redirect_uri=redirect_uri, state=state)
        flow.fetch_token(authorization_response=authorization_response_url)
        credentials = flow.credentials

        # Confirm gmail.readonly scope was actually granted on Google's consent screen
        granted = set(credentials.scopes or [])
        if granted and cls.REQUIRED_GMAIL_SCOPE not in granted:
            raise ValueError(
                "Gmail read-only permission was not granted. Please authorize read-only Gmail access."
            )

        # Fetch authorized Gmail address
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        profile = cls._execute_with_backoff(service.users().getProfile(userId="me"))
        email_address = profile.get("emailAddress", "")
        history_id = str(profile.get("historyId", ""))

        return credentials, email_address, history_id

    @staticmethod
    def save_connection(user_id, credentials, email_address, history_id=None):
        """Persists or updates encrypted Gmail OAuth tokens in the backend database."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            conn = GmailConnection(user_id=user_id, email_address=email_address)
            db.session.add(conn)

        conn.email_address = email_address
        conn.token_uri = credentials.token_uri
        conn.client_id = credentials.client_id
        conn.scopes = json.dumps(list(credentials.scopes or []))
        conn.expiry = credentials.expiry

        # Preserve prior encrypted refresh token if Google omits it on re-consent
        encrypted_access = TokenCipher.encrypt_token(credentials.token)
        conn.access_token = encrypted_access
        if credentials.refresh_token:
            conn.refresh_token = TokenCipher.encrypt_token(credentials.refresh_token)
        if credentials.client_secret:
            conn.client_secret = TokenCipher.encrypt_token(credentials.client_secret)

        if history_id and not conn.history_id:
            conn.history_id = history_id
        conn.updated_at = datetime.utcnow()

        db.session.commit()
        return conn

    @staticmethod
    def get_valid_credentials(user_id):
        """Returns valid Google credentials, auto-refreshing and re-encrypting if expired."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            return None

        creds = conn.to_credentials()
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                conn.access_token = TokenCipher.encrypt_token(creds.token)
                conn.expiry = creds.expiry
                conn.updated_at = datetime.utcnow()
                db.session.commit()
            except Exception as err:
                logger.warning("Token refresh failed for user %s: %s", user_id, err)
                db.session.delete(conn)
                db.session.commit()
                return None

        return creds

    @classmethod
    def _execute_with_backoff(cls, api_call, max_retries=4):
        """Executes a Google API request with exponential backoff on rate limits / 5xx errors."""
        for attempt in range(max_retries + 1):
            try:
                return api_call.execute()
            except HttpError as err:
                status = getattr(err.resp, "status", None)
                reason = str(getattr(err, "reason", "") or "")
                is_rate_limit = status == 429 or (
                    status == 403
                    and any(
                        token in reason.lower()
                        for token in ("ratelimit", "quota", "backend")
                    )
                )
                is_server_err = status in (500, 502, 503, 504)
                if (is_rate_limit or is_server_err) and attempt < max_retries:
                    delay = (0.8 * (2**attempt)) + random.uniform(0.05, 0.35)
                    logger.warning(
                        "Gmail API transient HTTP %s (attempt %s/%s). Retrying in %.2fs.",
                        status,
                        attempt + 1,
                        max_retries,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise

    @classmethod
    def _get_label_map(cls, service):
        """Fetches user's Gmail label ID -> display name mapping (Inbox, Sent, Custom)."""
        label_map = {}
        try:
            res = cls._execute_with_backoff(service.users().labels().list(userId="me"))
            for lbl in res.get("labels", []):
                lbl_id = lbl.get("id")
                lbl_name = lbl.get("name", lbl_id)
                if lbl_id:
                    label_map[lbl_id] = lbl_name
        except Exception as err:
            logger.debug("Could not fetch Gmail label list: %s", err)
        return label_map

    @classmethod
    def list_messages(
        cls, user_id, max_results=20, page_token=None, query=None, preset="all"
    ):
        """
        Lists Gmail messages across Inbox, Sent, Archived, and normal labels
        with metadata, folder/label tags, and deduplication status.
        """
        creds = cls.get_valid_credentials(user_id)
        if not creds:
            raise ValueError("Gmail account is not connected or token expired.")

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        label_map = cls._get_label_map(service)

        # Build Gmail search query covering requested folders while excluding drafts/spam/trash
        q_parts = []
        if preset == "inbox":
            q_parts.append("in:inbox")
        elif preset == "sent":
            q_parts.append("in:sent")
        elif preset == "archived":
            q_parts.append("-in:inbox -in:sent -in:drafts")
        elif preset == "unread":
            q_parts.append("is:unread -in:drafts")
        elif preset == "academic":
            q_parts.append(
                "(college OR university OR assignment OR exam OR placement OR deadline) -in:drafts"
            )
        else:
            q_parts.append("-in:drafts")

        if query:
            q_parts.append(query)

        params = {
            "userId": "me",
            "maxResults": min(max(max_results, 5), 100),
            "includeSpamTrash": False,
            "q": " ".join(q_parts).strip(),
        }
        if page_token:
            params["pageToken"] = page_token

        try:
            res = cls._execute_with_backoff(service.users().messages().list(**params))
        except HttpError as err:
            logger.error("Gmail API list error: %s", err)
            raise ValueError(f"Gmail API error: {err.reason}") from err

        raw_messages = res.get("messages", [])
        next_page_token = res.get("nextPageToken")
        result_size_estimate = res.get("resultSizeEstimate", len(raw_messages))

        existing_ids = set()
        if raw_messages:
            msg_ids = [m["id"] for m in raw_messages]
            existing_records = (
                Email.query.filter(
                    Email.user_id == user_id,
                    Email.gmail_message_id.in_(msg_ids),
                )
                .with_entities(Email.gmail_message_id)
                .all()
            )
            existing_ids = {r[0] for r in existing_records if r[0]}

        messages = []
        for m in raw_messages:
            m_id = m["id"]
            try:
                meta = cls._execute_with_backoff(
                    service.users()
                    .messages()
                    .get(
                        userId="me",
                        id=m_id,
                        format="metadata",
                        metadataHeaders=["Subject", "From", "Date"],
                    )
                )
            except Exception as err:
                logger.debug("Failed to fetch message metadata %s: %s", m_id, err)
                continue

            headers = {
                h["name"].lower(): h["value"]
                for h in meta.get("payload", {}).get("headers", [])
            }
            label_ids = meta.get("labelIds", []) or []
            normalized_labels = cls._normalize_labels(label_ids, label_map)
            folder = cls._infer_folder(label_ids)

            subject = cls._decode_header(headers.get("subject", "No Subject"))
            sender = cls._decode_header(headers.get("from", "Unknown Sender"))
            date_str = headers.get("date", "")
            received_dt = cls._parse_email_date(date_str)

            messages.append(
                {
                    "id": m_id,
                    "thread_id": m.get("threadId"),
                    "subject": subject,
                    "sender": sender,
                    "date": received_dt.strftime("%b %d, %Y %I:%M %p")
                    if received_dt
                    else date_str,
                    "snippet": meta.get("snippet", ""),
                    "labels": normalized_labels,
                    "folder": folder,
                    "already_imported": m_id in existing_ids,
                }
            )

        return {
            "messages": messages,
            "next_page_token": next_page_token,
            "result_size_estimate": result_size_estimate,
        }

    @classmethod
    def fetch_full_message(cls, creds, message_id, service=None, label_map=None):
        """Fetches and decodes full message content, subject, sender, date, and labels."""
        if service is None:
            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        msg_obj = cls._execute_with_backoff(
            service.users().messages().get(userId="me", id=message_id, format="full")
        )

        label_ids = msg_obj.get("labelIds", []) or []
        payload = msg_obj.get("payload", {})
        headers = {
            h["name"].lower(): h["value"] for h in payload.get("headers", [])
        }

        subject = cls._decode_header(headers.get("subject", "No Subject"))
        sender_raw = cls._decode_header(headers.get("from", "unknown@college.edu"))
        sender_name, sender_email = email.utils.parseaddr(sender_raw)
        sender_display = sender_raw.strip() if sender_raw.strip() else sender_email

        date_str = headers.get("date", "")
        received_date = cls._parse_email_date(date_str) or datetime.utcnow()

        body = cls._extract_body(payload)
        if not body.strip():
            body = msg_obj.get("snippet", "No message body found.")

        normalized_labels = cls._normalize_labels(label_ids, label_map or {})

        return {
            "gmail_message_id": message_id,
            "gmail_thread_id": msg_obj.get("threadId"),
            "label_ids": label_ids,
            "gmail_labels": normalized_labels,
            "subject": subject.strip(),
            "sender": sender_display,
            "sender_name": sender_name.strip() if sender_name else None,
            "body": body.strip(),
            "received_date": received_date,
        }

    @classmethod
    def import_and_process_emails(cls, user_id, message_ids, batch_size=10):
        """
        Selectively fetches checked Gmail messages and processes them through
        the full AI pipeline with duplicate detection and semantic grouping.
        """
        creds = cls.get_valid_credentials(user_id)
        if not creds:
            raise ValueError("Gmail account is not connected.")

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        label_map = cls._get_label_map(service)

        settings = UserSettings.query.filter_by(user_id=user_id).first()
        auto_extract = (not settings) or bool(settings.auto_extract_tasks)

        # Bulk pre-check for duplicates scoped to this user
        existing_ids = set()
        if message_ids:
            existing_rows = (
                Email.query.filter(
                    Email.user_id == user_id,
                    Email.gmail_message_id.in_(message_ids),
                )
                .with_entities(Email.gmail_message_id)
                .all()
            )
            existing_ids = {r[0] for r in existing_rows if r[0]}

        imported_count = 0
        skipped_count = 0
        tasks_created = 0
        imported_email_objects = []

        for idx, m_id in enumerate(message_ids, start=1):
            if m_id in existing_ids:
                skipped_count += 1
                continue

            status, email_rec, t_created = cls._fetch_and_save_single_message(
                user_id=user_id,
                creds=creds,
                service=service,
                message_id=m_id,
                label_map=label_map,
                auto_extract=auto_extract,
            )
            if status == "imported" and email_rec:
                imported_count += 1
                if t_created:
                    tasks_created += 1
                imported_email_objects.append(email_rec)
                existing_ids.add(m_id)
                if idx % batch_size == 0:
                    db.session.commit()
            elif status == "skipped":
                skipped_count += 1

        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if conn:
            conn.last_sync_at = datetime.utcnow()

        db.session.commit()

        cls._group_imported_emails(user_id, imported_email_objects)

        return {
            "imported_count": imported_count,
            "skipped_count": skipped_count,
            "tasks_created": tasks_created,
        }

    # -----------------------------------------------------------------
    # Resumable Background Full & Incremental Sync Engine
    # -----------------------------------------------------------------
    @classmethod
    def get_latest_sync_job(cls, user_id):
        """
        Returns the user's latest GmailSyncJob, recovering any orphaned 'running'
        job left behind by a server restart as 'paused' so it can be resumed.
        """
        job = (
            GmailSyncJob.query.filter_by(user_id=user_id)
            .order_by(GmailSyncJob.id.desc())
            .first()
        )
        if not job:
            return None

        if job.status in ("running", "pending"):
            with _sync_lock:
                thread = _active_sync_threads.get(job.id)
                is_alive = bool(thread and thread.is_alive())
            if not is_alive:
                job.status = "paused"
                job.error_message = (
                    "Previous sync was interrupted (e.g., server restart). "
                    "Click Resume to continue from checkpoint."
                )
                db.session.commit()

        return job

    @classmethod
    def start_sync_job(
        cls, app, user_id, sync_mode="full", query_filter=None, run_async=True
    ):
        """
        Starts a resumable full-mailbox or incremental Gmail sync job.
        Supports Inbox, Sent, Archived, and all normal labels via full pagination.
        """
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            raise ValueError("Gmail account is not connected.")

        # Check if a live sync is already running for this user
        latest = cls.get_latest_sync_job(user_id)
        if latest and latest.status in ("running", "pending"):
            return latest

        job = GmailSyncJob(
            user_id=user_id,
            status="pending",
            sync_mode=sync_mode,
            query_filter=query_filter,
        )
        db.session.add(job)
        db.session.commit()

        return cls._launch_job_worker(app, job, run_async=run_async)

    @classmethod
    def resume_sync_job(cls, app, user_id, job_id=None, run_async=True):
        """Resumes a paused or failed GmailSyncJob from its saved next_page_token."""
        if job_id:
            job = GmailSyncJob.query.filter_by(id=job_id, user_id=user_id).first()
        else:
            job = (
                GmailSyncJob.query.filter(
                    GmailSyncJob.user_id == user_id,
                    GmailSyncJob.status.in_(["paused", "failed"]),
                )
                .order_by(GmailSyncJob.id.desc())
                .first()
            )

        if not job:
            raise ValueError("No paused or interrupted sync job found to resume.")

        if job.status == "completed":
            return job

        job.status = "pending"
        job.error_message = None
        job.updated_at = datetime.utcnow()
        db.session.commit()

        return cls._launch_job_worker(app, job, run_async=run_async)

    @staticmethod
    def pause_sync_job(user_id):
        """Signals any active sync job for this user to pause cleanly at next checkpoint."""
        job = (
            GmailSyncJob.query.filter(
                GmailSyncJob.user_id == user_id,
                GmailSyncJob.status.in_(["running", "pending"]),
            )
            .order_by(GmailSyncJob.id.desc())
            .first()
        )
        if not job:
            return None
        job.status = "paused"
        job.updated_at = datetime.utcnow()
        db.session.commit()
        return job

    @staticmethod
    def cancel_sync_job(user_id):
        """Cancels any running or paused sync job for this user."""
        job = (
            GmailSyncJob.query.filter(
                GmailSyncJob.user_id == user_id,
                GmailSyncJob.status.in_(["running", "pending", "paused"]),
            )
            .order_by(GmailSyncJob.id.desc())
            .first()
        )
        if not job:
            return None
        job.status = "cancelled"
        job.next_page_token = None
        job.updated_at = datetime.utcnow()
        db.session.commit()
        return job

    @classmethod
    def _launch_job_worker(cls, app, job, run_async=True):
        """Executes job synchronously (testing) or in a background worker thread."""
        if not run_async:
            cls.execute_sync_job(job.id)
            return db.session.get(GmailSyncJob, job.id)

        job_id = job.id
        thread = threading.Thread(
            target=cls._worker_thread_target,
            args=(app, job_id),
            name=f"gmail-sync-{job.user_id}-{job_id}",
            daemon=True,
        )
        with _sync_lock:
            _active_sync_threads[job_id] = thread
        thread.start()
        return job

    @classmethod
    def _worker_thread_target(cls, app, job_id):
        """Background thread entrypoint establishing Flask app_context."""
        try:
            with app.app_context():
                cls.execute_sync_job(job_id)
        except Exception:
            logger.exception("Unhandled exception in Gmail sync thread for job %s", job_id)
        finally:
            with _sync_lock:
                _active_sync_threads.pop(job_id, None)

    @classmethod
    def execute_sync_job(cls, job_id):
        """
        Core resumable sync execution engine.
        Supports:
        1. Incremental delta sync via Gmail History API (historyId).
        2. Full mailbox paginated traversal across Inbox, Sent, Archived, and normal labels.
        3. Micro-batch commits, pause/cancel responsiveness, and duplicate prevention.
        """
        job = db.session.get(GmailSyncJob, job_id)
        if not job or job.status in ("completed", "cancelled"):
            return job

        conn = GmailConnection.query.filter_by(user_id=job.user_id).first()
        creds = cls.get_valid_credentials(job.user_id)
        if not conn or not creds:
            job.status = "failed"
            job.error_message = (
                "Gmail authorization missing or revoked. Please reconnect Gmail."
            )
            db.session.commit()
            return job

        job.status = "running"
        job.error_message = None
        job.updated_at = datetime.utcnow()
        db.session.commit()

        imported_email_objects = []
        try:
            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            profile = cls._execute_with_backoff(
                service.users().getProfile(userId="me")
            )
            latest_history_id = str(profile.get("historyId", ""))

            if not job.target_history_id and latest_history_id:
                job.target_history_id = latest_history_id
                db.session.commit()

            label_map = cls._get_label_map(service)
            settings = UserSettings.query.filter_by(user_id=job.user_id).first()
            auto_extract = (not settings) or bool(settings.auto_extract_tasks)

            # Incremental sync path when history_id exists
            if job.sync_mode == "incremental" and conn.history_id:
                fell_back_to_full = cls._run_incremental_history_sync(
                    service=service,
                    creds=creds,
                    job=job,
                    start_history_id=conn.history_id,
                    label_map=label_map,
                    auto_extract=auto_extract,
                    imported_email_objects=imported_email_objects,
                )
                if not fell_back_to_full:
                    cls._finalize_job_completion(
                        job, conn, latest_history_id, imported_email_objects
                    )
                    return job
                # Fall through to full paginated scan if historyId expired (HTTP 404)
                job.sync_mode = "full"
                job.next_page_token = None
                db.session.commit()

            # Full paginated mailbox sync (Inbox, Sent, Archived, custom labels)
            cls._run_full_paginated_sync(
                service=service,
                creds=creds,
                job=job,
                label_map=label_map,
                auto_extract=auto_extract,
                imported_email_objects=imported_email_objects,
            )

            # Refresh job state to verify if paused or cancelled mid-run
            db.session.refresh(job)
            if job.status in ("paused", "cancelled"):
                cls._group_imported_emails(job.user_id, imported_email_objects)
                return job

            cls._finalize_job_completion(
                job, conn, latest_history_id, imported_email_objects
            )
            return job

        except Exception as err:
            logger.exception("Gmail sync job %s failed", job_id)
            db.session.rollback()
            job = db.session.get(GmailSyncJob, job_id)
            if job and job.status not in ("paused", "cancelled"):
                job.status = "failed"
                job.error_message = str(err)[:500]
                job.updated_at = datetime.utcnow()
                db.session.commit()
            return job

    @classmethod
    def _run_incremental_history_sync(
        cls,
        service,
        creds,
        job,
        start_history_id,
        label_map,
        auto_extract,
        imported_email_objects,
    ):
        """
        Fetches newly added messages across all mailbox labels since start_history_id.
        Returns True if historyId expired (404) so caller can fall back to full sync.
        """
        page_token = job.next_page_token
        seen_ids = set()

        while True:
            if cls._should_stop_job(job.id):
                return False

            params = {
                "userId": "me",
                "startHistoryId": start_history_id,
                "historyTypes": ["messageAdded"],
                "maxResults": 100,
            }
            if page_token:
                params["pageToken"] = page_token

            try:
                res = cls._execute_with_backoff(
                    service.users().history().list(**params)
                )
            except HttpError as err:
                if getattr(err.resp, "status", None) == 404:
                    logger.info(
                        "Gmail historyId %s expired; falling back to paginated full sync.",
                        start_history_id,
                    )
                    return True
                raise

            if res.get("historyId"):
                job.target_history_id = str(res["historyId"])

            candidate_ids = []
            for record in res.get("history", []):
                for added in record.get("messagesAdded", []):
                    msg = added.get("message", {})
                    m_id = msg.get("id")
                    lbls = set(msg.get("labelIds", []))
                    if (
                        m_id
                        and m_id not in seen_ids
                        and not lbls.intersection({"SPAM", "TRASH", "DRAFT"})
                    ):
                        seen_ids.add(m_id)
                        candidate_ids.append(m_id)

            cls._process_id_batch(
                service=service,
                creds=creds,
                job=job,
                batch_ids=candidate_ids,
                label_map=label_map,
                auto_extract=auto_extract,
                imported_email_objects=imported_email_objects,
            )

            next_token = res.get("nextPageToken")
            job.pages_processed += 1
            job.next_page_token = next_token
            job.updated_at = datetime.utcnow()
            db.session.commit()

            if not next_token:
                break
            page_token = next_token

        return False

    @classmethod
    def _run_full_paginated_sync(
        cls,
        service,
        creds,
        job,
        label_map,
        auto_extract,
        imported_email_objects,
    ):
        """
        Paginates through ALL messages in the Gmail account across Inbox, Sent,
        Archived, and normal labels (saving pageToken checkpoint after each page).
        """
        page_token = job.next_page_token
        query_str = "-in:drafts"
        if job.query_filter:
            query_str = f"-in:drafts {job.query_filter}".strip()

        while True:
            if cls._should_stop_job(job.id):
                return

            params = {
                "userId": "me",
                "maxResults": 100,
                "includeSpamTrash": False,
                "q": query_str,
            }
            if page_token:
                params["pageToken"] = page_token

            res = cls._execute_with_backoff(service.users().messages().list(**params))
            raw_messages = res.get("messages", [])
            est = res.get("resultSizeEstimate", 0) or 0
            if est > (job.total_estimated or 0):
                job.total_estimated = est

            batch_ids = [m["id"] for m in raw_messages if m.get("id")]
            cls._process_id_batch(
                service=service,
                creds=creds,
                job=job,
                batch_ids=batch_ids,
                label_map=label_map,
                auto_extract=auto_extract,
                imported_email_objects=imported_email_objects,
            )

            next_token = res.get("nextPageToken")
            job.pages_processed += 1
            job.next_page_token = next_token
            job.updated_at = datetime.utcnow()
            db.session.commit()

            if not next_token:
                break
            page_token = next_token

    @classmethod
    def _process_id_batch(
        cls,
        service,
        creds,
        job,
        batch_ids,
        label_map,
        auto_extract,
        imported_email_objects,
    ):
        """Fast SQL-deduplicates a batch of Gmail IDs, then imports unseen messages."""
        if not batch_ids:
            return

        existing_rows = (
            Email.query.filter(
                Email.user_id == job.user_id,
                Email.gmail_message_id.in_(batch_ids),
            )
            .with_entities(Email.gmail_message_id)
            .all()
        )
        existing_ids = {r[0] for r in existing_rows if r[0]}

        for idx, m_id in enumerate(batch_ids, start=1):
            if idx % 10 == 0 and cls._should_stop_job(job.id):
                return

            job.fetched_count += 1
            if m_id in existing_ids:
                job.skipped_count += 1
                continue

            status, email_rec, t_created = cls._fetch_and_save_single_message(
                user_id=job.user_id,
                creds=creds,
                service=service,
                message_id=m_id,
                label_map=label_map,
                auto_extract=auto_extract,
            )

            if status == "imported" and email_rec:
                job.imported_count += 1
                if t_created:
                    job.tasks_created += 1
                job.last_message_id = m_id
                existing_ids.add(m_id)
                imported_email_objects.append(email_rec)
            elif status == "skipped":
                job.skipped_count += 1
            else:
                job.failed_count += 1

            # Flush / commit every 5 messages for live UI stats and crash safety
            if idx % 5 == 0:
                job.updated_at = datetime.utcnow()
                db.session.commit()

    @classmethod
    def _fetch_and_save_single_message(
        cls, user_id, creds, service, message_id, label_map, auto_extract
    ):
        """Fetches, skips unwanted system folders, runs AI NLP, and stores Email safely."""
        try:
            email_data = cls.fetch_full_message(
                creds, message_id, service=service, label_map=label_map
            )
        except Exception as err:
            logger.error("Failed to fetch Gmail message %s: %s", message_id, err)
            return "failed", None, False

        label_ids = set(email_data.get("label_ids") or [])
        if label_ids.intersection({"SPAM", "TRASH", "DRAFT"}):
            return "skipped", None, False

        try:
            with db.session.begin_nested():
                email_record, task_created = process_and_stage_email(
                    user_id=user_id,
                    sender=email_data["sender"],
                    sender_name=email_data.get("sender_name"),
                    subject=email_data["subject"],
                    body=email_data["body"],
                    received_date=email_data["received_date"],
                    source="gmail_api",
                    gmail_message_id=email_data["gmail_message_id"],
                    gmail_thread_id=email_data["gmail_thread_id"],
                    gmail_labels=email_data.get("gmail_labels"),
                    auto_extract_tasks=auto_extract,
                )
            return "imported", email_record, task_created
        except IntegrityError:
            # Caught database unique constraint (duplicate concurrently inserted)
            logger.debug("Duplicate gmail_message_id %s skipped via DB constraint.", message_id)
            return "skipped", None, False
        except Exception as err:
            logger.error("Failed to process/save message %s: %s", message_id, err)
            return "failed", None, False

    @classmethod
    def _finalize_job_completion(cls, job, conn, latest_history_id, imported_email_objects):
        """Finalizes sync checkpoint, runs semantic grouping, and notifies user."""
        conn.history_id = job.target_history_id or latest_history_id or conn.history_id
        conn.last_sync_at = datetime.utcnow()

        job.status = "completed"
        job.next_page_token = None
        job.completed_at = datetime.utcnow()
        job.updated_at = datetime.utcnow()

        if job.imported_count > 0:
            notif = Notification(
                user_id=job.user_id,
                title=f"Gmail Sync Completed ({job.imported_count} new emails)",
                message=(
                    f"Imported {job.imported_count} email(s) across your Gmail labels "
                    f"({job.skipped_count} already synced) and created {job.tasks_created} "
                    "deadline task(s)."
                ),
                notif_type="system",
                is_read=False,
                sent_at=datetime.utcnow(),
            )
            db.session.add(notif)

        db.session.commit()
        cls._group_imported_emails(job.user_id, imported_email_objects)

    @staticmethod
    def _should_stop_job(job_id):
        """Checks DB status cleanly to honor Pause/Cancel requests."""
        row = (
            db.session.query(GmailSyncJob.status)
            .filter_by(id=job_id)
            .first()
        )
        return not row or row[0] in ("paused", "cancelled")

    @staticmethod
    def _group_imported_emails(user_id, imported_email_objects):
        """Clusters newly imported emails semantically into EmailGroup records."""
        if len(imported_email_objects) < 2:
            return
        try:
            # Cap single clustering pass to latest 100 emails for snappy background execution
            clusters = ai_engine.group_emails(imported_email_objects[-100:])
            for c in clusters:
                existing_grp = EmailGroup.query.filter_by(
                    user_id=user_id, title=c["title"]
                ).first()
                if not existing_grp:
                    grp = EmailGroup(
                        user_id=user_id,
                        title=c["title"],
                        category=c["category"],
                        description=f"Group with {len(c['emails'])} imported emails.",
                        summary=c["summary"],
                    )
                    db.session.add(grp)
                    db.session.flush()
                    for e_it in c["emails"]:
                        db.session.add(
                            EmailGroupMember(group_id=grp.id, email_id=e_it.id)
                        )
            db.session.commit()
        except Exception as err:
            logger.warning("Semantic clustering after Gmail import: %s", err)

    @staticmethod
    def disconnect(user_id):
        """Revokes Gmail access token with Google and removes stored GmailConnection."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            return False

        # Cancel any paused/active sync jobs cleanly
        GmailSyncJob.query.filter(
            GmailSyncJob.user_id == user_id,
            GmailSyncJob.status.in_(["running", "pending", "paused"]),
        ).update({"status": "cancelled", "next_page_token": None})

        raw_token = TokenCipher.decrypt_token(conn.access_token)
        if raw_token:
            try:
                requests.post(
                    "https://oauth2.googleapis.com/revoke",
                    params={"token": raw_token},
                    headers={"content-type": "application/x-www-form-urlencoded"},
                    timeout=5,
                )
            except Exception as err:
                logger.debug("Token revocation request: %s", err)

        db.session.delete(conn)
        db.session.commit()
        return True

    # -----------------------------------------------------------------
    # Parsing & Normalization Helpers
    # -----------------------------------------------------------------
    @staticmethod
    def _normalize_labels(label_ids, label_map):
        """Maps raw Gmail labelIds into readable labels, explicitly marking ARCHIVED."""
        labels = []
        lbl_set = set(label_ids or [])
        for lid in label_ids or []:
            if lid in ("SPAM", "TRASH", "DRAFT"):
                continue
            labels.append(label_map.get(lid, lid))
        if (
            "INBOX" not in lbl_set
            and "SENT" not in lbl_set
            and not lbl_set.intersection({"SPAM", "TRASH", "DRAFT"})
            and "ARCHIVED" not in labels
        ):
            labels.append("ARCHIVED")
        return labels

    @staticmethod
    def _infer_folder(label_ids):
        lbl_set = set(label_ids or [])
        if "INBOX" in lbl_set:
            return "Inbox"
        if "SENT" in lbl_set:
            return "Sent"
        return "Archived"

    @staticmethod
    def _parse_email_date(date_str):
        """Parses RFC-2822 / natural email dates and returns naive UTC datetime."""
        if not date_str:
            return None
        dt = None
        try:
            dt = email.utils.parsedate_to_datetime(date_str)
        except Exception:
            dt = None
        if dt is None:
            dt = dateparser.parse(date_str)
        if dt is None:
            return None
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt

    @staticmethod
    def _decode_header(header_val):
        """Decodes RFC 2047 encoded email headers."""
        if not header_val:
            return ""
        decoded_parts = decode_header(header_val)
        result = []
        for part, encoding in decoded_parts:
            if isinstance(part, bytes):
                result.append(part.decode(encoding or "utf-8", errors="replace"))
            else:
                result.append(str(part))
        return "".join(result)

    @classmethod
    def _extract_body(cls, payload):
        """Recursively extracts plain text or stripped HTML from Gmail message payload."""
        body_parts = []

        def _traverse(part):
            mime_type = part.get("mimeType", "")
            data = part.get("body", {}).get("data")
            if data and mime_type == "text/plain":
                try:
                    text = base64.urlsafe_b64decode(data).decode(
                        "utf-8", errors="replace"
                    )
                    body_parts.append(text)
                    return
                except Exception:
                    pass
            elif data and mime_type == "text/html" and not body_parts:
                try:
                    html = base64.urlsafe_b64decode(data).decode(
                        "utf-8", errors="replace"
                    )
                    clean_text = re.sub(r"<[^>]+>", " ", html)
                    clean_text = re.sub(r"\s+", " ", clean_text)
                    body_parts.append(clean_text)
                    return
                except Exception:
                    pass

            for subpart in part.get("parts", []):
                _traverse(subpart)

        _traverse(payload)
        return "\n\n".join(body_parts)
