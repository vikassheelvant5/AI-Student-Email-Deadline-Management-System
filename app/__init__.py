import os
import sqlite3
import threading

from flask import Flask, jsonify, request
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFError, CSRFProtect
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import (
    build_engine_options,
    config_by_name,
    is_cloudflare_worker,
    normalize_database_url,
    validate_production_config,
)
from app.models import (
    BackgroundJob,
    GmailConnection,
    GmailSyncJob,
    Notification,
    User,
    UserSettings,
    db,
)
from app.services.cache_service import app_cache

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please log in to access your student dashboard."
login_manager.login_message_category = "info"
csrf = CSRFProtect()

_engine_id_lock = threading.Lock()
_next_engine_id = 0


def get_engine_cache_id(engine=None) -> int:
    """Returns a stable unique integer ID for the current SQLAlchemy Engine."""
    global _next_engine_id
    eng = engine or db.engine
    cid = getattr(eng, "_cache_id", None)
    if cid is None:
        with _engine_id_lock:
            cid = getattr(eng, "_cache_id", None)
            if cid is None:
                _next_engine_id += 1
                cid = _next_engine_id
                eng._cache_id = cid
    return cid


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@event.listens_for(Engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record):
    """Enables SQLite WAL journaling, memory cache, mmap, and busy_timeout."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.execute("PRAGMA cache_size=-16000;")
            cursor.execute("PRAGMA temp_store=MEMORY;")
            cursor.execute("PRAGMA mmap_size=67108864;")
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
                if "content_hash" not in email_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE emails ADD COLUMN content_hash VARCHAR(64);"
                        )
                    )
                if "is_important" not in email_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE emails ADD COLUMN is_important BOOLEAN DEFAULT {bool_false};"
                        )
                    )
                if "response_required" not in email_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE emails ADD COLUMN response_required BOOLEAN DEFAULT {bool_false};"
                        )
                    )
                if "response_reason" not in email_cols:
                    conn.execute(
                        text("ALTER TABLE emails ADD COLUMN response_reason TEXT;")
                    )
                if "ai_insights" not in email_cols:
                    conn.execute(
                        text("ALTER TABLE emails ADD COLUMN ai_insights TEXT;")
                    )
                if "ai_processed_at" not in email_cols:
                    ts_type = "DATETIME" if is_sqlite else "TIMESTAMP"
                    conn.execute(
                        text(f"ALTER TABLE emails ADD COLUMN ai_processed_at {ts_type};")
                    )
                if "ai_edited_by_user" not in email_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE emails ADD COLUMN ai_edited_by_user BOOLEAN DEFAULT {bool_false};"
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
                for idx_sql in (
                    "CREATE INDEX IF NOT EXISTS ix_emails_content_hash ON emails (content_hash);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_arch_recv ON emails (user_id, is_archived, received_date);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_cat_recv ON emails (user_id, category, received_date);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_prio ON emails (user_id, priority);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_read ON emails (user_id, is_read);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_imp ON emails (user_id, is_important);",
                    "CREATE INDEX IF NOT EXISTS ix_emails_user_thread ON emails (user_id, gmail_thread_id);",
                ):
                    conn.execute(text(idx_sql))

            if "user_settings" in table_names:
                us_cols = {c["name"] for c in inspector.get_columns("user_settings")}
                bool_true = "1" if is_sqlite else "TRUE"
                if "same_day_hours" not in us_cols:
                    conn.execute(
                        text("ALTER TABLE user_settings ADD COLUMN same_day_hours INTEGER DEFAULT 12;")
                    )
                if "overdue_alerts" not in us_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE user_settings ADD COLUMN overdue_alerts BOOLEAN DEFAULT {bool_true};"
                        )
                    )

            if "notifications" in table_names:
                notif_cols = {c["name"] for c in inspector.get_columns("notifications")}
                if "is_dismissed" not in notif_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE notifications ADD COLUMN is_dismissed BOOLEAN DEFAULT {bool_false};"
                        )
                    )

            if "gmail_sync_jobs" in table_names:
                gsj_cols = {c["name"] for c in inspector.get_columns("gmail_sync_jobs")}
                if "max_items" not in gsj_cols:
                    conn.execute(
                        text("ALTER TABLE gmail_sync_jobs ADD COLUMN max_items INTEGER;")
                    )

            if "user_profiles" in table_names:
                up_cols = {c["name"] for c in inspector.get_columns("user_profiles")}
                if "current_semester" not in up_cols:
                    conn.execute(
                        text("ALTER TABLE user_profiles ADD COLUMN current_semester INTEGER;")
                    )

            if "placement_requirements" in table_names:
                pr_cols = {c["name"] for c in inspector.get_columns("placement_requirements")}
                if "eligible_semesters" not in pr_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE placement_requirements ADD COLUMN eligible_semesters VARCHAR(100);"
                        )
                    )

            if "study_plans" in table_names:
                sp_cols = {c["name"] for c in inspector.get_columns("study_plans")}
                if "daily_available_hours" not in sp_cols:
                    conn.execute(
                        text(
                            "ALTER TABLE study_plans ADD COLUMN daily_available_hours FLOAT DEFAULT 4.0;"
                        )
                    )
                if "target_hours" not in sp_cols:
                    conn.execute(
                        text("ALTER TABLE study_plans ADD COLUMN target_hours FLOAT DEFAULT 4.0;")
                    )
                if "is_edited" not in sp_cols:
                    conn.execute(
                        text(
                            f"ALTER TABLE study_plans ADD COLUMN is_edited BOOLEAN DEFAULT {bool_false};"
                        )
                    )

            # 3. Remaining hot-path composite indexes across tables
            for idx_sql in (
                "CREATE INDEX IF NOT EXISTS ix_email_summaries_email_id ON email_summaries (email_id);",
                "CREATE INDEX IF NOT EXISTS ix_tasks_user_status_due ON tasks (user_id, status, due_date);",
                "CREATE INDEX IF NOT EXISTS ix_tasks_user_cat ON tasks (user_id, category);",
                "CREATE INDEX IF NOT EXISTS ix_tasks_email_id ON tasks (email_id);",
                "CREATE INDEX IF NOT EXISTS ix_notif_user_read_sent ON notifications (user_id, is_read, sent_at);",
                "CREATE INDEX IF NOT EXISTS ix_notif_user_task_type ON notifications (user_id, task_id, notif_type);",
                "CREATE INDEX IF NOT EXISTS ix_notif_user_dismissed_sent ON notifications (user_id, is_dismissed, sent_at);",
                "CREATE INDEX IF NOT EXISTS ix_notif_user_email_type ON notifications (user_id, email_id, notif_type);",
                "CREATE INDEX IF NOT EXISTS ix_egm_group_id ON email_group_members (group_id);",
                "CREATE INDEX IF NOT EXISTS ix_egm_email_id ON email_group_members (email_id);",
                "CREATE INDEX IF NOT EXISTS ix_placement_req_email_id ON placement_requirements (email_id);",
                "CREATE INDEX IF NOT EXISTS ix_elig_user_req ON eligibility_results (user_id, requirement_id);",
                "CREATE INDEX IF NOT EXISTS ix_cal_user_start ON calendar_events (user_id, start_time);",
                "CREATE INDEX IF NOT EXISTS ix_gsj_user_id_id ON gmail_sync_jobs (user_id, id);",
                "CREATE INDEX IF NOT EXISTS ix_bgjob_user_status_id ON background_jobs (user_id, status, id);",
            ):
                try:
                    conn.execute(text(idx_sql))
                except Exception:
                    pass

            conn.commit()
    except Exception:
        pass


_CACHE_SCOPE_MAP = {
    "emails": "email",
    "email_summaries": "email",
    "tasks": "task",
    "notifications": "notif",
    "gmail_connections": "gmail",
    "gmail_sync_jobs": "gmail",
    "background_jobs": "job",
    "user_settings": "all",
    "user_profiles": "all",
    "email_groups": "all",
    "email_group_members": "all",
    "placement_requirements": "all",
    "eligibility_results": "all",
    "study_subjects": "all",
    "study_topics": "all",
    "study_plans": "all",
    "calendar_events": "all",
}


def _collect_invalidation(session: Session, user_id: int | None, scope: str):
    if not user_id:
        return
    inv = session.info.setdefault("_cache_inv", set())
    inv.add((int(user_id), scope))


@event.listens_for(Session, "after_flush")
def _track_session_mutations(session: Session, _flush_context):
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        tbl = getattr(obj, "__tablename__", None)
        scope = _CACHE_SCOPE_MAP.get(tbl)
        if not scope:
            continue
        uid = getattr(obj, "user_id", None)
        if uid is None and tbl == "email_summaries":
            em = getattr(obj, "email", None)
            uid = getattr(em, "user_id", None) if em else None
        if uid is not None:
            _collect_invalidation(session, uid, scope)


@event.listens_for(Session, "do_orm_execute")
def _track_bulk_execute(execute_state):
    if not (execute_state.is_update or execute_state.is_delete):
        return
    try:
        from flask_login import current_user as cu

        uid = cu.id if getattr(cu, "is_authenticated", False) else None
    except Exception:
        uid = None
    stmt = execute_state.statement
    tbl_name = getattr(getattr(stmt, "table", None), "name", None)
    scope = _CACHE_SCOPE_MAP.get(tbl_name, "all")
    if uid is not None:
        _collect_invalidation(execute_state.session, uid, scope)
    elif tbl_name in _CACHE_SCOPE_MAP:
        execute_state.session.info["_cache_clear_all"] = True


@event.listens_for(Session, "after_commit")
def _flush_cache_invalidations(session: Session):
    try:
        bind = session.get_bind()
    except Exception:
        bind = None
    clear_all = session.info.pop("_cache_clear_all", False)
    inv = session.info.pop("_cache_inv", None)
    if clear_all:
        app_cache.clear_all()
        return
    if inv and bind is not None:
        eng_id = get_engine_cache_id(bind)
        for uid, scope in inv:
            app_cache.bump_revision(eng_id, uid, scope)


@event.listens_for(Session, "after_rollback")
def _clear_pending_invalidations(session: Session):
    session.info.pop("_cache_clear_all", None)
    session.info.pop("_cache_inv", None)


def create_app(config_name=None):
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")

    app = Flask(__name__)
    app.config.from_object(config_by_name.get(config_name, config_by_name["default"]))

    if config_name == "production" and not app.config.get("TESTING"):
        # Ensure live production environment variables (including Worker env bindings) govern config values
        for key in (
            "SECRET_KEY",
            "TOKEN_ENCRYPTION_KEY",
            "GOOGLE_REDIRECT_URI",
            "SUPABASE_REDIRECT_URI",
        ):
            app.config[key] = (os.environ.get(key) or "").strip()

        for opt_key in (
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "SUPABASE_URL",
            "SUPABASE_ANON_KEY",
            "SUPABASE_JWT_SECRET",
            "MAIL_SERVER",
            "MAIL_USERNAME",
            "MAIL_PASSWORD",
            "MAIL_DEFAULT_SENDER",
        ):
            env_val = os.environ.get(opt_key)
            if env_val is not None:
                app.config[opt_key] = env_val.strip()

        if "MAIL_PORT" in os.environ:
            try:
                app.config["MAIL_PORT"] = int(os.environ["MAIL_PORT"])
            except ValueError:
                pass
        if "MAIL_USE_TLS" in os.environ:
            app.config["MAIL_USE_TLS"] = os.environ["MAIL_USE_TLS"].lower() in ("true", "on", "1")
        if "USE_TRANSFORMERS" in os.environ:
            app.config["USE_TRANSFORMERS"] = os.environ["USE_TRANSFORMERS"].lower() in ("true", "on", "1")

        db_url = normalize_database_url(os.environ.get("DATABASE_URL"))
        if db_url:
            final_url, engine_opts = build_engine_options(db_url)
            app.config["SQLALCHEMY_DATABASE_URI"] = final_url
            app.config["SQLALCHEMY_ENGINE_OPTIONS"] = engine_opts

        validate_production_config(app.config)

    # Trust reverse-proxy headers (Render / Cloudflare) so external URLs and HTTPS cookies work
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Ensure upload folder exists (guarded for read-only serverless environments)
    try:
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    except OSError:
        pass

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def handle_csrf_error(_err):
        wants_json = (
            request.is_json
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or request.path.startswith("/api/")
            or request.accept_mimetypes.best == "application/json"
        )
        if wants_json:
            return jsonify({"status": "error", "message": "Invalid or missing CSRF token."}), 400
        return (
            "CSRF validation failed. Please refresh the page and try again.",
            400,
        )

    # Create missing tables and idempotently align existing tables
    with app.app_context():
        db.create_all()
        _ensure_database_schema()

        # Recover interrupted background Gmail & bulk upload jobs left over from restarts
        if not app.config.get("TESTING"):
            try:
                GmailSyncJob.query.filter(
                    GmailSyncJob.status.in_(["running", "pending"])
                ).update(
                    {
                        "status": "paused",
                        "error_message": "Paused after server restart. Click Resume to continue from checkpoint.",
                    },
                    synchronize_session=False,
                )
                BackgroundJob.query.filter(
                    BackgroundJob.status.in_(["running", "pending"])
                ).update(
                    {
                        "status": "failed",
                        "error_message": "Interrupted by server restart.",
                    },
                    synchronize_session=False,
                )
                db.session.commit()
            except Exception:
                db.session.rollback()

    # Context processors for global template variables
    @app.context_processor
    def inject_global_data():
        if request.endpoint == "static":
            return {}

        from app.services.supabase_auth_service import SupabaseAuthService

        sb_configured = SupabaseAuthService.is_configured()
        if not current_user.is_authenticated:
            return {
                "unread_notifications_count": 0,
                "user_theme": "light",
                "gmail_connected": False,
                "gmail_email": None,
                "supabase_configured": sb_configured,
                "active_sync_job": None,
                "active_bg_job": None,
            }

        eng_id = get_engine_cache_id()
        uid = current_user.id
        cached = app_cache.header_cache.get((eng_id, uid, "header"))
        if cached is not None:
            out = dict(cached)
            out["supabase_configured"] = sb_configured
            return out

        unread_count = Notification.query.filter_by(
            user_id=uid, is_read=False, is_dismissed=False
        ).count()
        user_theme = (
            db.session.query(UserSettings.theme)
            .filter_by(user_id=uid)
            .scalar()
            or "light"
        )
        gmail_email = (
            db.session.query(GmailConnection.email_address)
            .filter_by(user_id=uid)
            .scalar()
        )
        latest_sync_row = None
        if gmail_email:
            latest_sync = (
                GmailSyncJob.query.filter_by(user_id=uid)
                .order_by(GmailSyncJob.id.desc())
                .first()
            )
            latest_sync_row = latest_sync.to_dict() if latest_sync else None

        latest_bg = (
            BackgroundJob.query.filter(
                BackgroundJob.user_id == uid,
                BackgroundJob.status.in_(["pending", "running"]),
            )
            .order_by(BackgroundJob.id.desc())
            .first()
        )

        payload = {
            "unread_notifications_count": unread_count,
            "user_theme": user_theme,
            "gmail_connected": bool(gmail_email),
            "gmail_email": gmail_email,
            "active_sync_job": latest_sync_row,
            "active_bg_job": latest_bg.to_dict() if latest_bg else None,
        }
        # Only cache briefly when no active sync/background job needs second-by-second refresh
        ttl = 1.5 if (latest_sync_row and latest_sync_row["status"] in ("running", "pending")) or latest_bg else 15.0
        app_cache.header_cache.set((eng_id, uid, "header"), payload, ttl=ttl)

        out = dict(payload)
        out["supabase_configured"] = sb_configured
        return out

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
    from app.routes.jobs import jobs_bp
    from app.routes.placement import placement_bp
    from app.routes.planner import planner_bp
    from app.routes.reminders import reminders_bp
    from app.routes.settings import settings_bp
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
    app.register_blueprint(jobs_bp, url_prefix="/jobs")
    app.register_blueprint(settings_bp, url_prefix="/settings")

    @app.route("/health", methods=["GET"])
    @app.route("/healthz", methods=["GET"])
    def health_check():
        """Lightweight health-check endpoint for Render."""
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify({"status": "ok", "database": "connected"}), 200
        except Exception:
            return jsonify({"status": "degraded", "database": "unavailable"}), 503

    # Initialize background scheduler (disabled automatically in single-threaded Wasm Workers)
    scheduler_enabled = (
        not is_cloudflare_worker()
        and os.environ.get("SCHEDULER_ENABLED", "true").lower() in ("true", "1", "yes")
    )
    if not app.config.get("TESTING") and scheduler_enabled:
        should_start_scheduler = (not app.debug) or (
            os.environ.get("WERKZEUG_RUN_MAIN") == "true"
        )
        if should_start_scheduler:
            try:
                from app.services.scheduler_service import reminder_scheduler

                reminder_scheduler.init_app(app)
            except Exception as e:
                app.logger.warning(f"Could not start background scheduler: {e}")

    return app
