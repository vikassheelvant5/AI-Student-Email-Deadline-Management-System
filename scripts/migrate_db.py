"""
Database Schema Migration Script
Safely and idempotently adds missing columns (e.g. Gmail integration fields)
to existing SQLite database instances without modifying or deleting existing records.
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migration")


def get_target_databases():
    """Identifies all SQLite database files associated with the project."""
    databases = []

    # 1. Database resolved from Flask config
    app = create_app()
    with app.app_context():
        engine_db = db.engine.url.database
        if engine_db and os.path.exists(engine_db):
            databases.append(os.path.abspath(engine_db))

    # 2. Known standard paths
    instance_db = os.path.abspath(os.path.join(BASE_DIR, "instance", "student_email_system.db"))
    root_db = os.path.abspath(os.path.join(BASE_DIR, "student_email_system.db"))

    for p in [instance_db, root_db]:
        if os.path.exists(p) and p not in databases:
            databases.append(p)

    return databases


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
        # Check existing tables
        cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {r[0] for r in cur.fetchall()}
        logger.info("Found existing tables: %s", sorted(tables))

        # -------------------------------------------------------------
        # 1. Emails Table: Add gmail_message_id and gmail_thread_id
        # -------------------------------------------------------------
        if "emails" in tables:
            cur.execute("PRAGMA table_info(emails);")
            cols = {r[1]: r for r in cur.fetchall()}

            # Check and add gmail_message_id
            if "gmail_message_id" not in cols:
                logger.info("Adding missing column 'gmail_message_id' to table 'emails'...")
                cur.execute("ALTER TABLE emails ADD COLUMN gmail_message_id VARCHAR(100);")
                logger.info("Column 'gmail_message_id' added successfully.")
            else:
                logger.info("Column 'gmail_message_id' already exists in 'emails'.")

            # Check and add gmail_thread_id
            if "gmail_thread_id" not in cols:
                logger.info("Adding missing column 'gmail_thread_id' to table 'emails'...")
                cur.execute("ALTER TABLE emails ADD COLUMN gmail_thread_id VARCHAR(100);")
                logger.info("Column 'gmail_thread_id' added successfully.")
            else:
                logger.info("Column 'gmail_thread_id' already exists in 'emails'.")

            # Ensure index on gmail_message_id
            cur.execute(
                "CREATE INDEX IF NOT EXISTS ix_emails_gmail_message_id ON emails (gmail_message_id);"
            )
            logger.info("Index 'ix_emails_gmail_message_id' verified.")

        # -------------------------------------------------------------
        # 2. GmailConnections Table: Ensure table and indices exist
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
            logger.info("Table 'gmail_connections' created successfully.")
        else:
            logger.info("Table 'gmail_connections' already exists.")

        conn.commit()
        logger.info("Schema migration committed successfully for %s", db_path)

        # Verification: Verify row counts and column availability
        for check_tbl in ["users", "emails", "tasks", "gmail_connections"]:
            if check_tbl in tables or check_tbl == "gmail_connections":
                cur.execute(f"SELECT COUNT(*) FROM {check_tbl};")
                count = cur.fetchone()[0]
                logger.info("Table '%s' contains %d existing rows (preserved).", check_tbl, count)

        # Check sample email query with new columns
        cur.execute("SELECT id, user_id, subject, gmail_message_id, gmail_thread_id FROM emails LIMIT 1;")
        sample = cur.fetchone()
        logger.info("Verification query (SELECT from emails): %s", sample)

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
    success = run_all_migrations()
    sys.exit(0 if success else 1)
