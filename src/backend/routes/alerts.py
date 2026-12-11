"""Service alert HTTP routes (Data-2)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from services.alerts import (
    AlertNotFound,
    AlertStateError,
    acknowledge_alert,
    evaluate_alerts,
    get_alert,
    list_alerts,
    resolve_alert,
    thresholds_payload,
)

router = APIRouter(prefix="/alerts", tags=["alerts"])

logger = logging.getLogger("dinesight.alerts")


class EvaluateRequest(BaseModel):
    """Optional explicit evaluation time (UTC if naive)."""

    now: Optional[datetime] = None


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _internal(context: str, exc: Exception) -> HTTPException:
    logger.exception("%s failed", context)
    return HTTPException(status_code=500, detail="Internal server error")


async def _broadcast_alert(alert) -> None:
    """Publish after commit; a WebSocket failure must not fail the API call."""
    try:
        from app import manager  # late import avoids a circular import

        await manager.broadcast({"type": "alert", **alert})
    except Exception:
        logger.warning("alert WebSocket broadcast failed", exc_info=True)


@router.get("")
def read_alerts(
    status: Optional[str] = None,
    alert_type: Optional[str] = None,
    table_id: Optional[str] = None,
    session_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=1000),
):
    try:
        return list_alerts(
            status=status,
            alert_type=alert_type,
            table_id=table_id,
            session_id=session_id,
            limit=limit,
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("alerts list", exc) from exc


@router.post("/evaluate")
async def evaluate_alerts_route(payload: Optional[EvaluateRequest] = None):
    try:
        result = evaluate_alerts((payload or EvaluateRequest()).now)

        for alert in result.get("created", []):
            await _broadcast_alert(alert)

        return result
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("alerts evaluate", exc) from exc


@router.get("/thresholds")
def read_thresholds():
    return thresholds_payload()


@router.get("/{alert_id}")
def read_alert(alert_id: int):
    try:
        return get_alert(alert_id)
    except AlertNotFound as exc:
        raise _not_found(exc) from exc
    except Exception as exc:
        raise _internal("alerts get", exc) from exc


@router.post("/{alert_id}/acknowledge")
async def acknowledge_alert_route(alert_id: int):
    try:
        alert = acknowledge_alert(alert_id)
        await _broadcast_alert(alert)
        return alert
    except AlertNotFound as exc:
        raise _not_found(exc) from exc
    except AlertStateError as exc:
        raise _conflict(exc) from exc
    except Exception as exc:
        raise _internal("alerts acknowledge", exc) from exc


@router.post("/{alert_id}/resolve")
async def resolve_alert_route(alert_id: int):
    try:
        alert = resolve_alert(alert_id)
        await _broadcast_alert(alert)
        return alert
    except AlertNotFound as exc:
        raise _not_found(exc) from exc
    except AlertStateError as exc:
        raise _conflict(exc) from exc
    except Exception as exc:
        raise _internal("alerts resolve", exc) from exc
