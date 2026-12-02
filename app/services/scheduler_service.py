import logging
import smtplib
from datetime import datetime
from email.mime.text import MIMEText

try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:  # Serverless / Wasm runtimes (e.g. Cloudflare Workers Cron Triggers)
    BackgroundScheduler = None

logger = logging.getLogger(__name__)


def _classify_deadline_window(
    title_label: str,
    due_dt: datetime,
    now: datetime,
    active_days: set[int],
    same_day_hrs: float,
    allow_overdue: bool,
    is_overdue_status: bool = False,
    noun: str = "Task",
) -> tuple[str, str, str] | None:
    """
    Computes (notif_type, title, message) if due_dt falls into an active
    notification window or overdue state; otherwise returns None.
    """
    if due_dt < now or is_overdue_status:
        if not allow_overdue:
            return None
        return (
            "overdue",
            f"⚠️ Overdue {noun}: {title_label}",
            (
                f"The deadline for '{title_label}' was "
                f"{due_dt.strftime('%b %d, %I:%M %p')}. Please complete it as soon as possible."
            ),
        )

    diff_seconds = (due_dt - now).total_seconds()
    diff_hours = diff_seconds / 3600.0
    diff_days = diff_seconds / 86400.0

    # Check standard & custom day buckets (highest day window first, down to same-day)
    if 7 in active_days and 6.0 <= diff_days <= 7.0:
        return (
            "7-day",
            f"🗓️ 7 Days Left: {title_label}",
            f"You have 7 days remaining for '{title_label}' (Due: {due_dt.strftime('%b %d')}). Plan your schedule.",
        )
    if 3 in active_days and 2.0 <= diff_days <= 3.0:
        return (
            "3-day",
            f"⏳ 3 Days Remaining: {title_label}",
            f"Reminder: '{title_label}' is due in 3 days on {due_dt.strftime('%A, %b %d')}.",
        )
    if 1 in active_days and 18.0 <= diff_hours <= 26.0:
        return (
            "1-day",
            f"🚨 Due Tomorrow: {title_label}",
            f"Urgent: '{title_label}' is due tomorrow at {due_dt.strftime('%I:%M %p')}.",
        )
    if 0 in active_days and 0 < diff_hours <= same_day_hrs:
        return (
            "same-day",
            f"🔥 Due Today ({int(diff_hours)}h left): {title_label}",
            f"Final reminder: '{title_label}' is due today at {due_dt.strftime('%I:%M %p')}!",
        )

    # Support any additional configured reminder days (e.g. 14, 5, 2)
    for d in sorted(active_days, reverse=True):
        if d in (0, 1, 3, 7) or d < 1:
            continue
        if (d - 1.0) <= diff_days <= float(d):
            return (
                f"{d}-day",
                f"🗓️ {d} Days Left: {title_label}",
                f"Reminder: '{title_label}' is due in {d} days ({due_dt.strftime('%b %d, %I:%M %p')}).",
            )
    return None


class ReminderScheduler:
    """
    Manages automated background checking of upcoming deadlines.
    Creates structured notifications for configured day windows (e.g., 7/3/1/same-day)
    and overdue tasks, across both Tasks and CalendarEvent deadlines.
    """

    def __init__(self, app=None):
        self.app = app
        self.scheduler = BackgroundScheduler() if BackgroundScheduler is not None else None

    def init_app(self, app):
        self.app = app
        if self.scheduler is None:
            logger.info("APScheduler unavailable; relying on external Cron trigger.")
            return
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
        """Scans pending tasks and standalone calendar deadlines without N+1 queries or duplicates."""
        if not self.app:
            return

        with self.app.app_context():
            from app.models import CalendarEvent, Notification, Task, User, UserSettings, db

            now = datetime.utcnow()

            # 1. Batch mark overdue tasks cleanly via indexed UPDATE
            Task.query.filter(
                Task.status.in_(["Pending", "In Progress"]),
                Task.due_date.isnot(None),
                Task.due_date < now,
            ).update({"status": "Overdue"}, synchronize_session=False)
            db.session.commit()

            active_tasks = Task.query.filter(
                Task.status.in_(["Pending", "In Progress", "Overdue"]),
                Task.due_date.isnot(None),
            ).all()

            # Standalone upcoming calendar events not linked to a task
            standalone_events = CalendarEvent.query.filter(
                CalendarEvent.task_id.is_(None),
                CalendarEvent.start_time >= now,
            ).all()

            if not active_tasks and not standalone_events:
                return

            uids = list(
                {t.user_id for t in active_tasks} | {ev.user_id for ev in standalone_events}
            )
            settings_map = {
                s.user_id: s
                for s in UserSettings.query.filter(UserSettings.user_id.in_(uids)).all()
            }
            user_email_map = dict(
                db.session.query(User.id, User.email).filter(User.id.in_(uids)).all()
            )

            # Include ALL existing notifications (including dismissed ones!) so
            # dismissed reminders are never recreated.
            existing_rows = (
                db.session.query(
                    Notification.user_id,
                    Notification.task_id,
                    Notification.email_id,
                    Notification.notif_type,
                    Notification.title,
                )
                .filter(Notification.user_id.in_(uids))
                .all()
            )
            existing_task_notifs = {
                (u, tid, ntype) for u, tid, _eid, ntype, _t in existing_rows if tid is not None
            }
            existing_event_notifs = {
                (u, eid, ntype, title)
                for u, tid, eid, ntype, title in existing_rows
                if tid is None
            }

            pending_email_sends = []
            created_any = False

            def _user_prefs(uid: int):
                settings = settings_map.get(uid)
                active_days = (
                    set(settings.get_reminder_days_list()) if settings else {7, 3, 1, 0}
                )
                allow_inapp = True if settings is None else bool(settings.browser_notifications)
                allow_email = bool(settings and settings.email_notifications)
                allow_overdue = (
                    True
                    if settings is None
                    else bool(getattr(settings, "overdue_alerts", True))
                )
                same_day_hrs = (
                    float(getattr(settings, "same_day_hours", 12) or 12)
                    if settings
                    else 12.0
                )
                return active_days, allow_inapp, allow_email, allow_overdue, same_day_hrs

            for task in active_tasks:
                active_days, allow_inapp, allow_email, allow_overdue, same_day_hrs = (
                    _user_prefs(task.user_id)
                )
                alert = _classify_deadline_window(
                    title_label=task.title,
                    due_dt=task.due_date,
                    now=now,
                    active_days=active_days,
                    same_day_hrs=same_day_hrs,
                    allow_overdue=allow_overdue,
                    is_overdue_status=(task.status == "Overdue"),
                    noun="Task",
                )
                if not alert:
                    continue
                notif_type, title, message = alert
                key = (task.user_id, task.id, notif_type)
                if key in existing_task_notifs:
                    continue
                existing_task_notifs.add(key)

                if allow_inapp:
                    db.session.add(
                        Notification(
                            user_id=task.user_id,
                            task_id=task.id,
                            email_id=task.email_id,
                            title=title,
                            message=message,
                            notif_type=notif_type,
                            is_read=False,
                            is_dismissed=False,
                            sent_at=now,
                        )
                    )
                    created_any = True

                if allow_email and user_email_map.get(task.user_id):
                    pending_email_sends.append(
                        (user_email_map[task.user_id], title, message)
                    )

            for ev in standalone_events:
                active_days, allow_inapp, allow_email, _allow_overdue, same_day_hrs = (
                    _user_prefs(ev.user_id)
                )
                alert = _classify_deadline_window(
                    title_label=ev.title,
                    due_dt=ev.start_time,
                    now=now,
                    active_days=active_days,
                    same_day_hrs=same_day_hrs,
                    allow_overdue=False,
                    noun="Deadline",
                )
                if not alert:
                    continue
                notif_type, title, message = alert
                ev_key = (ev.user_id, ev.email_id, notif_type, title)
                if ev_key in existing_event_notifs:
                    continue
                existing_event_notifs.add(ev_key)

                if allow_inapp:
                    db.session.add(
                        Notification(
                            user_id=ev.user_id,
                            task_id=None,
                            email_id=ev.email_id,
                            title=title,
                            message=message,
                            notif_type=notif_type,
                            is_read=False,
                            is_dismissed=False,
                            sent_at=now,
                        )
                    )
                    created_any = True

                if allow_email and user_email_map.get(ev.user_id):
                    pending_email_sends.append(
                        (user_email_map[ev.user_id], title, message)
                    )

            if created_any:
                db.session.commit()

            for recip, subj, msg_body in pending_email_sends:
                try:
                    self._send_smtp_email(recip, subj, msg_body)
                except Exception as e:
                    logger.debug(f"Email delivery skipped or not configured: {e}")

    def _send_smtp_email(self, recipient_email, subject, body_text):
        mail_server = self.app.config.get("MAIL_SERVER")
        mail_port = self.app.config.get("MAIL_PORT")
        mail_user = (self.app.config.get("MAIL_USERNAME") or "").strip()
        mail_pass = (self.app.config.get("MAIL_PASSWORD") or "").strip()
        sender = self.app.config.get("MAIL_DEFAULT_SENDER")

        if (
            not mail_user
            or not mail_pass
            or "your_" in mail_user.lower()
            or "your_" in mail_pass.lower()
        ):
            return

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
