"""Helpers shared by the real-PostgreSQL integration tests."""

from __future__ import annotations

import json

from src.backend.kafka.consumer import DineSightKafkaConsumer


def scalar(conn, sql: str, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        row = cur.fetchone()
        return row[0] if row else None


def room_count_event(
    ts: str = "2026-12-01T12:00:00Z",
    camera: str = "wide",
    customers: int = 3,
    staff: int = 1,
) -> dict:
    return {
        "camera_id": camera,
        "event_type": "room_count",
        "timestamp": ts,
        "meta": {
            "customers": customers,
            "staff": staff,
            "people": customers,
        },
    }


def payload(event: dict) -> bytes:
    return json.dumps(event).encode("utf-8")


def kafka_identity(
    offset: int,
    topic: str = "dinesight.events.raw",
    partition: int = 0,
) -> dict:
    return {
        "topic": topic,
        "partition": partition,
        "offset": offset,
    }


def make_consumer() -> DineSightKafkaConsumer:
    """Build a consumer without opening a broker connection."""
    consumer = DineSightKafkaConsumer.__new__(DineSightKafkaConsumer)
    consumer.metrics = {
        "consumed": 0,
        "saved": 0,
        "duplicates": 0,
        "ignored": 0,
        "errors": 0,
        "latest_latency_ms": 0.0,
        "avg_latency_ms": 0.0,
        "total_latency_ms": 0.0,
        "start_time": 0.0,
    }
    consumer.broadcast_callback = None
    consumer._consumer = None
    return consumer


class FakeMessage:
    def __init__(self, value: bytes, offset: int = 42):
        self._value = value
        self._offset = offset

    def value(self):
        return self._value

    def topic(self):
        return "dinesight.events.raw"

    def partition(self):
        return 0

    def offset(self):
        return self._offset

    def error(self):
        return None


class FakeConsumer:
    def __init__(self, message):
        self._message = message
        self.committed = []

    def poll(self, timeout):
        return self._message

    def commit(self, message=None, asynchronous=False):
        self.committed.append(
            (message.partition(), message.offset())
        )
        return []
