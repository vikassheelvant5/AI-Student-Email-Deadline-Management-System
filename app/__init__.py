import os
import sqlite3

from flask import Flask
from flask_login import LoginManager, current_user
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine

from app.config import config_by_name
from app.models import Notification, User, UserSettings, db

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please log in to access your student dashboard."
login_manager.login_message_category = "info"


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


@event.listens_for(Engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record):
    """Enables SQLite WAL journaling and busy_timeout for safe background sync concurrency."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
        finally:
            cursor.close()


def _ensure_database_schema():
    """Safely and idempotently adds newly introduced columns/indexes without deleting data."""
    try:
        engine = db.engine
        inspector = inspect(engine)
        table_names = set(inspector.get_table_names())
        is_sqlite = engine.name.startswith("sqlite")
        bool_false = "0" if is_sqlite else "FALSE"

        with engine.connect() as conn:
            # 1. Users table columns (Supabase Auth integration)
            if "users" in table_names:
                user_cols = {c["name"] for c in inspector.get_columns("users")}
                user_indexes = {idx["name"] for idx in inspector.get_indexes("users")}

                if "supabase_uid" not in user_cols:
                    conn.execute(
                        text("ALTER TABLE users ADD COLUMN supabase_uid VARCHAR(100);")
                    )
                if "auth_provider" not in user_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE users ADD COLUMN auth_provider VARCHAR(30) DEFAULT 'local';"
                        )
                    )
                if "email_verified" not in user_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE users ADD COLUMN email_verified BOOLEAN DEFAULT {bool_false};"
                        )
                    )
                if "ix_users_supabase_uid" not in user_indexes:
                    conn.execute(
                        text(
                            "CREATE UNIQUE INDEX ix_users_supabase_uid ON users (supabase_uid);"
                        )
                    )
                conn.commit()

            # 2. Emails table columns (Gmail labels, source, deduplication)
            if "emails" in table_names:
                email_cols = {c["name"] for c in inspector.get_columns("emails")}
                email_indexes = {
                    idx["name"] for idx in inspector.get_indexes("emails")
                }
                email_uqs = {
                    uq["name"] for uq in inspector.get_unique_constraints("emails")
                }

                if "gmail_message_id" not in email_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE emails ADD COLUMN gmail_message_id VARCHAR(100);"
                        )
                    )
                if "gmail_thread_id" not in email_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE emails ADD COLUMN gmail_thread_id VARCHAR(100);"
                        )
                    )
                if "gmail_labels" not in email_cols:
                    conn.execute(
                        text("ALTER TABLE emails ADD COLUMN gmail_labels TEXT;")
                    )
                if "source" not in email_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE emails ADD COLUMN source VARCHAR(30) DEFAULT 'manual';"
                        )
                    )
                if "ix_emails_gmail_message_id" not in email_indexes:
                    conn.execute(
                        text(
                            "CREATE INDEX ix_emails_gmail_message_id ON emails (gmail_message_id);"
                        )
                    )
                if (
                    "uq_emails_user_gmail_msg_id" not in email_indexes
                    and "uq_emails_user_gmail_msg_id" not in email_uqs
                ):
                    conn.execute(
                        text(
                            "CREATE UNIQUE INDEX uq_emails_user_gmail_msg_id ON emails (user_id, gmail_message_id);"
                        )
                    )
                conn.commit()
    except Exception:
        pass


def create_app(config_name=None):
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")

    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name["default"]))

    # Ensure upload folder exists
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)

    # Create missing tables and idempotently align existing tables
    with app.app_context():
        db.create_all()
        _ensure_database_schema()

        # Recover interrupted background Gmail sync jobs left over from restarts
        if not app.config.get("TESTING"):
            try:
                from app.models import GmailSyncJob

                GmailSyncJob.query.filter(
                    GmailSyncJob.status.in_(["running", "pending"])
                ).update(
                    {
                        "status": "paused",
                        "error_message": "Paused after server restart. Click Resume to continue from checkpoint.",
                    },
                    synchronize_session=False,
                )
                db.session.commit()
            except Exception:
                db.session.rollback()

    # Context processors for global template variables
    @app.context_processor
    def inject_global_data():
        from app.services.supabase_auth_service import SupabaseAuthService

        sb_configured = SupabaseAuthService.is_configured()
        if current_user.is_authenticated:
            unread_count = Notification.query.filter_by(
                user_id=current_user.id, is_read=False
            ).count()
            user_settings = UserSettings.query.filter_by(
                user_id=current_user.id
            ).first()
            user_theme = user_settings.theme if user_settings else "light"
            from app.models import GmailConnection
            from app.services.gmail_service import GmailService

            gmail_conn = GmailConnection.query.filter_by(
                user_id=current_user.id
            ).first()
            latest_job = GmailService.get_latest_sync_job(current_user.id)
            return {
                "unread_notifications_count": unread_count,
                "user_theme": user_theme,
                "gmail_connected": bool(gmail_conn),
                "gmail_email": gmail_conn.email_address if gmail_conn else None,
                "supabase_configured": sb_configured,
                "active_sync_job": latest_job,
            }
        return {
            "unread_notifications_count": 0,
            "user_theme": "light",
            "gmail_connected": False,
            "gmail_email": None,
            "supabase_configured": sb_configured,
            "active_sync_job": None,
        }

    # Register Blueprints
    from app.routes.analytics import analytics_bp
    from app.routes.api import api_bp
    from app.routes.auth import auth_bp
    from app.routes.calendar import calendar_bp
    from app.routes.chat import chat_bp
    from app.routes.dashboard import dashboard_bp
    from app.routes.emails import emails_bp
    from app.routes.gmail import gmail_bp
    from app.routes.groups import groups_bp
    from app.routes.placement import placement_bp
    from app.routes.planner import planner_bp
    from app.routes.reminders import reminders_bp
    from app.routes.tasks import tasks_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(emails_bp, url_prefix="/emails")
    app.register_blueprint(tasks_bp, url_prefix="/tasks")
    app.register_blueprint(calendar_bp, url_prefix="/calendar")
    app.register_blueprint(reminders_bp, url_prefix="/reminders")
    app.register_blueprint(groups_bp, url_prefix="/groups")
    app.register_blueprint(chat_bp, url_prefix="/chat")
    app.register_blueprint(placement_bp, url_prefix="/placement")
    app.register_blueprint(planner_bp, url_prefix="/planner")
    app.register_blueprint(analytics_bp, url_prefix="/analytics")
    app.register_blueprint(api_bp, url_prefix="/api")
    app.register_blueprint(gmail_bp, url_prefix="/gmail")

    # Initialize background scheduler if not in testing
    if not app.config.get("TESTING"):
        try:
            from app.services.scheduler_service import reminder_scheduler

            reminder_scheduler.init_app(app)
        except Exception as e:
            app.logger.warning(f"Could not start background scheduler: {e}")

    return app
