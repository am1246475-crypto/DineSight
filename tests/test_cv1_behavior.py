"""Deterministic unit tests for BehaviorTracker (CV-1 Task 1)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CV_DIR = ROOT / "src" / "cv"
if CV_DIR.is_dir() and str(CV_DIR) not in sys.path:
    sys.path.insert(0, str(CV_DIR))
elif str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from behavior import BehaviorTracker


FRAME_SHAPE = (720, 1280, 3)  # H, W, C


def _box_from_center(cx_norm: float, cy_norm: float, w: float = 60.0, h: float = 160.0):
    cx = cx_norm * 1280.0
    cy = cy_norm * 720.0
    return [cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0]


def _box_from_foot(fx_norm: float, fy_norm: float, w: float = 60.0, h: float = 160.0):
    fx = fx_norm * 1280.0
    fy = fy_norm * 720.0
    return [fx - w / 2.0, fy - h, fx + w / 2.0, fy]


def _make_tables():
    return {
        "T1": [(0.10, 0.20), (0.25, 0.20), (0.25, 0.40), (0.10, 0.40)],
        "T2": [(0.40, 0.20), (0.55, 0.20), (0.55, 0.40), (0.40, 0.40)],
        "T3": [(0.70, 0.20), (0.85, 0.20), (0.85, 0.40), (0.70, 0.40)],
    }


def test_waiter_visits_multiple_tables():
    tracker = BehaviorTracker(tables=_make_tables(), visit_min_dwell_s=2.0)
    t = 0.0
    last = None
    # Dwell 3.0s at T1, T2, then T3 (stepping by 0.5s)
    for center in [(0.17, 0.30), (0.47, 0.30), (0.77, 0.30)]:
        for _ in range(7):  # 0.0..3.0s at each table
            res = tracker.update(
                [{"track_id": 1, "bbox": _box_from_center(*center), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 0.5
        # Step outside between tables for 1.5s (> exit grace 1.0s)
        for _ in range(3):
            res = tracker.update(
                [{"track_id": 1, "bbox": _box_from_center(0.50, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 0.5

    assert last is not None
    assert last["table_visits"] >= 3
    assert last["distinct_tables_window"] == 3


def test_seated_customer_stays_at_one_table():
    tracker = BehaviorTracker(tables=_make_tables(), seated_window_s=300.0)
    t = 0.0
    last = None
    # Sit stationary inside T1 for 10 minutes (600s) at 1s steps
    for _ in range(601):
        res = tracker.update(
            [{"track_id": 2, "bbox": _box_from_center(0.17, 0.30), "conf": 0.9}],
            FRAME_SHAPE,
            t,
        )
        last = res[0]["behavior"]
        t += 1.0

    assert last is not None
    assert last["distinct_tables_window"] <= 1
    assert last["seated_ratio_window"] >= 0.95
    assert last["seated_s"] >= 290.0


def test_customer_walking_past_multiple_tables_not_counted():
    tracker = BehaviorTracker(tables=_make_tables(), visit_min_dwell_s=2.0)
    t = 0.0
    last = None
    # Walk briskly across x=0.05 -> 0.95 through T1, T2, T3 in 3.6s (only ~0.6s inside each)
    for step in range(19):
        cx = 0.05 + step * 0.05
        res = tracker.update(
            [{"track_id": 3, "bbox": _box_from_center(cx, 0.30), "conf": 0.9}],
            FRAME_SHAPE,
            t,
        )
        last = res[0]["behavior"]
        t += 0.2

    assert last is not None
    assert last["table_visits"] == 0
    assert last["distinct_tables_window"] == 0
    assert last["path_length"] > 0.5


def test_service_zone_entries_confirmed():
    service_zone = [(0.80, 0.60), (0.98, 0.60), (0.98, 0.95), (0.80, 0.95)]
    tracker = BehaviorTracker(
        tables=_make_tables(),
        service_zones=[service_zone],
        service_confirm_s=1.0,
    )
    t = 0.0
    last = None
    # Two separate visits to service zone, each 1.5s, separated by 1.0s outside
    for _visit in range(2):
        for _ in range(4):  # 0.0, 0.5, 1.0, 1.5s inside
            res = tracker.update(
                [{"track_id": 4, "bbox": _box_from_foot(0.88, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 0.5
        for _ in range(2):  # outside
            res = tracker.update(
                [{"track_id": 4, "bbox": _box_from_foot(0.50, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 0.5

    assert last is not None
    assert last["service_zone_entries"] == 2


def test_track_disappearance_prunes_state():
    tracker = BehaviorTracker(tables=_make_tables(), forget_after_s=10.0)
    tracker.update(
        [{"track_id": 99, "bbox": _box_from_center(0.17, 0.30), "conf": 0.9}],
        FRAME_SHAPE,
        0.0,
    )
    assert 99 in tracker._states

    # Advance time past forget_after_s with track 99 absent
    tracker.update([], FRAME_SHAPE, 15.0)
    assert 99 not in tracker._states


def test_frame_skipping_and_variable_fps_consistent():
    service_zone = [(0.80, 0.60), (0.98, 0.60), (0.98, 0.95), (0.80, 0.95)]
    tracker_dense = BehaviorTracker(
        tables=_make_tables(),
        service_zones=[service_zone],
        visit_min_dwell_s=2.0,
        service_confirm_s=1.0,
    )
    tracker_sparse = BehaviorTracker(
        tables=_make_tables(),
        service_zones=[service_zone],
        visit_min_dwell_s=2.0,
        service_confirm_s=1.0,
    )

    def run_sim(tr: BehaviorTracker, dt: float):
        t = 0.0
        out = None
        # 4s at T1, 2s in service zone, 4s at T2
        steps_t1 = int(round(4.0 / dt)) + 1
        for _ in range(steps_t1):
            out = tr.update(
                [{"track_id": 7, "bbox": _box_from_center(0.17, 0.30), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )[0]["behavior"]
            t += dt
        steps_sz = int(round(2.0 / dt)) + 1
        for _ in range(steps_sz):
            out = tr.update(
                [{"track_id": 7, "bbox": _box_from_foot(0.88, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )[0]["behavior"]
            t += dt
        steps_t2 = int(round(4.0 / dt)) + 1
        for _ in range(steps_t2):
            out = tr.update(
                [{"track_id": 7, "bbox": _box_from_center(0.47, 0.30), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )[0]["behavior"]
            t += dt
        return out

    dense = run_sim(tracker_dense, 0.25)
    sparse = run_sim(tracker_sparse, 1.0)

    assert dense["table_visits"] == sparse["table_visits"] == 2
    assert dense["service_zone_entries"] == sparse["service_zone_entries"] == 1
    assert abs(dense["seated_ratio_window"] - sparse["seated_ratio_window"]) < 0.15


def _run_two_visits_with_long_gap(window_s: float) -> dict:
    """Deterministic sequence: visit T1, visit T2, then return 190 s later."""
    tracker = BehaviorTracker(
        tables=_make_tables(),
        visit_min_dwell_s=2.0,
        window_s=window_s,
        seated_window_s=window_s,
        forget_after_s=1000.0,
    )
    t = 0.0
    last = None
    for center in [(0.17, 0.30), (0.47, 0.30)]:
        for _ in range(4):  # 3 s per table, 1 s steps
            res = tracker.update(
                [{"track_id": 8, "bbox": _box_from_center(*center), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 1.0
        for _ in range(2):  # step outside so the visit closes
            res = tracker.update(
                [{"track_id": 8, "bbox": _box_from_center(0.50, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )
            last = res[0]["behavior"]
            t += 1.0

    assert last is not None
    assert last["table_visits"] == 2

    # Jump far past the short window but stay well inside the long one.
    res = tracker.update(
        [{"track_id": 8, "bbox": _box_from_center(0.50, 0.80), "conf": 0.9}],
        FRAME_SHAPE,
        t + 190.0,
    )
    return res[0]["behavior"]


def test_configured_behavior_window_changes_output():
    short = _run_two_visits_with_long_gap(window_s=120.0)
    long = _run_two_visits_with_long_gap(window_s=600.0)

    assert short["window_s"] == 120.0
    assert long["window_s"] == 600.0
    assert short["distinct_tables_window"] == 0
    assert long["distinct_tables_window"] == 2

    # Deprecated aliases stay in sync with the configurable fields.
    assert short["distinct_tables_10m"] == short["distinct_tables_window"]
    assert long["seated_ratio_5m"] == long["seated_ratio_window"]


def test_configured_seated_window_changes_output():
    def run(seated_window_s: float) -> dict:
        tracker = BehaviorTracker(
            tables=_make_tables(),
            window_s=600.0,
            seated_window_s=seated_window_s,
            forget_after_s=1000.0,
        )
        t = 0.0
        last = None
        for _ in range(21):  # sit 20 s at T1
            last = tracker.update(
                [{"track_id": 9, "bbox": _box_from_center(0.17, 0.30), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )[0]["behavior"]
            t += 1.0
        for _ in range(40):  # move away and stay out for 40 s
            last = tracker.update(
                [{"track_id": 9, "bbox": _box_from_center(0.50, 0.80), "conf": 0.9}],
                FRAME_SHAPE,
                t,
            )[0]["behavior"]
            t += 1.0
        return last

    short = run(seated_window_s=10.0)
    long = run(seated_window_s=300.0)

    assert short["seated_window_s"] == 10.0
    assert long["seated_window_s"] == 300.0
    assert short["seated_s"] < 1.0
    assert long["seated_s"] >= 19.0
