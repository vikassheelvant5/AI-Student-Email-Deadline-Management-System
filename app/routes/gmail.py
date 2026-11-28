import logging

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required

from app.models import GmailConnection
from app.services.gmail_service import GmailService

logger = logging.getLogger(__name__)

gmail_bp = Blueprint("gmail", __name__)


@gmail_bp.route("/guide")
@gmail_bp.route("/setup-guide")
@login_required
def setup_guide():
    """Displays the step-by-step Google Cloud Console OAuth setup guide."""
    return render_template("gmail/setup_guide.html")


@gmail_bp.route("/connect")
@login_required
def connect():
    """
    Initiates separate Google OAuth 2.0 flow strictly for Gmail read-only access
    (gmail.readonly). Independent of Supabase Auth login.
    """
    if not GmailService.is_configured():
        return render_template("gmail/setup_guide.html")

    try:
        redirect_uri = url_for("gmail.callback", _external=True)
        login_hint = (
            current_user.email
            if current_user.email and "@" in current_user.email
            else None
        )
        auth_url, state = GmailService.get_authorization_url(
            redirect_uri=redirect_uri, login_hint=login_hint
        )
        session["oauth_state"] = state
        session["oauth_gmail_user_id"] = current_user.id
        return redirect(auth_url)
    except Exception as err:
        logger.error("Failed to generate Google OAuth URL: %s", err)
        flash(f"Could not initiate Google connection: {err}", "danger")
        return redirect(url_for("dashboard.index"))


@gmail_bp.route("/callback")
@login_required
def callback():
    """Handles OAuth 2.0 callback from Google for Gmail API authorization."""
    error = request.args.get("error")
    if error:
        flash(f"Google authorization cancelled or denied: {error}", "warning")
        return redirect(url_for("dashboard.index"))

    state = session.get("oauth_state")
    req_state = request.args.get("state")
    bound_user_id = session.pop("oauth_gmail_user_id", None)

    if not state or state != req_state or (
        bound_user_id is not None and bound_user_id != current_user.id
    ):
        flash("Invalid OAuth state parameter. Please try connecting again.", "danger")
        return redirect(url_for("dashboard.index"))

    try:
        redirect_uri = url_for("gmail.callback", _external=True)
        credentials, email_address, history_id = (
            GmailService.exchange_code_for_credentials(
                request.url, state=state, redirect_uri=redirect_uri
            )
        )
        GmailService.save_connection(
            current_user.id, credentials, email_address, history_id
        )
        flash(
            f"Successfully authorized read-only Gmail access for {email_address}! You can now run a Full Sync or selectively import emails.",
            "success",
        )
        return redirect(url_for("gmail.inbox"))
    except Exception as err:
        logger.error("OAuth callback error: %s", err)
        flash(f"Failed to complete Gmail authorization: {err}", "danger")
        return redirect(url_for("dashboard.index"))


@gmail_bp.route("/inbox")
@login_required
def inbox():
    """Displays authorized Gmail messages across labels with pagination & background sync."""
    connection = GmailConnection.query.filter_by(user_id=current_user.id).first()
    if not connection:
        return render_template(
            "gmail/connect_landing.html",
            is_configured=GmailService.is_configured(),
        )

    page_token = request.args.get("page_token", "").strip() or None
    query = request.args.get("q", "").strip() or None
    filter_preset = request.args.get("preset", "all")
    valid_presets = {"all", "inbox", "sent", "archived", "unread", "academic"}
    if filter_preset not in valid_presets:
        filter_preset = "all"

    try:
        result = GmailService.list_messages(
            current_user.id,
            max_results=25,
            page_token=page_token,
            query=query,
            preset=filter_preset,
        )
        messages = result["messages"]
        next_page_token = result["next_page_token"]
        result_size = result["result_size_estimate"]
    except Exception as err:
        logger.warning("Error listing Gmail messages: %s", err)
        flash(
            f"Could not fetch Gmail messages: {err}. Please re-authenticate if your token expired.",
            "warning",
        )
        messages = []
        next_page_token = None
        result_size = 0

    sync_job = GmailService.get_latest_sync_job(current_user.id)

    return render_template(
        "gmail/inbox.html",
        connection=connection,
        messages=messages,
        next_page_token=next_page_token,
        result_size=result_size,
        query=request.args.get("q", ""),
        filter_preset=filter_preset,
        sync_job=sync_job,
    )


@gmail_bp.route("/import-selected", methods=["POST"])
@login_required
def import_selected():
    """Imports checked Gmail messages and processes them through the AI pipeline."""
    message_ids = request.form.getlist("selected_messages")
    if not message_ids:
        flash("Please select at least one email message to import.", "warning")
        return redirect(url_for("gmail.inbox"))

    try:
        stats = GmailService.import_and_process_emails(current_user.id, message_ids)
        flash(
            f"Successfully imported and analyzed {stats['imported_count']} email(s)! "
            f"Extracted {stats['tasks_created']} actionable deadline task(s). "
            f"({stats['skipped_count']} duplicate messages skipped).",
            "success",
        )
        return redirect(url_for("emails.list_emails"))
    except Exception as err:
        logger.error("Import processing error: %s", err)
        flash(f"Error processing emails: {err}", "danger")
        return redirect(url_for("gmail.inbox"))


@gmail_bp.route("/quick-sync", methods=["POST"])
@login_required
def quick_sync():
    """Starts an incremental (or full initial) background sync across all new emails."""
    return _trigger_sync(default_mode="incremental")


@gmail_bp.route("/sync/start", methods=["POST"])
@login_required
def sync_start():
    """Starts a background full-mailbox (all pages) or incremental sync job."""
    sync_mode = request.form.get("sync_mode") or (
        request.get_json(silent=True) or {}
    ).get("sync_mode", "full")
    if sync_mode not in ("full", "incremental"):
        sync_mode = "full"
    return _trigger_sync(default_mode=sync_mode)


def _trigger_sync(default_mode="full"):
    """Shared helper to trigger full/incremental background Gmail sync."""
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )
    query_filter = request.form.get("q", "").strip() or None
    sync_mode = default_mode

    conn = GmailConnection.query.filter_by(user_id=current_user.id).first()
    if not conn:
        if wants_json:
            return jsonify({"status": "error", "message": "Gmail not connected."}), 400
        flash("Please connect your Gmail account first.", "warning")
        return redirect(url_for("gmail.inbox"))

    # If incremental requested on first ever sync (no history_id), use full scan
    if sync_mode == "incremental" and not conn.history_id:
        sync_mode = "full"

    try:
        job = GmailService.start_sync_job(
            app=current_app._get_current_object(),
            user_id=current_user.id,
            sync_mode=sync_mode,
            query_filter=query_filter,
            run_async=True,
        )
        label = "Full Mailbox Sync (All Pages)" if sync_mode == "full" else "Incremental Sync"
        if wants_json:
            return jsonify({"status": "ok", "job": job.to_dict()})
        flash(
            f"Started background {label}! Live progress is updating below—you can browse the dashboard safely.",
            "info",
        )
        return redirect(request.referrer or url_for("gmail.inbox"))
    except Exception as err:
        logger.error("Failed to start Gmail sync job: %s", err)
        if wants_json:
            return jsonify({"status": "error", "message": str(err)}), 500
        flash(f"Sync error: {err}", "danger")
        return redirect(url_for("gmail.inbox"))


@gmail_bp.route("/sync/resume", methods=["POST"])
@login_required
def sync_resume():
    """Resumes a paused or interrupted background Gmail import from its page checkpoint."""
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )
    try:
        job = GmailService.resume_sync_job(
            app=current_app._get_current_object(),
            user_id=current_user.id,
            run_async=True,
        )
        if wants_json:
            return jsonify({"status": "ok", "job": job.to_dict()})
        flash("Resumed your Gmail import right from the saved checkpoint!", "info")
        return redirect(request.referrer or url_for("gmail.inbox"))
    except Exception as err:
        if wants_json:
            return jsonify({"status": "error", "message": str(err)}), 400
        flash(f"Could not resume sync: {err}", "warning")
        return redirect(url_for("gmail.inbox"))


@gmail_bp.route("/sync/pause", methods=["POST"])
@login_required
def sync_pause():
    """Pauses an active background Gmail import preserving its checkpoint."""
    job = GmailService.pause_sync_job(current_user.id)
    if (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    ):
        return jsonify({"status": "ok", "job": job.to_dict() if job else None})
    flash("Sync paused cleanly. You can resume anytime.", "info")
    return redirect(request.referrer or url_for("gmail.inbox"))


@gmail_bp.route("/sync/cancel", methods=["POST"])
@login_required
def sync_cancel():
    """Cancels a running or paused Gmail import job."""
    job = GmailService.cancel_sync_job(current_user.id)
    if (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    ):
        return jsonify({"status": "ok", "job": job.to_dict() if job else None})
    flash("Background sync job cancelled.", "info")
    return redirect(request.referrer or url_for("gmail.inbox"))


@gmail_bp.route("/sync/status")
@login_required
def sync_status():
    """Returns real-time JSON progress for the user's background Gmail sync job."""
    conn = GmailConnection.query.filter_by(user_id=current_user.id).first()
    job = GmailService.get_latest_sync_job(current_user.id)
    return jsonify(
        {
            "connected": bool(conn),
            "email_address": conn.email_address if conn else None,
            "last_sync_at": (
                conn.last_sync_at.strftime("%b %d, %Y at %I:%M %p")
                if conn and conn.last_sync_at
                else "Never"
            ),
            "job": job.to_dict() if job else None,
        }
    )


@gmail_bp.route("/disconnect", methods=["GET", "POST"])
@login_required
def disconnect():
    """Disconnects and revokes user's Gmail authorization (keeps StudentAI login active)."""
    success = GmailService.disconnect(current_user.id)
    if success:
        flash(
            "Disconnected your Gmail mailbox successfully and revoked access tokens. Your StudentAI account and imported emails remain intact.",
            "info",
        )
    else:
        flash("No active Gmail account connection found.", "warning")
    return redirect(url_for("dashboard.index"))
