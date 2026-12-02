"""Shared helpers for the DineSight counting / table modules (CV-3).

* timestamp parsing + formatting (events always carry ISO-8601 UTC with ms, "...Z")
* frame_timestamp(): derive wall-clock time from frame index + fps, so every
  duration is timestamp based (never "frames / fps" on a skipped stream)
* coerce_timestamp(): video-time seconds (0, 1.5, ...) or epoch seconds -> datetime
* StaffMemory: stabilises the per-track ``is_staff`` flag
* publishers: Kafka (confluent_kafka) and an in-memory one for tests
"""
from __future__ import annotations

import json
import numbers
import os
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_TOPIC = os.getenv("DINESIGHT_KAFKA_TOPIC", "dinesight.events")


# --------------------------------------------------------------------------- time
def to_datetime(ts: Any) -> datetime:
    """datetime | ISO string (with or without Z) | epoch seconds -> aware UTC datetime."""
    if isinstance(ts, datetime):
        dt = ts
    elif isinstance(ts, numbers.Real) and not isinstance(ts, bool):
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc)
    elif isinstance(ts, str):
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    else:
        raise TypeError(f"unsupported timestamp type: {type(ts)!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_ts(ts: Any) -> str:
    """-> '2026-11-13T19:09:09.134Z' (same style as the existing events.jsonl)."""
    return to_datetime(ts).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def frame_timestamp(start: Any, frame_idx: int, fps: float) -> datetime:
    """Wall-clock time of a frame. Works the same whatever --frame-skip is used,
    because it depends on the *source* frame index, not on how many were processed."""
    return to_datetime(start) + timedelta(seconds=frame_idx / fps)


def coerce_timestamp(ts: Any, wall_base: datetime | None = None) -> datetime:
    """Return an aware UTC datetime for a timestamp coming from the pipeline.

    The CV analyzers are fed either:
      * video time in seconds (0, 1.5, 42.7 ...) when the source is a file, or
      * an epoch timestamp (time.time()) when the source is a live stream.

    Small numeric values are interpreted as "seconds since ``wall_base``" so video
    events still get readable wall-clock dates and durations stay exact. Large
    values (>= 1e9) are treated as Unix epoch seconds. ISO strings/datetimes pass
    straight through.
    """
    if isinstance(ts, datetime):
        return to_datetime(ts)
    if isinstance(ts, str):
        return to_datetime(ts)
    if isinstance(ts, numbers.Real) and not isinstance(ts, bool):
        value = float(ts)
        if abs(value) >= 1e9:
            return to_datetime(value)
        base = wall_base or datetime.now(timezone.utc)
        return base + timedelta(seconds=value)
    raise TypeError(f"unsupported timestamp type: {type(ts)!r}")


def get_field(obj: Any, name: str, default: Any = None) -> Any:
    """Read a field from a dict-like or attribute-style track."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


# ------------------------------------------------------------------------- staff
class StaffMemory:
    """Stabilises ``is_staff`` per track id.

    The classifier can be unsure for the first frames of a track and flicker
    afterwards. With ``sticky=True`` (default) a track that was *ever* reported as
    staff stays staff, so a waiter cannot flip into the customer count (or open a
    table session) for a few frames. Entries expire after ``ttl_s`` unseen.
    """

    def __init__(self, sticky: bool = True, ttl_s: float = 600.0):
        self.sticky = sticky
        self.ttl_s = ttl_s
        self._staff: dict[Any, datetime] = {}

    def resolve(self, track_id: Any, is_staff: Any, ts: datetime) -> bool:
        if not self.sticky:
            return bool(is_staff)
        if is_staff or track_id in self._staff:
            self._staff[track_id] = ts
            return True
        return False

    def prune(self, ts: datetime) -> None:
        if not self._staff:
            return
        limit = timedelta(seconds=self.ttl_s)
        for tid in [t for t, seen in self._staff.items() if ts - seen > limit]:
            del self._staff[tid]


# -------------------------------------------------------------------- publishers
class InMemoryPublisher:
    """Collects events; used by the tests and by --dry-run style runs."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def publish(self, event: dict) -> None:
        self.events.append(event)

    def flush(self) -> None:  # API parity with the Kafka publisher
        pass


class KafkaEventPublisher:
    """Publishes events as JSON to Kafka, keyed by camera_id (partition per camera).

    ``producer`` can be injected (any object with produce/poll/flush); otherwise a
    confluent_kafka Producer with idempotence enabled is created lazily.
    """

    def __init__(self, bootstrap_servers: str = "localhost:9092",
                 topic: str = DEFAULT_TOPIC, producer: Any = None):
        self.topic = topic
        if producer is None:
            from confluent_kafka import Producer  # lazy: tests don't need it

            producer = Producer({
                "bootstrap.servers": bootstrap_servers,
                "enable.idempotence": True,
            })
        self._producer = producer

    def publish(self, event: dict) -> None:
        self._producer.produce(
            self.topic,
            key=str(event.get("camera_id", "")),
            value=json.dumps(event, separators=(",", ":")),
        )
        self._producer.poll(0)

    def flush(self, timeout: float = 10.0) -> None:
        self._producer.flush(timeout)
