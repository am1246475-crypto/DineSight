"""Staff-to-table service visit detection.

A visit is an occupied-table interaction by a track already classified as staff.
The detector uses bottom-centre foot points and a conservative low-speed test to
reject ordinary walk-throughs. It does not infer orders, delivery, conversation,
or cleaning.

Frozen ``staff_table_visit`` payload (see docs/DATA_CONTRACTS.md):

    camera_id, track_id, event_type, timestamp/ts,
    meta.table_id, meta.staff_track_id, meta.started_at, meta.ended_at,
    meta.dwell_s, meta.confidence, meta.staff_source

Visits are camera-local: two cameras observing the same physical table may
independently emit a visit. Cross-camera identity/deduplication is not
implemented here; Data-2 owns backend acceptance and persistence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

try:
    from .common import coerce_timestamp, format_ts, get_field
    from .tables import point_in_polygon
except ImportError:
    from common import coerce_timestamp, format_ts, get_field
    from tables import point_in_polygon


@dataclass
class _Candidate:
    camera_id: str
    table_id: str
    track_id: Any
    started: datetime
    last_seen: datetime
    last_point: Tuple[float, float]
    stationary_s: float = 0.0
    confidence_sum: float = 0.0
    confidence_n: int = 0
    staff_source: str = "unknown"


class ServiceMonitor:
    """Detect confirmed staff visits to currently occupied tables.

    Missing tracks are held for ``track_grace_s``. A missing/false staff label,
    an unoccupied table, or a table exit cancels an unconfirmed candidate. A
    confirmed visit is emitted once on exit, disappearance timeout, or max time.
    """

    def __init__(self, tables: Dict[str, Sequence[Sequence[float]]],
                 camera_id: str = "wide", visit_min_s: float = 2.0,
                 visit_max_s: float = 120.0, visit_debounce_s: float = 10.0,
                 stationary_speed: float = 0.035, track_grace_s: float = 1.5,
                 publisher: Any = None) -> None:
        if not tables:
            raise ValueError("ServiceMonitor requires table polygons")
        if visit_min_s < 0 or visit_max_s <= 0 or visit_max_s < visit_min_s:
            raise ValueError("visit durations must satisfy 0 <= min <= max and max > 0")
        if visit_debounce_s < 0 or stationary_speed < 0 or track_grace_s < 0:
            raise ValueError("debounce, speed and grace values must be non-negative")
        self.polygons = {str(k): [(float(x), float(y)) for x, y in v]
                         for k, v in tables.items()}
        self._centers = {
            table_id: (sum(x for x, _ in poly) / len(poly),
                       sum(y for _, y in poly) / len(poly))
            for table_id, poly in self.polygons.items()
        }
        self.camera_id = camera_id
        self.visit_min_s = float(visit_min_s)
        self.visit_max_s = float(visit_max_s)
        self.visit_debounce_s = float(visit_debounce_s)
        self.stationary_speed = float(stationary_speed)
        self.track_grace_s = float(track_grace_s)
        self.publisher = publisher
        self._candidates: Dict[Tuple[Any, str], _Candidate] = {}
        self._completed_inside: Dict[Tuple[Any, str], datetime] = {}
        self._last_visit: Dict[Tuple[str, Any], datetime] = {}
        self._wall_base = datetime.now(timezone.utc)
        self._last_ts: Optional[datetime] = None
        self._last_points: Dict[Any, Tuple[Optional[str], Tuple[float, float], datetime]] = {}
        self.approach_max_gap_s = 5.0
        self.last_confirmed: list[dict] = []

    @staticmethod
    def _point(track: Any, frame_shape: Any) -> Optional[Tuple[float, float]]:
        bbox = get_field(track, "bbox")
        if bbox is None or len(bbox) != 4:
            return None
        x1, _y1, x2, y2 = map(float, bbox)
        px, py = (x1 + x2) / 2.0, y2
        if frame_shape is None:
            return (px, py) if 0 <= px <= 1 and 0 <= py <= 1 else None
        try:
            h, w = int(frame_shape[0]), int(frame_shape[1])
        except (TypeError, ValueError, IndexError):
            return None
        if w <= 0 or h <= 0:
            return None
        return px / w, py / h

    def _table_at(self, point: Tuple[float, float]) -> Optional[str]:
        hits = [tid for tid, poly in self.polygons.items()
                if point_in_polygon(point[0], point[1], poly)]
        if not hits:
            return None
        return min(hits, key=lambda tid: (point[0] - self._centers[tid][0]) ** 2
                   + (point[1] - self._centers[tid][1]) ** 2)

    def _event(self, candidate: _Candidate, ended: datetime) -> dict:
        dwell = max(0.0, (ended - candidate.started).total_seconds())
        confidence = (candidate.confidence_sum / candidate.confidence_n
                      if candidate.confidence_n else 0.5)
        ended_iso = format_ts(ended)
        return {
            "camera_id": candidate.camera_id,
            "track_id": int(candidate.track_id) if str(candidate.track_id).isdigit() else None,
            "event_type": "staff_table_visit",
            "table_id": candidate.table_id,
            "timestamp": ended_iso,
            "ts": ended_iso,
            "meta": {
                "table_id": candidate.table_id,
                "staff_track_id": candidate.track_id,
                "started_at": format_ts(candidate.started),
                "ended_at": ended_iso,
                "dwell_s": round(dwell, 3),
                "confidence": round(confidence, 3),
                "staff_source": candidate.staff_source,
            },
        }

    def _finish(self, key: Tuple[Any, str], ended: datetime,
                events: list[dict]) -> None:
        candidate = self._candidates.pop(key, None)
        if candidate is None:
            return
        dwell = (ended - candidate.started).total_seconds()
        if dwell + 1e-9 < self.visit_min_s or candidate.stationary_s + 1e-9 < self.visit_min_s:
            return
        debounce_key = (candidate.table_id, candidate.track_id)
        previous = self._last_visit.get(debounce_key)
        if previous is not None and (ended - previous).total_seconds() < self.visit_debounce_s:
            return
        event = self._event(candidate, ended)
        events.append(event)
        self._last_visit[(candidate.table_id, candidate.track_id)] = ended
        if self.publisher is not None:
            self.publisher.publish(event)

    def update(self, tracks: Iterable[Any], occupied_tables: Iterable[str],
               frame_shape: Any = None, ts: Any = None) -> list[dict]:
        if ts is None:
            raise ValueError("deterministic timestamp `ts` is required")
        now = coerce_timestamp(ts, self._wall_base)
        if self._last_ts is not None and now < self._last_ts:
            raise ValueError("timestamps must be monotonic")
        self._last_ts = now
        occupied = set(map(str, occupied_tables or []))
        events: list[dict] = []
        seen: set[Tuple[Any, str]] = set()
        active_tracks: Dict[Any, Tuple[str, Tuple[float, float], Any]] = {}
        observed_ids: set[Any] = set()
        confirmed_staff_ids: set[Any] = set()

        for track in tracks or []:
            tid = get_field(track, "track_id")
            if tid is None:
                continue
            observed_ids.add(tid)
            point = self._point(track, frame_shape)
            previous_point = self._last_points.get(tid)
            table_id = self._table_at(point) if point is not None else None
            if point is not None:
                self._last_points[tid] = (table_id, point, now)
            # Conservative policy: a false or unavailable label cancels an active candidate.
            if get_field(track, "is_staff", None) is not True:
                for candidate_key in [k for k in self._candidates if k[0] == tid]:
                    self._candidates.pop(candidate_key, None)
                for completed_key in [k for k in self._completed_inside if k[0] == tid]:
                    self._completed_inside.pop(completed_key, None)
                continue
            if point is None:
                continue
            confirmed_staff_ids.add(tid)
            if table_id is None:
                # Observed outside all table polygons: close only while that table
                # is still occupied; a newly-free table cancels the interaction.
                for candidate_key in [k for k in self._candidates if k[0] == tid]:
                    candidate = self._candidates.get(candidate_key)
                    if candidate is not None and candidate.table_id in occupied:
                        self._finish(candidate_key, candidate.last_seen, events)
                    else:
                        self._candidates.pop(candidate_key, None)
                for completed_key in [k for k in self._completed_inside if k[0] == tid]:
                    self._completed_inside.pop(completed_key, None)
                continue
            if table_id not in occupied:
                # A table that becomes free cancels its pending/active interaction.
                self._candidates.pop((tid, table_id), None)
                self._completed_inside.pop((tid, table_id), None)
                continue
            key = (tid, table_id)
            if key not in self._candidates and key not in self._completed_inside:
                # Require observed approach from outside this table; tracks first
                # seen already inside do not provide enough evidence to confirm entry.
                if previous_point is None:
                    continue
                previous_table, _old_point, previous_ts = previous_point
                gap = (now - previous_ts).total_seconds()
                if previous_table == table_id or gap > self.approach_max_gap_s:
                    continue
            active_tracks[tid] = (table_id, point, track)

        for tid, (table_id, point, track) in active_tracks.items():
            key = (tid, table_id)
            seen.add(key)
            if key in self._completed_inside:
                continue
            confidence = get_field(track, "staff_confidence", get_field(track, "confidence", 0.5))
            try:
                confidence = max(0.0, min(1.0, float(confidence)))
            except (TypeError, ValueError):
                confidence = 0.5
            source = str(get_field(track, "staff_source", "existing_staff_classifier") or "existing_staff_classifier")
            candidate = self._candidates.get(key)
            if candidate is None:
                candidate = _Candidate(self.camera_id, table_id, tid, now, now, point,
                                       confidence_sum=confidence, confidence_n=1,
                                       staff_source=source)
                self._candidates[key] = candidate
            else:
                dt = max(0.0, (now - candidate.last_seen).total_seconds())
                distance = math.hypot(point[0] - candidate.last_point[0],
                                      point[1] - candidate.last_point[1])
                speed = distance / dt if dt > 0 else 0.0
                if dt <= self.track_grace_s + 1e-9 and speed <= self.stationary_speed:
                    candidate.stationary_s += dt
                elif dt > self.track_grace_s:
                    candidate.stationary_s = 0.0
                candidate.last_seen = now
                candidate.last_point = point
                candidate.confidence_sum += confidence
                candidate.confidence_n += 1
                candidate.staff_source = source

            # A candidate becomes confirmed only after both dwell and stopping evidence.
            elapsed = (now - candidate.started).total_seconds()
            if elapsed >= self.visit_max_s:
                self._finish(key, candidate.started + timedelta(seconds=self.visit_max_s), events)
                self._completed_inside[key] = now

        # Close visits when the staff member leaves, disappears beyond grace, or table frees.
        for key, candidate in list(self._candidates.items()):
            if key in seen:
                continue
            age = (now - candidate.last_seen).total_seconds()
            if candidate.table_id not in occupied:
                self._candidates.pop(key, None)
                self._completed_inside.pop(key, None)
            elif key[0] in confirmed_staff_ids:
                # The same staff track was observed outside this table: close now.
                self._finish(key, candidate.last_seen, events)
            elif key[0] not in observed_ids and age > self.track_grace_s:
                # Track loss is a valid end boundary only after sufficient stationary dwell.
                if candidate.stationary_s >= self.visit_min_s:
                    self._finish(key, candidate.last_seen, events)
                else:
                    self._candidates.pop(key, None)

        for completed_key, completed_at in list(self._completed_inside.items()):
            if completed_key[1] not in occupied:
                self._completed_inside.pop(completed_key, None)
            elif completed_key[0] in observed_ids and completed_key not in seen:
                self._completed_inside.pop(completed_key, None)
            elif completed_key[0] not in observed_ids and (now - completed_at).total_seconds() > self.track_grace_s:
                self._completed_inside.pop(completed_key, None)

        for tid, (_table, _point, seen_at) in list(self._last_points.items()):
            if (now - seen_at).total_seconds() > 30.0:
                self._last_points.pop(tid, None)

        self.last_confirmed = list(events)
        return events

    def active_visits(self, ts: Any = None) -> list[dict]:
        now = coerce_timestamp(ts, self._wall_base) if ts is not None else self._last_ts
        out = []
        for c in self._candidates.values():
            elapsed = max(0.0, (now - c.started).total_seconds()) if now else 0.0
            out.append({"table_id": c.table_id, "staff_track_id": c.track_id,
                        "dwell_s": round(elapsed, 2), "confirmed": c.stationary_s >= self.visit_min_s})
        return out
