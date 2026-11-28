"""
Supabase Authentication Service for 'Sign in with Google'.
Strictly handles user identity authentication (separate from Gmail mailbox OAuth scopes).
"""

import logging
import re
import secrets

import jwt
from flask import current_app, has_request_context, session
from sqlalchemy import func
from supabase import ClientOptions, create_client
from supabase_auth import SyncSupportedStorage

from app.models import User, UserProfile, UserSettings, db

logger = logging.getLogger(__name__)


class FlaskSessionStorage(SyncSupportedStorage):
    """Per-request storage adapter persisting Supabase PKCE code verifiers in Flask session."""

    _PREFIX = "_sb_auth:"

    def __init__(self):
        self._memory_fallback = {}

    def get_item(self, key: str) -> str | None:
        store_key = f"{self._PREFIX}{key}"
        if has_request_context():
            return session.get(store_key)
        return self._memory_fallback.get(store_key)

    def set_item(self, key: str, value: str) -> None:
        store_key = f"{self._PREFIX}{key}"
        if has_request_context():
            session[store_key] = value
            session.modified = True
        else:
            self._memory_fallback[store_key] = value

    def remove_item(self, key: str) -> None:
        store_key = f"{self._PREFIX}{key}"
        if has_request_context():
            session.pop(store_key, None)
            session.modified = True
        else:
            self._memory_fallback.pop(store_key, None)


class SupabaseAuthService:
    """Service layer managing Supabase Auth Sign-In with Google and local user mapping."""

    @staticmethod
    def is_configured() -> bool:
        """Returns True when valid Supabase URL and Anon Key are configured."""
        url = (current_app.config.get("SUPABASE_URL") or "").strip()
        key = (current_app.config.get("SUPABASE_ANON_KEY") or "").strip()
        if not url or not key:
            return False
        if "your-project-ref" in url or "your_supabase_anon_key" in key:
            return False
        return url.startswith(("http://", "https://"))

    @staticmethod
    def create_supabase_client(storage=None):
        """Creates a configured Supabase sync client using PKCE flow and Flask session storage."""
        url = (current_app.config.get("SUPABASE_URL") or "").strip()
        key = (current_app.config.get("SUPABASE_ANON_KEY") or "").strip()
        if not url or not key:
            raise ValueError(
                "Supabase Auth is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY in .env."
            )

        storage_adapter = storage or FlaskSessionStorage()
        options = ClientOptions(
            storage=storage_adapter,
            flow_type="pkce",
            auto_refresh_token=False,
            persist_session=True,
        )
        return create_client(url, key, options=options)

    @classmethod
    def get_google_signin_url(cls, redirect_to: str, storage=None) -> str:
        """
        Generates Supabase OAuth URL for 'Sign in with Google' (identity only).
        Note: Never requests Gmail mailbox scopes here; those belong exclusively
        to the separate Google OAuth Gmail authorization flow.
        """
        client = cls.create_supabase_client(storage=storage)
        response = client.auth.sign_in_with_oauth(
            {
                "provider": "google",
                "options": {
                    "redirect_to": redirect_to,
                },
            }
        )
        if not response or not getattr(response, "url", None):
            raise ValueError("Supabase did not return an OAuth authorization URL.")
        return response.url

    @classmethod
    def exchange_code_for_user(cls, auth_code: str, storage=None) -> dict:
        """Exchanges Supabase PKCE auth_code for a verified user session."""
        client = cls.create_supabase_client(storage=storage)
        auth_response = client.auth.exchange_code_for_session({"auth_code": auth_code})
        sb_user = getattr(auth_response, "user", None)
        sb_session = getattr(auth_response, "session", None)

        if not sb_user and sb_session and getattr(sb_session, "access_token", None):
            user_res = client.auth.get_user(sb_session.access_token)
            sb_user = getattr(user_res, "user", None)

        if not sb_user:
            raise ValueError("Could not retrieve user profile from Supabase session.")

        # Validate access token signature locally if SUPABASE_JWT_SECRET is provided
        jwt_secret = (current_app.config.get("SUPABASE_JWT_SECRET") or "").strip()
        if jwt_secret and sb_session and getattr(sb_session, "access_token", None):
            cls._verify_jwt_signature(sb_session.access_token, jwt_secret)

        return cls._extract_user_info(sb_user)

    @classmethod
    def verify_access_token(cls, access_token: str, storage=None) -> dict:
        """Verifies a Supabase JWT access token (used for implicit flow fallback)."""
        if not access_token:
            raise ValueError("Missing Supabase access token.")

        jwt_secret = (current_app.config.get("SUPABASE_JWT_SECRET") or "").strip()
        if jwt_secret:
            cls._verify_jwt_signature(access_token, jwt_secret)

        client = cls.create_supabase_client(storage=storage)
        user_res = client.auth.get_user(access_token)
        sb_user = getattr(user_res, "user", None)
        if not sb_user:
            raise ValueError("Invalid or expired Supabase access token.")

        return cls._extract_user_info(sb_user)

    @staticmethod
    def _verify_jwt_signature(token: str, jwt_secret: str) -> dict:
        """Validates Supabase HS256 JWT signature and audience claim."""
        try:
            return jwt.decode(
                token,
                jwt_secret,
                algorithms=["HS256"],
                audience="authenticated",
            )
        except jwt.PyJWTError as err:
            raise ValueError(f"Supabase token verification failed: {err}") from err

    @staticmethod
    def _extract_user_info(sb_user) -> dict:
        """Normalizes a Supabase User model into a verified user info dict."""
        metadata = getattr(sb_user, "user_metadata", None) or {}
        app_meta = getattr(sb_user, "app_metadata", None) or {}
        email = (getattr(sb_user, "email", None) or metadata.get("email") or "").strip().lower()
        supabase_uid = str(getattr(sb_user, "id", "") or "").strip()

        if not supabase_uid or not email:
            raise ValueError("Authenticated Google account did not provide a valid email address.")

        email_verified = bool(
            getattr(sb_user, "email_confirmed_at", None)
            or getattr(sb_user, "confirmed_at", None)
            or metadata.get("email_verified")
        )
        full_name = (
            metadata.get("full_name")
            or metadata.get("name")
            or email.split("@")[0]
        )
        avatar_url = metadata.get("avatar_url") or metadata.get("picture")
        provider = app_meta.get("provider", "google")

        return {
            "supabase_uid": supabase_uid,
            "email": email,
            "email_verified": email_verified,
            "full_name": str(full_name).strip()[:120],
            "avatar_url": str(avatar_url).strip()[:255] if avatar_url else None,
            "provider": provider,
        }

    @classmethod
    def find_or_create_local_user(cls, sb_user_info: dict) -> User:
        """
        Finds an existing StudentAI user linked to this Supabase UID or verified email,
        or provisions a brand new isolated User + UserProfile + UserSettings record.
        """
        supabase_uid = sb_user_info["supabase_uid"]
        email = sb_user_info["email"].strip().lower()
        email_verified = bool(sb_user_info.get("email_verified"))

        # 1. Exact Supabase UID match
        user = User.query.filter_by(supabase_uid=supabase_uid).first()
        if user:
            changed = False
            if email_verified and not user.email_verified:
                user.email_verified = True
                changed = True
            if sb_user_info.get("full_name") and not user.full_name:
                user.full_name = sb_user_info["full_name"]
                changed = True
            if changed:
                db.session.commit()
            cls._ensure_profile_and_settings(user)
            return user

        # 2. Safe email reconciliation (only when provider verified the email!)
        if email_verified:
            existing_by_email = User.query.filter(
                func.lower(User.email) == email
            ).first()
            if existing_by_email:
                # Reject linking if already bound to a different supabase_uid
                if (
                    existing_by_email.supabase_uid
                    and existing_by_email.supabase_uid != supabase_uid
                ):
                    raise ValueError(
                        "This email is already associated with a different identity account."
                    )
                existing_by_email.supabase_uid = supabase_uid
                existing_by_email.email_verified = True
                if existing_by_email.auth_provider == "local":
                    existing_by_email.auth_provider = "both"
                if sb_user_info.get("full_name") and not existing_by_email.full_name:
                    existing_by_email.full_name = sb_user_info["full_name"]
                db.session.commit()
                cls._ensure_profile_and_settings(existing_by_email)
                return existing_by_email

        # 3. Create new isolated local StudentAI user
        username = cls._generate_unique_username(email)
        user = User(
            username=username,
            email=email,
            full_name=sb_user_info.get("full_name") or username,
            avatar=sb_user_info.get("avatar_url") or "default_avatar.png",
            supabase_uid=supabase_uid,
            auth_provider="supabase_google",
            email_verified=email_verified,
        )
        # Cryptographically random unusable password prevents empty-password logins
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        db.session.flush()

        profile = UserProfile(user_id=user.id)
        settings = UserSettings(user_id=user.id)
        db.session.add(profile)
        db.session.add(settings)
        db.session.commit()
        return user

    @staticmethod
    def _ensure_profile_and_settings(user: User):
        """Ensures profile and settings exist for reconciled accounts."""
        created = False
        if not user.profile:
            db.session.add(UserProfile(user_id=user.id))
            created = True
        if not user.settings:
            db.session.add(UserSettings(user_id=user.id))
            created = True
        if created:
            db.session.commit()

    @staticmethod
    def _generate_unique_username(email: str) -> str:
        """Generates a unique, URL-safe username from an email address."""
        local_part = email.split("@")[0] if "@" in email else email
        base = re.sub(r"[^a-zA-Z0-9_]", "_", local_part).strip("_").lower()
        if not base or len(base) < 3:
            base = "student"
        base = base[:60]

        candidate = base
        counter = 2
        while User.query.filter_by(username=candidate).first() is not None:
            candidate = f"{base}_{counter}"
            counter += 1
        return candidate

    @staticmethod
    def clear_session_artifacts():
        """Cleans temporary Supabase OAuth / PKCE items from Flask session."""
        if not has_request_context():
            return
        keys_to_drop = [k for k in list(session.keys()) if k.startswith(FlaskSessionStorage._PREFIX)]
        for k in keys_to_drop:
            session.pop(k, None)
