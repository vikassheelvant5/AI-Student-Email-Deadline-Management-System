"""
Cloudflare Python Workers WSGI entrypoint for the AI-Powered Student Email
and Deadline Management System.

Official runtime pattern:
https://developers.cloudflare.com/workers/languages/python/
"""

import os

os.environ.setdefault("CLOUDFLARE_WORKERS", "1")
os.environ.setdefault("FLASK_ENV", "production")

from workers import WorkerEntrypoint, wsgi  # noqa: E402

from app import create_app  # noqa: E402

_WORKER_ENV_KEYS = (
    "FLASK_ENV",
    "CLOUDFLARE_WORKERS",
    "SECRET_KEY",
    "TOKEN_ENCRYPTION_KEY",
    "DATABASE_URL",
    "USE_TRANSFORMERS",
    "SCHEDULER_ENABLED",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_REDIRECT_URI",
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_JWT_SECRET",
    "SUPABASE_REDIRECT_URI",
    "MAIL_SERVER",
    "MAIL_PORT",
    "MAIL_USE_TLS",
    "MAIL_USERNAME",
    "MAIL_PASSWORD",
    "MAIL_DEFAULT_SENDER",
)

_flask_app = None


def _sync_worker_env(env) -> None:
    """Propagates Cloudflare Worker vars/secrets and Hyperdrive URI into os.environ."""
    if env is None:
        return

    for key in _WORKER_ENV_KEYS:
        val = getattr(env, key, None)
        if isinstance(val, str) and val.strip():
            os.environ[key] = val.strip()

    hyperdrive = getattr(env, "HYPERDRIVE", None)
    if hyperdrive is not None:
        conn_str = getattr(hyperdrive, "connectionString", None) or getattr(
            hyperdrive, "connection_string", None
        )
        if isinstance(conn_str, str) and conn_str.strip():
            os.environ["DATABASE_URL"] = conn_str.strip()


def _get_flask_app(env):
    """Lazily creates the Flask WSGI app once per Worker isolate after env bindings load."""
    global _flask_app
    _sync_worker_env(env)
    if _flask_app is None:
        _flask_app = create_app(os.environ.get("FLASK_ENV", "production"))
    return _flask_app


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        flask_app = _get_flask_app(self.env)
        return await wsgi.fetch(flask_app, request, self.env)

    async def scheduled(self, _controller):
        flask_app = _get_flask_app(self.env)
        from app.services.scheduler_service import ReminderScheduler

        scheduler = ReminderScheduler(flask_app)
        scheduler.check_deadlines()
