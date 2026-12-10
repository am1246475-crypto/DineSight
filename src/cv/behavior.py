"""behavior.py - Temporal behavior feature extraction for CV-1 staff classification.

Tracks each person's movement, table visits, seated time, and service-zone
entries over a configurable sliding time window (in seconds, never frame counts)
and attaches ``track["behavior"]`` to every track.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]
Polygon = List[Point]


def _point_in_polygon(pt: Point, poly: Polygon) -> bool:
    x, y = pt
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _poly_center(poly: Polygon) -> Point:
    n = len(poly)
    if n == 0:
        return (0.0, 0.0)
    return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)


def _normalize_zones(zones: Optional[Sequence[Any]]) -> List[Polygon]:
    if not zones:
        return []
    first = zones[0]
    # Single polygon: [(x, y), ...]
    if isinstance(first, (tuple, list)) and len(first) == 2 and isinstance(first[0], (int, float)):
        return [[(float(x), float(y)) for x, y in zones]]
    return [[(float(x), float(y)) for x, y in poly] for poly in zones if len(poly) >= 3]


@dataclass
class _TableVisitTracker:
    table_id: Optional[str] = None
    enter_t: Optional[float] = None
    last_in_t: Optional[float] = None
    confirmed: bool = False


@dataclass
class _ZoneEntryTracker:
    inside: bool = False
    enter_t: Optional[float] = None
    confirmed: bool = False


@dataclass
class _TrackBehaviorState:
    first_t: Optional[float] = None
    last_t: Optional[float] = None
    last_center: Optional[Point] = None

    # Sliding-window timestamped events / samples
    # (t, table_id)
    table_visits: List[Tuple[float, str]] = field(default_factory=list)
    # (t, dt, is_seated)
    seated_samples: List[Tuple[float, float, bool]] = field(default_factory=list)
    # (t,)
    service_entries: List[float] = field(default_factory=list)
    # (t, dt, in_corridor)
    corridor_samples: List[Tuple[float, float, bool]] = field(default_factory=list)
    # (t,)
    approach_events: List[float] = field(default_factory=list)
    # (t, dist)
    path_samples: List[Tuple[float, float]] = field(default_factory=list)
    # (t, dt, in_customer_zone)
    customer_samples: List[Tuple[float, float, bool]] = field(default_factory=list)

    # Ongoing state
    active_table: _TableVisitTracker = field(default_factory=_TableVisitTracker)
    service_states: List[_ZoneEntryTracker] = field(default_factory=list)
    approach_table: Optional[str] = None
    approach_stop_s: float = 0.0
    approach_counted: bool = False


class BehaviorTracker:
    """Extracts temporal behavior features per tracked person over sliding windows."""

    def __init__(
        self,
        tables: Optional[Dict[str, Polygon]] = None,
        service_zones: Optional[Sequence[Any]] = None,
        service_corridors: Optional[Sequence[Any]] = None,
        customer_zones: Optional[Sequence[Any]] = None,
        window_s: float = 600.0,
        seated_window_s: float = 300.0,
        visit_min_dwell_s: float = 2.0,
        visit_exit_grace_s: float = 1.0,
        service_confirm_s: float = 1.0,
        stationary_speed_norm: float = 0.03,
        approach_dist_norm: float = 0.12,
        approach_stop_s: float = 1.5,
        max_gap_s: float = 5.0,
        forget_after_s: float = 60.0,
    ) -> None:
        self.tables: Dict[str, Polygon] = dict(tables) if tables else {}
        self._table_centers: Dict[str, Point] = {
            tid: _poly_center(poly) for tid, poly in self.tables.items()
        }
        self.service_zones: List[Polygon] = _normalize_zones(service_zones)
        self.service_corridors: List[Polygon] = _normalize_zones(service_corridors)
        self.customer_zones: List[Polygon] = _normalize_zones(customer_zones)

        self.window_s = float(window_s)
        self.seated_window_s = float(seated_window_s)
        self.visit_min_dwell_s = float(visit_min_dwell_s)
        self.visit_exit_grace_s = float(visit_exit_grace_s)
        self.service_confirm_s = float(service_confirm_s)
        self.stationary_speed_norm = float(stationary_speed_norm)
        self.approach_dist_norm = float(approach_dist_norm)
        self.approach_stop_s = float(approach_stop_s)
        self.max_gap_s = float(max_gap_s)
        self.forget_after_s = float(forget_after_s)

        self._states: Dict[Any, _TrackBehaviorState] = {}

    def _prune_track_history(self, st: _TrackBehaviorState, ts: float) -> None:
        cutoff_main = ts - self.window_s
        cutoff_seated = ts - self.seated_window_s

        if st.table_visits and st.table_visits[0][0] < cutoff_main:
            st.table_visits = [v for v in st.table_visits if v[0] >= cutoff_main]
        if st.service_entries and st.service_entries[0] < cutoff_main:
            st.service_entries = [t for t in st.service_entries if t >= cutoff_main]
        if st.approach_events and st.approach_events[0] < cutoff_main:
            st.approach_events = [t for t in st.approach_events if t >= cutoff_main]
        if st.path_samples and st.path_samples[0][0] < cutoff_main:
            st.path_samples = [p for p in st.path_samples if p[0] >= cutoff_main]

        if st.seated_samples and st.seated_samples[0][0] < cutoff_seated:
            st.seated_samples = [s for s in st.seated_samples if s[0] >= cutoff_seated]
        if st.corridor_samples and st.corridor_samples[0][0] < cutoff_main:
            st.corridor_samples = [c for c in st.corridor_samples if c[0] >= cutoff_main]
        if st.customer_samples and st.customer_samples[0][0] < cutoff_main:
            st.customer_samples = [c for c in st.customer_samples if c[0] >= cutoff_main]

    def _update_table_visit(
        self,
        st: _TrackBehaviorState,
        current_table: Optional[str],
        ts: float,
    ) -> None:
        tv = st.active_table
        if current_table is not None:
            if tv.table_id == current_table:
                tv.last_in_t = ts
                if not tv.confirmed and tv.enter_t is not None:
                    if (ts - tv.enter_t) >= self.visit_min_dwell_s:
                        tv.confirmed = True
                        st.table_visits.append((ts, current_table))
            else:
                # Switched directly to a new table
                tv.table_id = current_table
                tv.enter_t = ts
                tv.last_in_t = ts
                tv.confirmed = False
        else:
            if tv.table_id is not None and tv.last_in_t is not None:
                if (ts - tv.last_in_t) > self.visit_exit_grace_s:
                    tv.table_id = None
                    tv.enter_t = None
                    tv.last_in_t = None
                    tv.confirmed = False

    def update(
        self,
        tracks: Sequence[Dict[str, Any]],
        frame_shape: Sequence[int],
        ts: float,
    ) -> List[Dict[str, Any]]:
        """Update temporal behavior features for all tracks and attach track['behavior']."""
        fh, fw = float(frame_shape[0]), float(frame_shape[1])
        if fh <= 0 or fw <= 0:
            return [dict(t) for t in tracks]

        out: List[Dict[str, Any]] = []
        for tr in tracks:
            tid = tr["track_id"]
            st = self._states.get(tid)
            if st is None:
                st = _TrackBehaviorState(
                    first_t=ts,
                    service_states=[_ZoneEntryTracker() for _ in self.service_zones],
                )
                self._states[tid] = st
            elif len(st.service_states) != len(self.service_zones):
                st.service_states = [_ZoneEntryTracker() for _ in self.service_zones]

            dt = 0.0 if st.last_t is None else ts - st.last_t
            if dt < 0.0 or dt > self.max_gap_s:
                dt = 0.0
            st.last_t = ts

            x1, y1, x2, y2 = tr["bbox"]
            center_pt: Point = (((x1 + x2) * 0.5) / fw, ((y1 + y2) * 0.5) / fh)
            foot_pt: Point = (((x1 + x2) * 0.5) / fw, y2 / fh)

            # Movement distance and speed
            step_dist = 0.0
            if st.last_center is not None and dt > 0.0:
                step_dist = math.hypot(
                    center_pt[0] - st.last_center[0],
                    center_pt[1] - st.last_center[1],
                )
                st.path_samples.append((ts, step_dist))
            st.last_center = center_pt
            speed = (step_dist / dt) if dt > 0.0 else 0.0
            is_stationary = speed <= self.stationary_speed_norm

            # 1 & 2 & 3: Table presence (use center point for seated/table matching)
            current_table: Optional[str] = None
            for t_name, poly in self.tables.items():
                if _point_in_polygon(center_pt, poly):
                    current_table = t_name
                    break

            self._update_table_visit(st, current_table, ts)

            if dt > 0.0:
                st.seated_samples.append((ts, dt, current_table is not None and is_stationary))

            # 4: Service-only zone entries (use foot point)
            for idx, poly in enumerate(self.service_zones):
                zst = st.service_states[idx]
                in_z = _point_in_polygon(foot_pt, poly)
                if in_z:
                    if not zst.inside:
                        zst.inside = True
                        zst.enter_t = ts
                        zst.confirmed = False
                    elif not zst.confirmed and zst.enter_t is not None:
                        if (ts - zst.enter_t) >= self.service_confirm_s:
                            zst.confirmed = True
                            st.service_entries.append(ts)
                else:
                    zst.inside = False
                    zst.enter_t = None
                    zst.confirmed = False

            # 5: Corridor ratio
            in_corridor = any(_point_in_polygon(foot_pt, p) for p in self.service_corridors)
            if dt > 0.0:
                st.corridor_samples.append((ts, dt, in_corridor))

            # 6: Table approach events (near a table and pausing briefly without long seating)
            nearest_table: Optional[str] = None
            nearest_dist = float("inf")
            for t_name, t_center in self._table_centers.items():
                d = math.hypot(center_pt[0] - t_center[0], center_pt[1] - t_center[1])
                if d < nearest_dist:
                    nearest_dist = d
                    nearest_table = t_name

            if nearest_table is not None and nearest_dist <= self.approach_dist_norm:
                if st.approach_table != nearest_table:
                    st.approach_table = nearest_table
                    st.approach_stop_s = 0.0
                    st.approach_counted = False
                elif is_stationary and dt > 0.0:
                    st.approach_stop_s += dt
                    if not st.approach_counted and st.approach_stop_s >= self.approach_stop_s:
                        st.approach_counted = True
                        st.approach_events.append(ts)
            else:
                st.approach_table = None
                st.approach_stop_s = 0.0
                st.approach_counted = False

            # 8: Customer-only zone ratio
            in_customer = any(_point_in_polygon(foot_pt, p) for p in self.customer_zones)
            if dt > 0.0:
                st.customer_samples.append((ts, dt, in_customer))

            self._prune_track_history(st, ts)

            # Aggregate sliding-window metrics. The window is fully controlled by
            # ``window_s`` / ``seated_window_s``; nothing is padded to a fixed
            # 5- or 10-minute minimum.
            cutoff_window = ts - self.window_s
            distinct_tables_window = len({
                t_id for v_t, t_id in st.table_visits if v_t >= cutoff_window
            })

            seated_total = sum(d for _, d, _ in st.seated_samples)
            seated_active = sum(d for _, d, flag in st.seated_samples if flag)
            seated_ratio_window = (seated_active / seated_total) if seated_total > 0.0 else 0.0

            corridor_total = sum(d for _, d, _ in st.corridor_samples)
            corridor_active = sum(d for _, d, flag in st.corridor_samples if flag)
            corridor_ratio = (corridor_active / corridor_total) if corridor_total > 0.0 else 0.0

            customer_total = sum(d for _, d, _ in st.customer_samples)
            customer_active = sum(d for _, d, flag in st.customer_samples if flag)
            customer_zone_ratio = (customer_active / customer_total) if customer_total > 0.0 else 0.0

            path_length = sum(d for _, d in st.path_samples)

            behavior_info = {
                "table_visits": len(st.table_visits),
                "distinct_tables_window": distinct_tables_window,
                "distinct_tables_10m": distinct_tables_window,  # deprecated alias
                "seated_ratio_window": round(seated_ratio_window, 3),
                "seated_ratio_5m": round(seated_ratio_window, 3),  # deprecated alias
                "window_s": self.window_s,
                "seated_window_s": self.seated_window_s,
                "seated_s": round(seated_active, 2),
                "service_zone_entries": len(st.service_entries),
                "corridor_ratio": round(corridor_ratio, 3),
                "table_approach_events": len(st.approach_events),
                "path_length": round(path_length, 3),
                "customer_zone_ratio": round(customer_zone_ratio, 3),
                "observed_s": round(ts - (st.first_t or ts), 2),
            }

            new_tr = dict(tr)
            new_tr["behavior"] = behavior_info
            out.append(new_tr)

        # Clean up disappeared tracks to prevent unbounded memory growth
        stale = [
            tid
            for tid, st in self._states.items()
            if st.last_t is not None and (ts - st.last_t) > self.forget_after_s
        ]
        for tid in stale:
            del self._states[tid]

        return out
