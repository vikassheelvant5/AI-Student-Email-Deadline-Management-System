import base64
import json
import logging
import os
import re
from datetime import datetime
from email.header import decode_header

import dateparser
import requests
from flask import current_app
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.models import (
    CalendarEvent,
    Email,
    EmailGroup,
    EmailGroupMember,
    EmailSummary,
    GmailConnection,
    PlacementRequirement,
    Task,
    db,
)
from app.services.ai_nlp_service import ai_engine

logger = logging.getLogger(__name__)

# Development: Allow HTTP for local testing if not in production
if os.environ.get("FLASK_ENV") != "production":
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"


class GmailService:
    """Service class for Google OAuth 2.0 and Gmail API integration."""

    @staticmethod
    def is_configured():
        """Checks if Google OAuth credentials are provided via env or JSON file."""
        client_id = current_app.config.get("GOOGLE_CLIENT_ID")
        client_secret = current_app.config.get("GOOGLE_CLIENT_SECRET")
        json_file = current_app.config.get("GOOGLE_CLIENT_SECRETS_FILE")

        if client_id and client_secret:
            return True
        return bool(json_file and os.path.exists(json_file))

    @classmethod
    def get_flow(cls, redirect_uri=None, state=None):
        """Builds a Google OAuth Flow object."""
        scopes = current_app.config.get(
            "GMAIL_SCOPES",
            [
                "https://www.googleapis.com/auth/gmail.readonly",
                "https://www.googleapis.com/auth/userinfo.email",
                "openid",
            ],
        )
        json_file = current_app.config.get("GOOGLE_CLIENT_SECRETS_FILE")

        if json_file and os.path.exists(json_file):
            flow = Flow.from_client_secrets_file(
                json_file, scopes=scopes, state=state
            )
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
                        redirect_uri
                        or current_app.config.get("GOOGLE_REDIRECT_URI")
                    ],
                }
            }
            flow = Flow.from_client_config(
                client_config, scopes=scopes, state=state
            )

        flow.redirect_uri = (
            redirect_uri or current_app.config.get("GOOGLE_REDIRECT_URI")
        )
        return flow

    @classmethod
    def get_authorization_url(cls, redirect_uri=None):
        """Generates Google OAuth consent screen URL and CSRF state token."""
        flow = cls.get_flow(redirect_uri=redirect_uri)
        auth_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
        return auth_url, state

    @classmethod
    def exchange_code_for_credentials(cls, authorization_response_url, state, redirect_uri=None):
        """Exchanges callback authorization code for OAuth tokens and fetches profile info."""
        flow = cls.get_flow(redirect_uri=redirect_uri, state=state)
        flow.fetch_token(authorization_response=authorization_response_url)
        credentials = flow.credentials

        # Fetch authorized Gmail address
        service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
        profile = service.users().getProfile(userId="me").execute()
        email_address = profile.get("emailAddress", "")
        history_id = str(profile.get("historyId", ""))

        return credentials, email_address, history_id

    @staticmethod
    def save_connection(user_id, credentials, email_address, history_id=None):
        """Persists or updates Gmail OAuth tokens in database for the given user."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            conn = GmailConnection(user_id=user_id, email_address=email_address)
            db.session.add(conn)

        conn.email_address = email_address
        conn.access_token = credentials.token
        conn.refresh_token = credentials.refresh_token or conn.refresh_token
        conn.token_uri = credentials.token_uri
        conn.client_id = credentials.client_id
        conn.client_secret = credentials.client_secret
        conn.scopes = json.dumps(list(credentials.scopes or []))
        conn.expiry = credentials.expiry
        if history_id:
            conn.history_id = history_id
        conn.updated_at = datetime.utcnow()

        db.session.commit()
        return conn

    @staticmethod
    def get_valid_credentials(user_id):
        """Returns valid Google credentials, automatically refreshing if expired."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            return None

        creds = conn.to_credentials()
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                conn.access_token = creds.token
                conn.expiry = creds.expiry
                conn.updated_at = datetime.utcnow()
                db.session.commit()
            except Exception as err:
                logger.warning("Token refresh failed for user %s: %s", user_id, err)
                # Permission revoked or expired refresh token
                db.session.delete(conn)
                db.session.commit()
                return None

        return creds

    @classmethod
    def list_messages(cls, user_id, max_results=15, page_token=None, query=None):
        """
        Lists Gmail inbox messages with metadata, indicating whether
        each message is already imported into the system.
        """
        creds = cls.get_valid_credentials(user_id)
        if not creds:
            raise ValueError("Gmail account is not connected or token expired.")

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        params = {
            "userId": "me",
            "maxResults": min(max(max_results, 5), 50),
        }
        if page_token:
            params["pageToken"] = page_token
        if query:
            params["q"] = query

        try:
            res = service.users().messages().list(**params).execute()
        except HttpError as err:
            logger.error("Gmail API list error: %s", err)
            raise ValueError(f"Gmail API error: {err.reason}") from err

        raw_messages = res.get("messages", [])
        next_page_token = res.get("nextPageToken")
        result_size_estimate = res.get("resultSizeEstimate", len(raw_messages))

        # Check existing imported Gmail message IDs for this user
        existing_ids = set()
        if raw_messages:
            msg_ids = [m["id"] for m in raw_messages]
            existing_records = Email.query.filter(
                Email.user_id == user_id,
                Email.gmail_message_id.in_(msg_ids),
            ).with_entities(Email.gmail_message_id).all()
            existing_ids = {r[0] for r in existing_records if r[0]}

        messages = []
        for m in raw_messages:
            m_id = m["id"]
            try:
                meta = service.users().messages().get(
                    userId="me",
                    id=m_id,
                    format="metadata",
                    metadataHeaders=["Subject", "From", "Date"],
                ).execute()
            except Exception as err:
                logger.debug("Failed to fetch message metadata %s: %s", m_id, err)
                continue

            headers = {
                h["name"].lower(): h["value"]
                for h in meta.get("payload", {}).get("headers", [])
            }

            subject = cls._decode_header(headers.get("subject", "No Subject"))
            sender = cls._decode_header(headers.get("from", "Unknown Sender"))
            date_str = headers.get("date", "")
            received_dt = dateparser.parse(date_str) if date_str else None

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
                    "already_imported": m_id in existing_ids,
                }
            )

        return {
            "messages": messages,
            "next_page_token": next_page_token,
            "result_size_estimate": result_size_estimate,
        }

    @classmethod
    def fetch_full_message(cls, creds, message_id):
        """Fetches and decodes full message content, subject, sender, and date."""
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        msg_obj = service.users().messages().get(
            userId="me", id=message_id, format="full"
        ).execute()

        payload = msg_obj.get("payload", {})
        headers = {
            h["name"].lower(): h["value"]
            for h in payload.get("headers", [])
        }

        subject = cls._decode_header(headers.get("subject", "No Subject"))
        sender_raw = cls._decode_header(headers.get("from", "unknown@college.edu"))
        date_str = headers.get("date", "")

        received_date = dateparser.parse(date_str) if date_str else datetime.utcnow()
        if not received_date:
            received_date = datetime.utcnow()

        body = cls._extract_body(payload)
        if not body.strip():
            body = msg_obj.get("snippet", "No message body found.")

        return {
            "gmail_message_id": message_id,
            "gmail_thread_id": msg_obj.get("threadId"),
            "subject": subject.strip(),
            "sender": sender_raw.strip(),
            "body": body.strip(),
            "received_date": received_date,
        }

    @classmethod
    def import_and_process_emails(cls, user_id, message_ids):
        """
        Fetches full email content from Gmail and runs them through the complete AI pipeline:
        Summarization, 12-category Classification, Priority detection,
        Deadlines extraction, Action items, and automated Task/Calendar creation.
        """
        creds = cls.get_valid_credentials(user_id)
        if not creds:
            raise ValueError("Gmail account is not connected.")

        imported_count = 0
        skipped_count = 0
        tasks_created = 0
        imported_email_objects = []

        for m_id in message_ids:
            # Check duplicate
            existing = Email.query.filter_by(
                user_id=user_id, gmail_message_id=m_id
            ).first()
            if existing:
                skipped_count += 1
                continue

            try:
                email_data = cls.fetch_full_message(creds, m_id)
            except Exception as err:
                logger.error("Failed to fetch message %s: %s", m_id, err)
                continue

            # Run AI pipeline
            category = ai_engine.classify_email(
                email_data["body"], email_data["subject"]
            )
            deadlines = ai_engine.extract_deadlines(
                email_data["body"], email_data["subject"]
            )
            priority, reason = ai_engine.detect_priority(
                email_data["body"],
                email_data["subject"],
                category,
                deadlines,
            )
            action_items = ai_engine.extract_action_items(email_data["body"])
            summary_dict = ai_engine.summarize_email(
                email_data["body"],
                email_data["subject"],
                email_data["sender"],
            )

            # Persist Email Record
            email_record = Email(
                user_id=user_id,
                sender=email_data["sender"],
                subject=email_data["subject"],
                body=email_data["body"],
                received_date=email_data["received_date"],
                category=category,
                priority=priority,
                priority_reason=reason,
                action_items=json.dumps(action_items),
                deadlines=json.dumps(deadlines),
                processing_status="completed",
                gmail_message_id=email_data["gmail_message_id"],
                gmail_thread_id=email_data["gmail_thread_id"],
            )
            db.session.add(email_record)
            db.session.flush()

            # Save 4-Format Summary
            summary_record = EmailSummary(
                email_id=email_record.id,
                short_summary=summary_dict["short_summary"],
                detailed_summary=summary_dict["detailed_summary"],
                key_points=json.dumps(summary_dict["key_points"]),
                action_items=json.dumps(summary_dict["action_items"]),
                model_used=summary_dict["model_used"],
            )
            db.session.add(summary_record)

            # Auto-create Task & Calendar Event if actionable
            if deadlines or action_items:
                due_dt = None
                p_date = (
                    deadlines[0].get("parsed_date") if deadlines else None
                )
                if isinstance(p_date, str):
                    try:
                        due_dt = datetime.fromisoformat(p_date)
                    except (ValueError, TypeError):
                        pass

                subj_str = email_data["subject"]
                action_txt = (
                    action_items[0] if action_items else "Review important instructions."
                )
                task = Task(
                    user_id=user_id,
                    email_id=email_record.id,
                    title=f"Action: {subj_str[:75]}",
                    description=f"{action_txt}\n{summary_dict['short_summary']}",
                    due_date=due_dt,
                    priority=priority,
                    category=category,
                    status="Pending",
                )
                db.session.add(task)
                db.session.flush()
                tasks_created += 1

                if due_dt:
                    event = CalendarEvent(
                        user_id=user_id,
                        task_id=task.id,
                        email_id=email_record.id,
                        title=task.title,
                        start_time=due_dt,
                        category=category,
                        event_type="deadline",
                    )
                    db.session.add(event)

            # Placement Requirement Extraction if category is Placements
            if category == "Placements":
                req_data = ai_engine.parse_placement_requirements(
                    email_data["body"], email_data["subject"]
                )
                p_due_dt = None
                p_date = deadlines[0].get("parsed_date") if deadlines else None
                if isinstance(p_date, str):
                    try:
                        p_due_dt = datetime.fromisoformat(p_date)
                    except (ValueError, TypeError):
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
                    deadline=p_due_dt,
                )
                db.session.add(placement_req)

            imported_count += 1
            imported_email_objects.append(email_record)

        # Update last sync timestamp
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if conn:
            conn.last_sync_at = datetime.utcnow()

        db.session.commit()

        # Semantic Grouping if new emails imported
        if len(imported_email_objects) >= 2:
            try:
                clusters = ai_engine.group_emails(imported_email_objects)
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
                                EmailGroupMember(
                                    group_id=grp.id, email_id=e_it.id
                                )
                            )
                db.session.commit()
            except Exception as e:
                logger.warning("Semantic clustering after Gmail import: %s", e)

        return {
            "imported_count": imported_count,
            "skipped_count": skipped_count,
            "tasks_created": tasks_created,
        }

    @staticmethod
    def disconnect(user_id):
        """Revokes access token with Google and removes stored connection."""
        conn = GmailConnection.query.filter_by(user_id=user_id).first()
        if not conn:
            return False

        if conn.access_token:
            try:
                requests.post(
                    "https://oauth2.googleapis.com/revoke",
                    params={"token": conn.access_token},
                    headers={"content-type": "application/x-www-form-urlencoded"},
                    timeout=5,
                )
            except Exception as err:
                logger.debug("Token revocation request: %s", err)

        db.session.delete(conn)
        db.session.commit()
        return True

    # Helper functions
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
