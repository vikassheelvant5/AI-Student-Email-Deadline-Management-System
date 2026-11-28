# pyrefly: ignore-errors[unexpected-keyword]
import json
from datetime import datetime

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()

EMAIL_CATEGORIES = [
    "Academics",
    "Assignments",
    "Examinations",
    "Placements",
    "Internships",
    "Scholarships",
    "Workshops",
    "Hackathons",
    "College Events",
    "Certifications",
    "General Announcements",
    "Others",
]


class User(UserMixin, db.Model):
    __tablename__ = "users"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120), nullable=True)
    avatar = db.Column(db.String(255), nullable=True, default="default_avatar.png")
    supabase_uid = db.Column(db.String(100), unique=True, nullable=True, index=True)
    auth_provider = db.Column(db.String(30), default="local")
    email_verified = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    profile = db.relationship(
        "UserProfile", backref="user", uselist=False, cascade="all, delete-orphan"
    )
    settings = db.relationship(
        "UserSettings", backref="user", uselist=False, cascade="all, delete-orphan"
    )
    emails = db.relationship(
        "Email", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    tasks = db.relationship(
        "Task", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    notifications = db.relationship(
        "Notification", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    groups = db.relationship(
        "EmailGroup", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    chat_sessions = db.relationship(
        "ChatSession", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    study_plans = db.relationship(
        "StudyPlan", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    calendar_events = db.relationship(
        "CalendarEvent", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    eligibility_results = db.relationship(
        "EligibilityResult",
        backref="user",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    gmail_connection = db.relationship(
        "GmailConnection",
        backref="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    sync_jobs = db.relationship(
        "GmailSyncJob",
        backref="user",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "full_name": self.full_name or self.username,
            "avatar": self.avatar,
        }


class UserProfile(db.Model):
    __tablename__ = "user_profiles"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    degree = db.Column(db.String(80), default="B.Tech")
    branch = db.Column(db.String(80), default="Computer Science and Engineering")
    cgpa = db.Column(db.Float, default=8.5)
    backlogs = db.Column(db.Integer, default=0)
    graduation_year = db.Column(db.Integer, default=2028)
    college_name = db.Column(db.String(150), default="Apex Institute of Technology")
    phone = db.Column(db.String(20), nullable=True)
    skills = db.Column(db.Text, nullable=True)
    bio = db.Column(db.Text, nullable=True)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    def to_dict(self):
        return {
            "id": self.id,
            "degree": self.degree,
            "branch": self.branch,
            "cgpa": self.cgpa,
            "backlogs": self.backlogs,
            "graduation_year": self.graduation_year,
            "college_name": self.college_name,
            "phone": self.phone,
            "skills": self.skills,
        }


class UserSettings(db.Model):
    __tablename__ = "user_settings"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    theme = db.Column(db.String(20), default="light")  # 'light' or 'dark'
    email_notifications = db.Column(db.Boolean, default=True)
    browser_notifications = db.Column(db.Boolean, default=True)
    reminder_days = db.Column(db.String(100), default="7,3,1,0")
    auto_extract_tasks = db.Column(db.Boolean, default=True)
    default_view = db.Column(db.String(30), default="kanban")

    def get_reminder_days_list(self):
        try:
            return [
                int(d.strip())
                for d in self.reminder_days.split(",")
                if d.strip().isdigit()
            ]
        except Exception:
            return [7, 3, 1, 0]


class Email(db.Model):
    __tablename__ = "emails"
    __table_args__ = (
        db.UniqueConstraint(
            "user_id", "gmail_message_id", name="uq_emails_user_gmail_msg_id"
        ),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender = db.Column(db.String(150), nullable=False)
    sender_name = db.Column(db.String(120), nullable=True)
    subject = db.Column(db.String(300), nullable=False)
    body = db.Column(db.Text, nullable=False)
    received_date = db.Column(db.DateTime, default=datetime.utcnow)
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_read = db.Column(db.Boolean, default=False)
    is_archived = db.Column(db.Boolean, default=False)
    processing_status = db.Column(
        db.String(50), default="completed"
    )  # 'pending', 'processing', 'completed', 'error'

    # External Gmail integration
    gmail_message_id = db.Column(db.String(100), nullable=True, index=True)
    gmail_thread_id = db.Column(db.String(100), nullable=True)
    gmail_labels = db.Column(db.Text, nullable=True)  # JSON list of Gmail label IDs
    source = db.Column(db.String(30), default="manual")

    # AI Processed fields
    category = db.Column(db.String(80), default="Others", index=True)
    priority = db.Column(
        db.String(20), default="Medium", index=True
    )  # 'Critical', 'High', 'Medium', 'Low'
    priority_reason = db.Column(db.Text, nullable=True)
    action_items = db.Column(db.Text, nullable=True)  # JSON string
    deadlines = db.Column(db.Text, nullable=True)  # JSON string
    embedding_vector = db.Column(
        db.Text, nullable=True
    )  # Cached serialized vector for RAG

    # Relationships
    summaries = db.relationship(
        "EmailSummary", backref="email", cascade="all, delete-orphan"
    )
    tasks = db.relationship("Task", backref="email", cascade="all, delete-orphan")
    group_memberships = db.relationship(
        "EmailGroupMember", backref="email", cascade="all, delete-orphan"
    )
    placement_reqs = db.relationship(
        "PlacementRequirement", backref="email", cascade="all, delete-orphan"
    )

    def get_action_items_list(self):
        if not self.action_items:
            return []
        try:
            return json.loads(self.action_items)
        except Exception:
            return [self.action_items]

    def get_deadlines_list(self):
        if not self.deadlines:
            return []
        try:
            return json.loads(self.deadlines)
        except Exception:
            return []

    def get_gmail_labels_list(self):
        if not self.gmail_labels:
            return []
        try:
            return json.loads(self.gmail_labels)
        except Exception:
            return []

    def get_gmail_folder(self):
        labels = set(self.get_gmail_labels_list())
        if not labels:
            return None
        if "INBOX" in labels:
            return "Inbox"
        if "SENT" in labels:
            return "Sent"
        return "Archived"

    def to_dict(self):
        summary_obj = self.summaries[0] if self.summaries else None
        return {
            "id": self.id,
            "sender": self.sender,
            "sender_name": self.sender_name or self.sender,
            "subject": self.subject,
            "body": self.body,
            "received_date": self.received_date.strftime("%Y-%m-%d %H:%M")
            if self.received_date
            else "",
            "category": self.category,
            "priority": self.priority,
            "priority_reason": self.priority_reason,
            "is_read": self.is_read,
            "is_archived": self.is_archived,
            "source": self.source or "manual",
            "gmail_labels": self.get_gmail_labels_list(),
            "gmail_folder": self.get_gmail_folder(),
            "short_summary": summary_obj.short_summary if summary_obj else "",
            "action_items": self.get_action_items_list(),
            "deadlines": self.get_deadlines_list(),
        }


class EmailSummary(db.Model):
    __tablename__ = "email_summaries"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="CASCADE"), nullable=False
    )
    short_summary = db.Column(db.Text, nullable=False)
    detailed_summary = db.Column(db.Text, nullable=True)
    key_points = db.Column(db.Text, nullable=True)  # JSON string list
    action_items = db.Column(db.Text, nullable=True)  # JSON string list
    model_used = db.Column(
        db.String(100), default="BART-Summarizer / Extractive Fallback"
    )
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def get_key_points(self):
        if not self.key_points:
            return []
        try:
            return json.loads(self.key_points)
        except Exception:
            return [self.key_points]

    def get_action_items(self):
        if not self.action_items:
            return []
        try:
            return json.loads(self.action_items)
        except Exception:
            return [self.action_items]


class Task(db.Model):
    __tablename__ = "tasks"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="SET NULL"), nullable=True
    )
    title = db.Column(db.String(250), nullable=False)
    description = db.Column(db.Text, nullable=True)
    due_date = db.Column(db.DateTime, nullable=True, index=True)
    priority = db.Column(
        db.String(20), default="Medium"
    )  # 'Critical', 'High', 'Medium', 'Low'
    category = db.Column(db.String(80), default="Academics")
    status = db.Column(
        db.String(30), default="Pending", index=True
    )  # 'Pending', 'In Progress', 'Completed', 'Overdue'
    estimated_hours = db.Column(db.Float, default=2.0)
    scheduled_date = db.Column(db.Date, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationship
    notifications = db.relationship(
        "Notification", backref="task", cascade="all, delete-orphan"
    )
    calendar_event = db.relationship(
        "CalendarEvent", backref="task", uselist=False, cascade="all, delete-orphan"
    )

    def check_and_update_overdue(self):
        if (
            self.status != "Completed"
            and self.due_date
            and self.due_date < datetime.utcnow()
        ):
            self.status = "Overdue"

    def to_dict(self):
        self.check_and_update_overdue()
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description or "",
            "due_date": self.due_date.strftime("%Y-%m-%d %H:%M")
            if self.due_date
            else None,
            "due_date_iso": self.due_date.isoformat() if self.due_date else None,
            "priority": self.priority,
            "category": self.category,
            "status": self.status,
            "estimated_hours": self.estimated_hours,
            "email_id": self.email_id,
            "email_subject": self.email.subject if self.email else None,
            "created_at": self.created_at.strftime("%Y-%m-%d"),
        }


class Notification(db.Model):
    __tablename__ = "notifications"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    task_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True
    )
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="CASCADE"), nullable=True
    )
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    notif_type = db.Column(
        db.String(50), default="reminder"
    )  # '7-day', '3-day', '1-day', 'same-day', 'overdue', 'placement', 'system'
    is_read = db.Column(db.Boolean, default=False, index=True)
    scheduled_for = db.Column(db.DateTime, default=datetime.utcnow)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "message": self.message,
            "notif_type": self.notif_type,
            "is_read": self.is_read,
            "task_id": self.task_id,
            "email_id": self.email_id,
            "sent_at": self.sent_at.strftime("%b %d, %I:%M %p") if self.sent_at else "",
        }


class EmailGroup(db.Model):
    __tablename__ = "email_groups"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(80), default="Placements")
    description = db.Column(db.Text, nullable=True)
    summary = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    members = db.relationship(
        "EmailGroupMember", backref="group", cascade="all, delete-orphan"
    )

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "description": self.description,
            "summary": self.summary,
            "email_count": len(self.members),
            "created_at": self.created_at.strftime("%Y-%m-%d"),
        }


class EmailGroupMember(db.Model):
    __tablename__ = "email_group_members"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(
        db.Integer, db.ForeignKey("email_groups.id", ondelete="CASCADE"), nullable=False
    )
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="CASCADE"), nullable=False
    )
    added_at = db.Column(db.DateTime, default=datetime.utcnow)


class ChatSession(db.Model):
    __tablename__ = "chat_sessions"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(150), default="New Chat")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    messages = db.relationship(
        "ChatMessage", backref="session", lazy="dynamic", cascade="all, delete-orphan"
    )

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M"),
        }


class ChatMessage(db.Model):
    __tablename__ = "chat_messages"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.Integer,
        db.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender = db.Column(db.String(20), nullable=False)  # 'user' or 'assistant'
    message = db.Column(db.Text, nullable=False)
    sources = db.Column(
        db.Text, nullable=True
    )  # JSON string of source email IDs and subjects
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def get_sources(self):
        if not self.sources:
            return []
        try:
            return json.loads(self.sources)
        except Exception:
            return []

    def to_dict(self):
        return {
            "id": self.id,
            "sender": self.sender,
            "message": self.message,
            "sources": self.get_sources(),
            "created_at": self.created_at.strftime("%I:%M %p"),
        }


class PlacementRequirement(db.Model):
    __tablename__ = "placement_requirements"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="CASCADE"), nullable=False
    )
    company_name = db.Column(db.String(150), nullable=False)
    job_role = db.Column(db.String(150), default="Software Engineer / Intern")
    min_cgpa = db.Column(db.Float, default=7.0)
    eligible_branches = db.Column(db.String(300), default="CSE,ISE,ECE,IT")
    max_backlogs = db.Column(db.Integer, default=0)
    graduation_years = db.Column(db.String(100), default="2028")
    deadline = db.Column(db.DateTime, nullable=True)
    package_details = db.Column(db.String(100), nullable=True)
    raw_extracted = db.Column(db.Text, nullable=True)

    # Relationship
    results = db.relationship(
        "EligibilityResult", backref="requirement", cascade="all, delete-orphan"
    )

    def to_dict(self):
        return {
            "id": self.id,
            "email_id": self.email_id,
            "company_name": self.company_name,
            "job_role": self.job_role,
            "min_cgpa": self.min_cgpa,
            "eligible_branches": self.eligible_branches,
            "max_backlogs": self.max_backlogs,
            "graduation_years": self.graduation_years,
            "deadline": self.deadline.strftime("%Y-%m-%d %H:%M")
            if self.deadline
            else None,
            "package_details": self.package_details,
        }


class EligibilityResult(db.Model):
    __tablename__ = "eligibility_results"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requirement_id = db.Column(
        db.Integer,
        db.ForeignKey("placement_requirements.id", ondelete="CASCADE"),
        nullable=False,
    )
    status = db.Column(
        db.String(30), nullable=False
    )  # 'Eligible', 'Not Eligible', 'Needs Verification'
    reason = db.Column(db.Text, nullable=False)
    matched_criteria = db.Column(db.Text, nullable=True)  # JSON string
    checked_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "requirement_id": self.requirement_id,
            "status": self.status,
            "reason": self.reason,
            "checked_at": self.checked_at.strftime("%Y-%m-%d %H:%M"),
        }


class StudyPlan(db.Model):
    __tablename__ = "study_plans"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title = db.Column(db.String(150), default="Weekly Study Schedule")
    plan_date = db.Column(db.Date, default=datetime.utcnow)
    tasks_schedule = db.Column(db.Text, nullable=False)  # JSON string of schedule slots
    summary = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def get_schedule(self):
        if not self.tasks_schedule:
            return []
        try:
            return json.loads(self.tasks_schedule)
        except Exception:
            return []


class CalendarEvent(db.Model):
    __tablename__ = "calendar_events"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    task_id = db.Column(
        db.Integer, db.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True
    )
    email_id = db.Column(
        db.Integer, db.ForeignKey("emails.id", ondelete="SET NULL"), nullable=True
    )
    title = db.Column(db.String(250), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=True)
    category = db.Column(db.String(80), default="Academics")
    event_type = db.Column(
        db.String(50), default="deadline"
    )  # 'deadline', 'exam', 'interview', 'event'
    is_all_day = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_calendar_dict(self):
        category_colors = {
            "Academics": "#4f46e5",
            "Assignments": "#0284c7",
            "Examinations": "#dc2626",
            "Placements": "#16a34a",
            "Internships": "#059669",
            "Scholarships": "#ca8a04",
            "Workshops": "#9333ea",
            "Hackathons": "#ea580c",
            "College Events": "#db2777",
            "Certifications": "#0891b2",
            "General Announcements": "#64748b",
            "Others": "#475569",
        }
        color = category_colors.get(self.category, "#4f46e5")
        return {
            "id": str(self.id),
            "title": self.title,
            "start": self.start_time.isoformat(),
            "end": self.end_time.isoformat()
            if self.end_time
            else self.start_time.isoformat(),
            "allDay": self.is_all_day,
            "backgroundColor": color,
            "borderColor": color,
            "extendedProps": {
                "category": self.category,
                "eventType": self.event_type,
                "taskId": self.task_id,
                "emailId": self.email_id,
            },
        }


class GmailConnection(db.Model):
    __tablename__ = "gmail_connections"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    email_address = db.Column(db.String(150), nullable=False)
    access_token = db.Column(db.Text, nullable=False)
    refresh_token = db.Column(db.Text, nullable=True)
    token_uri = db.Column(
        db.String(255), default="https://oauth2.googleapis.com/token"
    )
    client_id = db.Column(db.String(255), nullable=True)
    client_secret = db.Column(db.String(255), nullable=True)
    scopes = db.Column(db.Text, nullable=True)
    expiry = db.Column(db.DateTime, nullable=True)
    history_id = db.Column(db.String(100), nullable=True)
    last_sync_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    def set_encrypted_tokens(
        self, access_token=None, refresh_token=None, client_secret=None
    ):
        """Encrypts OAuth secrets before storing them on the backend."""
        from app.services.crypto_service import TokenCipher

        if access_token is not None:
            self.access_token = TokenCipher.encrypt_token(access_token)
        if refresh_token is not None:
            self.refresh_token = TokenCipher.encrypt_token(refresh_token)
        if client_secret is not None:
            self.client_secret = TokenCipher.encrypt_token(client_secret)

    def to_credentials(self):
        """Builds a google.oauth2.credentials.Credentials object with decrypted tokens."""
        from google.oauth2.credentials import Credentials

        from app.services.crypto_service import TokenCipher

        scopes_list = json.loads(self.scopes) if self.scopes else None
        return Credentials(
            token=TokenCipher.decrypt_token(self.access_token),
            refresh_token=TokenCipher.decrypt_token(self.refresh_token),
            token_uri=self.token_uri,
            client_id=self.client_id,
            client_secret=TokenCipher.decrypt_token(self.client_secret),
            scopes=scopes_list,
            expiry=self.expiry,
        )

    def to_dict(self):
        return {
            "id": self.id,
            "email_address": self.email_address,
            "has_refresh_token": bool(self.refresh_token),
            "last_sync_at": self.last_sync_at.strftime("%Y-%m-%d %H:%M")
            if self.last_sync_at
            else "Never",
            "created_at": self.created_at.strftime("%Y-%m-%d"),
        }


class GmailSyncJob(db.Model):
    """Persistent checkpointed state for resumable full and incremental Gmail syncs."""

    __tablename__ = "gmail_sync_jobs"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = db.Column(
        db.String(30), default="pending", index=True
    )  # 'pending', 'running', 'paused', 'completed', 'failed', 'cancelled'
    sync_mode = db.Column(
        db.String(30), default="full"
    )  # 'full', 'incremental', 'selective'
    query_filter = db.Column(db.Text, nullable=True)
    next_page_token = db.Column(db.Text, nullable=True)
    target_history_id = db.Column(db.String(100), nullable=True)
    total_estimated = db.Column(db.Integer, default=0)
    pages_processed = db.Column(db.Integer, default=0)
    fetched_count = db.Column(db.Integer, default=0)
    imported_count = db.Column(db.Integer, default=0)
    skipped_count = db.Column(db.Integer, default=0)
    failed_count = db.Column(db.Integer, default=0)
    tasks_created = db.Column(db.Integer, default=0)
    last_message_id = db.Column(db.String(100), nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )
    completed_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "status": self.status,
            "sync_mode": self.sync_mode,
            "has_checkpoint": bool(self.next_page_token),
            "total_estimated": self.total_estimated or 0,
            "pages_processed": self.pages_processed or 0,
            "fetched_count": self.fetched_count or 0,
            "imported_count": self.imported_count or 0,
            "skipped_count": self.skipped_count or 0,
            "failed_count": self.failed_count or 0,
            "tasks_created": self.tasks_created or 0,
            "error_message": self.error_message,
            "started_at": self.started_at.strftime("%b %d, %I:%M %p")
            if self.started_at
            else "",
            "updated_at": self.updated_at.strftime("%b %d, %I:%M:%S %p")
            if self.updated_at
            else "",
            "completed_at": self.completed_at.strftime("%b %d, %I:%M %p")
            if self.completed_at
            else None,
        }
