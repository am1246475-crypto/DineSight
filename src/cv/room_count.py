"""
cv/room_count.py  --  How many customers/staff are inside the restaurant (CV-3)

Input  (per processed frame): tracks from Tracker.update() / StaffClassifier:
       [{"track_id": 7, "bbox": [x1, y1, x2, y2], "is_staff": False}, ...]
Output (events, compatible with the backend event contract):
    {"camera_id": "wide", "track_id": None, "event_type": "room_count",
     "timestamp": "2026-11-18T14:30:10.000Z",
     "meta": {"customers": 8, "staff": 3, "people": 8}}

Rules
-----
* Customers and staff are counted separately. Staff are NEVER part of
  ``meta.customers`` (``meta.people`` is the customer count so the existing
  backend/DB keep working).
* Counting is per ``track_id``: the same person cannot be counted twice in one
  frame, and a missing/invalid tracking id is ignored (can't be counted safely).
* ``is_staff`` is stabilised with StaffMemory, so a classifier flicker (staff ->
  customer for a few frames) cannot leak a waiter into the customer count.
* The event is emitted when the counts change, and at least every ``interval_s``
  seconds (heartbeat) so a live dashboard keeps receiving updates.
* Everything is timestamp based: durations are independent of FPS and
  --frame-skip.

The old RoomCounter interface used by main.py is preserved:
    counter.update(tracks, frame.shape, ts)
    counter.stable_count / counter.raw_count / counter.polygon / counter.inside_ids(...)
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from common import StaffMemory, coerce_timestamp, format_ts, get_field
except ImportError:  # imported as a package (src.cv.room_count)
    from src.cv.common import StaffMemory, coerce_timestamp, format_ts, get_field

Point = Tuple[float, float]
Polygon = List[Point]

DEFAULT_ROOM: Polygon = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]     # the whole frame


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def point_in_polygon(x: float, y: float, poly: Sequence[Sequence[float]]) -> bool:
    """Ray casting; works for any simple polygon in normalized 0..1 coordinates."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def load_room_file(path: str) -> Polygon:
    """JSON file: [[x, y], [x, y], ...]  or  {"room": [[x, y], ...]}  (normalized 0..1)"""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict):
        raw = raw.get("room")
    if not isinstance(raw, list):
        raise ValueError('room file must be [[x, y], ...] or {"room": [[x, y], ...]}')
    poly = [(float(x), float(y)) for x, y in raw]
    if len(poly) < 3 or not all(0.0 <= v <= 1.0 for p in poly for v in p):
        raise ValueError("room polygon: need >= 3 points with values between 0 and 1")
    return poly


class RoomCounter:
    def __init__(
        self,
        polygon: Optional[Polygon] = None,
        camera_id: str = "wide",
        anchor: str = "center",
        window_s: float = 4.0,
        interval_s: float = 10.0,
        max_rise: int = 1,
        rise_interval_s: float = 1.0,
        publisher: Any = None,
        heartbeat_s: Optional[float] = None,
        sticky_staff: bool = True,
    ) -> None:
        """
        polygon        room polygon in normalized 0..1 coordinates (default: whole frame)
        camera_id      written in every event
        anchor         "center" (default) or "bottom" / "bottom_center" (feet point)
        window_s       kept for compatibility (the count is now exact per frame)
        interval_s     also re-emit the unchanged count every N seconds
        publisher      object with .publish(event) (KafkaEventPublisher / InMemoryPublisher)
        heartbeat_s    override the reporting interval (None = use interval_s)
        sticky_staff   once a track id is seen as staff it stays staff (see StaffMemory)
        """
        poly = list(polygon) if polygon else list(DEFAULT_ROOM)
        # Desktop/CV-3 style: RoomCounter("wide") passes the camera id first.
        if isinstance(polygon, str):
            if camera_id == "wide":
                camera_id = polygon
            poly = list(DEFAULT_ROOM)
        poly = [(float(x), float(y)) for x, y in poly]
        if len(poly) < 3 or not all(0.0 <= v <= 1.0 for p in poly for v in p):
            raise ValueError("room polygon: need >= 3 points with values between 0 and 1")
        if anchor not in ("bottom", "bottom_center", "center"):
            raise ValueError("anchor must be 'bottom', 'bottom_center' or 'center'")

        self.camera_id = camera_id
        self.polygon: Polygon = poly
        self.anchor = "bottom" if anchor in ("bottom", "bottom_center") else "center"
        self.window_s = window_s
        self.interval_s = interval_s
        self.max_rise = max(1, int(max_rise))
        self.rise_interval_s = rise_interval_s

        heartbeat = heartbeat_s if heartbeat_s is not None else interval_s
        self.heartbeat = timedelta(seconds=heartbeat) if heartbeat else None

        self.publisher = publisher
        self._staff_memory = StaffMemory(sticky=sticky_staff)
        self._wall_base = datetime.now(timezone.utc)
        self._last_dt: Optional[datetime] = None

        # Customers / staff currently inside (stable_count/raw_count are kept for
        # the existing overlay code; both mean "customers" now).
        self.customers = 0
        self.staff = 0
        self.stable_count = 0
        self.raw_count = 0

        self._last_emitted: Optional[Tuple[int, int]] = None
        self._last_emit_ts: Optional[datetime] = None

    # ------------------------------------------------------------------ helpers
    def _anchor_point(self, bbox: Sequence[float]) -> Point:
        x1, y1, x2, y2 = bbox
        cx = (x1 + x2) / 2.0
        return (cx, y2) if self.anchor == "bottom" else (cx, (y1 + y2) / 2.0)

    def _inside(self, bbox: Sequence[float], frame_shape: Sequence[int]) -> bool:
        height, width = int(frame_shape[0]), int(frame_shape[1])
        if width <= 0 or height <= 0:
            return False
        px, py = self._anchor_point(bbox)
        return point_in_polygon(px / width, py / height, self.polygon)

    def inside_ids(self, tracks: Sequence[Dict[str, Any]], frame_shape: Sequence[int]) -> List[Any]:
        """track_ids of customers whose anchor is inside the room (used by the preview)."""
        out: List[Any] = []
        for t in tracks:
            bbox = get_field(t, "bbox")
            if not bbox or len(bbox) != 4:
                continue
            if bool(get_field(t, "is_staff", False)):
                continue
            if self._inside(bbox, frame_shape):
                out.append(get_field(t, "track_id"))
        return out

    def _event(self, ts: datetime) -> Dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "track_id": None,
            "event_type": "room_count",
            "timestamp": format_ts(ts),
            "meta": {
                "customers": int(self.customers),
                "staff": int(self.staff),
                "people": int(self.customers),      # backend contract field
            },
        }

    def _reset(self) -> None:
        self._staff_memory = StaffMemory(sticky=self._staff_memory.sticky)
        self.customers = self.staff = 0
        self.stable_count = self.raw_count = 0
        self._last_emitted = self._last_emit_ts = self._last_dt = None

    def _publish(self, event: Dict[str, Any]) -> None:
        if self.publisher is not None:
            self.publisher.publish(event)

    # ------------------------------------------------------------------ main API
    def update(self, tracks: Iterable[Any], frame_shape: Any = None,
               ts: Any = None) -> List[Dict[str, Any]]:
        """Feed the tracks of one processed frame.

        Supports both call styles:
            counter.update(tracks, timestamp)                  # CV-3
            counter.update(tracks, frame.shape, timestamp)     # legacy main.py
        """
        if ts is None:                       # update(tracks, timestamp)
            ts, frame_shape = frame_shape, None

        ts_dt = coerce_timestamp(ts, self._wall_base)
        if self._last_dt is not None and ts_dt < self._last_dt - timedelta(seconds=1):
            self._reset()                    # video restarted (--loop)
            ts_dt = coerce_timestamp(ts, self._wall_base)
        self._last_dt = ts_dt

        customers: set = set()
        staff: set = set()
        for t in tracks or []:
            tid = get_field(t, "track_id")
            if tid is None:                  # untracked detection: cannot be counted reliably
                continue
            if frame_shape is not None:
                bbox = get_field(t, "bbox")
                if not bbox or len(bbox) != 4 or not self._inside(bbox, frame_shape):
                    continue                 # outside the configured room polygon
            if self._staff_memory.resolve(tid, get_field(t, "is_staff", False), ts_dt):
                staff.add(tid)
            else:
                customers.add(tid)
        customers -= staff                  # same id flagged both ways in one frame -> staff wins
        self._staff_memory.prune(ts_dt)

        self.customers, self.staff = len(customers), len(staff)
        self.stable_count = self.raw_count = self.customers
        counts = (self.customers, self.staff)

        changed = counts != self._last_emitted
        heartbeat_due = (
            self.heartbeat is not None
            and self._last_emit_ts is not None
            and ts_dt - self._last_emit_ts >= self.heartbeat
        )
        if not (changed or heartbeat_due):
            return []

        event = self._event(ts_dt)
        self._last_emitted, self._last_emit_ts = counts, ts_dt
        self._publish(event)
        return [event]


# ---------------------------------------------------------------------- self-test
SHAPE = (432, 768, 3)


def _person(x: float, y: float, tid: Optional[int], staff: bool = False) -> Dict[str, Any]:
    return {
        "track_id": tid,
        "bbox": [x - 20, y - 40, x + 20, y + 40],
        "conf": 0.9,
        "is_staff": staff,
    }


def _selftest() -> None:
    # 1) one customer
    c = RoomCounter()
    ev = c.update([_person(100, 200, 1)], "2026-11-13T19:00:00Z")
    assert len(ev) == 1 and ev[0]["meta"]["customers"] == 1

    # 2) three customers + two staff
    c = RoomCounter()
    tracks = [_person(100 + 40 * i, 200, i + 1) for i in range(3)]
    tracks += [_person(500 + 40 * i, 200, 100 + i, staff=True) for i in range(2)]
    ev = c.update(tracks, "2026-11-13T19:00:01Z")
    assert ev[0]["meta"] == {"customers": 3, "staff": 2, "people": 3}

    # 3) unchanged count -> no duplicate event before the heartbeat
    assert c.update(tracks, "2026-11-13T19:00:02Z") == []

    # 4) a customer leaves
    ev = c.update(tracks[:2] + tracks[3:], "2026-11-13T19:00:03Z")
    assert ev[0]["meta"]["customers"] == 2

    # 5) missing track ids are ignored safely
    ev = c.update([_person(100, 200, None)], "2026-11-13T19:00:04Z")
    assert ev[0]["meta"]["customers"] == 0

    # 6) heartbeat
    c = RoomCounter(heartbeat_s=5)
    c.update([_person(100, 200, 1)], "2026-11-13T19:00:00Z")
    assert c.update([_person(100, 200, 1)], "2026-11-13T19:00:04Z") == []
    assert len(c.update([_person(100, 200, 1)], "2026-11-13T19:00:06Z")) == 1

    # 7) legacy 3-argument call
    c = RoomCounter()
    assert c.update([_person(100, 200, 1)], SHAPE, 0.0)[0]["meta"]["customers"] == 1

    print("selftest OK")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Room people-count module (customers / staff)")
    ap.add_argument("--selftest", action="store_true", help="run the built-in tests")
    cli = ap.parse_args()
    if cli.selftest:
        _selftest()
    else:
        ap.print_help()
