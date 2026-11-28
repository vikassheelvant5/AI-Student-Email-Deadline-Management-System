"""
Database Schema Migration Script
Safely and idempotently adds missing columns/tables/indexes (including Supabase Auth
and Gmail resumable sync fields) to existing SQLite databases without modifying or deleting
any existing records.
"""

import logging
import os
import sqlite3
import sys

# Ensure application package is on sys.path
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app import create_app
from app.models import db
from app.services.crypto_service import ENC_PREFIX, TokenCipher

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("migration")


def get_target_databases():
    """Identifies all SQLite database files associated with the project."""
    databases = []

    app = create_app()
    with app.app_context():
        engine_db = db.engine.url.database
        if engine_db and os.path.exists(engine_db):
            databases.append(os.path.abspath(engine_db))

    instance_db = os.path.abspath(
        os.path.join(BASE_DIR, "instance", "student_email_system.db")
    )
    root_db = os.path.abspath(os.path.join(BASE_DIR, "student_email_system.db"))

    for p in [instance_db, root_db]:
        if os.path.exists(p) and p not in databases:
            databases.append(p)

    return databases


def _add_column_if_missing(cur, table_name, existing_cols, col_name, col_ddl):
    if col_name not in existing_cols:
        logger.info("Adding missing column '%s' to table '%s'...", col_name, table_name)
        cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_ddl};")
        return True
    logger.info("Column '%s' already exists in '%s'.", col_name, table_name)
    return False


def migrate_sqlite_db(db_path):
    """
    Applies idempotent schema upgrades to a specific SQLite database.
    Preserves all existing tables, rows, relationships, and user accounts.
    """
    logger.info("=" * 60)
    logger.info("Migrating SQLite Database: %s", db_path)

    if not os.path.exists(db_path):
        logger.warning("Database file not found: %s. Skipping.", db_path)
        return False

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    try:
        cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {r[0] for r in cur.fetchall()}
        logger.info("Found existing tables: %s", sorted(tables))

        # -------------------------------------------------------------
        # 1. Users Table: Supabase Auth columns
        # -------------------------------------------------------------
        if "users" in tables:
            cur.execute("PRAGMA table_info(users);")
            user_cols = {r[1]: r for r in cur.fetchall()}
            _add_column_if_missing(
                cur, "users", user_cols, "supabase_uid", "supabase_uid VARCHAR(100)"
            )
            _add_column_if_missing(
                cur,
                "users",
                user_cols,
                "auth_provider",
                "auth_provider VARCHAR(30) DEFAULT 'local'",
            )
            _add_column_if_missing(
                cur,
                "users",
                user_cols,
                "email_verified",
                "email_verified BOOLEAN DEFAULT 0",
            )
            cur.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_supabase_uid ON users (supabase_uid);"
            )

        # -------------------------------------------------------------
        # 2. Emails Table: Gmail IDs, labels, source, deduplication constraint
        # -------------------------------------------------------------
        if "emails" in tables:
            cur.execute("PRAGMA table_info(emails);")
            email_cols = {r[1]: r for r in cur.fetchall()}
            _add_column_if_missing(
                cur,
                "emails",
                email_cols,
                "gmail_message_id",
                "gmail_message_id VARCHAR(100)",
            )
            _add_column_if_missing(
                cur,
                "emails",
                email_cols,
                "gmail_thread_id",
                "gmail_thread_id VARCHAR(100)",
            )
            _add_column_if_missing(
                cur, "emails", email_cols, "gmail_labels", "gmail_labels TEXT"
            )
            _add_column_if_missing(
                cur,
                "emails",
                email_cols,
                "source",
                "source VARCHAR(30) DEFAULT 'manual'",
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS ix_emails_gmail_message_id ON emails (gmail_message_id);"
            )
            cur.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_emails_user_gmail_msg_id ON emails (user_id, gmail_message_id);"
            )

        # -------------------------------------------------------------
        # 3. GmailConnections Table: Ensure exists & encrypt plaintext tokens
        # -------------------------------------------------------------
        if "gmail_connections" not in tables:
            logger.info("Creating missing table 'gmail_connections'...")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS gmail_connections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                    email_address VARCHAR(150) NOT NULL,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    token_uri VARCHAR(255) DEFAULT 'https://oauth2.googleapis.com/token',
                    client_id VARCHAR(255),
                    client_secret VARCHAR(255),
                    scopes TEXT,
                    expiry DATETIME,
                    history_id VARCHAR(100),
                    last_sync_at DATETIME,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS ix_gmail_connections_user_id ON gmail_connections (user_id);"
            )
        else:
            # Encrypt any legacy plaintext tokens in-place without dropping anything
            cur.execute(
                "SELECT id, access_token, refresh_token, client_secret FROM gmail_connections;"
            )
            for row_id, acc_tok, ref_tok, cli_sec in cur.fetchall():
                new_acc = (
                    TokenCipher.encrypt_token(acc_tok)
                    if acc_tok and not str(acc_tok).startswith(ENC_PREFIX)
                    else acc_tok
                )
                new_ref = (
                    TokenCipher.encrypt_token(ref_tok)
                    if ref_tok and not str(ref_tok).startswith(ENC_PREFIX)
                    else ref_tok
                )
                new_sec = (
                    TokenCipher.encrypt_token(cli_sec)
                    if cli_sec and not str(cli_sec).startswith(ENC_PREFIX)
                    else cli_sec
                )
                if (new_acc, new_ref, new_sec) != (acc_tok, ref_tok, cli_sec):
                    cur.execute(
                        "UPDATE gmail_connections SET access_token=?, refresh_token=?, client_secret=? WHERE id=?;",
                        (new_acc, new_ref, new_sec, row_id),
                    )
                    logger.info("Encrypted stored Gmail OAuth tokens for row id=%s.", row_id)

        # -------------------------------------------------------------
        # 4. GmailSyncJobs Table: Checkpoint table for resumable imports
        # -------------------------------------------------------------
        if "gmail_sync_jobs" not in tables:
            logger.info("Creating missing table 'gmail_sync_jobs'...")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS gmail_sync_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    status VARCHAR(30) DEFAULT 'pending',
                    sync_mode VARCHAR(30) DEFAULT 'full',
                    query_filter TEXT,
                    next_page_token TEXT,
                    target_history_id VARCHAR(100),
                    total_estimated INTEGER DEFAULT 0,
                    pages_processed INTEGER DEFAULT 0,
                    fetched_count INTEGER DEFAULT 0,
                    imported_count INTEGER DEFAULT 0,
                    skipped_count INTEGER DEFAULT 0,
                    failed_count INTEGER DEFAULT 0,
                    tasks_created INTEGER DEFAULT 0,
                    last_message_id VARCHAR(100),
                    error_message TEXT,
                    started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    completed_at DATETIME
                );
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS ix_gmail_sync_jobs_user_id ON gmail_sync_jobs (user_id);"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS ix_gmail_sync_jobs_status ON gmail_sync_jobs (status);"
            )

        conn.commit()
        logger.info("Schema migration committed successfully for %s", db_path)

        for check_tbl in ["users", "emails", "tasks", "gmail_connections", "gmail_sync_jobs"]:
            cur.execute(f"SELECT COUNT(*) FROM {check_tbl};")
            count = cur.fetchone()[0]
            logger.info("Table '%s' contains %d row(s).", check_tbl, count)

        return True

    except Exception:
        conn.rollback()
        logger.exception("Migration failed on %s", db_path)
        return False
    finally:
        conn.close()


def run_all_migrations():
    """Finds all SQLite databases and applies migrations to each."""
    target_dbs = get_target_databases()
    logger.info("Discovered %d SQLite database(s) to inspect/migrate:", len(target_dbs))
    for p in target_dbs:
        logger.info(" - %s", p)

    success = True
    for db_path in target_dbs:
        if not migrate_sqlite_db(db_path):
            success = False

    if success:
        logger.info("\nAll database migrations completed successfully without data loss!")
    else:
        logger.error("\nOne or more migrations failed.")
    return success


if __name__ == "__main__":
    ok = run_all_migrations()
    sys.exit(0 if ok else 1)
