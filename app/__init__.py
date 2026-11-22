import os

from flask import Flask
from flask_login import LoginManager, current_user

from app.config import config_by_name
from app.models import Notification, User, UserSettings, db

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please log in to access your student dashboard."
login_manager.login_message_category = "info"


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


def _ensure_sqlite_schema():
    """Safely and idempotently adds missing columns to existing SQLite databases on startup."""
    try:
        from sqlalchemy import inspect, text

        engine = db.engine
        if not engine.name.startswith("sqlite"):
            return

        inspector = inspect(engine)
        table_names = inspector.get_table_names()
        if "emails" in table_names:
            cols = {c["name"] for c in inspector.get_columns("emails")}
            with engine.connect() as conn:
                if "gmail_message_id" not in cols:
                    conn.execute(
                        text("ALTER TABLE emails ADD COLUMN gmail_message_id VARCHAR(100);")
                    )
                    conn.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS ix_emails_gmail_message_id ON emails (gmail_message_id);"
                        )
                    )
                    conn.commit()
                if "gmail_thread_id" not in cols:
                    conn.execute(
                        text("ALTER TABLE emails ADD COLUMN gmail_thread_id VARCHAR(100);")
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

    # Ensure SQLite schema parity without deleting existing data
    with app.app_context():
        _ensure_sqlite_schema()

    # Context processors for global template variables
    @app.context_processor
    def inject_global_data():
        if current_user.is_authenticated:
            unread_count = Notification.query.filter_by(
                user_id=current_user.id, is_read=False
            ).count()
            user_settings = UserSettings.query.filter_by(
                user_id=current_user.id
            ).first()
            user_theme = user_settings.theme if user_settings else "light"
            from app.models import GmailConnection
            gmail_conn = GmailConnection.query.filter_by(
                user_id=current_user.id
            ).first()
            return {
                "unread_notifications_count": unread_count,
                "user_theme": user_theme,
                "gmail_connected": bool(gmail_conn),
                "gmail_email": gmail_conn.email_address if gmail_conn else None,
            }
        return {
            "unread_notifications_count": 0,
            "user_theme": "light",
            "gmail_connected": False,
            "gmail_email": None,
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

    # Create tables
    with app.app_context():
        db.create_all()

    return app
