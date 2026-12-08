"""Real PostgreSQL tests for the connection/transaction lifecycle.

These prove that db.save_event() commits before returning, so a separate
connection sees the data immediately, and that failures roll back both the
payload and its Kafka identity row.
"""

from __future__ import annotations

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from src.backend import db

from helpers import room_count_event, scalar


def test_saved_event_is_visible_from_separate_connection(
    other_connection,
):
    result = db.save_event(room_count_event())

    assert result["status"] == "saved"
    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 1
    assert scalar(
        other_connection,
        "SELECT customer_count FROM room_counts",
    ) == 3
    assert scalar(
        other_connection,
        "SELECT staff_count FROM room_counts",
    ) == 1

    # The shared connection must not be left inside an open transaction.
    with db._pool.connection() as conn:
        assert conn.info.transaction_status == TransactionStatus.IDLE


def test_multiple_events_are_persisted_without_manual_commit(
    use_test_database,
):
    for i in range(5):
        result = db.save_event(
            room_count_event(
                ts=f"2026-12-01T12:0{i}:00Z",
                customers=i,
            )
        )
        assert result["status"] == "saved"

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as other:
        assert scalar(other, "SELECT count(*) FROM room_counts") == 5

    # Closing the writer must not be what persists the rows.
    db.close_connection()

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as other:
        assert scalar(other, "SELECT count(*) FROM room_counts") == 5


def test_failed_write_rolls_back_payload_and_identity(
    use_test_database,
):
    identity = {
        "topic": "dinesight.events.raw",
        "partition": 0,
        "offset": 99,
    }

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as admin:
        admin.execute(
            """
            CREATE OR REPLACE FUNCTION dinesight_fail_room_counts()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RAISE EXCEPTION 'forced room_counts failure';
            END;
            $$
            """
        )
        admin.execute(
            """
            CREATE TRIGGER dinesight_fail_room_counts
            BEFORE INSERT ON room_counts
            FOR EACH ROW
            EXECUTE FUNCTION dinesight_fail_room_counts()
            """
        )

    try:
        with pytest.raises(psycopg.errors.RaiseException):
            db.save_event(
                room_count_event(),
                kafka_identity=identity,
            )
    finally:
        with psycopg.connect(
            use_test_database, autocommit=True
        ) as admin:
            admin.execute(
                "DROP TRIGGER IF EXISTS dinesight_fail_room_counts "
                "ON room_counts"
            )
            admin.execute(
                "DROP FUNCTION IF EXISTS dinesight_fail_room_counts()"
            )

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as other:
        assert scalar(other, "SELECT count(*) FROM room_counts") == 0
        assert scalar(
            other,
            "SELECT count(*) FROM processed_kafka_messages",
        ) == 0

    # The failed transaction must not have leaked its identity row:
    # the same message can be processed again successfully.
    retry = db.save_event(
        room_count_event(),
        kafka_identity=identity,
    )
    assert retry["status"] == "saved"

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as other:
        assert scalar(other, "SELECT count(*) FROM room_counts") == 1
        assert scalar(
            other,
            "SELECT count(*) FROM processed_kafka_messages",
        ) == 1

    with db._pool.connection() as conn:
        assert conn.info.transaction_status == TransactionStatus.IDLE


def test_pool_connection_is_reusable_after_success_and_failure():
    db.save_event(room_count_event())

    with pytest.raises(psycopg.errors.DivisionByZero):
        with db.get_connection() as conn:
            conn.execute("SELECT 1 / 0")

    with db.get_connection() as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)

    assert conn.info.transaction_status == TransactionStatus.IDLE
