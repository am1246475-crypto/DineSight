"""
Shared fixtures for real-PostgreSQL integration tests.

These tests require a disposable PostgreSQL database:

    TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55432/dinesight_test

They refuse to run against the shared Neon database, and they never read
the production DATABASE_URL. If TEST_DATABASE_URL is not set the tests
are skipped.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "src" / "backend"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# The consumer imports ``db`` as a top-level module; make sure it resolves
# to the same module the tests use.
from src.backend import db as backend_db  # noqa: E402

sys.modules["db"] = backend_db

TRUNCATE_SQL = """
TRUNCATE TABLE
    events,
    daily_stats,
    table_status,
    table_sessions,
    restaurant_tables,
    room_counts,
    heatmap_snapshots,
    processed_kafka_messages
RESTART IDENTITY CASCADE
"""


def _test_database_url() -> str:
    url = os.getenv("TEST_DATABASE_URL") or os.getenv(
        "DINESIGHT_TEST_DATABASE_URL"
    )
    if not url:
        pytest.skip(
            "TEST_DATABASE_URL is not set; real PostgreSQL tests skipped"
        )

    lowered = url.lower()
    if "neon.tech" in lowered or "/neondb" in lowered:
        pytest.fail(
            "TEST_DATABASE_URL points at the shared Neon database; "
            "refusing to run destructive integration tests"
        )

    return url


@pytest.fixture(scope="session")
def database_url() -> str:
    """Apply the base schema and all numbered migrations once."""
    url = _test_database_url()

    schema_sql = (BACKEND_DIR / "schema.sql").read_text(encoding="utf-8")
    tracking_sql = (
        BACKEND_DIR / "migrations" / "000_migration_tracking.sql"
    ).read_text(encoding="utf-8")

    migration_files = sorted(
        path for path in (BACKEND_DIR / "migrations").glob("*.sql")
        if path.name != "000_migration_tracking.sql"
    )

    with psycopg.connect(url, autocommit=True) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(tracking_sql)

        for migration in migration_files:
            version = migration.stem.split("_", 1)[0]

            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM schema_migrations WHERE version = %s",
                        (version,),
                    )

                    if cur.fetchone():
                        continue

                    cur.execute(migration.read_text(encoding="utf-8"))
                    cur.execute(
                        """
                        INSERT INTO schema_migrations (version, name)
                        VALUES (%s, %s)
                        """,
                        (version, migration.name),
                    )

    return url


@pytest.fixture(autouse=True)
def use_test_database(database_url):
    """Point the shared db module at the disposable database."""
    backend_db.close_connection()
    sys.modules["db"] = backend_db
    original_url = backend_db.DATABASE_URL
    backend_db.DATABASE_URL = database_url

    try:
        yield database_url
    finally:
        backend_db.close_connection()
        backend_db.DATABASE_URL = original_url


@pytest.fixture(autouse=True)
def clean_db(use_test_database):
    """Start every test from an empty schema (base cameras are kept)."""
    with psycopg.connect(use_test_database, autocommit=True) as conn:
        # Remove the fault-injection trigger used by the rollback test.
        # If a previous run was interrupted the trigger can survive, and
        # CREATE TRIGGER would then fail on the next run.
        conn.execute(
            "DROP TRIGGER IF EXISTS dinesight_fail_room_counts "
            "ON room_counts"
        )
        conn.execute(
            "DROP FUNCTION IF EXISTS dinesight_fail_room_counts()"
        )
        conn.execute(TRUNCATE_SQL)

    yield


@pytest.fixture
def other_connection(use_test_database):
    """A second connection, used to prove writes are really committed."""
    with psycopg.connect(use_test_database, autocommit=True) as conn:
        yield conn


def scalar(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        row = cur.fetchone()
        return row[0] if row else None
