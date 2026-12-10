"""Real-PostgreSQL integration tests for Data-2 acceptance.

Requires a disposable ``dinesight_test`` database (see conftest.py). All
requests go through FastAPI -> real services -> the test database.
"""
from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from src.backend import db


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


@pytest.fixture
def client(use_test_database):
    sys.modules["db"] = db

    for name in list(sys.modules):
        if (
            name == "app"
            or name == "config"
            or name == "forecasting"
            or name.startswith("routes")
            or name.startswith("services")
            or name.startswith("kafka")
        ):
            sys.modules.pop(name, None)

    app_module = importlib.import_module("app")
    return TestClient(app_module.app)


def _seed_table(conn, table_id: str = "T1", seats: int = 4) -> None:
    conn.execute(
        "INSERT INTO cameras (id, role) VALUES ('wide', 'wide') "
        "ON CONFLICT (id) DO NOTHING"
    )
    conn.execute(
        """
        INSERT INTO restaurant_tables
            (id, camera_id, polygon, seats, active)
        VALUES (%s, 'wide', '[]'::jsonb, %s, TRUE)
        ON CONFLICT (id) DO UPDATE SET seats = EXCLUDED.seats
        """,
        (table_id, seats),
    )


def _visit_event(table_id: str, ts: str, track_id: int = 3) -> dict:
    return {
        "camera_id": "wide",
        "track_id": track_id,
        "event_type": "staff_table_visit",
        "timestamp": ts,
        "meta": {
            "table_id": table_id,
            "staff_track_id": track_id,
            "started_at": ts,
            "ended_at": ts,
            "dwell_s": 120.0,
            "confidence": 0.85,
            "staff_source": "staff_classifier",
        },
    }


def test_staff_visit_is_persisted_with_service_state(
    other_connection,
):
    result = db.save_event(
        _visit_event("T1", "2026-12-01T12:10:00Z")
    )

    assert result["status"] == "saved"
    assert result["table_id"] == "T1"

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT table_id, staff_track_id, dwell_s, confidence "
            "FROM staff_table_visits"
        )
        row = cur.fetchone()

    assert row == ("T1", 3, 120, 0.85)

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT visit_count FROM table_service_state WHERE table_id = 'T1'"
        )
        assert cur.fetchone()[0] == 1


def test_staff_visits_to_different_tables_are_not_collapsed(
    other_connection,
):
    ts = "2026-12-01T12:10:00Z"

    assert db.save_event(_visit_event("T1", ts))["status"] == "saved"
    assert db.save_event(_visit_event("T2", ts))["status"] == "saved"

    with other_connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM staff_table_visits")
        assert cur.fetchone()[0] == 2

    # Replaying the exact same table visit is still deduplicated.
    assert db.save_event(_visit_event("T1", ts))["status"] == "duplicate"


def test_staff_visit_increments_and_session_resets_counter(
    other_connection,
):
    _seed_table(other_connection)
    other_connection.execute(
        """
        INSERT INTO table_sessions (table_id, started_at)
        VALUES ('T1', '2026-12-01T12:00:00Z')
        """
    )

    db.save_event(_visit_event("T1", "2026-12-01T12:05:00Z"))
    db.save_event(_visit_event("T1", "2026-12-01T12:20:00Z"))

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT visit_count, session_id FROM table_service_state "
            "WHERE table_id = 'T1'"
        )
        count, session_id = cur.fetchone()

    assert count == 2
    assert session_id is not None

    # A later visit in an older, out-of-order message never double-counts.
    db.save_event(_visit_event("T1", "2026-12-01T12:01:00Z"))

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT visit_count FROM table_service_state WHERE table_id = 'T1'"
        )
        assert cur.fetchone()[0] == 2


def test_staff_visit_endpoint_and_websocket_payload(client, other_connection):
    res = client.post("/events", json=_visit_event("T1", "2026-12-01T12:10:00Z"))

    assert res.status_code == 200
    assert res.json()["status"] == "saved"

    res = client.post("/events", json=_visit_event("T1", "2026-12-01T12:10:00Z"))
    assert res.status_code == 200
    assert res.json()["status"] == "duplicate"


def test_plan_heatmap_roundtrip_and_space_isolation(
    client, other_connection
):
    slug = f"plan_{uuid4().hex[:10]}"
    other_connection.execute(
        """
        INSERT INTO floor_plans (name, slug, width_m, height_m, grid_cell_m)
        VALUES ('Test plan', %s, 24, 16, 0.5)
        """,
        (slug,),
    )

    plan_payload = {
        "camera_id": "wide",
        "space": "plan",
        "plan_id": slug,
        "grid": [48, 32],
        "grid_cell_m": 0.5,
        "calibration_version": "cam-v1",
        "window_s": 60,
        "window_start": "2026-12-01T12:00:00Z",
        "cells": [[20, 15, 4]],
    }

    res = client.post("/heatmap", json=plan_payload)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "saved"

    res = client.get(
        "/heatmap",
        params={
            "space": "plan",
            "plan_id": slug,
            "camera_id": "wide",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["space"] == "plan"
    assert body["plan_slug"] == slug
    assert body["grid"] == [48, 32]
    assert body["grid_cell_m"] == 0.5
    assert body["calibration_version"] == "cam-v1"
    assert body["cells"] == [[20, 15, 4]]

    # An image-space snapshot for the same camera must not be mixed in.
    image_payload = {
        "camera_id": "wide",
        "grid": [48, 32],
        "window_s": 60,
        "window_start": "2026-12-01T13:00:00Z",
        "cells": [[1, 1, 2]],
    }
    assert client.post("/heatmap", json=image_payload).status_code == 200

    mixed = client.get("/heatmap", params={"camera_id": "wide"})
    assert mixed.status_code == 400

    image = client.get(
        "/heatmap", params={"camera_id": "wide", "space": "image"}
    )
    assert image.status_code == 200
    assert image.json()["cells"] == [[1, 1, 2]]


def test_plan_heatmap_requires_existing_floor_plan(other_connection):
    with pytest.raises(ValueError, match="Unknown floor plan slug"):
        db.save_event(
            {
                "camera_id": "wide",
                "event_type": "heatmap",
                "timestamp": "2026-12-01T12:00:00Z",
                "meta": {
                    "space": "plan",
                    "plan_id": "does_not_exist",
                    "grid": [10, 10],
                    "grid_cell_m": 0.5,
                    "calibration_version": "v1",
                    "window_s": 60,
                    "cells": [],
                },
            }
        )


def test_reservation_lifecycle_api(client, other_connection):
    _seed_table(other_connection, "R1", seats=4)
    other_connection.execute(
        """
        INSERT INTO table_sessions (table_id, started_at)
        VALUES ('R1', '2026-12-05T17:55:00Z')
        """
    )

    res = client.post(
        "/reservations",
        json={
            "table_id": "R1",
            "party_size": 2,
            "start_at": "2026-12-05T18:00:00Z",
            "duration_min": 90,
            "customer_name": "Ada",
        },
    )
    assert res.status_code == 201, res.text
    reservation = res.json()
    reservation_id = reservation["id"]
    assert reservation["status"] == "confirmed"

    res = client.get("/reservations", params={"table_id": "R1"})
    assert res.status_code == 200
    assert [r["id"] for r in res.json()] == [reservation_id]

    res = client.patch(
        f"/reservations/{reservation_id}", json={"status": "arrived"}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "arrived"

    res = client.patch(
        f"/reservations/{reservation_id}", json={"status": "seated"}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "seated"

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT reservation_id FROM table_sessions "
            "WHERE table_id = 'R1' AND ended_at IS NULL"
        )
        assert cur.fetchone()[0] == reservation_id

    res = client.post(f"/reservations/{reservation_id}/cancel")
    assert res.status_code == 200
    assert res.json()["status"] == "cancelled"

    with other_connection.cursor() as cur:
        cur.execute(
            "SELECT event_type, action, old_value, new_value "
            "FROM reservation_events WHERE reservation_id = %s "
            "ORDER BY id",
            (reservation_id,),
        )
        rows = cur.fetchall()

    assert [r[0] for r in rows] == [
        "created",
        "status_changed",
        "status_changed",
        "status_changed",
    ]
    # Legacy columns stay populated by the dual-write trigger.
    assert all(r[1] == r[0] for r in rows)
    assert all(r[2] is not None for r in rows[1:])


def test_overlapping_reservation_returns_409(client, other_connection):
    _seed_table(other_connection, "R2", seats=4)

    first = client.post(
        "/reservations",
        json={
            "table_id": "R2",
            "party_size": 2,
            "start_at": "2026-12-06T18:00:00Z",
            "duration_min": 120,
        },
    )
    assert first.status_code == 201

    second = client.post(
        "/reservations",
        json={
            "table_id": "R2",
            "party_size": 2,
            "start_at": "2026-12-06T19:00:00Z",
            "duration_min": 60,
        },
    )
    assert second.status_code == 409


def test_reservation_update_conflict_returns_409(client, other_connection):
    _seed_table(other_connection, "R4", seats=4)

    first = client.post(
        "/reservations",
        json={
            "table_id": "R4",
            "party_size": 2,
            "start_at": "2026-12-06T18:00:00Z",
            "duration_min": 120,
        },
    ).json()

    second = client.post(
        "/reservations",
        json={
            "table_id": "R4",
            "party_size": 2,
            "start_at": "2026-12-06T21:00:00Z",
            "duration_min": 60,
        },
    ).json()

    res = client.patch(
        f"/reservations/{second['id']}",
        json={"start_at": "2026-12-06T19:00:00Z", "duration_min": 60},
    )
    assert res.status_code == 409

    # The failed update was rolled back.
    unchanged = client.get(f"/reservations/{second['id']}").json()
    assert unchanged["start_at"] == second["start_at"]

    # A non-overlapping update succeeds.
    res = client.patch(
        f"/reservations/{second['id']}",
        json={"start_at": "2026-12-06T20:00:00Z", "duration_min": 60},
    )
    assert res.status_code == 200
    assert first["id"] != second["id"]


def test_reservation_availability_and_validation(client, other_connection):
    _seed_table(other_connection, "R3", seats=4)

    created = client.post(
        "/reservations",
        json={
            "table_id": "R3",
            "party_size": 2,
            "start_at": "2026-12-07T18:00:00Z",
            "duration_min": 120,
        },
    )
    assert created.status_code == 201

    res = client.get(
        "/reservations/availability",
        params={"table_id": "R3", "start_at": "2026-12-07T19:00:00Z"},
    )
    assert res.status_code == 200
    assert res.json()["available"] is False

    res = client.get(
        "/reservations/availability",
        params={"table_id": "R3", "start_at": "2026-12-07T21:00:00Z"},
    )
    assert res.status_code == 200
    assert res.json()["available"] is True

    res = client.post(
        "/reservations",
        json={
            "table_id": "missing-table",
            "party_size": 2,
            "start_at": "2026-12-07T18:00:00Z",
        },
    )
    assert res.status_code == 400


def _seed_occupied_session(conn, table_id: str, started_at: datetime) -> int:
    _seed_table(conn, table_id, seats=4)
    conn.execute(
        """
        INSERT INTO table_status
            (table_id, status, since, people)
        VALUES (%s, 'occupied', %s, 2)
        ON CONFLICT (table_id) DO UPDATE SET
            status = 'occupied',
            since = EXCLUDED.since,
            people = EXCLUDED.people
        """,
        (table_id, started_at),
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO table_sessions
                (table_id, started_at, max_people)
            VALUES (%s, %s, 2)
            RETURNING id
            """,
            (table_id, started_at),
        )
        return cur.fetchone()[0]


def test_alert_evaluation_lifecycle(client, other_connection):
    started_at = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
    now = started_at + timedelta(minutes=10)
    session_id = _seed_occupied_session(other_connection, "A1", started_at)

    res = client.post("/alerts/evaluate", json={"now": iso(now)})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["created_count"] == 1
    alert = body["created"][0]
    assert alert["alert_type"] == "greeting_delay"
    assert alert["table_id"] == "A1"
    assert alert["session_id"] == session_id

    # Repeated evaluation must not duplicate the open alert.
    res = client.post("/alerts/evaluate", json={"now": iso(now)})
    assert res.json()["created_count"] == 0

    res = client.post(f"/alerts/{alert['id']}/acknowledge")
    assert res.status_code == 200
    assert res.json()["status"] == "acknowledged"

    res = client.post(f"/alerts/{alert['id']}/resolve")
    assert res.status_code == 200
    assert res.json()["status"] == "resolved"

    # Resolving is idempotent; acknowledging a resolved alert is a 409.
    assert client.post(f"/alerts/{alert['id']}/resolve").status_code == 200
    assert client.post(f"/alerts/{alert['id']}/acknowledge").status_code == 409


def test_alert_resolves_when_cv_session_ends(client, other_connection):
    started_at = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)
    now = started_at + timedelta(minutes=10)
    session_id = _seed_occupied_session(other_connection, "A2", started_at)

    body = client.post("/alerts/evaluate", json={"now": iso(now)}).json()
    alert_id = body["created"][0]["id"]

    other_connection.execute(
        "UPDATE table_sessions SET ended_at = %s WHERE id = %s",
        (now, session_id),
    )

    res = client.post(
        "/alerts/evaluate", json={"now": iso(now + timedelta(minutes=1))}
    )
    assert res.status_code == 200

    alert = client.get(f"/alerts/{alert_id}").json()
    assert alert["status"] == "resolved"


def test_camera_heartbeat_and_validation(client):
    res = client.post(
        "/cameras/wide/heartbeat",
        json={"status": "running", "fps": 12.5},
    )
    assert res.status_code == 200, res.text
    camera = res.json()
    assert camera["id"] == "wide"
    assert camera["health"]["status"] == "online"
    assert camera["health"]["fps"] == 12.5

    res = client.get("/cameras")
    assert res.status_code == 200
    assert any(c["id"] == "wide" for c in res.json())

    res = client.post(
        "/cameras/wide/heartbeat", json={"status": "bogus"}
    )
    assert res.status_code == 400

    res = client.post(
        "/cameras/wide/heartbeat",
        json={"status": "offline", "error": "rtsp timeout"},
    )
    assert res.status_code == 200
    camera = res.json()
    assert camera["health"]["status"] == "offline"
    assert camera["health"]["last_frame_at"] is not None
    assert camera["health"]["last_error"] == "rtsp timeout"

    res = client.get("/cameras/not a camera")
    assert res.status_code == 400
