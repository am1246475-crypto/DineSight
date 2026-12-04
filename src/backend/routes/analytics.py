from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, Query

from services.analytics import (
    get_hourly_traffic,
    get_peak_hours,
    get_table_kpis,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])

logger = logging.getLogger("dinesight.analytics")


def _validate_time_range(from_date, to_date) -> None:
    if (
        from_date is not None
        and to_date is not None
        and from_date > to_date
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "'from' timestamp must be earlier than or equal to "
                "'to' timestamp"
            ),
        )


def _internal_error(context: str, exc: Exception) -> HTTPException:
    logger.exception("%s failed", context)
    return HTTPException(
        status_code=500,
        detail="Internal server error",
    )


@router.get("/hourly-traffic")
def read_hourly_traffic(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
) -> List[Dict[str, Any]]:
    """Retrieve hourly entry/exit traffic metrics."""
    _validate_time_range(from_date, to_date)

    try:
        return get_hourly_traffic(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _internal_error("analytics/hourly-traffic", exc) from exc


@router.get("/peak-hours")
def read_peak_hours(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
) -> List[Dict[str, Any]]:
    """Retrieve peak hours analysis based on room occupancy readings."""
    _validate_time_range(from_date, to_date)

    try:
        return get_peak_hours(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _internal_error("analytics/peak-hours", exc) from exc


@router.get("/table-kpis")
def read_table_kpis(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    table_id: Optional[str] = Query(default=None, min_length=1),
) -> Dict[str, Any]:
    """Retrieve Average Occupancy Duration, Table Turnover Rate, and session metrics."""
    _validate_time_range(from_date, to_date)

    try:
        return get_table_kpis(
            from_date=from_date,
            to_date=to_date,
            table_id=table_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise _internal_error("analytics/table-kpis", exc) from exc
