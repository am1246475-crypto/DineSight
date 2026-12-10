from datetime import datetime, timezone, timedelta
import os
from pathlib import Path
from contextlib import contextmanager

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv


# Load database configuration
PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing from .env")


# Connection pool configuration
POOL_MIN_SIZE = int(os.getenv("DB_POOL_MIN_SIZE", "1"))
POOL_MAX_SIZE = int(os.getenv("DB_POOL_MAX_SIZE", "10"))
POOL_TIMEOUT = float(os.getenv("DB_POOL_TIMEOUT", "10"))

_pool = None


def open_pool():
    """Initialize the PostgreSQL connection pool."""
    global _pool

    if POOL_MIN_SIZE < 0:
        raise ValueError("DB_POOL_MIN_SIZE cannot be negative")

    if POOL_MAX_SIZE < 1 or POOL_MAX_SIZE < POOL_MIN_SIZE:
        raise ValueError("Invalid DB_POOL_MAX_SIZE")

    if POOL_TIMEOUT <= 0:
        raise ValueError("DB_POOL_TIMEOUT must be positive")

    if _pool is None:
        _pool = ConnectionPool(
            conninfo=DATABASE_URL,
            min_size=POOL_MIN_SIZE,
            max_size=POOL_MAX_SIZE,
            timeout=POOL_TIMEOUT,
            kwargs={"autocommit": True},
            open=False,
        )
        _pool.open(wait=True)


def close_connection():
    """Close the database connection pool."""
    global _pool

    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_connection():
    """Get a pooled connection and manage its transaction."""
    if _pool is None:
        open_pool()

    with _pool.connection() as conn:
        with conn.transaction():
            yield conn


def parse_timestamp(value):
    if value is None:
        return datetime.now(timezone.utc)

    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value


def _validate_non_negative_int(value, field_name):
    if type(value) is not int or value < 0:
        raise ValueError(
            f"{field_name} must be a non-negative integer"
        )
    return value


def _register_camera(cur, camera_id):
    cur.execute(
        """
        INSERT INTO cameras (id, role)
        VALUES (%s, 'general')
        ON CONFLICT (id) DO NOTHING
        """,
        (camera_id,),
    )


def _register_kafka_message(cur, kafka_identity):
    """
    Register a Kafka message inside the same transaction as its data.

    kafka_identity format:
    {
        "topic": "...",
        "partition": 0,
        "offset": 123
    }
    """
    if kafka_identity is None:
        return True

    topic = kafka_identity.get("topic")
    partition = kafka_identity.get("partition")
    offset = kafka_identity.get("offset")

    if (
        not isinstance(topic, str)
        or not topic
        or type(partition) is not int
        or type(offset) is not int
        or partition < 0
        or offset < 0
    ):
        raise ValueError("Invalid Kafka message identity")

    cur.execute(
        """
        INSERT INTO processed_kafka_messages
            (topic, partition_id, message_offset)
        VALUES (%s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING topic
        """,
        (topic, partition, offset),
    )

    return cur.fetchone() is not None


def _validate_plan_slug(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("plan slug/id must be a non-empty string")

    slug = value.strip()
    if len(slug) > 64:
        raise ValueError("plan slug/id must be at most 64 characters")

    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")
    if slug[0] not in allowed or slug[0] in "_.-":
        raise ValueError("plan slug/id must start with a letter or digit")
    if any(ch not in allowed for ch in slug):
        raise ValueError(
            "plan slug/id may contain letters, digits, '_', '.' and '-'"
        )
    return slug


def _get_heatmap_metadata(meta):
    """Validate and normalize optional plan-space heatmap metadata."""
    space = meta.get("space", "image")

    if space not in ("image", "plan"):
        raise ValueError("Heatmap space must be 'image' or 'plan'")

    if space == "image":
        return {
            "space": "image",
            "plan_slug": None,
            "grid_cell_m": None,
            "calibration_version": None,
        }

    plan_slug = _validate_plan_slug(
        meta.get("plan_slug") or meta.get("plan_id")
    )

    grid_cell_m = meta.get("grid_cell_m")
    if (
        isinstance(grid_cell_m, bool)
        or not isinstance(grid_cell_m, (int, float))
        or float(grid_cell_m) <= 0
    ):
        raise ValueError(
            "Plan heatmaps require a positive grid_cell_m"
        )

    calibration_version = meta.get("calibration_version")
    if (
        not isinstance(calibration_version, str)
        or not calibration_version.strip()
    ):
        raise ValueError(
            "Plan heatmaps require a non-empty calibration_version"
        )

    return {
        "space": "plan",
        "plan_slug": plan_slug,
        "grid_cell_m": float(grid_cell_m),
        "calibration_version": calibration_version.strip(),
    }


def _ensure_table_exists(cur, table_id, camera_id):
    """Create a placeholder restaurant table for an event if it is unknown."""
    cur.execute(
        """
        SELECT id
        FROM restaurant_tables
        WHERE id = %s
        FOR UPDATE
        """,
        (table_id,),
    )

    if cur.fetchone() is not None:
        return

    cur.execute(
        """
        INSERT INTO restaurant_tables
            (
                id,
                camera_id,
                polygon,
                source,
                active,
                updated_at
            )
        VALUES (%s, %s, '[]'::jsonb, 'auto_event', TRUE, NOW())
        ON CONFLICT (id) DO NOTHING
        """,
        (table_id, camera_id),
    )


def _validate_staff_visit(meta, track_id, timestamp):
    """Validate the frozen CV-3 staff_table_visit payload."""
    table_id = meta.get("table_id")
    if not isinstance(table_id, str) or not table_id.strip():
        raise ValueError("staff_table_visit requires meta.table_id")
    table_id = table_id.strip()

    staff_track_id = meta.get("staff_track_id", track_id)
    if (
        isinstance(staff_track_id, bool)
        or not isinstance(staff_track_id, int)
        or staff_track_id < 0
    ):
        raise ValueError(
            "staff_table_visit requires a non-negative integer staff_track_id"
        )

    started_at = meta.get("started_at")
    if started_at is None:
        raise ValueError("staff_table_visit requires meta.started_at")

    started_at = parse_timestamp(started_at)
    ended_at = parse_timestamp(
        meta.get("ended_at") or timestamp
    )

    if ended_at < started_at:
        raise ValueError("ended_at must not be before started_at")

    dwell_s = meta.get("dwell_s")
    if dwell_s is None:
        dwell_s = (ended_at - started_at).total_seconds()

    if (
        isinstance(dwell_s, bool)
        or not isinstance(dwell_s, (int, float))
        or float(dwell_s) < 0
    ):
        raise ValueError(
            "staff_table_visit requires a non-negative dwell_s"
        )

    confidence = meta.get("confidence", 0.5)
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not (0 <= float(confidence) <= 1)
    ):
        raise ValueError(
            "staff_table_visit confidence must be between 0 and 1"
        )

    staff_source = meta.get("staff_source")
    if staff_source is not None and not isinstance(staff_source, str):
        raise ValueError("staff_table_visit staff_source must be a string")

    return {
        "table_id": table_id,
        "staff_track_id": staff_track_id,
        "started_at": started_at,
        "ended_at": ended_at,
        "dwell_s": float(dwell_s),
        "confidence": float(confidence),
        "staff_source": staff_source,
    }


def _insert_staff_visit(
    cur,
    event_id,
    camera_id,
    staff_track_id,
    visit,
    event_uid=None,
):
    """Persist a visit and update per-table service state atomically."""
    _ensure_table_exists(cur, visit["table_id"], camera_id)

    cur.execute(
        """
        INSERT INTO staff_table_visits
            (
                event_id,
                event_uid,
                table_id,
                staff_track_id,
                camera_id,
                started_at,
                ended_at,
                dwell_s,
                confidence,
                staff_source
            )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (
            event_id,
            event_uid,
            visit["table_id"],
            staff_track_id,
            camera_id,
            visit["started_at"],
            visit["ended_at"],
            int(round(visit["dwell_s"])),
            visit["confidence"],
            visit["staff_source"],
        ),
    )

    if cur.fetchone() is None:
        return False

    cur.execute(
        """
        SELECT id
        FROM table_sessions
        WHERE table_id = %s
          AND ended_at IS NULL
        ORDER BY started_at DESC
        LIMIT 1
        """,
        (visit["table_id"],),
    )

    session_row = cur.fetchone()
    session_id = session_row[0] if session_row else None

    # Session-aware counters: a new session restarts the count, and an
    # out-of-order older visit never increments it twice.
    cur.execute(
        """
        INSERT INTO table_service_state
            (
                table_id,
                session_id,
                last_staff_visit_at,
                visit_count,
                updated_at
            )
        VALUES (%s, %s, %s, 1, NOW())
        ON CONFLICT (table_id)
        DO UPDATE SET
            session_id = COALESCE(
                EXCLUDED.session_id,
                table_service_state.session_id
            ),
            last_staff_visit_at = GREATEST(
                table_service_state.last_staff_visit_at,
                EXCLUDED.last_staff_visit_at
            ),
            visit_count = CASE
                WHEN table_service_state.session_id
                     IS DISTINCT FROM EXCLUDED.session_id
                    THEN 1
                WHEN table_service_state.last_staff_visit_at IS NULL
                     OR EXCLUDED.last_staff_visit_at
                        > table_service_state.last_staff_visit_at
                    THEN table_service_state.visit_count + 1
                ELSE table_service_state.visit_count
            END,
            updated_at = NOW()
        """,
        (
            visit["table_id"],
            session_id,
            visit["ended_at"],
        ),
    )

    return True


def _validate_heatmap(meta):
    grid = meta.get("grid")
    cells = meta.get("cells")

    if (
        not isinstance(grid, list)
        or len(grid) != 2
        or type(grid[0]) is not int
        or type(grid[1]) is not int
        or grid[0] <= 0
        or grid[1] <= 0
    ):
        raise ValueError(
            "Heatmap grid must contain two positive integers"
        )

    grid_w, grid_h = grid

    if not isinstance(cells, list):
        raise ValueError("Heatmap cells must be a list")

    for cell in cells:
        if not isinstance(cell, (list, tuple)) or len(cell) != 3:
            raise ValueError(
                "Each heatmap cell must contain x, y, and visits"
            )

        x, y, visits = cell

        if (
            type(x) is not int
            or type(y) is not int
            or type(visits) is not int
            or not (0 <= x < grid_w)
            or not (0 <= y < grid_h)
            or visits < 0
        ):
            raise ValueError("Invalid heatmap cell values")

    return grid_w, grid_h, cells


def save_event(event, kafka_identity=None):
    """Save an event and update related database tables."""

    event_type = event.get("event_type")
    camera_id = event.get("camera_id")
    track_id = event.get("track_id")
    event_uid = event.get("event_uid")
    schema_version = event.get("schema_version", 1)
    camera_role = event.get("camera_role")
    meta = event.get("meta") or {}

    if event_uid is not None:
        if not isinstance(event_uid, str) or not event_uid.strip():
            raise ValueError("event_uid must be a non-empty string")

    if type(schema_version) is not int or schema_version < 1:
        raise ValueError("schema_version must be a positive integer")

    if camera_role is not None:
        if not isinstance(camera_role, str) or not camera_role.strip():
            raise ValueError("camera_role must be a non-empty string")

    if not isinstance(meta, dict):
        raise ValueError("meta must be a dictionary")

    if not isinstance(camera_id, str) or not camera_id.strip():
        raise ValueError("camera_id is required")

    timestamp = parse_timestamp(
        event.get("timestamp") or event.get("ts")
    )

    allowed_types = {
        "enter",
        "exit",
        "table_occupied",
        "table_free",
        "room_count",
        "heatmap",
        "staff_table_visit",
    }

    if event_type not in allowed_types:
        raise ValueError("Unsupported event_type")

    # Validate room count fields before opening the transaction.
    if event_type == "room_count":
        customer_count = meta.get(
            "customers",
            meta.get("customer_count", meta.get("people")),
        )
        staff_count = meta.get(
            "staff",
            meta.get("staff_count", 0),
        )

        _validate_non_negative_int(
            customer_count, "customer_count"
        )
        _validate_non_negative_int(
            staff_count, "staff_count"
        )

        # Keep compatibility with older events and API responses.
        people = meta.get("people", customer_count)
        _validate_non_negative_int(people, "people")

    # Validate table event fields. The frozen staff_table_visit payload also
    # carries meta.table_id and must be part of the event deduplication key.
    table_id = (
        meta.get("table_id")
        if (
            event_type.startswith("table_")
            or event_type == "staff_table_visit"
        )
        else None
    )

    if event_type.startswith("table_") and not table_id:
        raise ValueError("Table events require meta.table_id")

    if event_type == "table_occupied":
        people = _validate_non_negative_int(
            meta.get("people", 0), "people"
        )

    if event_type == "table_free":
        supplied_duration = meta.get("session_duration_s")
        supplied_max_people = meta.get("max_people")

        if supplied_duration is not None:
            _validate_non_negative_int(
                supplied_duration, "session_duration_s"
            )

        if supplied_max_people is not None:
            _validate_non_negative_int(
                supplied_max_people, "max_people"
            )

    # Validate heatmap data.
    if event_type == "heatmap":
        grid_w, grid_h, cells = _validate_heatmap(meta)
        heatmap_meta = _get_heatmap_metadata(meta)

        window_seconds = meta.get("window_s", 60)
        _validate_non_negative_int(
            window_seconds, "window_s"
        )

        if window_seconds == 0:
            raise ValueError("window_s must be greater than zero")

        raw_window_start = (
            meta.get("window_start")
            or event.get("window_start")
        )

        if raw_window_start is not None:
            window_start = parse_timestamp(raw_window_start)
        else:
            window_start = timestamp - timedelta(
                seconds=window_seconds
            )

    # Validate frozen CV-3 staff visit payload.
    staff_visit = None
    if event_type == "staff_table_visit":
        staff_visit = _validate_staff_visit(
            meta,
            track_id,
            timestamp,
        )
        table_id = staff_visit["table_id"]

    with get_connection() as conn:
        with conn.cursor() as cur:

            # Kafka deduplication and data writes share one transaction.
            if not _register_kafka_message(cur, kafka_identity):
                return {"status": "duplicate"}

            _register_camera(cur, camera_id)

            # Save room count events.
            if event_type == "room_count":
                cur.execute(
                    """
                    INSERT INTO room_counts
                        (
                            camera_id,
                            ts,
                            people,
                            customer_count,
                            staff_count
                        )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        camera_id,
                        timestamp,
                        people,
                        customer_count,
                        staff_count,
                    ),
                )

                return {
                    "status": "saved",
                    "event_type": event_type,
                }

            # Save heatmap snapshots.
            if event_type == "heatmap":

                # Fallback logical deduplication for calls without Kafka identity.
                if kafka_identity is None:
                    cur.execute(
                        """
                        SELECT id
                        FROM heatmap_snapshots
                        WHERE camera_id = %s
                          AND window_start = %s
                          AND space = %s
                          AND COALESCE(plan_slug, '') = COALESCE(%s, '')
                        LIMIT 1
                        """,
                        (
                            camera_id,
                            window_start,
                            heatmap_meta["space"],
                            heatmap_meta["plan_slug"],
                        ),
                    )

                    if cur.fetchone() is not None:
                        return {"status": "duplicate"}

                if heatmap_meta["space"] == "plan":
                    cur.execute(
                        """
                        SELECT id
                        FROM floor_plans
                        WHERE slug = %s
                        """,
                        (heatmap_meta["plan_slug"],),
                    )

                    if cur.fetchone() is None:
                        raise ValueError(
                            "Unknown floor plan slug: "
                            f"{heatmap_meta['plan_slug']}"
                        )

                cur.execute(
                    """
                    INSERT INTO heatmap_snapshots
                        (
                            camera_id,
                            window_start,
                            grid_w,
                            grid_h,
                            cells,
                            space,
                            plan_slug,
                            grid_cell_m,
                            calibration_version
                        )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        camera_id,
                        window_start,
                        grid_w,
                        grid_h,
                        Jsonb(cells),
                        heatmap_meta["space"],
                        heatmap_meta["plan_slug"],
                        heatmap_meta["grid_cell_m"],
                        heatmap_meta["calibration_version"],
                    ),
                )

                return {
                    "status": "saved",
                    "event_type": event_type,
                }

            # Handle table events.
            if event_type.startswith("table_"):

                cur.execute(
                    """
                    SELECT id
                    FROM restaurant_tables
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (table_id,),
                )

                if cur.fetchone() is None:
                    cur.execute(
                        """
                        INSERT INTO restaurant_tables
                            (
                                id,
                                camera_id,
                                polygon,
                                source,
                                active,
                                updated_at
                            )
                        VALUES (%s, %s, '[]'::jsonb, 'auto_event', TRUE, NOW())
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (table_id, camera_id),
                    )

                cur.execute(
                    """
                    SELECT status
                    FROM table_status
                    WHERE table_id = %s
                    FOR UPDATE
                    """,
                    (table_id,),
                )

                status_row = cur.fetchone()
                current_status = (
                    status_row[0] if status_row else "free"
                )

                if (
                    event_type == "table_occupied"
                    and current_status == "occupied"
                ):
                    return {
                        "status": "ignored",
                        "reason": "already occupied",
                    }

                if (
                    event_type == "table_free"
                    and current_status != "occupied"
                ):
                    return {
                        "status": "ignored",
                        "reason": "no open session",
                    }

            # Insert regular event using Event Schema v2 fields.
            cur.execute(
                """
                INSERT INTO events
                    (
                        event_uid,
                        schema_version,
                        camera_id,
                        camera_role,
                        track_id,
                        event_type,
                        ts,
                        table_id,
                        meta
                    )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING id
                """,
                (
                    event_uid,
                    schema_version,
                    camera_id,
                    camera_role,
                    track_id,
                    event_type,
                    timestamp,
                    table_id,
                    Jsonb(meta),
                ),
            )

            inserted = cur.fetchone()

            if inserted is None:
                return {"status": "duplicate"}

            # Persist the staff table visit and update table service state.
            if event_type == "staff_table_visit":
                _insert_staff_visit(
                    cur,
                    event_id=inserted[0],
                    camera_id=camera_id,
                    staff_track_id=staff_visit["staff_track_id"],
                    visit=staff_visit,
                    event_uid=event_uid,
                )

                return {
                    "status": "saved",
                    "event_type": event_type,
                    "table_id": table_id,
                }

            # Handle entry and exit events.
            if event_type in ("enter", "exit"):
                entered = 1 if event_type == "enter" else 0
                exited = 1 if event_type == "exit" else 0

                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (
                            WHERE event_type = 'enter'
                        ),
                        COUNT(*) FILTER (
                            WHERE event_type = 'exit'
                        )
                    FROM events
                    WHERE event_type IN ('enter', 'exit')
                      AND ts <= %s
                    """,
                    (timestamp,),
                )

                total_entered, total_exited = cur.fetchone()
                current = max(total_entered - total_exited, 0)

                cur.execute(
                    """
                    INSERT INTO daily_stats
                        (day, total_entered, total_exited, peak_occupancy)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (day)
                    DO UPDATE SET
                        total_entered =
                            daily_stats.total_entered
                            + EXCLUDED.total_entered,
                        total_exited =
                            daily_stats.total_exited
                            + EXCLUDED.total_exited,
                        peak_occupancy = GREATEST(
                            daily_stats.peak_occupancy,
                            EXCLUDED.peak_occupancy
                        )
                    """,
                    (
                        timestamp.date(),
                        entered,
                        exited,
                        current,
                    ),
                )

            # Handle table occupied events.
            elif event_type == "table_occupied":
                cur.execute(
                    """
                    INSERT INTO table_status
                        (table_id, status, since, people, updated_at)
                    VALUES (%s, 'occupied', %s, %s, %s)
                    ON CONFLICT (table_id)
                    DO UPDATE SET
                        status = 'occupied',
                        since = EXCLUDED.since,
                        people = EXCLUDED.people,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        table_id,
                        timestamp,
                        people,
                        timestamp,
                    ),
                )

                cur.execute(
                    """
                    INSERT INTO table_sessions
                        (table_id, started_at, max_people)
                    VALUES (%s, %s, %s)
                    """,
                    (table_id, timestamp, people),
                )

            # Handle table free events.
            elif event_type == "table_free":

                cur.execute(
                    """
                    SELECT started_at, max_people
                    FROM table_sessions
                    WHERE table_id = %s
                      AND ended_at IS NULL
                    ORDER BY started_at DESC
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (table_id,),
                )

                session_row = cur.fetchone()

                if session_row is None:
                    return {
                        "status": "ignored",
                        "reason": "no open session",
                    }

                started_at, existing_max_people = session_row

                duration = meta.get("session_duration_s")

                if duration is None:
                    duration = max(
                        0,
                        round((timestamp - started_at).total_seconds()),
                    )

                max_people = meta.get(
                    "max_people",
                    existing_max_people or 0,
                )

                cur.execute(
                    """
                    UPDATE table_sessions
                    SET ended_at = %s,
                        session_duration_s = %s,
                        max_people = GREATEST(
                            COALESCE(max_people, 0),
                            %s
                        )
                    WHERE table_id = %s
                      AND ended_at IS NULL
                    """,
                    (
                        timestamp,
                        duration,
                        max_people,
                        table_id,
                    ),
                )

                cur.execute(
                    """
                    UPDATE table_status
                    SET status = 'free',
                        since = %s,
                        people = 0,
                        updated_at = %s
                    WHERE table_id = %s
                    """,
                    (timestamp, timestamp, table_id),
                )

    return {
        "status": "saved",
        "event_type": event_type,
    }


def upsert_tables(tables, camera_id="wide", source="automatic"):
    """Insert or update restaurant table polygons."""

    with get_connection() as conn:
        with conn.cursor() as cur:
            for table_id, polygon in tables.items():
                cur.execute(
                    """
                    INSERT INTO restaurant_tables
                        (id, camera_id, polygon, source, active, updated_at)
                    VALUES (%s, %s, %s, %s, TRUE, NOW())
                    ON CONFLICT (id)
                    DO UPDATE SET
                        camera_id = EXCLUDED.camera_id,
                        polygon = EXCLUDED.polygon,
                        source = EXCLUDED.source,
                        active = TRUE,
                        updated_at = NOW()
                    """,
                    (
                        table_id,
                        camera_id,
                        Jsonb(polygon),
                        source,
                    ),
                )


def get_tables():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, camera_id, polygon, source, active, updated_at
                FROM restaurant_tables
                ORDER BY id
                """
            )

            return [
                {
                    "id": row[0],
                    "camera_id": row[1],
                    "polygon": row[2],
                    "source": row[3],
                    "active": row[4],
                    "updated_at": row[5].isoformat() if row[5] else None,
                }
                for row in cur.fetchall()
            ]


def get_table_status():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT table_id, status, since, people, updated_at
                FROM table_status
                ORDER BY table_id
                """
            )

            return [
                {
                    "table_id": row[0],
                    "status": row[1],
                    "since": row[2].isoformat() if row[2] else None,
                    "people": row[3],
                    "updated_at": row[4].isoformat() if row[4] else None,
                }
                for row in cur.fetchall()
            ]


def get_table_sessions(from_date=None, to_date=None, table_id=None):
    """Get sessions that overlap the requested time range."""

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    table_id,
                    started_at,
                    ended_at,
                    max_people,
                    session_duration_s
                FROM table_sessions
                WHERE (
                    %s::timestamptz IS NULL
                    OR COALESCE(ended_at, 'infinity'::timestamptz) >= %s
                )
                AND (
                    %s::timestamptz IS NULL
                    OR started_at <= %s
                )
                AND (
                    %s::text IS NULL
                    OR table_id = %s
                )
                ORDER BY started_at DESC
                """,
                (
                    from_date,
                    from_date,
                    to_date,
                    to_date,
                    table_id,
                    table_id,
                ),
            )

            return [
                {
                    "id": row[0],
                    "table_id": row[1],
                    "started_at": row[2].isoformat(),
                    "ended_at": row[3].isoformat() if row[3] else None,
                    "max_people": row[4],
                    "session_duration_s": row[5],
                }
                for row in cur.fetchall()
            ]


def get_room_counts(from_date=None, to_date=None, camera_id=None):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    camera_id,
                    ts,
                    people,
                    customer_count,
                    staff_count
                FROM room_counts
                WHERE (%s::timestamptz IS NULL OR ts >= %s)
                  AND (%s::timestamptz IS NULL OR ts <= %s)
                  AND (%s::text IS NULL OR camera_id = %s)
                ORDER BY ts DESC, id DESC
                """,
                (
                    from_date,
                    from_date,
                    to_date,
                    to_date,
                    camera_id,
                    camera_id,
                ),
            )

            return [
                {
                    "id": row[0],
                    "camera_id": row[1],
                    "timestamp": row[2].isoformat(),
                    "people": row[3],
                    "customer_count": row[4],
                    "staff_count": row[5],
                }
                for row in cur.fetchall()
            ]


def get_heatmap_snapshots(
    from_date=None,
    to_date=None,
    camera_id=None,
    space=None,
    plan_slug=None,
):
    """Retrieve heatmap snapshots for a camera, period, space and plan."""

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    camera_id,
                    window_start,
                    grid_w,
                    grid_h,
                    cells,
                    created_at,
                    space,
                    plan_slug,
                    grid_cell_m,
                    calibration_version
                FROM heatmap_snapshots
                WHERE (%s::timestamptz IS NULL OR window_start >= %s)
                  AND (%s::timestamptz IS NULL OR window_start <= %s)
                  AND (%s::text IS NULL OR camera_id = %s)
                  AND (%s::text IS NULL OR space = %s)
                  AND (%s::text IS NULL OR plan_slug = %s)
                ORDER BY window_start
                """,
                (
                    from_date,
                    from_date,
                    to_date,
                    to_date,
                    camera_id,
                    camera_id,
                    space,
                    space,
                    plan_slug,
                    plan_slug,
                ),
            )

            return [
                {
                    "id": row[0],
                    "camera_id": row[1],
                    "window_start": row[2].isoformat(),
                    "grid_w": row[3],
                    "grid_h": row[4],
                    "cells": row[5],
                    "created_at": row[6].isoformat() if row[6] else None,
                    "space": row[7] or "image",
                    "plan_slug": row[8],
                    "grid_cell_m": row[9],
                    "calibration_version": row[10],
                }
                for row in cur.fetchall()
            ]


def get_floor_plan_by_slug(slug):
    """Resolve a textual CV plan identifier to the internal floor-plan row."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name, slug, width_m, height_m, grid_cell_m
                FROM floor_plans
                WHERE slug = %s
                """,
                (slug,),
            )

            row = cur.fetchone()

            if row is None:
                return None

            return {
                "id": row[0],
                "name": row[1],
                "slug": row[2],
                "width_m": row[3],
                "height_m": row[4],
                "grid_cell_m": row[5],
            }


def _empty_heatmap_aggregation(camera_id, space, plan_slug):
    resolved_space = space or ("plan" if plan_slug else "image")
    return {
        "camera_id": camera_id,
        "space": resolved_space,
        "plan_id": plan_slug,
        "plan_slug": plan_slug,
        "grid_w": 0,
        "grid_h": 0,
        "grid": [0, 0],
        "grid_cell_m": None,
        "calibration_version": None,
        "cells": [],
        "snapshots_count": 0,
        "window_start": None,
        "window_end": None,
    }


def get_heatmap_aggregation(
    from_date,
    to_date,
    camera_id=None,
    space=None,
    plan_slug=None,
):
    """Aggregate heatmap cell visits over a selected time range.

    Image-space snapshots and plan-space snapshots are never mixed. Plan
    snapshots are additionally grouped by plan slug and grid-cell size so two
    incompatible floor plans cannot be summed together.
    """

    if plan_slug is not None:
        plan_slug = _validate_plan_slug(plan_slug)
        if get_floor_plan_by_slug(plan_slug) is None:
            raise ValueError(f"Unknown floor plan slug: {plan_slug}")

    snapshots = get_heatmap_snapshots(
        from_date=from_date,
        to_date=to_date,
        camera_id=camera_id,
        space=space,
        plan_slug=plan_slug,
    )

    if not snapshots:
        return _empty_heatmap_aggregation(
            camera_id,
            space,
            plan_slug,
        )

    if space is None:
        spaces = {
            snapshot.get("space", "image") for snapshot in snapshots
        }

        if len(spaces) > 1:
            raise ValueError(
                "space is required to aggregate image-space and "
                "plan-space heatmaps together"
            )

        space = snapshots[0].get("space", "image")

    camera_ids = {snapshot["camera_id"] for snapshot in snapshots}
    if len(camera_ids) > 1:
        raise ValueError(
            "camera_id is required to aggregate heatmaps from multiple cameras"
        )

    if space == "plan":
        plan_slugs = {
            snapshot.get("plan_slug") for snapshot in snapshots
        }

        if plan_slug is None:
            if len(plan_slugs) > 1:
                raise ValueError(
                    "plan_id is required to aggregate heatmaps "
                    "from multiple floor plans"
                )

            plan_slug = snapshots[0].get("plan_slug")

        if plan_slug is None:
            raise ValueError("Plan heatmap snapshot is missing plan slug")

        snapshots = [
            snapshot
            for snapshot in snapshots
            if snapshot.get("plan_slug") == plan_slug
        ]

        cell_sizes = {
            snapshot.get("grid_cell_m") for snapshot in snapshots
        }

        if len(cell_sizes) > 1:
            raise ValueError(
                "Heatmap snapshots must use the same grid_cell_m"
            )

    grid_w = snapshots[0]["grid_w"]
    grid_h = snapshots[0]["grid_h"]
    aggregated = {}

    for snapshot in snapshots:
        if snapshot["grid_w"] != grid_w or snapshot["grid_h"] != grid_h:
            raise ValueError(
                "Heatmap snapshots must have matching grid dimensions"
            )

        for cell in snapshot["cells"]:
            if not isinstance(cell, (list, tuple)) or len(cell) != 3:
                raise ValueError("Invalid stored heatmap cell")

            x, y, visits = cell
            if (
                type(x) is not int
                or type(y) is not int
                or type(visits) is not int
                or not (0 <= x < grid_w)
                or not (0 <= y < grid_h)
                or visits < 0
            ):
                raise ValueError("Invalid stored heatmap cell values")

            key = (x, y)
            aggregated[key] = aggregated.get(key, 0) + visits

    cells = [
        [x, y, visits]
        for (x, y), visits in sorted(aggregated.items())
    ]

    return {
        "camera_id": snapshots[0]["camera_id"],
        "space": space,
        "plan_id": plan_slug,
        "plan_slug": plan_slug,
        "grid_w": grid_w,
        "grid_h": grid_h,
        "grid": [grid_w, grid_h],
        "grid_cell_m": snapshots[0].get("grid_cell_m"),
        "calibration_version": snapshots[0].get("calibration_version"),
        "cells": cells,
        "snapshots_count": len(snapshots),
        "window_start": snapshots[0].get("window_start"),
        "window_end": snapshots[-1].get("window_start"),
    }


def get_occupancy():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (
                        WHERE event_type = 'enter'
                    ),
                    COUNT(*) FILTER (
                        WHERE event_type = 'exit'
                    )
                FROM events
                WHERE event_type IN ('enter', 'exit')
                """
            )

            entered, exited = cur.fetchone()

            cur.execute(
                """
                SELECT people
                FROM room_counts
                ORDER BY ts DESC
                LIMIT 1
                """
            )

            row = cur.fetchone()
            in_room = row[0] if row else 0

            return {
                "entered": entered,
                "exited": exited,
                "current": max(entered - exited, 0),
                "in_room": in_room,
            }


def get_occupancy_stats():
    occupancy = get_occupancy()

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT MAX(ts) FROM events")
            updated_at = cur.fetchone()[0]

    return {
        **occupancy,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }


def get_events(from_date=None, to_date=None, camera_id=None):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id,
                    event_uid,
                    schema_version,
                    camera_id,
                    camera_role,
                    track_id,
                    event_type,
                    ts,
                    table_id,
                    meta
                FROM events
                WHERE (%s::timestamptz IS NULL OR ts >= %s)
                  AND (%s::timestamptz IS NULL OR ts <= %s)
                  AND (%s::text IS NULL OR camera_id = %s)
                ORDER BY ts DESC
                """,
                (
                    from_date,
                    from_date,
                    to_date,
                    to_date,
                    camera_id,
                    camera_id,
                ),
            )

            return [
                {
                    "id": row[0],
                    "event_uid": row[1],
                    "schema_version": row[2],
                    "camera_id": row[3],
                    "camera_role": row[4],
                    "track_id": row[5],
                    "event_type": row[6],
                    "timestamp": row[7].isoformat(),
                    "table_id": row[8],
                    "meta": row[9],
                }
                for row in cur.fetchall()
            ]
