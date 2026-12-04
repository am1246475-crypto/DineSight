"""Optional real-broker redelivery test.

Runs only when KAFKA_TEST_BOOTSTRAP points at a disposable broker:

    KAFKA_TEST_BOOTSTRAP=127.0.0.1:9092
"""

from __future__ import annotations

import json
import os
import time
import uuid

import pytest
from confluent_kafka import Producer, TopicPartition

from src.backend.kafka.consumer import DineSightKafkaConsumer

from helpers import room_count_event, scalar

BOOTSTRAP = os.getenv("KAFKA_TEST_BOOTSTRAP")

pytestmark = pytest.mark.skipif(
    not BOOTSTRAP,
    reason="KAFKA_TEST_BOOTSTRAP is not set; broker test skipped",
)


def wait_for_result(consumer, timeout: float = 45.0):
    deadline = time.time() + timeout

    while time.time() < deadline:
        result = consumer.poll_and_process(timeout=1.0)
        if result is not None:
            return result

    raise AssertionError("Timed out waiting for a Kafka message")


def test_real_broker_redelivery_is_idempotent(other_connection):
    topic = f"dinesight.test.{uuid.uuid4().hex}"
    group = f"dinesight-test-{uuid.uuid4().hex}"

    producer = Producer({"bootstrap.servers": BOOTSTRAP})
    producer.produce(
        topic,
        value=json.dumps(room_count_event()).encode("utf-8"),
        key=b"wide",
    )
    assert producer.flush(10) == 0

    consumer = DineSightKafkaConsumer(
        bootstrap_servers=BOOTSTRAP,
        group_id=group,
        topic=topic,
        auto_offset_reset="earliest",
    )

    try:
        first = wait_for_result(consumer)
        assert first["status"] == "saved"

        assignment = consumer._consumer.assignment()
        assert assignment, "Consumer was never assigned a partition"

        # Rewind the position to force the broker to redeliver the same
        # topic/partition/offset tuple.
        tp = assignment[0]
        consumer._consumer.seek(
            TopicPartition(tp.topic, tp.partition, 0)
        )

        second = wait_for_result(consumer)
        assert second["status"] == "duplicate"
    finally:
        consumer.stop()

    assert scalar(
        other_connection,
        "SELECT count(*) FROM room_counts",
    ) == 1
    assert scalar(
        other_connection,
        "SELECT count(*) FROM processed_kafka_messages",
    ) == 1
