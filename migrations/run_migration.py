"""
run_migration.py (Owner: Member A)
=================================
Applies non-destructive SQL migration scripts in migrations/ inside an ACID transaction,
tracking applied filenames in schema_migrations so migrations are idempotent.
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn

MIGRATIONS_DIR = Path(__file__).resolve().parent


def apply_migrations() -> list[str]:
    sql_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    applied_now: list[str] = []

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  id         SERIAL PRIMARY KEY,
                  filename   TEXT NOT NULL UNIQUE,
                  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            )
            cur.execute("SELECT filename FROM schema_migrations;")
            already_applied = {row[0] for row in cur.fetchall()}

            for sql_file in sql_files:
                if sql_file.name in already_applied:
                    continue
                sql_text = sql_file.read_text(encoding="utf-8")
                cur.execute(sql_text)
                cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s);",
                    (sql_file.name,),
                )
                applied_now.append(sql_file.name)

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return applied_now


if __name__ == "__main__":
    applied = apply_migrations()
    if applied:
        print("Applied migrations:", ", ".join(applied))
    else:
        print("Database schema is already up to date.")
