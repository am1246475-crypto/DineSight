"""
cv/tables.py  --  Table occupancy + session tracking (CV-3)

Input  (per processed frame): tracks from Tracker.update() / StaffClassifier:
       [{"track_id": 7, "bbox": [x1, y1, x2, y2], "is_staff": False}, ...]
Output (events, compatible with the backend event contract):
    table_occupied
        {"camera_id": "wide", "track_id": None, "event_type": "table_occupied",
         "table_id": "T1", "timestamp": "...",
         "meta": {"table_id": "T1", "people": 2}}
    table_free
        {"camera_id": "wide", "track_id": None, "event_type": "table_free",
         "table_id": "T1", "timestamp": "...",
         "meta": {"table_id": "T1", "people": 0,
                  "session_duration_s": 1250, "max_people": 4,
                  "started_at": "...", "ended_at": "..."}}

Rules
-----
* Only customers count. Track ids flagged ``is_staff=True`` are ignored
  completely: they neither open a session nor keep one alive.
* Tracking ids are used to de-duplicate people, so the same person is counted
  once per frame (and track-id switches do not inflate ``max_people``).
* Time based hysteresis (FPS / --frame-skip independent):
    - free -> occupied after customers were present for ``occupy_s``;
    - occupied -> free after no customer was seen for ``vacate_s``;
    - detection dropouts shorter than ``pending_grace_s`` do not reset a
      pending occupation.
* No duplicate events while the status stays unchanged.
* A session stores started_at, ended_at, session_duration_s and max_people.
  ``session_duration_s`` = last customer seen - first customer seen; the empty
  "vacate" wait is not billed to the session.
* The old TableMonitor interface used by main.py is preserved:
    monitor.update(tracks, frame.shape, ts)
    monitor.polygons / monitor.status() / monitor.occupied_count / _anchor_point
"""
from __future__ import annotations

import argparse
import json
import numbers
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from common import StaffMemory, coerce_timestamp, format_ts, get_field
except ImportError:  # imported as a package (src.cv.tables)
    from src.cv.common import StaffMemory, coerce_timestamp, format_ts, get_field

try:
    from counting import parse_polygon
except ImportError:
    from src.cv.counting import parse_polygon

Point = Tuple[float, float]
Polygon = List[Point]

FREE, OCCUPIED = "free", "occupied"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def point_in_polygon(x: float, y: float, poly: Sequence[Sequence[float]]) -> bool:
    """Ray casting; works for any simple polygon (tables.json uses 4 corners)."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


# ---------------------------------------------------------------------- config helpers
def parse_table(text: str) -> Tuple[str, Polygon]:
    """'T1=x1,y1;x2,y2;x3,y3;...' (normalized 0..1)  ->  ('T1', [(x1, y1), ...])"""
    if "=" not in text:
        raise argparse.ArgumentTypeError("table format: T1=x1,y1;x2,y2;x3,y3;...")
    name, poly = text.split("=", 1)
    name = name.strip()
    if not name:
        raise argparse.ArgumentTypeError("table name is empty (example: T1=0.1,0.2;0.3,0.2;0.3,0.4)")
    return name, parse_polygon(poly.strip())


def load_tables_file(path: str) -> Dict[str, Polygon]:
    """JSON file: {"T1": [[x, y], [x, y], ...], "T2": [...]}  (normalized 0..1)"""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    tables: Dict[str, Polygon] = {}
    for name, pts in raw.items():
        poly = [(float(x), float(y)) for x, y in pts]
        if len(poly) < 3 or not all(0.0 <= v <= 1.0 for p in poly for v in p):
            raise ValueError(f"table {name!r}: need >= 3 points with values between 0 and 1")
        tables[str(name)] = poly
    if not tables:
        raise ValueError("tables file is empty")
    return tables


class _TableState:
    __slots__ = ("state", "people", "pending_since", "pending_max", "last_present",
                 "session_start", "max_people")

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.state = FREE
        self.people = 0
        self.pending_since: Optional[datetime] = None
        self.pending_max = 0
        self.last_present: Optional[datetime] = None
        self.session_start: Optional[datetime] = None
        self.max_people = 0


class TableMonitor:
    def __init__(
        self,
        tables: Dict[str, Polygon],
        frame_size: Optional[Tuple[int, int]] = None,
        camera_id: str = "wide",
        publisher: Any = None,
        occupy_s: float = 3.0,
        vacate_s: float = 10.0,
        pending_grace_s: float = 2.0,
        anchor: str = "bottom_center",
        sticky_staff: bool = True,
        # legacy keyword names used by main.py
        occupy_after_s: Optional[float] = None,
        free_after_s: Optional[float] = None,
        gap_tolerance_s: Optional[float] = None,
        **_: Any,
    ) -> None:
        """
        tables          {"T1": [[x,y],...]} polygons in normalized 0..1 coords (tables.json)
        frame_size      (width, height) in pixels of the frames the bboxes refer to;
                        may be omitted when update() receives frame.shape
        occupy_s        customers must be present this long before a session opens
        vacate_s        table must be customer-free this long before the session closes
        pending_grace_s detection dropouts shorter than this don't cancel a pending open
        anchor          "bottom_center" (feet) or "center" - bbox point tested against zones
        """
        if not tables:
            raise ValueError("at least one table is required")
        if anchor not in ("bottom", "bottom_center", "center"):
            raise ValueError("anchor must be 'bottom', 'bottom_center' or 'center'")

        if occupy_after_s is not None:
            occupy_s = occupy_after_s
        if free_after_s is not None:
            vacate_s = free_after_s
        if gap_tolerance_s is not None:
            pending_grace_s = gap_tolerance_s

        self.tables: Dict[str, Polygon] = {
            str(name): [(float(x), float(y)) for x, y in poly]
            for name, poly in tables.items()
        }
        self.polygons = self.tables                    # legacy overlay attribute
        self.camera_id = camera_id
        self.publisher = publisher
        self.anchor = "bottom" if anchor in ("bottom", "bottom_center") else "center"
        self.occupy = timedelta(seconds=occupy_s)
        self.vacate = timedelta(seconds=vacate_s)
        self.grace = timedelta(seconds=pending_grace_s)
        self.occupy_after_s = occupy_s
        self.free_after_s = vacate_s
        self.gap_tolerance_s = pending_grace_s

        if frame_size:
            self.width, self.height = int(frame_size[0]), int(frame_size[1])
        else:
            self.width = self.height = None
        self._wall_base = datetime.now(timezone.utc)
        self._epoch_input = False
        self._last_dt: Optional[datetime] = None

        self._staff_memory = StaffMemory(sticky=sticky_staff)
        self._centers = {
            tid: (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))
            for tid, poly in self.tables.items()
        }
        self._state: Dict[str, _TableState] = {tid: _TableState() for tid in self.tables}

    @classmethod
    def from_json(cls, path: str, frame_size: Optional[Tuple[int, int]] = None,
                  **kwargs: Any) -> "TableMonitor":
        with open(path, encoding="utf-8") as f:
            return cls(json.load(f), frame_size, **kwargs)

    # ------------------------------------------------------------------ geometry
    def _anchor_point(self, bbox: Sequence[float]) -> Point:
        x1, y1, x2, y2 = bbox
        cx = (x1 + x2) / 2.0
        return (cx, y2) if self.anchor == "bottom" else (cx, (y1 + y2) / 2.0)

    def _anchor_norm(self, bbox: Sequence[float]) -> Optional[Point]:
        px, py = self._anchor_point(bbox)
        if self.width and self.height:
            return px / self.width, py / self.height
        # No frame size yet: accept already-normalized boxes, otherwise we cannot map.
        if all(0.0 <= v <= 1.0 for v in bbox):
            return px, py
        return None

    def _table_for(self, bbox: Sequence[float]) -> Optional[str]:
        point = self._anchor_norm(bbox)
        if point is None:
            return None
        nx, ny = point
        hits = [tid for tid, poly in self.tables.items() if point_in_polygon(nx, ny, poly)]
        if not hits:
            return None
        # overlapping zones: pick the table whose centre is closest
        return min(hits, key=lambda t: (nx - self._centers[t][0]) ** 2
                   + (ny - self._centers[t][1]) ** 2)

    def _body_for(self, tid: str) -> _TableState:
        return self._state[tid]

    # ------------------------------------------------------------------ status
    def occupied_tables(self) -> List[str]:
        return [t for t, s in self._state.items() if s.state == OCCUPIED]

    @property
    def occupied_count(self) -> int:
        return len(self.occupied_tables())

    def _seconds_since(self, dt: Optional[datetime]) -> float:
        if dt is None:
            return 0.0
        return (dt - self._wall_base).total_seconds()

    def _since_value(self, dt: Optional[datetime]) -> float:
        """Same units as the `ts` that main.py passes (video seconds or epoch)."""
        secs = self._seconds_since(dt)
        return self._wall_base.timestamp() + secs if self._epoch_input else secs

    def status(self) -> Dict[str, Dict[str, Any]]:
        """Current status of every table (kept compatible with the preview overlay)."""
        return {
            name: {
                "status": st.state,
                "since": self._since_value(st.session_start),
                "people": int(st.people),
                "max_people": int(st.max_people),
            }
            for name, st in self._state.items()
        }

    # -------------------------------------------------------------------- update
    def update(self, tracks: Iterable[Any], frame_shape: Any = None,
               ts: Any = None) -> List[Dict[str, Any]]:
        """Feed one processed frame.

        Supports both call styles:
            monitor.update(tracks, timestamp)                  # CV-3
            monitor.update(tracks, frame.shape, timestamp)     # legacy main.py
        """
        if ts is None:                       # update(tracks, timestamp)
            ts, frame_shape = frame_shape, None

        if isinstance(ts, numbers.Real) and not isinstance(ts, bool) and abs(float(ts)) >= 1e9:
            self._epoch_input = True

        if frame_shape is not None:
            try:
                self.height, self.width = int(frame_shape[0]), int(frame_shape[1])
            except (TypeError, IndexError, ValueError):
                pass

        ts_dt = coerce_timestamp(ts, self._wall_base)
        if self._last_dt is not None and ts_dt < self._last_dt - timedelta(seconds=1):
            self._reset_all()               # video restarted (--loop)
            ts_dt = coerce_timestamp(ts, self._wall_base)
        self._last_dt = ts_dt

        people: Dict[str, set] = {tid: set() for tid in self.tables}
        for t in tracks or []:
            tid = get_field(t, "track_id")
            bbox = get_field(t, "bbox")
            if tid is None or bbox is None or len(bbox) != 4:
                continue
            if self._staff_memory.resolve(tid, get_field(t, "is_staff", False), ts_dt):
                continue                    # staff never affect occupancy
            table = self._table_for(bbox)
            if table is not None:
                people[table].add(tid)
        self._staff_memory.prune(ts_dt)

        events: List[Dict[str, Any]] = []
        for table_id, ids in people.items():
            ev = self._step(table_id, len(ids), ts_dt)
            if ev:
                events.append(ev)
        for ev in events:
            self._publish(ev)
        return events

    def _step(self, table_id: str, n: int, ts: datetime) -> Optional[Dict[str, Any]]:
        s = self._state[table_id]
        s.people = n

        if s.state == FREE:
            if n > 0:
                if s.pending_since is None:
                    s.pending_since, s.pending_max = ts, 0
                s.pending_max = max(s.pending_max, n)
                s.last_present = ts
                if ts - s.pending_since >= self.occupy:
                    s.state = OCCUPIED
                    s.session_start = s.pending_since
                    s.max_people = s.pending_max
                    return self._event("table_occupied", table_id, ts, {
                        "table_id": table_id,
                        "people": int(n),
                    })
            elif s.pending_since is not None and s.last_present is not None \
                    and ts - s.last_present > self.grace:
                s.reset()                   # somebody just walked past
            return None

        # OCCUPIED
        if n > 0:
            s.last_present = ts
            s.max_people = max(s.max_people, n)
            return None
        if s.last_present is not None and ts - s.last_present >= self.vacate:
            return self._close(table_id, ts)
        return None

    def _close(self, table_id: str, ts: datetime) -> Dict[str, Any]:
        s = self._state[table_id]
        start = s.session_start or s.last_present
        end = s.last_present or ts
        duration = (end - start).total_seconds() if start is not None else 0.0
        meta = {
            "table_id": table_id,
            "people": 0,                    # backend contract field
            "session_duration_s": int(round(duration)),
            "max_people": int(s.max_people),
            "started_at": format_ts(start) if start is not None else None,
            "ended_at": format_ts(end) if end is not None else None,
        }
        ev = self._event("table_free", table_id, ts, meta)
        s.reset()
        return ev

    def flush(self, timestamp: Any = None) -> List[Dict[str, Any]]:
        """End of stream: close every open session so final sessions are not lost."""
        ts = coerce_timestamp(timestamp if timestamp is not None else datetime.now(timezone.utc),
                              self._wall_base)
        events = [self._close(t, ts) for t, s in self._state.items() if s.state == OCCUPIED]
        for ev in events:
            self._publish(ev)
        return events

    # ------------------------------------------------------------------- helpers
    def _event(self, event_type: str, table_id: str, ts: datetime,
               meta: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "track_id": None,
            "event_type": event_type,
            "table_id": table_id,
            "timestamp": format_ts(ts),
            "meta": meta,
        }

    def _publish(self, event: Dict[str, Any]) -> None:
        if self.publisher is not None:
            self.publisher.publish(event)

    def _reset_all(self) -> None:
        self._staff_memory = StaffMemory(sticky=self._staff_memory.sticky)
        for st in self._state.values():
            st.reset()
        self._last_dt = None


# ---------------------------------------------------------------------- self-test
SHAPE = (432, 768, 3)
T1: Polygon = [(0.4, 0.4), (0.6, 0.4), (0.6, 0.7), (0.4, 0.7)]       # pixels: x 307-461, y 173-302
T2: Polygon = [(0.7, 0.4), (0.9, 0.4), (0.9, 0.7), (0.7, 0.7)]       # pixels: x 538-691, y 173-302


def _person(x: float, y: float, tid: Optional[int] = None,
            staff: bool = False) -> Dict[str, Any]:
    return {
        "track_id": tid,
        "bbox": [x - 20, y - 80, x + 20, y],      # bottom-center == (x, y)
        "conf": 0.9,
        "is_staff": staff,
    }


def _run(monitor: TableMonitor, present, t_end: float, dt: float = 0.2,
         shape=SHAPE, scale: float = 1.0):
    """present(t) -> list of (x, y) in 768x432 coordinates. Returns [(t, event), ...]."""
    out = []
    t = 0.0
    while t <= t_end:
        tracks = [_person(x * scale, y * scale, i + 1) for i, (x, y) in enumerate(present(t))]
        for ev in monitor.update(tracks, shape, t):
            out.append((round(t, 1), ev))
        t += dt
    return out


def _types(evs) -> List[str]:
    return [e["event_type"] for _, e in evs]


def _selftest() -> None:
    P1 = (384.0, 260.0)       # inside T1
    P2 = (600.0, 260.0)       # inside T2

    # 1) someone sits from 3 s to 13 s: occupied after 3 s, free 10 s after they leave
    m = TableMonitor({"T1": T1}, SHAPE[:2])
    evs = _run(m, lambda t: [P1] if 3.0 <= t < 13.0 else [], 60)
    assert _types(evs) == ["table_occupied", "table_free"], evs
    assert 5.9 <= evs[0][0] <= 6.3, evs
    assert evs[1][1]["meta"]["table_id"] == "T1" and evs[1][1]["track_id"] is None
    assert evs[1][1]["meta"]["max_people"] == 1

    # 2) repeated occupied frames don't duplicate the event
    m = TableMonitor({"T1": T1}, SHAPE[:2])
    evs = _run(m, lambda t: [P1], 30)
    assert _types(evs) == ["table_occupied"], evs

    # 3) staff never open a session
    m = TableMonitor({"T1": T1}, SHAPE[:2])
    evs = _run(m, lambda t: [], 5)  # warm-up
    for t in range(0, 300):
        m.update([_person(P1[0], P1[1], 9, staff=True)], SHAPE, t / 10.0)
    assert evs == [] and m.occupied_tables() == []

    # 4) two tables are independent
    m = TableMonitor({"T1": T1, "T2": T2}, SHAPE[:2])
    evs = _run(m, lambda t: [P1] + [P2, (610.0, 270.0)] if t >= 1.0 else [], 20)
    got = {e["meta"]["table_id"]: e["meta"]["people"]
           for _, e in evs if e["event_type"] == "table_occupied"}
    assert got == {"T1": 1, "T2": 2}, got
    assert m.occupied_count == 2

    # 5) config parsing
    name, poly = parse_table("T9=0.1,0.1;0.3,0.1;0.3,0.3")
    assert name == "T9" and len(poly) == 3

    print("selftest OK")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Table occupancy module (CV-3)")
    ap.add_argument("--selftest", action="store_true", help="run the built-in tests")
    cli = ap.parse_args()
    if cli.selftest:
        _selftest()
    else:
        ap.print_help()
