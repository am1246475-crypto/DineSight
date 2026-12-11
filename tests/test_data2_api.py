"""HTTP contract tests for the Data-2 routers (no database required)."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "src" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import routes.alerts as alerts_routes  # noqa: E402
import routes.cameras as cameras_routes  # noqa: E402
import routes.reservations as reservations_routes  # noqa: E402
from services.alerts import AlertNotFound, AlertStateError  # noqa: E402
from services.reservations import (  # noqa: E402
    ReservationConflict,
    ReservationNotFound,
    ReservationValidationError,
)


@pytest.fixture
def reservation_client():
    app = FastAPI()
    app.include_router(reservations_routes.router)
    return TestClient(app)


@pytest.fixture
def alert_client():
    app = FastAPI()
    app.include_router(alerts_routes.router)
    return TestClient(app)


@pytest.fixture
def camera_client():
    app = FastAPI()
    app.include_router(cameras_routes.router)
    return TestClient(app)


def _reservation():
    return {
        "id": 1,
        "customer_name": "Ada",
        "customer_contact": "+100",
        "table_id": "T1",
        "party_size": 2,
        "start_at": "2026-12-01T18:00:00+00:00",
        "end_at": "2026-12-01T19:30:00+00:00",
        "status": "confirmed",
        "notes": None,
        "created_at": "2026-12-01T10:00:00+00:00",
        "updated_at": "2026-12-01T10:00:00+00:00",
    }


def _alert():
    return {
        "id": 4,
        "table_id": "T1",
        "session_id": 3,
        "alert_type": "greeting_delay",
        "status": "open",
        "created_at": "2026-12-01T10:00:00+00:00",
        "acknowledged_at": None,
        "resolved_at": None,
        "metadata": None,
    }


def test_create_reservation_returns_201(reservation_client, monkeypatch):
    seen = {}
    sent = []

    import app as backend_app

    class FakeManager:
        async def broadcast(self, data):
            sent.append(data)

    monkeypatch.setattr(backend_app, "manager", FakeManager())

    def fake_create(payload):
        seen.update(payload)
        return _reservation()

    monkeypatch.setattr(reservations_routes, "create_reservation", fake_create)

    res = reservation_client.post(
        "/reservations",
        json={
            "table_id": "T1",
            "party_size": 2,
            "start_at": "2026-12-01T18:00:00Z",
            "customer_name": "Ada",
        },
    )

    assert res.status_code == 201
    assert seen["table_id"] == "T1"
    assert res.json()["status"] == "confirmed"
    assert sent == [{
        "type": "reservation",
        "action": "created",
        "reservation": _reservation(),
    }]


def test_create_reservation_maps_conflict_to_409(reservation_client, monkeypatch):
    def fake_create(payload):
        raise ReservationConflict("overlap")

    monkeypatch.setattr(reservations_routes, "create_reservation", fake_create)

    res = reservation_client.post(
        "/reservations",
        json={
            "table_id": "T1",
            "party_size": 2,
            "start_at": "2026-12-01T18:00:00Z",
        },
    )

    assert res.status_code == 409


def test_create_reservation_maps_validation_to_400(
    reservation_client, monkeypatch
):
    def fake_create(payload):
        raise ReservationValidationError("bad table")

    monkeypatch.setattr(reservations_routes, "create_reservation", fake_create)

    res = reservation_client.post(
        "/reservations",
        json={
            "table_id": "T1",
            "party_size": 2,
            "start_at": "2026-12-01T18:00:00Z",
        },
    )

    assert res.status_code == 400
    assert res.json()["detail"] == "bad table"


def test_get_missing_reservation_returns_404(reservation_client, monkeypatch):
    def fake_get(reservation_id):
        raise ReservationNotFound("nope")

    monkeypatch.setattr(reservations_routes, "get_reservation", fake_get)

    res = reservation_client.get("/reservations/9")

    assert res.status_code == 404


def test_patch_without_fields_returns_400(reservation_client):
    res = reservation_client.patch("/reservations/1", json={})

    assert res.status_code == 400


def test_patch_passes_only_explicit_fields(reservation_client, monkeypatch):
    seen = {}

    def fake_update(reservation_id, changes):
        seen["id"] = reservation_id
        seen["changes"] = changes
        return {**_reservation(), "status": "arrived"}

    monkeypatch.setattr(reservations_routes, "update_reservation", fake_update)

    res = reservation_client.patch("/reservations/1", json={"status": "arrived"})

    assert res.status_code == 200
    assert seen == {"id": 1, "changes": {"status": "arrived"}}


def test_availability_requires_query_values(reservation_client, monkeypatch):
    def fake_availability(**kwargs):
        return {"available": True, "conflicts": []}

    monkeypatch.setattr(
        reservations_routes, "check_availability", fake_availability
    )

    res = reservation_client.get("/reservations/availability")
    assert res.status_code == 422

    res = reservation_client.get(
        "/reservations/availability",
        params={"table_id": "T1", "start_at": "2026-12-01T18:00:00Z"},
    )
    assert res.status_code == 200


def test_list_alerts_maps_filters(alert_client, monkeypatch):
    seen = {}

    def fake_list(**kwargs):
        seen.update(kwargs)
        return [{"id": 1, "status": "open"}]

    monkeypatch.setattr(alerts_routes, "list_alerts", fake_list)

    res = alert_client.get("/alerts", params={"status": "open", "limit": 5})

    assert res.status_code == 200
    assert seen["status"] == "open"
    assert seen["limit"] == 5


def test_acknowledge_missing_alert_returns_404(alert_client, monkeypatch):
    def fake_ack(alert_id):
        raise AlertNotFound("nope")

    monkeypatch.setattr(alerts_routes, "acknowledge_alert", fake_ack)

    res = alert_client.post("/alerts/4/acknowledge")
    assert res.status_code == 404


def test_acknowledge_resolved_alert_maps_conflict_to_409(
    alert_client, monkeypatch
):
    def fake_ack(alert_id):
        raise AlertStateError("resolved")

    monkeypatch.setattr(alerts_routes, "acknowledge_alert", fake_ack)

    res = alert_client.post("/alerts/4/acknowledge")
    assert res.status_code == 409


def test_acknowledge_broadcasts_the_updated_alert(alert_client, monkeypatch):
    sent = []

    import app as backend_app

    class FakeManager:
        async def broadcast(self, data):
            sent.append(data)

    monkeypatch.setattr(backend_app, "manager", FakeManager())

    updated = {**_alert(), "status": "acknowledged"}
    monkeypatch.setattr(alerts_routes, "acknowledge_alert", lambda _: updated)

    res = alert_client.post("/alerts/4/acknowledge")

    assert res.status_code == 200
    assert res.json() == updated
    assert sent == [{"type": "alert", **updated}]


def test_thresholds_endpoint(alert_client):
    res = alert_client.get("/alerts/thresholds")

    assert res.status_code == 200
    assert "greeting_delay_s" in res.json()


def test_camera_snapshot_404_when_no_file(camera_client, monkeypatch):
    monkeypatch.setattr(cameras_routes, "find_snapshot", lambda camera_id: None)

    res = camera_client.get("/cameras/wide/snapshot")
    assert res.status_code == 404


def test_camera_snapshot_serves_existing_jpeg(
    camera_client, monkeypatch, tmp_path
):
    snapshot = tmp_path / "wide_000.jpg"
    snapshot.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")

    monkeypatch.setattr(
        cameras_routes, "find_snapshot", lambda camera_id: snapshot
    )

    res = camera_client.get("/cameras/wide/snapshot")

    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    assert res.content.startswith(b"\xff\xd8")


def test_camera_heartbeat_validates_status(camera_client):
    res = camera_client.post(
        "/cameras/wide/heartbeat",
        json={"status": "not-a-status"},
    )

    assert res.status_code == 400


def test_camera_heartbeat_broadcasts_health(camera_client, monkeypatch):
    sent = []

    import app as backend_app

    class FakeManager:
        async def broadcast(self, data):
            sent.append(data)

    monkeypatch.setattr(backend_app, "manager", FakeManager())
    monkeypatch.setattr(
        cameras_routes,
        "register_heartbeat",
        lambda camera_id, payload: {
            "id": camera_id,
            "health": {"status": "online"},
        },
    )

    res = camera_client.post(
        "/cameras/wide/heartbeat",
        json={"status": "running"},
    )

    assert res.status_code == 200
    assert sent == [{
        "type": "camera_health",
        "camera": {"id": "wide", "health": {"status": "online"}},
    }]
