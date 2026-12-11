"""Camera inventory, heartbeat and snapshot routes (Data-2)."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from services.cameras import (
    CameraNotFound,
    find_snapshot,
    get_camera,
    list_cameras,
    register_heartbeat,
)

router = APIRouter(prefix="/cameras", tags=["cameras"])

logger = logging.getLogger("dinesight.cameras")


class HeartbeatPayload(BaseModel):
    status: str = "unknown"
    last_frame_at: Optional[str] = None
    fps: Optional[float] = None
    error: Optional[str] = None


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def _internal(context: str, exc: Exception) -> HTTPException:
    logger.exception("%s failed", context)
    return HTTPException(status_code=500, detail="Internal server error")


@router.get("")
def read_cameras():
    try:
        return list_cameras()
    except Exception as exc:
        raise _internal("cameras list", exc) from exc


@router.get("/{camera_id}")
def read_camera(camera_id: str):
    try:
        return get_camera(camera_id)
    except CameraNotFound as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("cameras get", exc) from exc


@router.post("/{camera_id}/heartbeat")
async def camera_heartbeat(camera_id: str, payload: HeartbeatPayload):
    try:
        camera = register_heartbeat(
            camera_id,
            payload.model_dump(exclude_none=True),
        )
        try:
            from app import manager  # late import avoids a circular import

            await manager.broadcast({
                "type": "camera_health",
                "camera": camera,
            })
        except Exception:
            logger.warning(
                "camera WebSocket broadcast failed", exc_info=True
            )
        return camera
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("cameras heartbeat", exc) from exc


@router.get("/{camera_id}/snapshot")
def camera_snapshot(camera_id: str):
    """Serve the existing CV snapshot for a camera as an image.

    Never generates or fabricates an image; returns 404 when CV has not saved
    a snapshot yet.
    """
    try:
        path = find_snapshot(camera_id)
    except ValueError as exc:
        raise _bad_request(exc) from exc

    if path is None:
        raise HTTPException(
            status_code=404,
            detail=f"No snapshot available for camera {camera_id}",
        )

    return FileResponse(
        path,
        media_type="image/jpeg" if path.suffix.lower() == ".jpg" else "image/png",
        headers={"Cache-Control": "no-cache"},
    )
