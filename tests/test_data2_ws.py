"""WebSocket publisher tests (no database required)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "src" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app as backend_app  # noqa: E402
from app import ConnectionManager, broadcast_event_data  # noqa: E402


class FakeWebSocket:
    def __init__(self):
        self.sent = []

    async def send_json(self, data):
        self.sent.append(data)


class BrokenWebSocket:
    async def send_json(self, data):
        raise RuntimeError("client gone")


def test_manager_drops_broken_clients_and_keeps_good_ones():
    manager = ConnectionManager()
    good = FakeWebSocket()
    bad = BrokenWebSocket()
    manager.active_connections = [good, bad]

    asyncio.run(manager.broadcast({"type": "ping"}))

    assert good.sent == [{"type": "ping"}]
    assert bad not in manager.active_connections


def test_staff_visit_broadcast_shape(monkeypatch):
    manager = ConnectionManager()
    good = FakeWebSocket()
    manager.active_connections = [good]
    monkeypatch.setattr(backend_app, "manager", manager)
    monkeypatch.setattr(
        backend_app,
        "get_table_status",
        lambda: [{"table_id": "T1", "status": "occupied", "people": 2}],
    )

    event = {
        "camera_id": "wide",
        "track_id": 5,
        "event_type": "staff_table_visit",
        "ts": "2026-12-01T12:00:05Z",
        "meta": {
            "table_id": "T1",
            "staff_track_id": 5,
            "started_at": "2026-12-01T12:00:01Z",
            "ended_at": "2026-12-01T12:00:05Z",
            "dwell_s": 4.0,
            "confidence": 0.9,
            "staff_source": "zone",
        },
    }

    asyncio.run(broadcast_event_data(event))

    assert len(good.sent) == 1
    message = good.sent[0]
    assert message["type"] == "table_service"
    assert message["table_id"] == "T1"
    assert message["visit"]["dwell_s"] == 4.0
    assert message["status"]["status"] == "occupied"


def test_heatmap_broadcast_shape(monkeypatch):
    manager = ConnectionManager()
    good = FakeWebSocket()
    manager.active_connections = [good]
    monkeypatch.setattr(backend_app, "manager", manager)

    event = {
        "camera_id": "wide",
        "event_type": "heatmap",
        "timestamp": "2026-12-01T12:01:00Z",
        "meta": {
            "space": "plan",
            "plan_id": "restaurant_1",
            "grid": [24, 16],
            "window_s": 60,
            "window_start": "2026-12-01T12:00:00Z",
            "cells": [[20, 15, 4]],
        },
    }

    asyncio.run(broadcast_event_data(event))

    message = good.sent[0]
    assert message["type"] == "heatmap"
    assert message["space"] == "plan"
    assert message["plan_id"] == "restaurant_1"
    assert message["grid"] == [24, 16]
    assert message["cells_count"] == 1
