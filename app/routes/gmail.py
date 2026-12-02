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

from app.config import is_cloudflare_worker
from app.models import GmailConnection, db
from app.services.gmail_service import GmailAuthExpiredError, GmailService

logger = logging.getLogger(__name__)

gmail_bp = Blueprint("gmail", __name__)


def _should_run_gmail_bg_async() -> bool:
    """Return False under TESTING, Cloudflare Workers, or in-memory SQLite."""
    return not (
        bool(current_app.config.get("TESTING"))
        or is_cloudflare_worker()
        or db.engine.url.database == ":memory:"
        or ":memory:" in str(current_app.config.get("SQLALCHEMY_DATABASE_URI", ""))
    )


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
    Persists CSRF state, redirect_uri, and PKCE code_verifier in Flask session.
    """
    if not GmailService.is_configured():
        return render_template("gmail/setup_guide.html")

    try:
        callback_url = url_for("gmail.callback", _external=True)
        redirect_uri = GmailService.resolve_redirect_uri(
            request.host, callback_url
        )
        login_hint = (
            current_user.email
            if current_user.email and "@" in current_user.email
            else None
        )
        auth_url, state, code_verifier = GmailService.start_authorization_flow(
            redirect_uri=redirect_uri, login_hint=login_hint
        )
        session["oauth_state"] = state
        session["oauth_gmail_user_id"] = current_user.id
        session["gmail_oauth_redirect_uri"] = redirect_uri
        if code_verifier:
            session["gmail_code_verifier"] = code_verifier
        else:
            session.pop("gmail_code_verifier", None)
        session.modified = True
        return redirect(auth_url)
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        logger.error("Failed to generate Google OAuth URL: %s", safe_err)
        flash(f"Could not initiate Google connection: {safe_err}", "danger")
        return redirect(url_for("dashboard.index"))


@gmail_bp.route("/callback")
@login_required
def callback():
    """Handles OAuth 2.0 callback from Google for Gmail API authorization."""
    error = request.args.get("error")
    if error:
        session.pop("oauth_state", None)
        session.pop("oauth_gmail_user_id", None)
        session.pop("gmail_code_verifier", None)
        session.pop("gmail_oauth_redirect_uri", None)
        logger.warning("Google OAuth authorization denied/cancelled: %s", error)
        flash(f"Google authorization cancelled or denied: {error}", "warning")
        return redirect(url_for("dashboard.index"))

    state = session.pop("oauth_state", None)
    req_state = request.args.get("state")
    bound_user_id = session.pop("oauth_gmail_user_id", None)
    code_verifier = session.pop("gmail_code_verifier", None)
    saved_redirect_uri = session.pop("gmail_oauth_redirect_uri", None)

    if not state or state != req_state or (
        bound_user_id is not None and bound_user_id != current_user.id
    ):
        logger.warning(
            "Invalid Gmail OAuth state or user mismatch (user_id=%s, state_present=%s, user_match=%s)",
            current_user.id,
            bool(state),
            bound_user_id == current_user.id if bound_user_id is not None else True,
        )
        flash("Invalid OAuth state parameter. Please try connecting again.", "danger")
        return redirect(url_for("dashboard.index"))

    if not code_verifier:
        logger.warning(
            "Gmail OAuth callback missing PKCE code_verifier in session for user_id=%s "
            "(host=%s). Session cookie may have dropped across domains (localhost vs 127.0.0.1).",
            current_user.id,
            request.host,
        )
        flash(
            "Your OAuth verification session expired or switched domains (keep using 127.0.0.1:5000 consistently). Please click Connect Gmail Account again.",
            "warning",
        )
        return redirect(url_for("dashboard.index"))

    try:
        redirect_uri = saved_redirect_uri or url_for("gmail.callback", _external=True)
        credentials, email_address, history_id = (
            GmailService.exchange_code_for_credentials(
                request.url,
                state=state,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
            )
        )
        GmailService.save_connection(
            current_user.id, credentials, email_address, history_id
        )
        logger.info(
            "Gmail OAuth connection saved securely for user_id=%s (mailbox=%s)",
            current_user.id,
            email_address,
        )
        flash(
            f"Successfully authorized read-only Gmail access for {email_address}! You can now run a Full Sync or selectively import emails.",
            "success",
        )
        return redirect(url_for("gmail.inbox"))
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        logger.error("Gmail OAuth callback failed for user_id=%s: %s", current_user.id, safe_err)
        flash(f"Failed to complete Gmail authorization: {safe_err}", "danger")
        return redirect(url_for("dashboard.index"))


_VALID_INBOX_PRESETS = {"all", "inbox", "sent", "archived", "unread", "academic"}


def _parse_inbox_filters():
    """Extracts sanitized page_token, search query, and folder preset from request args."""
    page_token = request.args.get("page_token", "").strip() or None
    raw_query = request.args.get("q", "")
    query = raw_query.strip() or None
    filter_preset = request.args.get("preset", "all")
    if filter_preset not in _VALID_INBOX_PRESETS:
        filter_preset = "all"
    return page_token, raw_query, query, filter_preset


@gmail_bp.route("/inbox")
@login_required
def inbox():
    """Displays authorized Gmail messages across labels with single-page infinite scroll."""
    connection = GmailConnection.query.filter_by(user_id=current_user.id).first()
    if not connection:
        return render_template(
            "gmail/connect_landing.html",
            is_configured=GmailService.is_configured(),
        )

    page_token, raw_query, query, filter_preset = _parse_inbox_filters()
    auth_expired = False
    gmail_error = None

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
    except GmailAuthExpiredError as err:
        auth_expired = True
        gmail_error = GmailService.redact_sensitive_error(err)
        logger.warning("Gmail token expired for user_id=%s: %s", current_user.id, gmail_error)
        flash(
            "Your Gmail authorization has expired or was revoked. Please reconnect Gmail below—all existing imported emails remain safe.",
            "warning",
        )
        messages = []
        next_page_token = None
        result_size = 0
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        gmail_error = safe_err
        logger.warning("Error listing Gmail messages: %s", safe_err)
        flash(
            f"Could not fetch Gmail messages: {safe_err}. Please retry or reconnect Gmail if needed.",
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
        query=raw_query,
        filter_preset=filter_preset,
        sync_job=sync_job,
        auth_expired=auth_expired,
        gmail_error=gmail_error,
    )


@gmail_bp.route("/inbox/messages")
@login_required
def inbox_messages():
    """Returns the next batch of Gmail messages as JSON for infinite scroll."""
    connection = GmailConnection.query.filter_by(user_id=current_user.id).first()
    if not connection:
        return jsonify(
            {"status": "error", "message": "Gmail account is not connected."}
        ), 400

    page_token, _, query, filter_preset = _parse_inbox_filters()

    try:
        result = GmailService.list_messages(
            current_user.id,
            max_results=25,
            page_token=page_token,
            query=query,
            preset=filter_preset,
        )
        return jsonify(
            {
                "status": "ok",
                "messages": result["messages"],
                "next_page_token": result["next_page_token"],
                "result_size": result["result_size_estimate"],
            }
        )
    except GmailAuthExpiredError as err:
        safe_err = GmailService.redact_sensitive_error(err)
        return (
            jsonify(
                {
                    "status": "error",
                    "auth_expired": True,
                    "reconnect_url": url_for("gmail.connect"),
                    "message": safe_err,
                }
            ),
            401,
        )
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        logger.warning("Error loading more Gmail messages: %s", safe_err)
        return jsonify({"status": "error", "message": safe_err}), 500


@gmail_bp.route("/import-selected", methods=["POST"])
@login_required
def import_selected():
    """Imports checked Gmail messages; offloads batches > 5 messages to background worker."""
    message_ids = request.form.getlist("selected_messages")
    if not message_ids:
        flash("Please select at least one email message to import.", "warning")
        return redirect(url_for("gmail.inbox"))

    try:
        from app.services.background_jobs import BackgroundJobService

        if len(message_ids) > 5 and _should_run_gmail_bg_async():
            job = BackgroundJobService.start_gmail_selective_import_job(
                app=current_app._get_current_object(),
                user_id=current_user.id,
                message_ids=message_ids,
                run_async=True,
            )
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"status": "queued", "job": job.to_dict()})
            flash(
                f"Queued {len(message_ids)} selected Gmail emails for AI processing in background.",
                "info",
            )
            return redirect(url_for("emails.list_emails", job_id=job.id))

        stats = GmailService.import_and_process_emails(current_user.id, message_ids)
        flash(
            f"Successfully imported and analyzed {stats['imported_count']} email(s)! "
            f"Extracted {stats['tasks_created']} actionable deadline task(s). "
            f"({stats['skipped_count']} duplicate messages skipped).",
            "success",
        )
        return redirect(url_for("emails.list_emails"))
    except GmailAuthExpiredError as err:
        safe_err = GmailService.redact_sensitive_error(err)
        flash(f"{safe_err}", "warning")
        return redirect(url_for("gmail.inbox"))
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        logger.error("Import processing error: %s", safe_err)
        flash(f"Error processing emails: {safe_err}", "danger")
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
    payload = request.get_json(silent=True) or {}
    query_filter = (request.form.get("q") or payload.get("q") or "").strip() or None
    raw_limit = request.form.get("max_items") or payload.get("max_items")
    max_items = None
    if raw_limit is not None and str(raw_limit).strip().lower() not in ("", "all", "0", "none"):
        try:
            parsed = int(str(raw_limit).strip())
            if parsed > 0:
                max_items = parsed
        except ValueError:
            max_items = None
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
            max_items=max_items,
            run_async=_should_run_gmail_bg_async(),
        )
        label = (
            f"Mailbox Sync (up to {max_items} emails)"
            if sync_mode == "full" and max_items
            else ("Full Mailbox Sync (All Pages)" if sync_mode == "full" else "Incremental Sync")
        )
        if wants_json:
            return jsonify({"status": "ok", "job": job.to_dict()})
        flash(
            f"Started background {label}! Live progress is updating below—you can browse the dashboard safely.",
            "info",
        )
        return redirect(request.referrer or url_for("gmail.inbox"))
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        logger.error("Failed to start Gmail sync job: %s", safe_err)
        if wants_json:
            return jsonify({"status": "error", "message": safe_err}), 500
        flash(f"Sync error: {safe_err}", "danger")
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
            run_async=_should_run_gmail_bg_async(),
        )
        if wants_json:
            return jsonify({"status": "ok", "job": job.to_dict()})
        flash("Resumed your Gmail import right from the saved checkpoint!", "info")
        return redirect(request.referrer or url_for("gmail.inbox"))
    except Exception as err:
        safe_err = GmailService.redact_sensitive_error(err)
        if wants_json:
            return jsonify({"status": "error", "message": safe_err}), 400
        flash(f"Could not resume sync: {safe_err}", "warning")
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


@gmail_bp.route("/disconnect", methods=["POST"])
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
