"""Real PostgreSQL tests for Kafka message idempotency.

The consumer is exercised through its real ``process_message`` /
``poll_and_process`` code paths; only the confluent_kafka ``Consumer``
object is replaced with a tiny fake, so no broker is required.
"""

from __future__ import annotations

import psycopg

from src.backend import db

from helpers import (
    FakeConsumer,
    FakeMessage,
    kafka_identity,
    make_consumer,
    payload,
    room_count_event,
    scalar,
)


def test_same_kafka_message_three_times_creates_one_row(
    other_connection,
):
    consumer = make_consumer()
    event = room_count_event()
    msg_identity = kafka_identity(offset=7)

    results = [
        consumer.process_message(
            payload(event),
            kafka_identity=msg_identity,
        )
        for _ in range(3)
    ]

    assert [r["status"] for r in results] == [
        "saved",
        "duplicate",
        "duplicate",
    ]
    assert consumer.metrics["saved"] == 1
    assert consumer.metrics["duplicates"] == 2

    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 1
    assert scalar(
        other_connection,
        "SELECT count(*) FROM processed_kafka_messages",
    ) == 1


def test_redelivery_after_reconnect_still_deduplicates(
    use_test_database,
):
    consumer = make_consumer()
    event = room_count_event()
    msg_identity = kafka_identity(offset=21)

    first = consumer.process_message(
        payload(event),
        kafka_identity=msg_identity,
    )
    assert first["status"] == "saved"

    # Simulate a backend restart: drop the connection, then redeliver.
    db.close_connection()

    second = consumer.process_message(
        payload(event),
        kafka_identity=msg_identity,
    )
    assert second["status"] == "duplicate"

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as other:
        assert scalar(other, "SELECT count(*) FROM room_counts") == 1
        assert scalar(
            other,
            "SELECT count(*) FROM processed_kafka_messages",
        ) == 1


def test_different_offsets_are_not_duplicates(other_connection):
    consumer = make_consumer()
    event = room_count_event()

    first = consumer.process_message(
        payload(event),
        kafka_identity=kafka_identity(offset=100),
    )
    second = consumer.process_message(
        payload(event),
        kafka_identity=kafka_identity(offset=101),
    )

    assert first["status"] == "saved"
    assert second["status"] == "saved"

    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 2
    assert scalar(
        other_connection,
        "SELECT count(distinct message_offset) "
        "FROM processed_kafka_messages",
    ) == 2


def test_different_partitions_are_not_duplicates(other_connection):
    consumer = make_consumer()
    event = room_count_event()

    assert consumer.process_message(
        payload(event),
        kafka_identity=kafka_identity(offset=5, partition=0),
    )["status"] == "saved"
    assert consumer.process_message(
        payload(event),
        kafka_identity=kafka_identity(offset=5, partition=1),
    )["status"] == "saved"

    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 2


def test_poll_and_process_passes_broker_identity(other_connection):
    consumer = make_consumer()
    message = FakeMessage(payload(room_count_event()), offset=42)
    fake = FakeConsumer(message)
    consumer._consumer = fake

    result = consumer.poll_and_process(timeout=0)

    assert result["status"] == "saved"
    assert fake.committed == [(0, 42)]
    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 1

    with other_connection.cursor() as cur:
        cur.execute(
            """
            SELECT topic, partition_id, message_offset
            FROM processed_kafka_messages
            """
        )
        assert cur.fetchone() == (
            "dinesight.events.raw",
            0,
            42,
        )


def test_failed_persistence_does_not_commit_offset():
    consumer = make_consumer()
    message = FakeMessage(b"{not valid json", offset=43)
    fake = FakeConsumer(message)
    consumer._consumer = fake

    result = consumer.poll_and_process(timeout=0)

    assert result["status"] == "error"
    assert fake.committed == []

def test_deadlock_redelivery_saves_once_without_early_commit(
    other_connection, monkeypatch
):
    import db as consumer_db

    consumer = make_consumer()
    message = FakeMessage(
        payload(room_count_event()),
        offset=44,
    )
    fake = FakeConsumer(message)
    consumer._consumer = fake

    original_save_event = consumer_db.save_event
    attempts = 0

    def fail_once_then_save(event, kafka_identity=None):
        nonlocal attempts
        attempts += 1

        if attempts == 1:
            raise psycopg.errors.DeadlockDetected(
                "simulated deadlock"
            )

        return original_save_event(event, kafka_identity)

    monkeypatch.setattr(
        consumer_db, "save_event", fail_once_then_save
    )

    first = consumer.poll_and_process(timeout=0)

    assert first["status"] == "error"
    assert first["permanent"] is False
    assert fake.committed == []

    second = consumer.poll_and_process(timeout=0)

    assert second["status"] == "saved"
    assert fake.committed == [(0, 44)]
    assert attempts == 2

    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 1

    assert scalar(
        other_connection,
        "SELECT count(*) FROM processed_kafka_messages",
    ) == 1
