import logging

from flask import (
    Blueprint,
    flash,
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
    """Initiates Google OAuth 2.0 flow to authorize Gmail read-only access."""
    if not GmailService.is_configured():
        return render_template("gmail/setup_guide.html")

    try:
        redirect_uri = url_for("gmail.callback", _external=True)
        auth_url, state = GmailService.get_authorization_url(redirect_uri=redirect_uri)
        session["oauth_state"] = state
        return redirect(auth_url)
    except Exception as err:
        logger.error("Failed to generate Google OAuth URL: %s", err)
        flash(f"Could not initiate Google connection: {err}", "danger")
        return redirect(url_for("dashboard.index"))


@gmail_bp.route("/callback")
@login_required
def callback():
    """Handles OAuth 2.0 callback from Google."""
    error = request.args.get("error")
    if error:
        flash(f"Google authorization cancelled or denied: {error}", "warning")
        return redirect(url_for("dashboard.index"))

    state = session.get("oauth_state")
    req_state = request.args.get("state")

    if not state or state != req_state:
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
            f"🎉 Successfully connected to Gmail as {email_address}! You can now select emails to analyze.",
            "success",
        )
        return redirect(url_for("gmail.inbox"))
    except Exception as err:
        logger.error("OAuth callback error: %s", err)
        flash(f"Failed to complete Google authentication: {err}", "danger")
        return redirect(url_for("dashboard.index"))


@gmail_bp.route("/inbox")
@login_required
def inbox():
    """Displays authorized Gmail messages with pagination and selective import."""
    connection = GmailConnection.query.filter_by(user_id=current_user.id).first()
    if not connection:
        return render_template(
            "gmail/connect_landing.html",
            is_configured=GmailService.is_configured(),
        )

    page_token = request.args.get("page_token", "").strip() or None
    query = request.args.get("q", "").strip() or None
    filter_preset = request.args.get("preset", "all")

    # Map presets to Gmail search operators
    if filter_preset == "unread":
        query = f"is:unread {query or ''}".strip()
    elif filter_preset == "academic":
        query = f"(college OR university OR assignment OR exam OR placement OR deadline) {query or ''}".strip()

    try:
        result = GmailService.list_messages(
            current_user.id, max_results=15, page_token=page_token, query=query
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

    return render_template(
        "gmail/inbox.html",
        connection=connection,
        messages=messages,
        next_page_token=next_page_token,
        result_size=result_size,
        query=request.args.get("q", ""),
        filter_preset=filter_preset,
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
        stats = GmailService.import_and_process_emails(
            current_user.id, message_ids
        )
        flash(
            f"✨ Successfully imported and analyzed {stats['imported_count']} email(s)! "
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
    """Automatically synchronizes and processes latest un-imported emails."""
    try:
        result = GmailService.list_messages(current_user.id, max_results=10)
        unimported_ids = [
            m["id"] for m in result.get("messages", []) if not m["already_imported"]
        ]
        if not unimported_ids:
            flash("Your inbox is already up to date! No new emails found to import.", "info")
            return redirect(url_for("gmail.inbox"))

        stats = GmailService.import_and_process_emails(
            current_user.id, unimported_ids
        )
        flash(
            f"⚡ Quick-sync completed! Imported {stats['imported_count']} new email(s) "
            f"and scheduled {stats['tasks_created']} task(s).",
            "success",
        )
        return redirect(url_for("emails.list_emails"))
    except Exception as err:
        logger.error("Quick sync error: %s", err)
        flash(f"Sync error: {err}", "danger")
        return redirect(url_for("gmail.inbox"))


@gmail_bp.route("/disconnect", methods=["GET", "POST"])
@login_required
def disconnect():
    """Disconnects and revokes user's Gmail authorization."""
    success = GmailService.disconnect(current_user.id)
    if success:
        flash("Disconnected your Gmail account successfully. Access tokens have been revoked.", "info")
    else:
        flash("No active Gmail account connection found.", "warning")
    return redirect(url_for("dashboard.index"))
