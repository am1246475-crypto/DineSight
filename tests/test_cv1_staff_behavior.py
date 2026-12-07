"""Integration tests for BehaviorTracker + StaffClassifier (CV-1 Tasks 2 & 4)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CV_DIR = ROOT / "src" / "cv"
if CV_DIR.is_dir() and str(CV_DIR) not in sys.path:
    sys.path.insert(0, str(CV_DIR))
elif str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from behavior import BehaviorTracker
from staff import StaffClassifier, parse_polygon


FRAME_H, FRAME_W = 360, 640


def _blank_frame() -> np.ndarray:
    return np.zeros((FRAME_H, FRAME_W, 3), dtype=np.uint8)


def _box_from_center(cx_norm: float, cy_norm: float, w: float = 40.0, h: float = 100.0):
    cx = cx_norm * FRAME_W
    cy = cy_norm * FRAME_H
    return [cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0]


def _box_from_foot(fx_norm: float, fy_norm: float, w: float = 40.0, h: float = 100.0):
    fx = fx_norm * FRAME_W
    fy = fy_norm * FRAME_H
    return [fx - w / 2.0, fy - h, fx + w / 2.0, fy]


def _tables():
    return {
        "T1": [(0.10, 0.20), (0.25, 0.20), (0.25, 0.45), (0.10, 0.45)],
        "T2": [(0.40, 0.20), (0.55, 0.20), (0.55, 0.45), (0.40, 0.45)],
        "T3": [(0.70, 0.20), (0.85, 0.20), (0.85, 0.45), (0.70, 0.45)],
    }


def test_waiter_classified_via_behavior_without_uniform_or_staff_zone():
    service_zone = [(0.80, 0.65), (0.98, 0.65), (0.98, 0.95), (0.80, 0.95)]
    bt = BehaviorTracker(
        tables=_tables(),
        service_zones=[service_zone],
        visit_min_dwell_s=2.0,
        service_confirm_s=1.0,
    )
    clf = StaffClassifier(
        min_seconds=2.0,
        behavior_enabled=True,
        behavior_min_tables=2,
        behavior_min_confidence=0.60,
    )

    frame = _blank_frame()
    t = 0.0
    last = None
    # Visit T1, T2, and service zone
    sequence = [
        (_box_from_center(0.17, 0.32), 6),  # 3.0s at T1
        (_box_from_center(0.32, 0.70), 3),  # 1.5s outside
        (_box_from_center(0.47, 0.32), 6),  # 3.0s at T2
        (_box_from_foot(0.88, 0.85), 4),    # 2.0s in service zone
    ]
    for bbox, steps in sequence:
        for _ in range(steps):
            tracks = [{"track_id": 10, "bbox": bbox, "conf": 0.9}]
            tracks = bt.update(tracks, frame.shape, t)
            last = clf.update(tracks, frame, t)[0]
            t += 0.5

    assert last is not None
    assert last["is_staff"] is True
    assert last["staff_source"] == "behavior"
    assert last["staff_confidence"] >= 0.60
    assert last["staff_behavior_tables"] >= 2
    assert last["staff_behavior_visits"] >= 2
    assert last["staff_behavior_status"] == "confirmed"


def test_seated_customer_not_classified_as_staff():
    bt = BehaviorTracker(tables=_tables(), visit_min_dwell_s=2.0)
    clf = StaffClassifier(
        min_seconds=2.0,
        behavior_enabled=True,
        seated_veto_s=20.0,
    )
    frame = _blank_frame()
    t = 0.0
    last = None
    for _ in range(70):  # 35s stationary inside T1
        tracks = [{"track_id": 20, "bbox": _box_from_center(0.17, 0.32), "conf": 0.9}]
        tracks = bt.update(tracks, frame.shape, t)
        last = clf.update(tracks, frame, t)[0]
        t += 0.5

    assert last is not None
    assert last["is_staff"] is False
    assert last["staff_source"] is None
    assert last["staff_behavior_status"] == "vetoed"


def test_walking_customer_past_tables_not_classified_as_staff():
    bt = BehaviorTracker(tables=_tables(), visit_min_dwell_s=2.0)
    clf = StaffClassifier(min_seconds=2.0, behavior_enabled=True)
    frame = _blank_frame()
    t = 0.0
    last = None
    # Walk continuously back and forth across tables for 6s without dwelling
    for step in range(30):
        cx = 0.05 + (step % 10) * 0.09
        tracks = [{"track_id": 30, "bbox": _box_from_center(cx, 0.32), "conf": 0.9}]
        tracks = bt.update(tracks, frame.shape, t)
        last = clf.update(tracks, frame, t)[0]
        t += 0.2

    assert last is not None
    assert last["is_staff"] is False
    assert last["staff_confidence"] == 0.0


def test_customer_zone_acts_as_veto():
    customer_poly = parse_polygon("0.05,0.15;0.90,0.15;0.90,0.55;0.05,0.55")
    bt = BehaviorTracker(
        tables=_tables(),
        customer_zones=[customer_poly],
        visit_min_dwell_s=2.0,
    )
    clf = StaffClassifier(
        customer_zone=customer_poly,
        min_seconds=2.0,
        behavior_enabled=True,
    )
    frame = _blank_frame()
    t = 0.0
    last = None
    # Even if visiting T1 and T2, staying inside customer-only zone vetoes behavior
    for center in [(0.17, 0.32), (0.47, 0.32)]:
        for _ in range(6):
            tracks = [{"track_id": 40, "bbox": _box_from_foot(center[0], center[1] + 0.12), "conf": 0.9}]
            tracks = bt.update(tracks, frame.shape, t)
            last = clf.update(tracks, frame, t)[0]
            t += 0.5

    assert last is not None
    assert last["is_staff"] is False
    assert last["staff_behavior_status"] == "vetoed"


def test_sticky_behavior_and_identity_guard_preserved():
    staff_zone = parse_polygon("0.75,0.50;0.98,0.50;0.98,0.98;0.75,0.98")
    clf = StaffClassifier(
        staff_zone=staff_zone,
        min_seconds=2.0,
        zone_dwell_s=2.0,
        sticky=True,
        identity_guard=True,
        identity_release_similarity=0.50,
        identity_release_s=1.0,
    )
    frame = _blank_frame()
    feat_a = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    feat_b = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)

    # Confirm staff via zone with feature A
    res = None
    for step in range(6):
        res = clf.update(
            [{
                "track_id": 50,
                "bbox": _box_from_foot(0.85, 0.85),
                "conf": 0.9,
                "feature": feat_a,
                "feature_raw": feat_a,
                "feature_type": "reid",
            }],
            frame,
            step * 0.5,
        )[0]
    assert res["is_staff"] is True
    assert res["staff_source"] == "zone"

    # Leave zone: sticky keeps staff=True with feat_a
    res = clf.update(
        [{
            "track_id": 50,
            "bbox": _box_from_foot(0.20, 0.85),
            "conf": 0.9,
            "feature": feat_a,
            "feature_raw": feat_a,
            "feature_type": "reid",
        }],
        frame,
        3.0,
    )[0]
    assert res["is_staff"] is True

    # Identity swaps to orthogonal feat_b for >= identity_release_s (1.0s)
    for ts in [3.5, 4.0, 4.6]:
        res = clf.update(
            [{
                "track_id": 50,
                "bbox": _box_from_foot(0.20, 0.85),
                "conf": 0.9,
                "feature": feat_b,
                "feature_raw": feat_b,
                "feature_type": "reid",
            }],
            frame,
            ts,
        )[0]
    assert res["is_staff"] is False


def test_behavior_disabled_preserves_prior_behavior():
    bt = BehaviorTracker(tables=_tables(), visit_min_dwell_s=2.0)
    clf = StaffClassifier(min_seconds=2.0, behavior_enabled=False)
    frame = _blank_frame()
    t = 0.0
    last = None
    for center in [(0.17, 0.32), (0.47, 0.32), (0.77, 0.32)]:
        for _ in range(6):
            tracks = [{"track_id": 60, "bbox": _box_from_center(*center), "conf": 0.9}]
            tracks = bt.update(tracks, frame.shape, t)
            last = clf.update(tracks, frame, t)[0]
            t += 0.5

    assert last is not None
    assert last["is_staff"] is False
    assert last["staff_source"] is None
    assert last["staff_behavior_status"] == "disabled"
    assert last["staff_confidence"] == 0.0


def test_missing_behavior_data_safely_falls_back():
    staff_zone = parse_polygon("0.75,0.50;0.98,0.50;0.98,0.98;0.75,0.98")
    clf = StaffClassifier(
        staff_zone=staff_zone,
        min_seconds=2.0,
        zone_dwell_s=2.0,
        behavior_enabled=True,
    )
    frame = _blank_frame()
    last = None
    for step in range(6):
        # No track["behavior"] attached
        last = clf.update(
            [{"track_id": 70, "bbox": _box_from_foot(0.85, 0.85), "conf": 0.9}],
            frame,
            step * 0.5,
        )[0]

    assert last is not None
    assert last["is_staff"] is True
    assert last["staff_source"] == "zone"
    assert last["staff_behavior_status"] == "unavailable"
    assert last["staff_confidence"] == 1.0
