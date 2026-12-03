import importlib
import json
import os
import sys
import tempfile
import tomllib
import types
import unittest
from types import SimpleNamespace

from cryptography.fernet import Fernet

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from app.config import build_engine_options, is_cloudflare_worker, normalize_database_url


def _run_coro(coro):
    """Drives a simple single-step async coroutine without OS event-loop sockets."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    finally:
        coro.close()
    raise AssertionError("Coroutine yielded unexpectedly in synchronous test")


class CloudflareWorkerConfigTestCase(unittest.TestCase):
    def test_wrangler_jsonc_and_pyproject_toml_are_valid(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        with open(os.path.join(root, "wrangler.jsonc"), encoding="utf-8") as f:
            wrangler_cfg = json.load(f)
        self.assertEqual(wrangler_cfg["main"], "worker.py")
        self.assertIn("python_workers", wrangler_cfg["compatibility_flags"])
        self.assertTrue(wrangler_cfg["compatibility_date"])
        self.assertEqual(wrangler_cfg["vars"]["CLOUDFLARE_WORKERS"], "1")
        self.assertEqual(wrangler_cfg["vars"]["USE_TRANSFORMERS"], "false")

        with open(os.path.join(root, "pyproject.toml"), "rb") as f:
            pyproj = tomllib.load(f)
        self.assertIn("Flask>=3.0.0", pyproj["project"]["dependencies"])
        self.assertIn("pg8000>=1.31.0", pyproj["project"]["dependencies"])
        self.assertIn("workers-py", pyproj["dependency-groups"]["dev"])
        self.assertIn("workers-runtime-sdk", pyproj["dependency-groups"]["dev"])
        self.assertIn("ruff", pyproj["tool"])

    def test_cloudflare_mode_detection_and_pg8000_url_normalization(self):
        old_env = dict(os.environ)
        try:
            os.environ["CLOUDFLARE_WORKERS"] = "1"
            self.assertTrue(is_cloudflare_worker())
            norm = normalize_database_url("postgres://user:pass@host:5432/db?sslmode=require")
            self.assertTrue(norm.startswith("postgresql"))
            final_url, opts = build_engine_options(
                "postgresql+pg8000://user:pass@host:5432/db?sslmode=require"
            )
            self.assertEqual(final_url, "postgresql+pg8000://user:pass@host:5432/db")
            self.assertIn("ssl_context", opts.get("connect_args", {}))
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_worker_entrypoint_syncs_env_and_handles_fetch_and_scheduled(self):
        old_env = dict(os.environ)
        old_workers = sys.modules.get("workers")
        old_worker_mod = sys.modules.get("worker")
        captured = {}

        class FakeWorkerEntrypoint:
            def __init__(self, env=None):
                self.env = env

        async def fake_wsgi_fetch(app, request, env):
            captured["app"] = app
            captured["request"] = request
            captured["env"] = env
            with app.test_client() as client:
                res = client.get("/healthz")
                return res

        fake_workers = types.ModuleType("workers")
        fake_workers.WorkerEntrypoint = FakeWorkerEntrypoint
        fake_workers.wsgi = SimpleNamespace(fetch=fake_wsgi_fetch)

        try:
            sys.modules["workers"] = fake_workers
            if "worker" in sys.modules:
                del sys.modules["worker"]
            worker_mod = importlib.import_module("worker")
            worker_mod._flask_app = None

            mock_env = SimpleNamespace(
                FLASK_ENV="production",
                CLOUDFLARE_WORKERS="1",
                SECRET_KEY="cloudflare-test-secret-key-with-length",
                TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
                DATABASE_URL="sqlite:///:memory:",
                HYPERDRIVE=SimpleNamespace(connectionString=""),
                USE_TRANSFORMERS="false",
                SCHEDULER_ENABLED="false",
            )
            entry = worker_mod.Default(env=mock_env)
            res = _run_coro(entry.fetch({"url": "https://studentai.workers.dev/healthz"}))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["status"], "ok")
            self.assertIs(captured["env"], mock_env)
            self.assertFalse(captured["app"].config["DEBUG"])

            # Verify cron trigger runs cleanly without APScheduler thread startup
            _run_coro(entry.scheduled(SimpleNamespace(cron="*/15 * * * *")))
        finally:
            os.environ.clear()
            os.environ.update(old_env)
            if old_workers is None:
                sys.modules.pop("workers", None)
            else:
                sys.modules["workers"] = old_workers
            if old_worker_mod is None:
                sys.modules.pop("worker", None)
            else:
                sys.modules["worker"] = old_worker_mod

    def test_routes_disable_background_threads_under_cloudflare(self):
        old_env = dict(os.environ)
        try:
            os.environ["CLOUDFLARE_WORKERS"] = "1"
            app = create_app("testing")
            with app.app_context():
                from app.routes.emails import _should_run_bg_async
                from app.routes.gmail import _should_run_gmail_bg_async

                self.assertFalse(_should_run_bg_async())
                self.assertFalse(_should_run_gmail_bg_async())
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_prune_worker_bundle_keeps_gmail_discovery_and_removes_unused(self):
        from scripts.prune_worker_bundle import prune_python_modules

        with tempfile.TemporaryDirectory() as td:
            docs_dir = os.path.join(td, "googleapiclient", "discovery_cache", "documents")
            os.makedirs(docs_dir)
            for name in ("gmail.v1.json", "compute.v1.json", "youtube.v3.json"):
                with open(os.path.join(docs_dir, name), "w", encoding="utf-8") as f:
                    f.write("x" * 1024)
            mysql_dir = os.path.join(td, "sqlalchemy", "dialects", "mysql")
            os.makedirs(mysql_dir)
            with open(os.path.join(mysql_dir, "base.py"), "w", encoding="utf-8") as f:
                f.write("y" * 512)
            with open(os.path.join(td, "stub.pyi"), "w", encoding="utf-8") as f:
                f.write("z" * 256)

            removed, remaining = prune_python_modules(td)
            self.assertGreater(removed, 2000)
            self.assertTrue(os.path.exists(os.path.join(docs_dir, "gmail.v1.json")))
            self.assertFalse(os.path.exists(os.path.join(docs_dir, "compute.v1.json")))
            self.assertFalse(os.path.exists(mysql_dir))
            self.assertFalse(os.path.exists(os.path.join(td, "stub.pyi")))
            self.assertEqual(remaining, 1024)


if __name__ == "__main__":
    unittest.main()
