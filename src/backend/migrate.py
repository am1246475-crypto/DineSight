from pathlib import Path
import os

import psycopg
from psycopg.conninfo import conninfo_to_dict
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parent
MIGRATIONS_DIR = BACKEND_DIR / "migrations"
SCHEMA_FILE = BACKEND_DIR / "schema.sql"


def run_migrations():
    load_dotenv(PROJECT_ROOT / ".env")

    database_url = os.getenv("DINESIGHT_TEST_DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DINESIGHT_TEST_DATABASE_URL is required. "
            "No database changes were made."
        )

    db_name = conninfo_to_dict(database_url).get("dbname")
    if db_name != "dinesight_test":
        raise RuntimeError(
            f"Refusing to migrate database '{db_name}'. "
            "Only dinesight_test is allowed."
        )

    migration_files = sorted(
        path for path in MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")
        if path.name != "000_migration_tracking.sql"
    )

    with psycopg.connect(database_url) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))

        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                """)

        for migration_file in migration_files:
            version = migration_file.stem.split("_", 1)[0]

            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM schema_migrations WHERE version = %s",
                        (version,),
                    )

                    if cur.fetchone():
                        print(f"Skipped: {migration_file.name}")
                        continue

                    cur.execute(migration_file.read_text(encoding="utf-8"))
                    cur.execute(
                        """
                        INSERT INTO schema_migrations (version, name)
                        VALUES (%s, %s)
                        """,
                        (version, migration_file.name),
                    )

            print(f"Applied: {migration_file.name}")


if __name__ == "__main__":
    run_migrations()
