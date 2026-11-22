from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.models import User, UserProfile, UserSettings, db

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        full_name = request.form.get("full_name", "").strip()

        # Validation
        if not username or not email or not password:
            flash("All required fields must be filled.", "danger")
            return render_template("auth/register.html")

        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/register.html")

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return render_template("auth/register.html")

        existing_user = User.query.filter(
            (User.username == username) | (User.email == email)
        ).first()
        if existing_user:
            flash("Username or email is already registered.", "warning")
            return render_template("auth/register.html")

        # Create user
        user = User(username=username, email=email, full_name=full_name or username)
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

    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    if request.method == "POST":
        login_id = request.form.get("login_id", "").strip()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember"))

        if not login_id or not password:
            flash("Please enter your username/email and password.", "warning")
            return render_template("auth/login.html")

        user = User.query.filter(
            (User.username == login_id) | (User.email == login_id.lower())
        ).first()

        if user and user.check_password(password):
            login_user(user, remember=remember)
            flash(f"Welcome back, {user.full_name or user.username}!", "success")
            next_page = request.args.get("next")
            return redirect(next_page or url_for("dashboard.index"))
        else:
            flash("Invalid username or password. Please try again.", "danger")

    return render_template("auth/login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out safely.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if user:
            # Demonstration password reset workflow
            flash(
                "If an account exists with that email, a password reset link has been dispatched to your inbox.",
                "info",
            )
        else:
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
        current_user.full_name = request.form.get(
            "full_name", current_user.full_name
        ).strip()
        profile.degree = request.form.get("degree", profile.degree).strip()
        profile.branch = request.form.get("branch", profile.branch).strip()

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

        profile.college_name = request.form.get(
            "college_name", profile.college_name
        ).strip()
        profile.phone = request.form.get("phone", profile.phone).strip()
        profile.skills = request.form.get("skills", profile.skills).strip()
        profile.bio = request.form.get("bio", profile.bio).strip()

        db.session.commit()
        flash("Profile details updated successfully.", "success")
        return redirect(url_for("auth.profile"))

    return render_template("profile/index.html", profile=profile)


@auth_bp.route("/change-password", methods=["POST"])
@login_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "")
    confirm_pw = request.form.get("confirm_password", "")

    if not current_user.check_password(current_pw):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("auth.profile"))

    if new_pw != confirm_pw:
        flash("New passwords do not match.", "danger")
        return redirect(url_for("auth.profile"))

    if len(new_pw) < 6:
        flash("New password must be at least 6 characters long.", "danger")
        return redirect(url_for("auth.profile"))

    current_user.set_password(new_pw)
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

    theme = request.form.get("theme", "light")
    settings.theme = "dark" if theme == "dark" else "light"
    db.session.commit()
    return {"status": "success", "theme": settings.theme}
