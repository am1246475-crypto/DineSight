"""Real-PostgreSQL API tests for the Data-2 endpoints.

Every request goes through FastAPI -> the real db module -> a disposable
PostgreSQL database with the base schema and migration applied. No mocked
database calls are used here.
"""

from __future__ import annotations

import importlib
import sys
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from src.backend import db

from helpers import room_count_event


@pytest.fixture
def client(use_test_database):
    """Import a fresh real app whose ``db`` module is the test DB module."""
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


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def seed_room_counts(
    url: str,
    camera: str,
    *,
    days: int = 21,
    value: int = 10,
    start: datetime | None = None,
) -> None:
    start = start or (
        datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        - timedelta(days=days - 1)
    )

    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO cameras (id, role) VALUES (%s, 'general') "
            "ON CONFLICT (id) DO NOTHING",
            (camera,),
        )
        with conn.cursor() as cur:
            for i in range(days * 24):
                ts = start + timedelta(hours=i)
                cur.execute(
                    """
                    INSERT INTO room_counts
                        (camera_id, ts, people, customer_count, staff_count)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (camera, ts, value, value, 1),
                )


def seed_heatmap(url: str, camera: str, start: datetime, cells):
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO cameras (id, role) VALUES (%s, 'general') "
            "ON CONFLICT (id) DO NOTHING",
            (camera,),
        )
        conn.execute(
            """
            INSERT INTO heatmap_snapshots
                (camera_id, window_start, grid_w, grid_h, cells)
            VALUES (%s, %s, 32, 18, %s)
            """,
            (camera, start, Jsonb(cells)),
        )


def seed_busy_tables(url: str, now: datetime) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO cameras (id, role) VALUES ('wide', 'wide') "
            "ON CONFLICT (id) DO NOTHING"
        )
        conn.execute(
            """
            INSERT INTO restaurant_tables (id, camera_id, polygon)
            VALUES ('T1', 'wide', '[]'::jsonb),
                   ('T2', 'wide', '[]'::jsonb)
            ON CONFLICT (id) DO NOTHING
            """
        )
        conn.execute(
            """
            INSERT INTO table_status (table_id, status, since, people)
            VALUES ('T1', 'occupied', %s, 2),
                   ('T2', 'occupied', %s, 4)
            ON CONFLICT (table_id) DO UPDATE SET
                status = EXCLUDED.status,
                since = EXCLUDED.since,
                people = EXCLUDED.people
            """,
            (now - timedelta(minutes=10), now - timedelta(minutes=2)),
        )
        for i in range(6):
            started = now - timedelta(hours=i + 1)
            conn.execute(
                """
                INSERT INTO table_sessions
                    (table_id, started_at, ended_at, session_duration_s,
                     max_people)
                VALUES ('T1', %s, %s, 1200, 2)
                """,
                (started, started + timedelta(minutes=20)),
            )


# ------------------------------------------------------------------
# Empty database
# ------------------------------------------------------------------

def test_empty_database_endpoints(client):
    assert client.get("/room-count/history").json() == []

    forecast = client.get("/forecast/occupancy?hours=3").json()
    assert len(forecast) == 3
    for point in forecast:
        assert point["predicted"] == 0
        assert point["lower"] == 0
        assert point["upper"] == 0

    assert client.get("/heatmap").json()["snapshots_count"] == 0
    assert client.get("/tables/wait-estimate").json() == {
        "all_busy": False,
        "wait_minutes": 0,
        "confidence": "low",
        "sample_size": 0,
    }
    assert client.get("/analytics/peak-hours").json() == []
    assert client.get("/analytics/table-kpis").json()["overall"][
        "total_sessions"
    ] == 0

    accuracy = client.get("/forecast/accuracy").json()
    assert accuracy["mae"] is None
    assert accuracy["test_samples"] == 0
    assert accuracy["is_synthetic"] is False


# ------------------------------------------------------------------
# Sparse history
# ------------------------------------------------------------------

def test_sparse_history_forecast_still_returns_all_hours(
    client, use_test_database
):
    when = datetime.now(timezone.utc).replace(
        minute=0, second=0, microsecond=0
    ) - timedelta(hours=2)
    db.save_event(
        room_count_event(ts=iso(when), camera="wide", customers=4)
    )

    response = client.get("/forecast/occupancy?hours=6&camera_id=wide")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 6
    for point in data:
        assert point["lower"] <= point["predicted"] <= point["upper"]


# ------------------------------------------------------------------
# Multiple cameras
# ------------------------------------------------------------------

def test_forecast_and_history_filter_by_camera(
    client, use_test_database
):
    seed_room_counts(use_test_database, "wide", value=10)
    seed_room_counts(use_test_database, "entrance_room", value=50)

    wide = client.get(
        "/forecast/occupancy?hours=3&camera_id=wide"
    ).json()
    entrance = client.get(
        "/forecast/occupancy?hours=3&camera_id=entrance_room"
    ).json()

    assert [p["predicted"] for p in wide] == [10, 10, 10]
    assert [p["predicted"] for p in entrance] == [50, 50, 50]

    history = client.get(
        "/room-count/history?camera_id=wide"
    ).json()
    assert history
    assert {row["camera_id"] for row in history} == {"wide"}

    accuracy = client.get(
        "/forecast/accuracy?camera_id=wide"
    ).json()
    assert accuracy["is_synthetic"] is False
    assert accuracy["mae"] == 0.0
    assert accuracy["train_samples"] > 0
    assert accuracy["test_samples"] > 0


# ------------------------------------------------------------------
# Heatmap
# ------------------------------------------------------------------

def test_heatmap_requires_camera_when_multiple_cameras(
    client, use_test_database
):
    start = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    seed_heatmap(use_test_database, "wide", start, [[1, 2, 5]])
    seed_heatmap(use_test_database, "hall2", start, [[0, 0, 1]])

    response = client.get("/heatmap")
    assert response.status_code == 400
    assert "camera_id" in response.json()["detail"]

    wide = client.get("/heatmap?camera_id=wide").json()
    assert wide["camera_id"] == "wide"
    assert wide["cells"] == [[1, 2, 5]]
    assert wide["snapshots_count"] == 1

    empty = client.get(
        "/heatmap?camera_id=wide&from=2027-01-01T00:00:00Z"
        "&to=2027-01-02T00:00:00Z"
    ).json()
    assert empty["snapshots_count"] == 0
    assert empty["cells"] == []


# ------------------------------------------------------------------
# Wait-time estimation
# ------------------------------------------------------------------

def test_wait_estimate_all_busy_with_real_history(
    client, use_test_database
):
    now = datetime.now(timezone.utc)
    seed_busy_tables(use_test_database, now)

    body = client.get("/tables/wait-estimate").json()

    assert body["all_busy"] is True
    assert body["confidence"] == "high"
    assert body["sample_size"] == 6
    assert 9.0 <= body["wait_minutes"] <= 11.0


def test_wait_estimate_all_busy_without_history_is_low_confidence(
    client, use_test_database
):
    now = datetime.now(timezone.utc)
    with psycopg.connect(
        use_test_database, autocommit=True
    ) as conn:
        conn.execute(
            "INSERT INTO cameras (id, role) VALUES ('wide', 'wide') "
            "ON CONFLICT (id) DO NOTHING"
        )
        conn.execute(
            "INSERT INTO restaurant_tables (id, camera_id, polygon) "
            "VALUES ('T1', 'wide', '[]'::jsonb) ON CONFLICT DO NOTHING"
        )
        conn.execute(
            """
            INSERT INTO table_status (table_id, status, since, people)
            VALUES ('T1', 'occupied', %s, 2)
            ON CONFLICT (table_id) DO UPDATE SET
                status = EXCLUDED.status,
                since = EXCLUDED.since,
                people = EXCLUDED.people
            """,
            (now - timedelta(minutes=5),),
        )

    body = client.get("/tables/wait-estimate").json()

    assert body["all_busy"] is True
    assert body["wait_minutes"] is None
    assert body["confidence"] == "low"
    assert body["sample_size"] == 0


# ------------------------------------------------------------------
# Analytics
# ------------------------------------------------------------------

def test_analytics_endpoints_use_real_rows(client, use_test_database):
    now = datetime.now(timezone.utc).replace(
        minute=0, second=0, microsecond=0
    )

    db.save_event(
        room_count_event(
            ts=iso(now - timedelta(hours=2)),
            camera="wide",
            customers=10,
        )
    )
    db.save_event(
        room_count_event(
            ts=iso(now - timedelta(hours=1)),
            camera="wide",
            customers=20,
        )
    )
    db.save_event(
        {
            "camera_id": "entrance",
            "track_id": 1,
            "event_type": "enter",
            "timestamp": iso(now),
            "meta": {},
        }
    )
    db.save_event(
        {
            "camera_id": "exit",
            "track_id": 1,
            "event_type": "exit",
            "timestamp": iso(now + timedelta(minutes=5)),
            "meta": {},
        }
    )

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as conn:
        conn.execute(
            "INSERT INTO restaurant_tables (id, camera_id, polygon) "
            "VALUES ('T1', 'wide', '[]'::jsonb) ON CONFLICT DO NOTHING"
        )
        for i in range(3):
            started = now - timedelta(hours=i + 1)
            conn.execute(
                """
                INSERT INTO table_sessions
                    (table_id, started_at, ended_at, session_duration_s,
                     max_people)
                VALUES ('T1', %s, %s, 1800, 2)
                """,
                (started, started + timedelta(minutes=30)),
            )

    peak = client.get(
        "/analytics/peak-hours?camera_id=wide"
    ).json()
    assert peak
    assert sum(row["samples"] for row in peak) == 2
    assert all(row["samples"] >= 1 for row in peak)

    traffic = client.get("/analytics/hourly-traffic").json()
    assert sum(row["enter"] for row in traffic) == 1
    assert sum(row["exit"] for row in traffic) == 1

    kpis = client.get(
        "/analytics/table-kpis?table_id=T1"
    ).json()
    assert kpis["overall"]["total_sessions"] == 3
    assert kpis["overall"]["avg_occupancy_duration_minutes"] == 30.0
    assert kpis["overall"]["active_tables"] == 1
    assert kpis["tables"][0]["avg_duration_minutes"] == 30.0
    assert kpis["tables"][0]["avg_people"] == 2.0


# ------------------------------------------------------------------
# Validation
# ------------------------------------------------------------------

@pytest.mark.parametrize("hours", [0, 25, -1, "abc"])
def test_forecast_rejects_invalid_hours(client, hours):
    response = client.get(f"/forecast/occupancy?hours={hours}")
    assert response.status_code == 422


def test_reversed_ranges_return_400(client):
    assert client.get(
        "/room-count/history?from=2026-12-02T00:00:00Z"
        "&to=2026-12-01T00:00:00Z"
    ).status_code == 400
    assert client.get(
        "/heatmap?from=2026-12-02T00:00:00Z&to=2026-12-01T00:00:00Z"
    ).status_code == 400
    assert client.get(
        "/analytics/peak-hours?from=2026-12-02T00:00:00Z"
        "&to=2026-12-01T00:00:00Z"
    ).status_code == 400
    assert client.get(
        "/forecast/accuracy?from=2026-12-02T00:00:00Z"
        "&to=2026-12-01T00:00:00Z"
    ).status_code == 400


def test_invalid_query_values_return_422(client):
    assert client.get("/forecast/occupancy?camera_id=").status_code == 422
    assert client.get("/heatmap?camera_id=").status_code == 422
    assert client.get(
        "/forecast/accuracy?test_ratio=0"
    ).status_code == 422
    assert client.get(
        "/forecast/accuracy?test_ratio=1"
    ).status_code == 422
    assert client.get(
        "/room-count/history?from=not-a-date"
    ).status_code == 422


def test_unknown_camera_returns_empty_not_error(client):
    response = client.get(
        "/forecast/occupancy?hours=1&camera_id=does-not-exist"
    )
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["predicted"] == 0


# ------------------------------------------------------------------
# WebSocket
# ------------------------------------------------------------------

def test_websocket_serves_real_forecast_and_camera_filter(
    client, use_test_database
):
    seed_room_counts(use_test_database, "wide", value=10)
    seed_room_counts(use_test_database, "entrance_room", value=50)

    with client.websocket_connect(
        "/ws/live?camera_id=wide"
    ) as ws:
        occupancy = ws.receive_json()
        forecast = ws.receive_json()

        assert occupancy["type"] == "occupancy"
        assert forecast["type"] == "forecast"
        assert forecast["camera_id"] == "wide"
        assert len(forecast["predictions"]) == 3
        assert [p["predicted"] for p in forecast["predictions"]] == [
            10,
            10,
            10,
        ]

        ws.send_json(
            {"type": "get_forecast", "hours": 6, "camera_id": "wide"}
        )
        forecast6 = ws.receive_json()
        assert len(forecast6["predictions"]) == 6
        assert forecast6["camera_id"] == "wide"


# ------------------------------------------------------------------
# Remaining endpoints / OpenAPI
# ------------------------------------------------------------------

def test_other_endpoints_smoke_on_migrated_schema(
    client, use_test_database
):
    now = datetime.now(timezone.utc)
    db.save_event(
        {
            "camera_id": "wide",
            "track_id": 1,
            "event_type": "enter",
            "timestamp": iso(now),
            "meta": {},
        }
    )
    db.save_event(
        room_count_event(ts=iso(now), camera="wide", customers=3)
    )

    with psycopg.connect(
        use_test_database, autocommit=True
    ) as conn:
        conn.execute(
            "INSERT INTO restaurant_tables (id, camera_id, polygon) "
            "VALUES ('T1', 'wide', '[]'::jsonb) ON CONFLICT DO NOTHING"
        )
        conn.execute(
            """
            INSERT INTO table_sessions
                (table_id, started_at, ended_at, session_duration_s,
                 max_people)
            VALUES ('T1', %s, %s, 600, 2)
            """,
            (now - timedelta(minutes=20), now - timedelta(minutes=10)),
        )

    for path in (
        "/health",
        "/occupancy/current",
        "/tables",
        "/tables/status",
        "/tables/history",
        "/events",
        "/room-count/history",
        "/heatmap",
        "/kafka/metrics",
    ):
        response = client.get(path)
        assert response.status_code == 200, (path, response.text)


def test_post_heatmap_writes_to_migrated_table(client):
    payload = {
        "camera_id": "wide",
        "grid": [32, 18],
        "cells": [[1, 2, 3]],
        "window_s": 60,
        "window_start": "2026-12-01T12:00:00Z",
    }

    first = client.post("/heatmap", json=payload)
    assert first.status_code == 200
    assert first.json()["status"] == "saved"

    second = client.post("/heatmap", json=payload)
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"

    body = client.get(
        "/heatmap?camera_id=wide&from=2026-12-01T00:00:00Z"
        "&to=2026-12-02T00:00:00Z"
    ).json()
    assert body["snapshots_count"] == 1


def test_openapi_documents_forecast_camera_filter_and_accuracy(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]

    forecast_params = {
        param["name"]
        for param in paths["/forecast/occupancy"]["get"]["parameters"]
    }
    assert {"hours", "camera_id"} <= forecast_params

    history_params = {
        param["name"]
        for param in paths["/room-count/history"]["get"]["parameters"]
    }
    assert "camera_id" in history_params

    assert "/forecast/accuracy" in paths
    accuracy_params = {
        param["name"]
        for param in paths["/forecast/accuracy"]["get"]["parameters"]
    }
    assert {"from", "to", "camera_id", "test_ratio"} <= accuracy_params

