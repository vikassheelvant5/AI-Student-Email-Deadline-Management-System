import logging
import smtplib
from datetime import datetime
from email.mime.text import MIMEText

from apscheduler.schedulers.background import BackgroundScheduler

logger = logging.getLogger(__name__)


class ReminderScheduler:
    """
    Manages automated background checking of upcoming deadlines.
    Creates structured notifications for:
    - 7-day reminder
    - 3-day reminder
    - 1-day reminder
    - Same-day reminder (due within 12 hours)
    - Overdue alerts
    """

    def __init__(self, app=None):
        self.app = app
        self.scheduler = BackgroundScheduler()

    def init_app(self, app):
        self.app = app
        # Run check every 30 minutes in background, or on trigger
        self.scheduler.add_job(
            func=self.check_deadlines,
            trigger="interval",
            minutes=15,
            id="deadline_reminder_job",
            replace_existing=True,
        )
        self.scheduler.add_job(
            func=self.sync_connected_gmails,
            trigger="interval",
            minutes=30,
            id="gmail_incremental_sync_job",
            replace_existing=True,
        )
        if not self.scheduler.running:
            try:
                self.scheduler.start()
                logger.info("APScheduler deadline monitor started successfully.")
            except Exception as e:
                logger.warning(f"Failed to start APScheduler: {e}")

    def sync_connected_gmails(self):
        """Runs periodic incremental sync across connected Gmail accounts."""
        if not self.app:
            return
        with self.app.app_context():
            from app.models import GmailConnection
            from app.services.gmail_service import GmailService

            connections = GmailConnection.query.all()
            for conn in connections:
                try:
                    latest = GmailService.get_latest_sync_job(conn.user_id)
                    if latest and latest.status in ("running", "pending"):
                        continue
                    mode = "incremental" if conn.history_id else "full"
                    GmailService.start_sync_job(
                        app=self.app,
                        user_id=conn.user_id,
                        sync_mode=mode,
                        run_async=True,
                    )
                except Exception as err:
                    logger.debug(
                        "Scheduled Gmail sync skipped for user %s: %s", conn.user_id, err
                    )

    def check_deadlines(self):
        """Scans pending tasks and generates notifications."""
        if not self.app:
            return

        with self.app.app_context():
            from app.models import Task, db

            now = datetime.utcnow()
            pending_tasks = Task.query.filter(
                Task.status.in_(["Pending", "In Progress", "Overdue"])
            ).all()

            for task in pending_tasks:
                if not task.due_date:
                    continue

                # Auto-mark overdue
                if task.due_date < now and task.status != "Overdue":
                    task.status = "Overdue"
                    db.session.commit()
                    self._create_notification_if_not_exists(
                        user_id=task.user_id,
                        task_id=task.id,
                        notif_type="overdue",
                        title=f"⚠️ Overdue Task: {task.title}",
                        message=f"The deadline for '{task.title}' was {task.due_date.strftime('%b %d, %I:%M %p')}. Please complete it as soon as possible.",
                    )
                    continue

                diff_seconds = (task.due_date - now).total_seconds()
                diff_hours = diff_seconds / 3600.0
                diff_days = diff_seconds / 86400.0

                # 7-day reminder (between 6.8 and 7.2 days)
                if 6.0 <= diff_days <= 7.0:
                    self._create_notification_if_not_exists(
                        user_id=task.user_id,
                        task_id=task.id,
                        notif_type="7-day",
                        title=f"🗓️ 7 Days Left: {task.title}",
                        message=f"You have 7 days remaining for '{task.title}' (Due: {task.due_date.strftime('%b %d')}). Plan your schedule.",
                    )

                # 3-day reminder
                elif 2.0 <= diff_days <= 3.0:
                    self._create_notification_if_not_exists(
                        user_id=task.user_id,
                        task_id=task.id,
                        notif_type="3-day",
                        title=f"⏳ 3 Days Remaining: {task.title}",
                        message=f"Reminder: '{task.title}' is due in 3 days on {task.due_date.strftime('%A, %b %d')}.",
                    )

                # 1-day reminder
                elif 18.0 <= diff_hours <= 26.0:
                    self._create_notification_if_not_exists(
                        user_id=task.user_id,
                        task_id=task.id,
                        notif_type="1-day",
                        title=f"🚨 Due Tomorrow: {task.title}",
                        message=f"Urgent: '{task.title}' is due tomorrow at {task.due_date.strftime('%I:%M %p')}.",
                    )

                # Same-day reminder (due within 12 hours)
                elif 0 < diff_hours <= 12.0:
                    self._create_notification_if_not_exists(
                        user_id=task.user_id,
                        task_id=task.id,
                        notif_type="same-day",
                        title=f"🔥 Due Today ({int(diff_hours)}h left): {task.title}",
                        message=f"Final reminder: '{task.title}' is due today at {task.due_date.strftime('%I:%M %p')}!",
                    )

    def _create_notification_if_not_exists(
        self, user_id, task_id, notif_type, title, message
    ):
        from app.models import Notification, User, UserSettings, db

        # Prevent duplicate reminders of same type for same task
        existing = Notification.query.filter_by(
            user_id=user_id, task_id=task_id, notif_type=notif_type
        ).first()

        if existing:
            return

        notif = Notification(
            user_id=user_id,
            task_id=task_id,
            title=title,
            message=message,
            notif_type=notif_type,
            is_read=False,
            sent_at=datetime.utcnow(),
        )
        db.session.add(notif)
        db.session.commit()

        # Send optional SMTP email if configured
        try:
            settings = UserSettings.query.filter_by(user_id=user_id).first()
            if settings and settings.email_notifications:
                user = User.query.get(user_id)
                if user and user.email:
                    self._send_smtp_email(user.email, title, message)
        except Exception as e:
            logger.debug(f"Email delivery skipped or not configured: {e}")

    def _send_smtp_email(self, recipient_email, subject, body_text):
        mail_server = self.app.config.get("MAIL_SERVER")
        mail_port = self.app.config.get("MAIL_PORT")
        mail_user = self.app.config.get("MAIL_USERNAME")
        mail_pass = self.app.config.get("MAIL_PASSWORD")
        sender = self.app.config.get("MAIL_DEFAULT_SENDER")

        if not mail_user or not mail_pass:
            return  # SMTP credentials not configured, skip gracefully

        msg = MIMEText(body_text)
        msg["Subject"] = f"[Student AI Alert] {subject}"
        msg["From"] = sender
        msg["To"] = recipient_email

        with smtplib.SMTP(mail_server, mail_port, timeout=10) as server:
            if self.app.config.get("MAIL_USE_TLS"):
                server.starttls()
            server.login(mail_user, mail_pass)
            server.sendmail(sender, [recipient_email], msg.as_string())


reminder_scheduler = ReminderScheduler()
