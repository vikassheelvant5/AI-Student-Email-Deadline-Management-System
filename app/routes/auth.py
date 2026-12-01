import logging
from urllib.parse import urlparse

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user

from app.models import GmailConnection, User, UserProfile, UserSettings, db
from app.services.supabase_auth_service import SupabaseAuthService

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    supabase_configured = SupabaseAuthService.is_configured()

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        full_name = request.form.get("full_name", "").strip()

        # Validation
        if not username or not email or not password:
            flash("All required fields must be filled.", "danger")
            return render_template(
                "auth/register.html", supabase_configured=supabase_configured
            )

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template(
                "auth/register.html", supabase_configured=supabase_configured
            )

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return render_template(
                "auth/register.html", supabase_configured=supabase_configured
            )

        existing_user = User.query.filter(
            (User.username == username) | (User.email == email)
        ).first()
        if existing_user:
            flash("Username or email is already registered.", "warning")
            return render_template(
                "auth/register.html", supabase_configured=supabase_configured
            )

        # Create user
        user = User(
            username=username,
            email=email,
            full_name=full_name or username,
            auth_provider="local",
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()

        # Create default profile & settings
        profile = UserProfile(user_id=user.id)
        settings = UserSettings(user_id=user.id)
        db.session.add(profile)
        db.session.add(settings)
        db.session.commit()

        login_user(user)
        flash(
            "Account registered successfully! Welcome to your AI Student Email Workspace.",
            "success",
        )
        return redirect(url_for("dashboard.index"))

    return render_template(
        "auth/register.html", supabase_configured=supabase_configured
    )


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    supabase_configured = SupabaseAuthService.is_configured()

    if request.method == "POST":
        login_id = request.form.get("login_id", "").strip()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember"))

        if not login_id or not password:
            flash("Please enter your username/email and password.", "warning")
            return render_template(
                "auth/login.html", supabase_configured=supabase_configured
            )

        user = User.query.filter(
            (User.username == login_id) | (User.email == login_id.lower())
        ).first()

        if user and user.check_password(password):
            login_user(user, remember=remember)
            flash(f"Welcome back, {user.full_name or user.username}!", "success")
            next_page = (request.args.get("next") or "").strip()
            parsed_next = urlparse(next_page)
            if (
                next_page
                and not parsed_next.scheme
                and not parsed_next.netloc
                and next_page.startswith("/")
                and not next_page.startswith("//")
            ):
                return redirect(next_page)
            return redirect(url_for("dashboard.index"))
        else:
            flash("Invalid username or password. Please try again.", "danger")

    return render_template("auth/login.html", supabase_configured=supabase_configured)


# ---------------------------------------------------------------------
# Supabase Auth: Sign in with Google (Identity Only — Separate from Gmail)
# ---------------------------------------------------------------------
@auth_bp.route("/auth/supabase/setup-guide")
def supabase_setup_guide():
    """Displays configuration instructions for Supabase Sign in with Google."""
    callback_url = (
        current_app.config.get("SUPABASE_REDIRECT_URI")
        or url_for("auth.supabase_callback", _external=True)
    )
    ready, reason = SupabaseAuthService.get_configuration_status()
    return render_template(
        "auth/supabase_setup_guide.html",
        callback_url=callback_url,
        supabase_configured=ready,
        config_reason=None if ready else reason,
    )


@auth_bp.route("/auth/supabase/google")
def supabase_google_login():
    """Initiates Sign in with Google via Supabase Auth PKCE flow (identity only)."""
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    ready, reason = SupabaseAuthService.get_configuration_status()
    callback_url = (
        current_app.config.get("SUPABASE_REDIRECT_URI")
        or url_for("auth.supabase_callback", _external=True)
    )
    if not ready:
        logger.warning("Redirecting /auth/supabase/google to setup guide: %s", reason)
        return render_template(
            "auth/supabase_setup_guide.html",
            callback_url=callback_url,
            supabase_configured=False,
            config_reason=reason,
        )

    try:
        oauth_url = SupabaseAuthService.get_google_signin_url(redirect_to=callback_url)
        logger.info("Redirecting user to Supabase Google OAuth screen (callback=%s)", callback_url)
        return redirect(oauth_url)
    except Exception as err:
        logger.exception("Failed to initiate Supabase Google Auth (callback=%s)", callback_url)
        flash(f"Could not start Google Sign-In via Supabase: {err}", "danger")
        return redirect(url_for("auth.login"))


@auth_bp.route("/auth/supabase/callback")
def supabase_callback():
    """Handles Supabase Auth OAuth callback (?code=... PKCE or #access_token=... fallback)."""
    error = request.args.get("error_description") or request.args.get("error")
    if error:
        logger.warning("Supabase OAuth callback returned error: %s", error)
        SupabaseAuthService.clear_session_artifacts()
        flash(f"Google sign-in was cancelled or denied: {error}", "warning")
        return redirect(url_for("auth.login"))

    auth_code = request.args.get("code", "").strip()
    if auth_code:
        try:
            sb_user_info = SupabaseAuthService.exchange_code_for_user(auth_code)
            user = SupabaseAuthService.find_or_create_local_user(sb_user_info)
            SupabaseAuthService.clear_session_artifacts()
            login_user(user, remember=True)
            logger.info("Supabase Google sign-in completed for user_id=%s (%s)", user.id, user.email)

            has_gmail = bool(
                GmailConnection.query.filter_by(user_id=user.id).first()
            )
            if has_gmail:
                flash(
                    f"Signed in with Google ({user.email}). Welcome back!",
                    "success",
                )
            else:
                flash(
                    f"Signed in with Google ({user.email})! To sync emails, separately click 'Connect Gmail Account' to grant read-only mailbox permission.",
                    "success",
                )
            return redirect(url_for("dashboard.index"))
        except Exception as err:
            SupabaseAuthService.clear_session_artifacts()
            logger.exception("Supabase PKCE callback failed")
            flash(f"Failed to complete Google sign-in via Supabase: {err}", "danger")
            return redirect(url_for("auth.login"))

    logger.info("Supabase callback invoked without query 'code'; rendering fragment handler.")
    # Implicit grant fragment fallback (#access_token=...) if Supabase returns hash fragment
    return render_template(
        "auth/supabase_callback.html",
        verify_url=url_for("auth.supabase_session_verify"),
        login_url=url_for("auth.login"),
    )


@auth_bp.route("/auth/supabase/session", methods=["POST"])
def supabase_session_verify():
    """Verifies implicit-flow Supabase access_token submitted from hash fragment callback."""
    payload = request.get_json(silent=True) or {}
    access_token = (payload.get("access_token") or "").strip()
    if not access_token:
        return jsonify({"status": "error", "message": "Missing access token."}), 400

    try:
        sb_user_info = SupabaseAuthService.verify_access_token(access_token)
        user = SupabaseAuthService.find_or_create_local_user(sb_user_info)
        SupabaseAuthService.clear_session_artifacts()
        login_user(user, remember=True)
        return jsonify({"status": "ok", "redirect": url_for("dashboard.index")})
    except Exception as err:
        logger.error("Supabase token verification failed: %s", err)
        return jsonify({"status": "error", "message": str(err)}), 401


@auth_bp.route("/logout")
@login_required
def logout():
    SupabaseAuthService.clear_session_artifacts()
    logout_user()
    flash("You have been logged out safely.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        flash(
            "If an account exists with that email, a password reset link has been dispatched to your inbox.",
            "info",
        )
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot_password.html")


@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    profile = current_user.profile
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.session.add(profile)
        db.session.commit()

    if request.method == "POST":
        current_user.full_name = (
            request.form.get("full_name") or current_user.full_name or ""
        ).strip()
        profile.degree = (request.form.get("degree") or profile.degree or "B.Tech").strip()
        profile.branch = (request.form.get("branch") or profile.branch or "").strip()

        try:
            profile.cgpa = float(request.form.get("cgpa", profile.cgpa))
        except (ValueError, TypeError):
            pass

        try:
            profile.backlogs = int(request.form.get("backlogs", profile.backlogs))
        except (ValueError, TypeError):
            pass

        try:
            profile.graduation_year = int(
                request.form.get("graduation_year", profile.graduation_year)
            )
        except (ValueError, TypeError):
            pass

        sem_raw = (request.form.get("current_semester") or "").strip()
        if sem_raw == "":
            profile.current_semester = None
        else:
            try:
                sem_val = int(sem_raw)
                if 1 <= sem_val <= 10:
                    profile.current_semester = sem_val
            except (ValueError, TypeError):
                pass

        profile.college_name = (
            request.form.get("college_name") if "college_name" in request.form else (profile.college_name or "")
        ).strip()
        profile.phone = (
            request.form.get("phone") if "phone" in request.form else (profile.phone or "")
        ).strip()
        profile.skills = (
            request.form.get("skills") if "skills" in request.form else (profile.skills or "")
        ).strip()
        profile.bio = (
            request.form.get("bio") if "bio" in request.form else (profile.bio or "")
        ).strip()

        db.session.commit()
        flash("Profile details updated successfully.", "success")
        return redirect(url_for("auth.profile"))

    return render_template(
        "profile/index.html",
        profile=profile,
        gmail_conn=current_user.gmail_connection,
    )


@auth_bp.route("/change-password", methods=["POST"])
@login_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")

    requires_current = (current_user.auth_provider or "local") != "supabase_google"
    if requires_current and not current_user.check_password(current_pw):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("auth.profile"))

    if new_pw != confirm_pw:
        flash("New passwords do not match.", "danger")
        return redirect(url_for("auth.profile"))

    if len(new_pw) < 6:
        flash("New password must be at least 6 characters long.", "danger")
        return redirect(url_for("auth.profile"))

    current_user.set_password(new_pw)
    if current_user.auth_provider == "supabase_google":
        current_user.auth_provider = "both"
    db.session.commit()
    flash("Password updated successfully.", "success")
    return redirect(url_for("auth.profile"))


@auth_bp.route("/toggle-theme", methods=["POST"])
@login_required
def toggle_theme():
    settings = current_user.settings
    if not settings:
        settings = UserSettings(user_id=current_user.id)
        db.session.add(settings)
        db.session.flush()

    settings.theme = "dark" if settings.theme == "light" else "light"
    db.session.commit()
    return {"status": "ok", "theme": settings.theme}
