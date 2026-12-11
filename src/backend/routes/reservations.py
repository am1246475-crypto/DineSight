"""Reservation HTTP routes (Data-2)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from services.reservations import (
    ReservationConflict,
    ReservationNotFound,
    ReservationValidationError,
    cancel_reservation,
    check_availability,
    create_reservation,
    get_reservation,
    list_reservations,
    update_reservation,
)

router = APIRouter(prefix="/reservations", tags=["reservations"])

logger = logging.getLogger("dinesight.reservations")


class ReservationCreate(BaseModel):
    table_id: str = Field(min_length=1)
    party_size: int = Field(ge=1)
    start_at: datetime
    end_at: Optional[datetime] = None
    duration_min: Optional[int] = Field(default=None, ge=1)
    status: Optional[str] = None
    customer_name: Optional[str] = None
    customer_contact: Optional[str] = None
    notes: Optional[str] = None


class ReservationUpdate(BaseModel):
    table_id: Optional[str] = Field(default=None, min_length=1)
    party_size: Optional[int] = Field(default=None, ge=1)
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    duration_min: Optional[int] = Field(default=None, ge=1)
    status: Optional[str] = None
    customer_name: Optional[str] = None
    customer_contact: Optional[str] = None
    notes: Optional[str] = None


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _internal(context: str, exc: Exception) -> HTTPException:
    logger.exception("%s failed", context)
    return HTTPException(status_code=500, detail="Internal server error")


async def _broadcast_reservation(action: str, reservation) -> None:
    """Publish after commit; a WebSocket failure must not fail the API call."""
    try:
        from app import manager  # late import avoids a circular import

        await manager.broadcast({
            "type": "reservation",
            "action": action,
            "reservation": reservation,
        })
    except Exception:
        logger.warning("reservation WebSocket broadcast failed", exc_info=True)


@router.get("")
def read_reservations(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    status: Optional[str] = None,
    table_id: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=1000),
):
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            status_code=400,
            detail="'from' must be earlier than or equal to 'to'",
        )

    try:
        return list_reservations(
            from_date=from_date,
            to_date=to_date,
            status=status,
            table_id=table_id,
            limit=limit,
        )
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations list", exc) from exc


@router.post("", status_code=201)
async def create_reservation_route(payload: ReservationCreate):
    try:
        reservation = create_reservation(
            payload.model_dump(exclude_none=True)
        )
        await _broadcast_reservation("created", reservation)
        return reservation
    except ReservationConflict as exc:
        raise _conflict(exc) from exc
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations create", exc) from exc


@router.get("/availability")
def read_availability(
    table_id: str = Query(min_length=1),
    start_at: datetime = Query(),
    duration_min: int = Query(default=90, ge=1, le=1440),
    exclude_reservation_id: Optional[int] = Query(default=None, ge=1),
):
    try:
        return check_availability(
            table_id=table_id,
            start_at=start_at,
            duration_min=duration_min,
            exclude_reservation_id=exclude_reservation_id,
        )
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations availability", exc) from exc


@router.get("/{reservation_id}")
def read_reservation(reservation_id: int):
    try:
        return get_reservation(reservation_id)
    except ReservationNotFound as exc:
        raise _not_found(exc) from exc
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations get", exc) from exc


@router.patch("/{reservation_id}")
async def update_reservation_route(reservation_id: int, payload: ReservationUpdate):
    try:
        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            raise ReservationValidationError("No fields to update")
        reservation = update_reservation(reservation_id, changes)
        await _broadcast_reservation("updated", reservation)
        return reservation
    except ReservationNotFound as exc:
        raise _not_found(exc) from exc
    except ReservationConflict as exc:
        raise _conflict(exc) from exc
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations update", exc) from exc


@router.post("/{reservation_id}/cancel")
async def cancel_reservation_route(reservation_id: int):
    try:
        reservation = cancel_reservation(reservation_id)
        await _broadcast_reservation("cancelled", reservation)
        return reservation
    except ReservationNotFound as exc:
        raise _not_found(exc) from exc
    except ReservationConflict as exc:
        raise _conflict(exc) from exc
    except ReservationValidationError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise _internal("reservations cancel", exc) from exc
