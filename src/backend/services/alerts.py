"""Service rules and alert lifecycle.

Rules run on occupied CV table sessions. A staff visit proves only that a
track classified as staff was near an occupied table; it never proves that an
order, delivery, cleaning or payment happened.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from psycopg.types.json import Jsonb

from db import get_connection

GREETING_DELAY_S = int(os.getenv("GREETING_DELAY_S", "300"))
NO_SERVICE_ATTENTION_S = int(os.getenv("NO_SERVICE_ATTENTION_S", "900"))
OVERSTAY_S = int(os.getenv("OVERSTAY_S", "5400"))

RULE_THRESHOLDS = {
    "greeting_delay": GREETING_DELAY_S,
    "no_service_attention": NO_SERVICE_ATTENTION_S,
    "overstay": OVERSTAY_S,
}


class AlertNotFound(LookupError):
    pass


class AlertStateError(Exception):
    """Invalid acknowledgement/resolution transition."""


def _serialize(row) -> Dict[str, Any]:
    return {
        "id": row[0],
        "table_id": row[1],
        "session_id": row[2],
        "alert_type": row[3],
        "status": row[4],
        "created_at": row[5].astimezone(timezone.utc).isoformat(),
        "acknowledged_at": (
            row[6].astimezone(timezone.utc).isoformat() if row[6] else None
        ),
        "resolved_at": (
            row[7].astimezone(timezone.utc).isoformat() if row[7] else None
        ),
        "metadata": row[8] or {},
    }


_SELECT_COLUMNS = """
    id,
    table_id,
    session_id,
    alert_type,
    status,
    created_at,
    acknowledged_at,
    resolved_at,
    metadata
"""


def evaluate_alerts(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Evaluate all rules for open, occupied sessions.

    Safe to run repeatedly and from multiple processes: the partial unique
    index ``uq_service_alerts_unresolved`` plus ``ON CONFLICT DO NOTHING``
    provides database-level deduplication.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    created: List[Dict[str, Any]] = []

    with get_connection() as conn:
        with conn.cursor() as cur:
            # Resolve alerts whose CV session has ended.
            cur.execute(
                """
                UPDATE service_alerts AS alert
                SET status = 'resolved',
                    resolved_at = COALESCE(
                        alert.resolved_at,
                        GREATEST(%s, alert.created_at)
                    )
                WHERE alert.status IN ('open', 'acknowledged')
                  AND alert.session_id IS NOT NULL
                  AND EXISTS (
                      SELECT 1
                      FROM table_sessions AS session
                      WHERE session.id = alert.session_id
                        AND session.ended_at IS NOT NULL
                  )
                """,
                (now,),
            )

            cur.execute(
                """
                SELECT
                    session.id,
                    session.table_id,
                    session.started_at,
                    COALESCE(status.people, 0) AS people
                FROM table_sessions AS session
                JOIN table_status AS status
                  ON status.table_id = session.table_id
                WHERE session.ended_at IS NULL
                  AND status.status = 'occupied'
                """
            )

            sessions = cur.fetchall()

            for session_id, table_id, started_at, people in sessions:
                elapsed_s = max(
                    0.0,
                    (now - started_at).total_seconds(),
                )

                cur.execute(
                    """
                    SELECT MAX(ended_at)
                    FROM staff_table_visits
                    WHERE table_id = %s
                      AND ended_at >= %s
                    """,
                    (table_id, started_at),
                )

                last_visit = cur.fetchone()[0]

                rules = []

                if (
                    last_visit is None
                    and elapsed_s >= GREETING_DELAY_S
                ):
                    rules.append("greeting_delay")

                since_attention = (
                    (now - last_visit).total_seconds()
                    if last_visit is not None
                    else elapsed_s
                )

                if (
                    elapsed_s >= NO_SERVICE_ATTENTION_S
                    and since_attention >= NO_SERVICE_ATTENTION_S
                ):
                    rules.append("no_service_attention")

                if elapsed_s >= OVERSTAY_S:
                    rules.append("overstay")

                for rule in rules:
                    cur.execute(
                        """
                        INSERT INTO service_alerts
                            (
                                table_id,
                                session_id,
                                alert_type,
                                status,
                                metadata
                            )
                        VALUES (
                            %s, %s, %s, 'open', %s
                        )
                        ON CONFLICT DO NOTHING
                        RETURNING
                        """ + _SELECT_COLUMNS,
                        (
                            table_id,
                            session_id,
                            rule,
                            Jsonb({
                                "rule": rule,
                                "threshold_s": RULE_THRESHOLDS[rule],
                                "elapsed_s": round(elapsed_s, 1),
                                "since_attention_s": round(
                                    since_attention, 1
                                ),
                                "last_staff_visit_at": (
                                    last_visit.isoformat()
                                    if last_visit
                                    else None
                                ),
                                "people": people,
                            }),
                        ),
                    )

                    row = cur.fetchone()
                    if row is not None:
                        created.append(_serialize(row))

    return {
        "evaluated_at": now.isoformat(),
        "created_count": len(created),
        "created": created,
        "thresholds": dict(RULE_THRESHOLDS),
    }


def list_alerts(
    status: Optional[str] = None,
    alert_type: Optional[str] = None,
    table_id: Optional[str] = None,
    session_id: Optional[int] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    limit = min(limit, 1000)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                """ + _SELECT_COLUMNS + """
                FROM service_alerts
                WHERE (%s::text IS NULL OR status = %s)
                  AND (%s::text IS NULL OR alert_type = %s)
                  AND (%s::text IS NULL OR table_id = %s)
                  AND (%s::bigint IS NULL OR session_id = %s)
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (
                    status,
                    status,
                    alert_type,
                    alert_type,
                    table_id,
                    table_id,
                    session_id,
                    session_id,
                    limit,
                ),
            )

            return [_serialize(row) for row in cur.fetchall()]


def get_alert(alert_id: int) -> Dict[str, Any]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT " + _SELECT_COLUMNS +
                " FROM service_alerts WHERE id = %s",
                (alert_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise AlertNotFound(f"Alert {alert_id} not found")

            return _serialize(row)


def acknowledge_alert(alert_id: int) -> Dict[str, Any]:
    """Idempotent acknowledgement. Resolved alerts cannot be acknowledged."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE service_alerts
                SET status = 'acknowledged',
                    acknowledged_at = COALESCE(acknowledged_at, NOW())
                WHERE id = %s
                  AND status = 'open'
                RETURNING
                """ + _SELECT_COLUMNS,
                (alert_id,),
            )

            row = cur.fetchone()

            if row is not None:
                return _serialize(row)

            cur.execute(
                "SELECT " + _SELECT_COLUMNS +
                " FROM service_alerts WHERE id = %s",
                (alert_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise AlertNotFound(f"Alert {alert_id} not found")

            alert = _serialize(row)

            if alert["status"] == "acknowledged":
                return alert

            raise AlertStateError(
                f"Cannot acknowledge a {alert['status']} alert"
            )


def resolve_alert(alert_id: int) -> Dict[str, Any]:
    """Idempotent resolution."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE service_alerts
                SET status = 'resolved',
                    resolved_at = COALESCE(resolved_at, NOW())
                WHERE id = %s
                  AND status IN ('open', 'acknowledged')
                RETURNING
                """ + _SELECT_COLUMNS,
                (alert_id,),
            )

            row = cur.fetchone()

            if row is not None:
                return _serialize(row)

            cur.execute(
                "SELECT " + _SELECT_COLUMNS +
                " FROM service_alerts WHERE id = %s",
                (alert_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise AlertNotFound(f"Alert {alert_id} not found")

            return _serialize(row)


def thresholds_payload() -> Dict[str, Any]:
    return {
        "greeting_delay_s": GREETING_DELAY_S,
        "no_service_attention_s": NO_SERVICE_ATTENTION_S,
        "overstay_s": OVERSTAY_S,
    }
