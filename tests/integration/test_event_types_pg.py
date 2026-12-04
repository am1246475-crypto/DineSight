"""Real PostgreSQL regression tests for every supported event type."""

from __future__ import annotations

from src.backend import db

from helpers import scalar


def event(event_type: str, ts: str, **meta) -> dict:
    return {
        "camera_id": "wide",
        "track_id": 1,
        "event_type": event_type,
        "timestamp": ts,
        "meta": meta,
    }


def test_enter_and_exit_still_update_events_and_daily_stats(
    other_connection,
):
    assert db.save_event(
        event("enter", "2026-12-01T12:00:00Z")
    )["status"] == "saved"
    assert db.save_event(
        event("exit", "2026-12-01T12:05:00Z")
    )["status"] == "saved"

    assert scalar(
        other_connection,
        "SELECT count(*) FROM events",
    ) == 2
    assert scalar(
        other_connection,
        "SELECT total_entered FROM daily_stats",
    ) == 1
    assert scalar(
        other_connection,
        "SELECT total_exited FROM daily_stats",
    ) == 1


def test_table_occupied_and_free_still_work(other_connection):
    occupied = event(
        "table_occupied",
        "2026-12-01T12:00:00Z",
        table_id="T1",
        people=2,
    )
    assert db.save_event(occupied)["status"] == "saved"

    assert scalar(
        other_connection,
        "SELECT status FROM table_status WHERE table_id = 'T1'",
    ) == "occupied"
    assert scalar(
        other_connection,
        "SELECT count(*) FROM table_sessions "
        "WHERE table_id = 'T1' AND ended_at IS NULL",
    ) == 1

    freed = event(
        "table_free",
        "2026-12-01T12:10:00Z",
        table_id="T1",
        session_duration_s=600,
        max_people=3,
    )
    assert db.save_event(freed)["status"] == "saved"

    assert scalar(
        other_connection,
        "SELECT status FROM table_status WHERE table_id = 'T1'",
    ) == "free"
    assert scalar(
        other_connection,
        "SELECT session_duration_s FROM table_sessions "
        "WHERE table_id = 'T1'",
    ) == 600
    assert scalar(
        other_connection,
        "SELECT count(*) FROM table_sessions "
        "WHERE table_id = 'T1' AND ended_at IS NOT NULL",
    ) == 1


def test_heatmap_event_is_persisted(other_connection):
    heatmap = event(
        "heatmap",
        "2026-12-01T12:00:00Z",
        grid=[32, 18],
        cells=[[1, 2, 3], [4, 5, 6]],
        window_s=60,
    )

    assert db.save_event(heatmap)["status"] == "saved"
    assert scalar(
        other_connection,
        "SELECT count(*) FROM heatmap_snapshots",
    ) == 1
    assert scalar(
        other_connection,
        "SELECT grid_w FROM heatmap_snapshots",
    ) == 32


def test_heatmap_without_kafka_identity_is_logically_deduplicated(
    other_connection,
):
    heatmap = event(
        "heatmap",
        "2026-12-01T12:00:00Z",
        grid=[32, 18],
        cells=[[1, 2, 3]],
        window_s=60,
    )

    assert db.save_event(heatmap)["status"] == "saved"
    assert db.save_event(heatmap)["status"] == "duplicate"
    assert scalar(
        other_connection,
        "SELECT count(*) FROM heatmap_snapshots",
    ) == 1
