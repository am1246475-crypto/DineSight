from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

MIGRATIONS_DIR = (
    Path(__file__).resolve().parents[2] / "src" / "backend" / "migrations"
)


@pytest.fixture
def feature_table(other_connection):
    table_id = f"TEST_{uuid4().hex[:12]}"

    other_connection.execute(
        """
        INSERT INTO restaurant_tables
            (id, camera_id, polygon)
        VALUES (%s, 'wide', %s)
        """,
        (table_id, Jsonb([])),
    )

    yield table_id

    # Remove only records belonging to this test table.
    other_connection.execute(
        """
        DELETE FROM reservation_events
        WHERE reservation_id IN (
            SELECT id FROM reservations WHERE table_id = %s
        )
        """,
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM service_alerts WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM staff_table_visits WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM table_service_state WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM table_status WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM table_sessions WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM reservations WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM camera_table_visibility WHERE table_id = %s",
        (table_id,),
    )
    other_connection.execute(
        "DELETE FROM restaurant_tables WHERE id = %s",
        (table_id,),
    )


def add_reservation(conn, table_id, start, end, status="confirmed"):
    conn.execute(
        """
        INSERT INTO reservations
            (table_id, party_size, start_at, end_at, status)
        VALUES (%s, 2, %s, %s, %s)
        """,
        (table_id, start, end, status),
    )


def test_overlapping_active_reservations_are_rejected(
    other_connection, feature_table
):
    start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    add_reservation(
        other_connection, feature_table,
        start, start + timedelta(hours=2)
    )

    with pytest.raises(psycopg.errors.ExclusionViolation):
        add_reservation(
            other_connection, feature_table,
            start + timedelta(hours=1),
            start + timedelta(hours=3)
        )


def test_non_overlapping_and_cancelled_reservations_are_allowed(
    other_connection, feature_table
):
    start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    add_reservation(
        other_connection, feature_table,
        start, start + timedelta(hours=1)
    )

    # Adjacent reservations do not overlap.
    add_reservation(
        other_connection, feature_table,
        start + timedelta(hours=1),
        start + timedelta(hours=2)
    )

    # Cancelled reservations do not block a new active reservation.
    add_reservation(
        other_connection, feature_table,
        start + timedelta(hours=3),
        start + timedelta(hours=5),
        status="cancelled",
    )
    add_reservation(
        other_connection, feature_table,
        start + timedelta(hours=3),
        start + timedelta(hours=5),
    )


def test_duplicate_open_service_alert_is_rejected(
    other_connection, feature_table
):
    other_connection.execute(
        """
        INSERT INTO service_alerts (table_id, alert_type)
        VALUES (%s, 'waiting_too_long')
        """,
        (feature_table,),
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        other_connection.execute(
            """
            INSERT INTO service_alerts (table_id, alert_type)
            VALUES (%s, 'waiting_too_long')
            """,
            (feature_table,),
        )


def test_resolved_alert_allows_a_new_open_alert(
    other_connection, feature_table
):
    other_connection.execute(
        """
        INSERT INTO service_alerts
            (table_id, alert_type, status)
        VALUES (%s, 'waiting_too_long', 'resolved')
        """,
        (feature_table,),
    )

    other_connection.execute(
        """
        INSERT INTO service_alerts (table_id, alert_type)
        VALUES (%s, 'waiting_too_long')
        """,
        (feature_table,),
    )

    count = other_connection.execute(
        """
        SELECT count(*) FROM service_alerts
        WHERE table_id = %s AND alert_type = 'waiting_too_long'
        """,
        (feature_table,),
    ).fetchone()[0]

    assert count == 2


def test_only_one_active_session_per_table(
    other_connection, feature_table
):
    start = datetime.now(timezone.utc)

    other_connection.execute(
        """
        INSERT INTO table_sessions (table_id, started_at)
        VALUES (%s, %s)
        """,
        (feature_table, start),
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        other_connection.execute(
            """
            INSERT INTO table_sessions (table_id, started_at)
            VALUES (%s, %s)
            """,
            (feature_table, start + timedelta(minutes=1)),
        )


def test_reservation_rejects_invalid_table_reference(other_connection):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        add_reservation(
            other_connection,
            f"MISSING_{uuid4().hex}",
            datetime(2026, 12, 10, 12, tzinfo=timezone.utc),
            datetime(2026, 12, 10, 13, tzinfo=timezone.utc),
        )

def test_overlapping_reservations_on_different_tables_are_allowed(
    other_connection, feature_table
):
    second_table = f"TEST_{uuid4().hex[:12]}"
    other_connection.execute(
        """
        INSERT INTO restaurant_tables (id, camera_id, polygon)
        VALUES (%s, 'wide', %s)
        """,
        (second_table, Jsonb([])),
    )

    start = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)

    try:
        add_reservation(
            other_connection, feature_table,
            start, start + timedelta(hours=2)
        )
        add_reservation(
            other_connection, second_table,
            start, start + timedelta(hours=2)
        )
    finally:
        other_connection.execute(
            "DELETE FROM reservations WHERE table_id = %s",
            (second_table,),
        )
        other_connection.execute(
            "DELETE FROM restaurant_tables WHERE id = %s",
            (second_table,),
        )


def test_reservation_rejects_invalid_party_size(other_connection, feature_table):
    start = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)

    with pytest.raises(psycopg.errors.CheckViolation):
        other_connection.execute(
            """
            INSERT INTO reservations
                (table_id, party_size, start_at, end_at)
            VALUES (%s, 0, %s, %s)
            """,
            (feature_table, start, start + timedelta(hours=1)),
        )


def test_reservation_rejects_invalid_time_range(other_connection, feature_table):
    start = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)

    with pytest.raises(psycopg.errors.CheckViolation):
        add_reservation(
            other_connection, feature_table,
            start, start
        )


def test_duplicate_acknowledged_service_alert_is_rejected(
    other_connection, feature_table
):
    other_connection.execute(
        """
        INSERT INTO service_alerts
            (table_id, alert_type, status)
        VALUES (%s, 'waiting_too_long', 'acknowledged')
        """,
        (feature_table,),
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        other_connection.execute(
            """
            INSERT INTO service_alerts
                (table_id, alert_type, status)
            VALUES (%s, 'waiting_too_long', 'open')
            """,
            (feature_table,),
        )


def test_duplicate_event_uid_is_rejected(other_connection):
    event_uid = f"TEST_{uuid4().hex}"
    timestamp = datetime.now(timezone.utc)

    other_connection.execute(
        """
        INSERT INTO events
            (camera_id, event_type, ts, event_uid)
        VALUES ('wide', 'enter', %s, %s)
        """,
        (timestamp, event_uid),
    )

    with pytest.raises(psycopg.errors.UniqueViolation):
        other_connection.execute(
            """
            INSERT INTO events
                (camera_id, event_type, ts, event_uid)
            VALUES ('wide', 'exit', %s, %s)
            """,
            (timestamp + timedelta(seconds=1), event_uid),
        )

def test_concurrent_reservations_cannot_double_book(
    use_test_database, feature_table
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    barrier = Barrier(2)

    def attempt_reservation():
        with psycopg.connect(
            use_test_database, autocommit=True
        ) as conn:
            barrier.wait(timeout=10)

            try:
                add_reservation(
                    conn,
                    feature_table,
                    start,
                    start + timedelta(hours=2),
                )
                return "saved"
            except (psycopg.errors.ExclusionViolation, psycopg.errors.DeadlockDetected):
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda _: attempt_reservation(),
            range(2),
        ))

    assert results.count("saved") == 1
    assert results.count("rejected") == 1


def test_migration_006_is_repeatable_and_creates_expected_objects(
    other_connection,
):
    migration = MIGRATIONS_DIR / "006_data2_integration.sql"

    # Re-applying the additive migration must be safe (upgrade / retry path).
    other_connection.execute(migration.read_text(encoding="utf-8"))

    with other_connection.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'heatmap_snapshots'
            """
        )
        heatmap_columns = {row[0] for row in cur.fetchall()}

        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'floor_plans' AND column_name = 'slug'
            """
        )
        assert cur.fetchone() is not None

        cur.execute(
            """
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'reservations'::regclass
            """
        )
        constraints = {row[0] for row in cur.fetchall()}

        cur.execute(
            """
            SELECT tgname
            FROM pg_trigger
            WHERE tgrelid = 'reservation_events'::regclass
              AND NOT tgisinternal
            """
        )
        triggers = {row[0] for row in cur.fetchall()}

    assert {
        "space",
        "plan_slug",
        "grid_cell_m",
        "calibration_version",
    } <= heatmap_columns
    assert "reservations_status_check" in constraints
    assert "reservations_no_active_overlap" in constraints
    assert "trg_reservation_events_dual_write" in triggers


def test_migration_006_dual_writes_legacy_and_canonical_fields(
    other_connection, feature_table
):
    start = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    add_reservation(other_connection, feature_table, start, start + timedelta(hours=1))
    reservation_id = other_connection.execute(
        "SELECT id FROM reservations WHERE table_id = %s",
        (feature_table,),
    ).fetchone()[0]

    # Legacy-only writer.
    other_connection.execute(
        """
        INSERT INTO reservation_events
            (reservation_id, action, old_data, new_data)
        VALUES (%s, 'updated', %s, %s)
        """,
        (reservation_id, Jsonb({"old": 1}), Jsonb({"new": 2})),
    )

    # Canonical-only writer.
    other_connection.execute(
        """
        INSERT INTO reservation_events
            (reservation_id, event_type, old_value, new_value)
        VALUES (%s, 'cancelled', %s, %s)
        """,
        (reservation_id, Jsonb({"old": 3}), Jsonb({"new": 4})),
    )

    with other_connection.cursor() as cur:
        cur.execute(
            """
            SELECT event_type, action, old_value, new_value
            FROM reservation_events
            WHERE reservation_id = %s
            ORDER BY id
            """,
            (reservation_id,),
        )
        rows = cur.fetchall()

    assert rows[0][:2] == ("updated", "updated")
    assert rows[0][2] == {"old": 1}
    assert rows[0][3] == {"new": 2}
    assert rows[1][:2] == ("cancelled", "cancelled")
    assert rows[1][2] == {"old": 3}
    assert rows[1][3] == {"new": 4}
