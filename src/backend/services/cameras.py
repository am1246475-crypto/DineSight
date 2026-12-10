"""Camera inventory, health ingestion and snapshot lookup."""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from db import get_connection, parse_timestamp

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT_DIR = Path(
    os.getenv("SNAPSHOT_DIR", str(PROJECT_ROOT / "snaps"))
).resolve()
CAMERA_STALE_AFTER_S = float(os.getenv("CAMERA_STALE_AFTER_S", "30"))

_CAMERA_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

_STATUS_MAP = {
    "running": "online",
    "online": "online",
    "healthy": "online",
    "disconnected": "offline",
    "offline": "offline",
    "failed": "offline",
    "stopped": "offline",
    "starting": "unknown",
    "connecting": "unknown",
    "unknown": "unknown",
    "degraded": "degraded",
}


class CameraNotFound(LookupError):
    pass


def validate_camera_id(camera_id: str) -> str:
    if not isinstance(camera_id, str) or not _CAMERA_ID_RE.match(camera_id):
        raise ValueError(
            "camera_id must contain only letters, digits, '_', '.' and '-'"
        )
    return camera_id


def _health_state(status: str, last_frame_at, now=None) -> str:
    if status == "online" and last_frame_at is not None:
        now = now or datetime.now(timezone.utc)
        age_s = (now - last_frame_at).total_seconds()
        if age_s > CAMERA_STALE_AFTER_S:
            return "stale"
    return status


def _serialize(row) -> Dict[str, Any]:
    last_frame_at = row[9]
    status = row[8] or "unknown"

    return {
        "id": row[0],
        "name": row[1],
        "role": row[2],
        "enabled": row[3],
        "plan_id": row[4],
        "plan_slug": row[5],
        "calibration_version": row[6],
        "created_at": (
            row[7].astimezone(timezone.utc).isoformat() if row[7] else None
        ),
        "health": {
            "status": status,
            "state": _health_state(status, last_frame_at),
            "last_frame_at": (
                last_frame_at.astimezone(timezone.utc).isoformat()
                if last_frame_at
                else None
            ),
            "fps": row[10],
            "last_error": row[11],
            "updated_at": (
                row[12].astimezone(timezone.utc).isoformat()
                if row[12]
                else None
            ),
        },
    }


_CAMERA_SELECT = """
    SELECT
        camera.id,
        camera.name,
        camera.role,
        camera.enabled,
        camera.plan_id,
        plan.slug,
        camera.calibration_version,
        camera.created_at,
        health.status,
        health.last_frame_at,
        health.fps,
        health.last_error,
        health.updated_at
    FROM cameras AS camera
    LEFT JOIN floor_plans AS plan
      ON plan.id = camera.plan_id
    LEFT JOIN camera_health AS health
      ON health.camera_id = camera.id
"""


def list_cameras() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(_CAMERA_SELECT + " ORDER BY camera.id")
            return [_serialize(row) for row in cur.fetchall()]


def get_camera(camera_id: str) -> Dict[str, Any]:
    validate_camera_id(camera_id)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                _CAMERA_SELECT + " WHERE camera.id = %s",
                (camera_id,),
            )

            row = cur.fetchone()

            if row is None:
                raise CameraNotFound(f"Camera {camera_id} not found")

            return _serialize(row)


def register_heartbeat(
    camera_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Ingest a CV worker heartbeat.

    Accepts the runner's ``[worker-heartbeat]`` payload shape:
    ``camera_id``, ``status``, ``last_frame_at``, ``fps``, ``error``.
    """
    validate_camera_id(camera_id)

    raw_status = payload.get("status", "unknown")
    if not isinstance(raw_status, str) or raw_status not in _STATUS_MAP:
        raise ValueError(f"Unsupported camera status: {raw_status!r}")

    status = _STATUS_MAP[raw_status]

    fps = payload.get("fps")
    if fps is not None and (
        isinstance(fps, bool)
        or not isinstance(fps, (int, float))
        or float(fps) < 0
    ):
        raise ValueError("fps must be a non-negative number")

    last_error = payload.get("error") or payload.get("last_error")
    if last_error is not None and not isinstance(last_error, str):
        raise ValueError("error must be a string")

    raw_last_frame = payload.get("last_frame_at")
    last_frame_at = (
        parse_timestamp(raw_last_frame)
        if raw_last_frame is not None
        else (datetime.now(timezone.utc) if status == "online" else None)
    )

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO cameras (id, role)
                VALUES (%s, 'general')
                ON CONFLICT (id) DO NOTHING
                """,
                (camera_id,),
            )

            cur.execute(
                """
                INSERT INTO camera_health
                    (
                        camera_id,
                        status,
                        last_frame_at,
                        fps,
                        last_error,
                        updated_at
                    )
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (camera_id)
                DO UPDATE SET
                    status = EXCLUDED.status,
                    last_frame_at = COALESCE(
                        EXCLUDED.last_frame_at,
                        camera_health.last_frame_at
                    ),
                    fps = COALESCE(EXCLUDED.fps, camera_health.fps),
                    last_error = EXCLUDED.last_error,
                    updated_at = NOW()
                """,
                (
                    camera_id,
                    status,
                    last_frame_at,
                    float(fps) if fps is not None else None,
                    last_error,
                ),
            )

    return get_camera(camera_id)


def find_snapshot(camera_id: str) -> Optional[Path]:
    """Return an existing snapshot file for a camera, or None.

    Never generates or fabricates an image. The returned path is guaranteed to
    stay inside the configured snapshot directory.
    """
    validate_camera_id(camera_id)

    if not SNAPSHOT_DIR.is_dir():
        return None

    candidates = [
        SNAPSHOT_DIR / f"{camera_id}.jpg",
        SNAPSHOT_DIR / f"{camera_id}.png",
        SNAPSHOT_DIR / f"{camera_id}_000.jpg",
        SNAPSHOT_DIR / f"{camera_id}_000.png",
    ]

    candidates.extend(
        sorted(SNAPSHOT_DIR.glob(f"{camera_id}_*.jpg"))
    )
    candidates.extend(
        sorted(SNAPSHOT_DIR.glob(f"{camera_id}_*.png"))
    )

    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue

        if resolved.parent != SNAPSHOT_DIR:
            continue

        if resolved.is_file():
            return resolved

    return None
