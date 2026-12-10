from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

# Allow running tests directly without a live PostgreSQL / Kafka instance
_HERE = Path(__file__).resolve().parent
BACKEND_DIR = _HERE if (_HERE / "app.py").exists() else _HERE.parent / "src" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

mock_db = MagicMock()
mock_db.parse_timestamp.side_effect = lambda v: (
    datetime.fromisoformat(v.replace("Z", "+00:00"))
    if isinstance(v, str)
    else (v if v.tzinfo else v.replace(tzinfo=timezone.utc))
)
sys.modules["db"] = mock_db
sys.modules["kafka"] = MagicMock()
sys.modules["kafka.consumer"] = MagicMock()

import app as backend_app  # noqa: E402
from forecasting import evaluate_mae  # noqa: E402


client = TestClient(backend_app.app)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


# ------------------------------------------------------------------
# 1-4. Wait Estimate tests
# ------------------------------------------------------------------

def test_wait_estimate_when_table_is_free(monkeypatch):
    monkeypatch.setattr(
        backend_app,
        "get_table_status",
        lambda: [
            {"table_id": "T1", "status": "occupied", "since": _iso(datetime.now(timezone.utc)), "people": 2},
            {"table_id": "T2", "status": "free", "since": None, "people": 0},
        ],
    )
    res = client.get("/tables/wait-estimate")
    assert res.status_code == 200
    assert res.json() == {
        "all_busy": False,
        "wait_minutes": 0,
        "confidence": "high",
        "sample_size": 0,
    }


def test_wait_estimate_all_occupied_high_confidence(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        backend_app,
        "get_table_status",
        lambda: [
            {"table_id": "T1", "status": "occupied", "since": _iso(now - timedelta(minutes=10)), "people": 2},
            {"table_id": "T2", "status": "occupied", "since": _iso(now - timedelta(minutes=2)), "people": 4},
        ],
    )
    monkeypatch.setattr(
        backend_app,
        "get_table_sessions",
        lambda: [
            {"table_id": "T1", "started_at": _iso(now - timedelta(hours=i + 1)), "ended_at": _iso(now - timedelta(hours=i)), "max_people": 2, "session_duration_s": 1200}
            for i in range(6)
        ],
    )
    res = client.get("/tables/wait-estimate")
    assert res.status_code == 200
    body = res.json()
    assert body["all_busy"] is True
    assert body["confidence"] == "high"
    assert body["sample_size"] == 6
    # 1200s (20 min) avg - 10 min elapsed = ~10.0 min remaining
    assert 9.5 <= body["wait_minutes"] <= 10.5


def test_wait_estimate_low_sample_size(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        backend_app,
        "get_table_status",
        lambda: [
            {"table_id": "T1", "status": "occupied", "since": _iso(now - timedelta(minutes=5)), "people": 2},
        ],
    )
    monkeypatch.setattr(
        backend_app,
        "get_table_sessions",
        lambda: [
            {"table_id": "T1", "started_at": _iso(now - timedelta(hours=2)), "ended_at": _iso(now - timedelta(hours=1)), "max_people": 2, "session_duration_s": 900},
            {"table_id": "T1", "started_at": _iso(now - timedelta(hours=4)), "ended_at": _iso(now - timedelta(hours=3)), "max_people": 2, "session_duration_s": 900},
        ],
    )
    res = client.get("/tables/wait-estimate")
    assert res.status_code == 200
    body = res.json()
    assert body["all_busy"] is True
    assert body["confidence"] == "low"
    assert body["sample_size"] == 2
    assert 9.5 <= body["wait_minutes"] <= 10.5


def test_wait_estimate_missing_historical_data(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        backend_app,
        "get_table_status",
        lambda: [
            {"table_id": "T1", "status": "occupied", "since": _iso(now - timedelta(minutes=5)), "people": 2},
        ],
    )
    monkeypatch.setattr(backend_app, "get_table_sessions", lambda: [])
    res = client.get("/tables/wait-estimate")
    assert res.status_code == 200
    assert res.json() == {
        "all_busy": True,
        "wait_minutes": None,
        "confidence": "low",
        "sample_size": 0,
    }


# ------------------------------------------------------------------
# 5. Forecast tests (1, 3, 6 hours + MAE)
# ------------------------------------------------------------------

@pytest.mark.parametrize("hours", [1, 3, 6])
def test_forecast_occupancy_hours(monkeypatch, hours):
    base = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    sample_counts = [
        {"timestamp": _iso(base + timedelta(hours=h)), "customer_count": 10 + (h % 5)}
        for h in range(48)
    ]
    monkeypatch.setattr(backend_app, "get_room_counts", lambda **kwargs: sample_counts)

    res = client.get(f"/forecast/occupancy?hours={hours}")
    assert res.status_code == 200
    data = res.json()
    assert len(data) == hours
    for item in data:
        assert set(item.keys()) == {"ts", "predicted", "lower", "upper"}
        assert item["lower"] <= item["predicted"] <= item["upper"]


def test_forecast_mae_evaluation():
    base = datetime(2026, 11, 1, 8, 0, tzinfo=timezone.utc)
    synthetic = [
        {"timestamp": _iso(base + timedelta(hours=h)), "customer_count": 12 + (h % 4)}
        for h in range(72)
    ]
    metrics = evaluate_mae(synthetic, is_synthetic=True)
    assert metrics["mae"] is not None
    assert metrics["is_synthetic"] is True
    assert "synthetic" in metrics["note"].lower()


def test_forecast_mae_rejects_invalid_test_ratio():
    with pytest.raises(ValueError):
        evaluate_mae([], test_ratio=0.0)
    with pytest.raises(ValueError):
        evaluate_mae([], test_ratio=1.0)


# ------------------------------------------------------------------
# 6-7. Heatmap filtering & validation tests
# ------------------------------------------------------------------

def test_heatmap_get_filtering(monkeypatch):
    called = {}

    def fake_agg(from_date=None, to_date=None, camera_id=None, space=None, plan_slug=None):
        called["camera_id"] = camera_id
        called["space"] = space
        called["plan_slug"] = plan_slug
        return {
            "camera_id": camera_id or "hall",
            "grid_w": 32,
            "grid_h": 18,
            "cells": [[1, 2, 5]],
            "snapshots_count": 1,
        }

    monkeypatch.setattr(backend_app, "get_heatmap_aggregation", fake_agg)
    res = client.get("/heatmap?from=2026-12-01T00:00:00Z&to=2026-12-01T12:00:00Z&camera_id=hall")
    assert res.status_code == 200
    assert called["camera_id"] == "hall"
    assert called["space"] is None
    assert called["plan_slug"] is None
    assert res.json()["cells"] == [[1, 2, 5]]


def test_heatmap_invalid_time_range_returns_400():
    res = client.get("/heatmap?from=2026-12-02T00:00:00Z&to=2026-12-01T00:00:00Z")
    assert 400 <= res.status_code < 500


def test_heatmap_invalid_payloads_return_4xx():
    # Out-of-bounds cell coordinate
    res1 = client.post(
        "/heatmap",
        json={"camera_id": "hall", "grid": [32, 18], "cells": [[40, 2, 5]]},
    )
    assert 400 <= res1.status_code < 500

    # Negative grid dimension
    res2 = client.post(
        "/heatmap",
        json={"camera_id": "hall", "grid": [-1, 18], "cells": []},
    )
    assert 400 <= res2.status_code < 500


# ------------------------------------------------------------------
# 8. WebSocket forecast integration test
# ------------------------------------------------------------------

def test_websocket_forecast_messages(monkeypatch):
    monkeypatch.setattr(
        backend_app,
        "get_occupancy_stats",
        lambda: {"current": 4, "entered": 10, "exited": 6, "in_room": 4},
    )
    monkeypatch.setattr(
        backend_app,
        "get_room_counts",
        lambda **kwargs: [{"timestamp": _iso(datetime.now(timezone.utc)), "customer_count": 8}],
    )

    with client.websocket_connect("/ws/live") as ws1, client.websocket_connect("/ws/live") as ws2:
        msg1_occ = ws1.receive_json()
        msg1_fc = ws1.receive_json()
        assert msg1_occ["type"] == "occupancy"
        assert msg1_fc["type"] == "forecast"
        assert len(msg1_fc["predictions"]) == 3

        msg2_occ = ws2.receive_json()
        msg2_fc = ws2.receive_json()
        assert msg2_occ["type"] == "occupancy"
        assert msg2_fc["type"] == "forecast"

        # Invalid message should not crash connection
        ws1.send_text("not-valid-json")
        ws1.send_json({"type": "get_forecast", "hours": 6})
        fc6 = ws1.receive_json()
        assert fc6["type"] == "forecast"
        assert len(fc6["predictions"]) == 6
