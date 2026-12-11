import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Optional, Literal

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, model_validator

from db import (
    save_event,
    get_occupancy_stats,
    get_events,
    upsert_tables,
    get_tables,
    get_table_status,
    get_table_sessions,
    get_room_counts,
    get_heatmap_aggregation,
    parse_timestamp,
    open_pool,
    close_connection,
)
from forecasting import generate_occupancy_forecast, evaluate_mae
from routes.analytics import router as analytics_router
from routes.alerts import router as alerts_router
from routes.cameras import router as cameras_router
from routes.reservations import router as reservations_router
from kafka.consumer import DineSightKafkaConsumer  # type: ignore

app = FastAPI(title="DineSight API")
app.include_router(analytics_router)
app.include_router(reservations_router)
app.include_router(alerts_router)
app.include_router(cameras_router)

logger = logging.getLogger("dinesight.api")

# Optional Kafka Consumer instance
_kafka_consumer: Optional[DineSightKafkaConsumer] = None


def _validate_time_range(from_date, to_date):
    """Reject reversed time ranges with a clear 400 instead of empty data."""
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
    """Log the real cause but do not leak SQL details to API clients."""
    logger.exception("%s failed", context)
    return HTTPException(
        status_code=500,
        detail="Internal server error",
    )


def build_forecast_payload(hours: int = 3, camera_id: Optional[str] = None) -> dict:
    records = get_room_counts(camera_id=camera_id)
    predictions = generate_occupancy_forecast(records, hours=hours)
    return {
        "type": "forecast",
        "hours": hours,
        "camera_id": camera_id,
        "predictions": predictions,
    }


async def broadcast_event_data(event_data: dict):
    event_type = event_data.get("event_type")
    meta = event_data.get("meta") or {}

    if event_type in ("enter", "exit"):
        stats = get_occupancy_stats()
        await manager.broadcast({
            "type": "occupancy",
            "current": stats["current"],
            "entered": stats["entered"],
            "exited": stats["exited"],
            "in_room": stats["in_room"],
        })

    elif event_type in ("table_occupied", "table_free"):
        table_id = meta.get("table_id")
        statuses = get_table_status()
        current_status = next(
            (item for item in statuses if item["table_id"] == table_id),
            None,
        )
        await manager.broadcast({
            "type": "table",
            "table_id": table_id,
            "event_type": event_type,
            "status": current_status,
        })

    elif event_type == "staff_table_visit":
        table_id = meta.get("table_id")
        statuses = get_table_status()
        current_status = next(
            (item for item in statuses if item["table_id"] == table_id),
            None,
        )
        await manager.broadcast({
            "type": "table_service",
            "event_type": event_type,
            "table_id": table_id,
            "status": current_status,
            "visit": {
                "staff_track_id": meta.get(
                    "staff_track_id",
                    event_data.get("track_id"),
                ),
                "started_at": meta.get("started_at"),
                "ended_at": meta.get("ended_at"),
                "dwell_s": meta.get("dwell_s"),
                "confidence": meta.get("confidence"),
                "staff_source": meta.get("staff_source"),
            },
        })

    elif event_type == "heatmap":
        space = meta.get("space", "image")
        await manager.broadcast({
            "type": "heatmap",
            "camera_id": event_data.get("camera_id"),
            "space": space,
            "plan_id": meta.get("plan_slug") or meta.get("plan_id"),
            "grid": meta.get("grid"),
            "window_s": meta.get("window_s"),
            "window_start": meta.get("window_start"),
            "cells_count": len(meta.get("cells") or []),
        })

    elif event_type == "room_count":
        camera_id = event_data.get("camera_id")
        room_counts = get_room_counts(camera_id=camera_id)
        latest_count = room_counts[0] if room_counts else None
        await manager.broadcast({
            "type": "room_count",
            "data": latest_count,
        })
        await manager.broadcast({
            "type": "forecast",
            "hours": 3,
            "camera_id": camera_id,
            "predictions": generate_occupancy_forecast(room_counts, hours=3),
        })


@app.on_event("startup")
async def startup_event():
    global _kafka_consumer
    open_pool()
    loop = asyncio.get_running_loop()

    def _sync_broadcast(ev_dict: dict):
        asyncio.run_coroutine_threadsafe(
            broadcast_event_data(ev_dict),
            loop,
        )

    try:
        _kafka_consumer = DineSightKafkaConsumer(
            broadcast_callback=_sync_broadcast
        )
        _kafka_consumer.start_background()
        print(
            "[FastAPI] Integrated Kafka Consumer started; "
            "real-time dashboard updates active!"
        )
    except Exception as exc:
        print(
            "[FastAPI] Note: Kafka Consumer background start skipped "
            f"({exc})"
        )


@app.on_event("shutdown")
def shutdown_event():
    global _kafka_consumer
    if _kafka_consumer:
        _kafka_consumer.stop()

    close_connection()


# Allow Dashboard to communicate with the backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =========================
# Event Schema
# =========================

class Event(BaseModel):
    camera_id: str
    event_uid: Optional[str] = None
    schema_version: int = Field(default=1, ge=1)
    camera_role: Optional[str] = None
    track_id: Optional[int] = None

    event_type: Literal[
        "enter",
        "exit",
        "table_occupied",
        "table_free",
        "room_count",
        "heatmap",
        "staff_table_visit",
    ]

    timestamp: Optional[datetime] = None
    meta: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_event_data(self):

        if not self.camera_id.strip():
            raise ValueError("camera_id is required")

        if self.event_uid is not None and not self.event_uid.strip():
            raise ValueError("event_uid cannot be empty")

        if self.camera_role is not None and not self.camera_role.strip():
            raise ValueError("camera_role cannot be empty")

        if self.event_type in ("table_occupied", "table_free"):
            table_id = self.meta.get("table_id")

            if not table_id:
                raise ValueError("Table events require meta.table_id")

        if self.event_type == "room_count":
            customers = self.meta.get(
                "customers",
                self.meta.get(
                    "customer_count",
                    self.meta.get("people")
                ),
            )

            staff = self.meta.get(
                "staff",
                self.meta.get("staff_count", 0),
            )

            if type(customers) is not int or customers < 0:
                raise ValueError(
                    "room_count requires a non-negative customer count"
                )

            if type(staff) is not int or staff < 0:
                raise ValueError(
                    "room_count requires a non-negative staff count"
                )

        if self.event_type == "table_occupied":
            people = self.meta.get("people", 0)

            if type(people) is not int or people < 0:
                raise ValueError(
                    "table_occupied requires a non-negative integer people"
                )

        if self.event_type == "staff_table_visit":
            table_id = self.meta.get("table_id")

            if not isinstance(table_id, str) or not table_id.strip():
                raise ValueError(
                    "staff_table_visit requires meta.table_id"
                )

            staff_track_id = self.meta.get("staff_track_id", self.track_id)

            if type(staff_track_id) is not int or staff_track_id < 0:
                raise ValueError(
                    "staff_table_visit requires a non-negative integer "
                    "staff_track_id"
                )

            dwell_s = self.meta.get("dwell_s")

            if dwell_s is not None and (
                isinstance(dwell_s, bool) or not isinstance(dwell_s, (int, float))
                or dwell_s < 0
            ):
                raise ValueError(
                    "staff_table_visit dwell_s must be a non-negative number"
                )

        return self


# =========================
# Heatmap Schema
# =========================

class HeatmapPayload(BaseModel):
    camera_id: str
    grid: list[int]
    cells: list[list[int]] = Field(default_factory=list)
    window_s: int = 60
    window_start: Optional[datetime] = None
    timestamp: Optional[datetime] = None

    # Plan-space metadata. Always optional so image-space heatmaps stay
    # backward compatible. `plan_id` is the textual floor-plan slug.
    space: Literal["image", "plan"] = "image"
    plan_id: Optional[str] = None
    plan_slug: Optional[str] = None
    grid_cell_m: Optional[float] = None
    calibration_version: Optional[str] = None

    @model_validator(mode="after")
    def validate_heatmap_payload(self):
        if not self.camera_id.strip():
            raise ValueError("camera_id is required")

        if len(self.grid) != 2 or self.grid[0] <= 0 or self.grid[1] <= 0:
            raise ValueError("grid must contain two positive integers [grid_w, grid_h]")

        if self.window_s <= 0:
            raise ValueError("window_s must be greater than zero")

        grid_w, grid_h = self.grid
        for cell in self.cells:
            if len(cell) != 3:
                raise ValueError("each cell must be [x, y, visits]")
            x, y, visits = cell
            if not (0 <= x < grid_w) or not (0 <= y < grid_h) or visits < 0:
                raise ValueError("cell coordinates out of bounds or negative visits")

        if self.space == "plan":
            if not (self.plan_id or self.plan_slug):
                raise ValueError(
                    "plan heatmaps require plan_id (floor plan slug)"
                )

            if self.grid_cell_m is None or self.grid_cell_m <= 0:
                raise ValueError(
                    "plan heatmaps require a positive grid_cell_m"
                )

            if not self.calibration_version or not self.calibration_version.strip():
                raise ValueError(
                    "plan heatmaps require calibration_version"
                )

        return self


# =========================
# Tables Schema
# =========================

class TablesUpdate(BaseModel):
    camera_id: str = "wide"
    source: str = "automatic"

    # Each table has an ID and a polygon made of coordinate pairs
    tables: dict[str, list[list[float]]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_tables(self):

        if not self.camera_id.strip():
            raise ValueError("camera_id is required")

        for table_id, polygon in self.tables.items():

            if not table_id.strip():
                raise ValueError("Table ID cannot be empty")

            if len(polygon) < 3:
                raise ValueError(
                    f"Table {table_id} polygon must have at least 3 points"
                )

            for point in polygon:
                if len(point) != 2:
                    raise ValueError(
                        f"Each point in table {table_id} must contain x and y"
                    )

        return self


# =========================
# WebSocket Connection Manager
# =========================

class ConnectionManager:

    def __init__(self):
        self.active_connections = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, data: dict):

        for connection in self.active_connections.copy():
            try:
                await connection.send_json(data)

            except Exception:
                self.disconnect(connection)


manager = ConnectionManager()


# =========================
# Health Endpoint
# =========================

@app.get("/health")
def health():
    return {"status": "ok"}


# =========================
# Events Endpoint
# =========================

@app.post("/events")
async def create_event(event: Event):

    try:
        event_data = event.model_dump(exclude_none=True)

        result = save_event(event_data)

        # Do not broadcast duplicate or ignored events
        if result.get("status") in ("duplicate", "ignored"):
            return {
                "message": "Event was not processed",
                **result,
            }

        # Broadcast live update to WebSockets
        await broadcast_event_data(event_data)

        return {
            "message": "Event saved successfully",
            **result,
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# =========================
# Tables Endpoints
# =========================

@app.put("/tables")
def update_tables(data: TablesUpdate):

    try:
        upsert_tables(
            tables=data.tables,
            camera_id=data.camera_id,
            source=data.source,
        )

        saved_tables = get_tables()

        return {
            "message": "Tables updated successfully",
            "count": len(data.tables),
            "tables": saved_tables,
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/tables")
def read_tables():

    try:
        return get_tables()

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/tables/status")
def read_table_status():

    try:
        return get_table_status()

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/tables/wait-estimate")
def read_wait_estimate():
    """Estimate wait time when all tables are occupied."""
    try:
        statuses = get_table_status()
        if not statuses:
            return {
                "all_busy": False,
                "wait_minutes": 0,
                "confidence": "low",
                "sample_size": 0,
            }

        any_free = any(item.get("status") != "occupied" for item in statuses)
        if any_free:
            return {
                "all_busy": False,
                "wait_minutes": 0,
                "confidence": "high",
                "sample_size": 0,
            }

        sessions = get_table_sessions()
        completed = [
            s for s in sessions
            if s.get("ended_at") is not None and s.get("session_duration_s") is not None
        ]

        if not completed:
            return {
                "all_busy": True,
                "wait_minutes": None,
                "confidence": "low",
                "sample_size": 0,
            }

        now = datetime.now(timezone.utc)
        best_remaining_s: Optional[float] = None
        best_sample_size = 0

        for st in statuses:
            table_id = st.get("table_id")
            people = st.get("people") or 0

            # Prefer matching table_id + party size, then table_id, then global history
            relevant = [
                s for s in completed
                if s.get("table_id") == table_id
                and (people <= 0 or s.get("max_people") == people)
            ]
            if not relevant:
                relevant = [s for s in completed if s.get("table_id") == table_id]
            if not relevant:
                relevant = completed

            durations = [float(s["session_duration_s"]) for s in relevant]
            avg_duration_s = sum(durations) / len(durations)

            elapsed_s = 0.0
            if st.get("since"):
                since_dt = parse_timestamp(st["since"])
                elapsed_s = max(0.0, (now - since_dt).total_seconds())

            remaining_s = max(0.0, avg_duration_s - elapsed_s)
            if best_remaining_s is None or remaining_s < best_remaining_s:
                best_remaining_s = remaining_s
                best_sample_size = len(relevant)

        wait_minutes = round((best_remaining_s or 0.0) / 60.0, 1)
        confidence = "high" if best_sample_size >= 5 else "low"

        return {
            "all_busy": True,
            "wait_minutes": wait_minutes,
            "confidence": confidence,
            "sample_size": best_sample_size,
        }

    except Exception as e:
        raise _internal_error("wait-estimate", e) from e


@app.get("/tables/history")
def read_table_history(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    table_id: Optional[str] = None,
):

    _validate_time_range(from_date, to_date)

    try:
        return get_table_sessions(
            from_date=from_date,
            to_date=to_date,
            table_id=table_id,
        )

    except Exception as e:
        raise _internal_error("table-history", e) from e


# =========================
# Occupancy & Forecast Endpoints
# =========================

@app.get("/occupancy/current")
def occupancy():

    try:
        return get_occupancy_stats()

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/forecast/occupancy")
def read_occupancy_forecast(
    hours: int = Query(default=3, ge=1, le=24),
    camera_id: Optional[str] = Query(default=None, min_length=1),
):
    try:
        records = get_room_counts(camera_id=camera_id)
        return generate_occupancy_forecast(records, hours=hours)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    except Exception as e:
        raise _internal_error("forecast/occupancy", e) from e


@app.get("/forecast/accuracy")
def read_forecast_accuracy(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
    test_ratio: float = Query(default=0.2, gt=0.0, lt=1.0),
):
    """Evaluate the baseline forecaster with a chronological held-out split."""
    _validate_time_range(from_date, to_date)

    try:
        records = get_room_counts(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
        )
        result = evaluate_mae(
            records,
            test_ratio=test_ratio,
            is_synthetic=False,
        )

        return {
            "camera_id": camera_id,
            "from": from_date.isoformat() if from_date else None,
            "to": to_date.isoformat() if to_date else None,
            "test_ratio": test_ratio,
            **result,
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    except Exception as e:
        raise _internal_error("forecast/accuracy", e) from e


# =========================
# Room Count History Endpoint
# =========================

@app.get("/room-count/history")
def read_room_count_history(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
):

    _validate_time_range(from_date, to_date)

    try:
        return get_room_counts(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
        )

    except Exception as e:
        raise _internal_error("room-count/history", e) from e


# =========================
# Heatmap Endpoints
# =========================

@app.get("/heatmap")
def read_heatmap(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
    space: Optional[str] = Query(default=None),
    plan_id: Optional[str] = Query(default=None, min_length=1),
):
    _validate_time_range(from_date, to_date)

    if space is not None and space not in ("image", "plan"):
        raise HTTPException(
            status_code=400,
            detail="space must be 'image' or 'plan'",
        )

    try:
        return get_heatmap_aggregation(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
            space=space,
            plan_slug=plan_id,
        )

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    except Exception as e:
        raise _internal_error("heatmap", e) from e


@app.post("/heatmap")
async def create_heatmap(payload: HeatmapPayload):
    try:
        meta = {
            "grid": payload.grid,
            "window_s": payload.window_s,
            "cells": payload.cells,
            "space": payload.space,
        }

        if payload.space == "plan":
            meta.update({
                "plan_id": payload.plan_slug or payload.plan_id,
                "grid_cell_m": payload.grid_cell_m,
                "calibration_version": payload.calibration_version,
            })

        if payload.window_start is not None:
            meta["window_start"] = payload.window_start.isoformat()

        event_data = {
            "camera_id": payload.camera_id,
            "event_type": "heatmap",
            "timestamp": payload.timestamp or payload.window_start,
            "meta": meta,
        }
        result = save_event(event_data)

        # Broadcast only after the transaction committed and only for new rows.
        if result.get("status") == "saved":
            await broadcast_event_data(event_data)

        return {"message": "Heatmap processed", **result}

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    except Exception as e:
        raise _internal_error("heatmap create", e) from e


# =========================
# Events History Endpoint
# =========================

@app.get("/events")
def read_events(
    from_date: Optional[datetime] = Query(default=None, alias="from"),
    to_date: Optional[datetime] = Query(default=None, alias="to"),
    camera_id: Optional[str] = Query(default=None, min_length=1),
):

    _validate_time_range(from_date, to_date)

    try:
        return get_events(
            from_date=from_date,
            to_date=to_date,
            camera_id=camera_id,
        )

    except Exception as e:
        raise _internal_error("events", e) from e


# =========================
# WebSocket Live Endpoint
# =========================

@app.websocket("/ws/live")
async def websocket_live(
    websocket: WebSocket,
    camera_id: Optional[str] = None,
):

    if camera_id is not None and not camera_id.strip():
        camera_id = None

    await manager.connect(websocket)

    try:
        stats = get_occupancy_stats()
        await websocket.send_json({
            "type": "occupancy",
            "current": stats["current"],
            "entered": stats["entered"],
            "exited": stats["exited"],
            "in_room": stats["in_room"],
        })

        await websocket.send_json(
            build_forecast_payload(hours=3, camera_id=camera_id)
        )

        while True:
            raw_msg = await websocket.receive_text()
            try:
                msg = json.loads(raw_msg)
            except Exception:
                # Ignore invalid/non-JSON client messages safely
                continue

            if isinstance(msg, dict) and msg.get("type") == "get_forecast":
                hours = msg.get("hours", 3)
                requested_camera = msg.get("camera_id", camera_id)
                if (
                    requested_camera is not None
                    and (
                        not isinstance(requested_camera, str)
                        or not requested_camera.strip()
                    )
                ):
                    requested_camera = camera_id

                if type(hours) is int and 1 <= hours <= 24:
                    await websocket.send_json(
                        build_forecast_payload(
                            hours=hours,
                            camera_id=requested_camera,
                        )
                    )

    except WebSocketDisconnect:
        manager.disconnect(websocket)

    except Exception:
        logger.exception("WebSocket /ws/live failed")
        manager.disconnect(websocket)


# =========================
# Kafka Metrics Endpoint
# =========================

@app.get("/kafka/metrics")
def kafka_metrics():
    global _kafka_consumer

    if _kafka_consumer:
        return _kafka_consumer.get_metrics()

    return {
        "status": "idle",
        "message": (
            "Kafka consumer not currently running inside API process "
            "(start via CLI or set KAFKA_ENABLE_CONSUMER=1)"
        ),
        "bootstrap_servers": os.getenv(
            "KAFKA_BOOTSTRAP_SERVERS",
            "localhost:9092",
        ),
        "topic": os.getenv(
            "KAFKA_TOPIC_EVENTS",
            "dinesight.events.raw",
        ),
    }
