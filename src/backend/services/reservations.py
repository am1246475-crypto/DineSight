"""Reservation business logic on top of the Data-1 schema.

Reservations are separate from CV occupancy: creating or seating a
reservation never writes ``table_status``. Only an explicit ``seated``
transition links the reservation to an already-open CV table session.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from db import get_connection

DEFAULT_DURATION_MIN = 90
MIN_DURATION_MIN = 1
MAX_DURATION_MIN = 24 * 60

ACTIVE_STATUSES = (
    "pending",
    "confirmed",
    "arrived",
    "seated",
)

_CREATABLE_STATUSES = {"pending", "confirmed"}

_TRANSITIONS = {
    "pending": {"confirmed", "cancelled"},
    "confirmed": {"arrived", "seated", "completed", "cancelled", "no_show"},
    "arrived": {"seated", "completed", "cancelled", "no_show"},
    "seated": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
    "no_show": set(),
}


class ReservationNotFound(LookupError):
    pass


class ReservationConflict(Exception):
    """Overlapping active reservation (HTTP 409)."""


class ReservationValidationError(ValueError):
    pass


def _venue_timezone() -> ZoneInfo:
    name = os.getenv("VENUE_TIMEZONE", "UTC")
    try:
        return ZoneInfo(name)
    except Exception as exc:  # pragma: no cover - configuration error
        raise ReservationValidationError(
            f"Invalid VENUE_TIMEZONE: {name}"
        ) from exc


def _to_utc(value: datetime) -> datetime:
    """Interpret naive datetimes in the configured venue timezone."""
    if not isinstance(value, datetime):
        raise ReservationValidationError("timestamp must be a datetime")

    if value.tzinfo is None:
        value = value.replace(tzinfo=_venue_timezone())

    return value.astimezone(timezone.utc)


def _validate_int(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ReservationValidationError(
            f"{name} must be an integer >= {minimum}"
        )
    return value


def _serialize(row) -> Dict[str, Any]:
    return {
        "id": row[0],
        "customer_name": row[1],
        "customer_contact": row[2],
        "table_id": row[3],
        "party_size": row[4],
        "start_at": row[5].astimezone(timezone.utc).isoformat(),
        "end_at": row[6].astimezone(timezone.utc).isoformat(),
        "status": row[7],
        "notes": row[8],
        "created_at": row[9].astimezone(timezone.utc).isoformat(),
        "updated_at": row[10].astimezone(timezone.utc).isoformat(),
    }


_SELECT_COLUMNS = """
    id,
    customer_name,
    customer_contact,
    table_id,
    party_size,
    start_at,
    end_at,
    status,
    notes,
    created_at,
    updated_at
"""


def _write_event(
    cur,
    reservation_id: int,
    event_type: str,
    old_value: Optional[Dict[str, Any]],
    new_value: Optional[Dict[str, Any]],
):
    """Dual-write canonical and legacy reservation-event columns."""
    cur.execute(
        """
        INSERT INTO reservation_events
            (
                reservation_id,
                action,
                old_data,
                new_data,
                event_type,
                old_value,
                new_value
            )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            reservation_id,
            event_type,
            Jsonb(old_value) if old_value is not None else None,
            Jsonb(new_value) if new_value is not None else None,
            event_type,
            Jsonb(old_value) if old_value is not None else None,
            Jsonb(new_value) if new_value is not None else None,
        ),
    )


def _validate_table(cur, table_id: str, party_size: int):
    cur.execute(
        """
        SELECT id, seats, active
        FROM restaurant_tables
        WHERE id = %s
        FOR UPDATE
        """,
        (table_id,),
    )

    row = cur.fetchone()

    if row is None:
        raise ReservationValidationError(f"Unknown table: {table_id}")

    if row[2] is False:
        raise ReservationValidationError(f"Table is inactive: {table_id}")

    seats = row[1]
    if seats is not None and party_size > seats:
        raise ReservationValidationError(
            f"Party size {party_size} exceeds table capacity {seats}"
        )


def create_reservation(payload: Dict[str, Any]) -> Dict[str, Any]:
    table_id = payload.get("table_id")
    if not isinstance(table_id, str) or not table_id.strip():
        raise ReservationValidationError("table_id is required")
    table_id = table_id.strip()

    party_size = _validate_int(payload.get("party_size"), "party_size", 1)

    start_at = _to_utc(payload.get("start_at"))

    end_at = payload.get("end_at")
    if end_at is not None:
        end_at = _to_utc(end_at)
    else:
        duration_min = payload.get("duration_min", DEFAULT_DURATION_MIN)
        _validate_int(duration_min, "duration_min", MIN_DURATION_MIN)
        if duration_min > MAX_DURATION_MIN:
            raise ReservationValidationError(
                f"duration_min must be <= {MAX_DURATION_MIN}"
            )
        end_at = start_at + timedelta(minutes=duration_min)

    if end_at <= start_at:
        raise ReservationValidationError("end_at must be after start_at")

    status = payload.get("status") or "confirmed"
    if status not in _CREATABLE_STATUSES:
        raise ReservationValidationError(
            f"New reservations must be pending or confirmed, not {status}"
        )

    customer_name = payload.get("customer_name")
    customer_contact = payload.get("customer_contact")
    notes = payload.get("notes")

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                _validate_table(cur, table_id, party_size)

                cur.execute(
                    """
                    INSERT INTO reservations
                        (
                            customer_name,
                            customer_contact,
                            table_id,
                            party_size,
                            start_at,
                            end_at,
                            status,
                            notes
                        )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING
                    """ + _SELECT_COLUMNS,
                    (
                        customer_name,
                        customer_contact,
                        table_id,
                        party_size,
                        start_at,
                        end_at,
                        status,
                        notes,
                    ),
                )

                row = cur.fetchone()
                reservation = _serialize(row)

                _write_event(
                    cur,
                    reservation["id"],
                    "created",
                    None,
                    reservation,
                )

                return reservation

    except psycopg.errors.ExclusionViolation as exc:
        raise ReservationConflict(
            "An active reservation overlaps this time range"
        ) from exc


def list_reservations(
    from_date: Optional[datetime] = None,
    to_date: Optional[datetime] = None,
    status: Optional[str] = None,
    table_id: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    _validate_int(limit, "limit", 1)
    limit = min(limit, 1000)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                """ + _SELECT_COLUMNS + """
                FROM reservations
                WHERE (%s::timestamptz IS NULL OR end_at >= %s)
                  AND (%s::timestamptz IS NULL OR start_at <= %s)
                  AND (%s::text IS NULL OR status = %s)
                  AND (%s::text IS NULL OR table_id = %s)
                ORDER BY start_at DESC, id DESC
                LIMIT %s
                """,
                (
                    from_date,
                    from_date,
                    to_date,
                    to_date,
                    status,
                    status,
                    table_id,
                    table_id,
                    limit,
                ),
            )

            return [_serialize(row) for row in cur.fetchall()]


def get_reservation(reservation_id: int) -> Dict[str, Any]:
    _validate_int(reservation_id, "reservation_id", 1)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT " + _SELECT_COLUMNS +
                " FROM reservations WHERE id = %s",
                (reservation_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise ReservationNotFound(
                    f"Reservation {reservation_id} not found"
                )

            return _serialize(row)


def _validate_transition(current: str, new: str):
    if current == new:
        return

    allowed = _TRANSITIONS.get(current, set())
    if new not in allowed:
        raise ReservationValidationError(
            f"Invalid status transition: {current} -> {new}"
        )


def _update_reservation(
    reservation_id: int,
    changes: Dict[str, Any],
) -> Dict[str, Any]:
    """Patch a reservation. A no-op patch writes no history row."""
    _validate_int(reservation_id, "reservation_id", 1)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT " + _SELECT_COLUMNS +
                " FROM reservations WHERE id = %s FOR UPDATE",
                (reservation_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise ReservationNotFound(
                    f"Reservation {reservation_id} not found"
                )

            before = _serialize(row)

            table_id = changes.get("table_id", before["table_id"])
            party_size = changes.get("party_size", before["party_size"])
            _validate_int(party_size, "party_size", 1)

            start_at = (
                _to_utc(changes["start_at"])
                if "start_at" in changes
                else datetime.fromisoformat(before["start_at"])
            )
            end_at = (
                _to_utc(changes["end_at"])
                if "end_at" in changes
                else datetime.fromisoformat(before["end_at"])
            )

            if "duration_min" in changes:
                duration_min = _validate_int(
                    changes["duration_min"],
                    "duration_min",
                    MIN_DURATION_MIN,
                )
                if duration_min > MAX_DURATION_MIN:
                    raise ReservationValidationError(
                        f"duration_min must be <= {MAX_DURATION_MIN}"
                    )
                end_at = start_at + timedelta(minutes=duration_min)

            if end_at <= start_at:
                raise ReservationValidationError(
                    "end_at must be after start_at"
                )

            status = changes.get("status", before["status"])
            _validate_transition(before["status"], status)

            if table_id != before["table_id"] or party_size != before["party_size"]:
                _validate_table(cur, table_id, party_size)

            cur.execute(
                """
                UPDATE reservations
                SET
                    customer_name = %s,
                    customer_contact = %s,
                    table_id = %s,
                    party_size = %s,
                    start_at = %s,
                    end_at = %s,
                    status = %s,
                    notes = %s,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING
                """ + _SELECT_COLUMNS,
                (
                    changes.get("customer_name", before["customer_name"]),
                    changes.get("customer_contact", before["customer_contact"]),
                    table_id,
                    party_size,
                    start_at,
                    end_at,
                    status,
                    changes.get("notes", before["notes"]),
                    reservation_id,
                ),
            )

            after = _serialize(cur.fetchone())

            if after == before:
                return after

            if status != before["status"]:
                event_type = "status_changed"
                _write_event(cur, reservation_id, event_type, before, after)

                # Explicit seating links the reservation to the open CV
                # session; it never writes table_status.
                if status == "seated":
                    cur.execute(
                        """
                        UPDATE table_sessions
                        SET reservation_id = %s
                        WHERE table_id = %s
                          AND ended_at IS NULL
                          AND reservation_id IS NULL
                        """,
                        (reservation_id, table_id),
                    )
            elif table_id != before["table_id"]:
                _write_event(cur, reservation_id, "table_assigned", before, after)
            else:
                _write_event(cur, reservation_id, "updated", before, after)

            return after


def update_reservation(
    reservation_id: int,
    changes: Dict[str, Any],
) -> Dict[str, Any]:
    try:
        return _update_reservation(reservation_id, changes)
    except psycopg.errors.ExclusionViolation as exc:
        raise ReservationConflict(
            "An active reservation overlaps this time range"
        ) from exc


def cancel_reservation(reservation_id: int) -> Dict[str, Any]:
    return update_reservation(reservation_id, {"status": "cancelled"})


def check_availability(
    table_id: str,
    start_at: datetime,
    duration_min: int = DEFAULT_DURATION_MIN,
    exclude_reservation_id: Optional[int] = None,
) -> Dict[str, Any]:
    if not isinstance(table_id, str) or not table_id.strip():
        raise ReservationValidationError("table_id is required")

    start_at = _to_utc(start_at)
    duration_min = _validate_int(duration_min, "duration_min", MIN_DURATION_MIN)
    end_at = start_at + timedelta(minutes=duration_min)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT seats, active FROM restaurant_tables WHERE id = %s",
                (table_id,),
            )
            table = cur.fetchone()

            if table is None:
                raise ReservationValidationError(f"Unknown table: {table_id}")

            cur.execute(
                """
                SELECT id, party_size, start_at, end_at, status
                FROM reservations
                WHERE table_id = %s
                  AND status IN ('pending', 'confirmed', 'arrived', 'seated')
                  AND start_at < %s
                  AND end_at > %s
                  AND (%s::bigint IS NULL OR id != %s)
                ORDER BY start_at
                """,
                (
                    table_id,
                    end_at,
                    start_at,
                    exclude_reservation_id,
                    exclude_reservation_id,
                ),
            )

            conflicts = [
                {
                    "id": row[0],
                    "party_size": row[1],
                    "start_at": row[2].isoformat(),
                    "end_at": row[3].isoformat(),
                    "status": row[4],
                }
                for row in cur.fetchall()
            ]

            return {
                "table_id": table_id,
                "available": not conflicts,
                "start_at": start_at.isoformat(),
                "end_at": end_at.isoformat(),
                "capacity": table[0],
                "conflicts": conflicts,
            }
