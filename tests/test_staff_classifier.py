"""Regression tests for src/cv/staff.py.

Synthetic frames only, so these run without a camera or detector.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from staff import StaffClassifier, UniformColor, parse_polygon  # noqa: E402

W, H, FPS = 640, 360, 10

# Right side of the frame is the staff-only area (kitchen / behind the counter).
ZONE = parse_polygon("0.55,0.30;1.0,0.30;1.0,1.0;0.55,1.0")
# The customer side of the counter overlaps the staff zone on purpose.
COUNTER = parse_polygon("0.55,0.70;0.72,0.70;0.72,1.0;0.55,1.0")

STAFF_IN_ZONE = [520, 150, 570, 300]
STAFF_OUTSIDE = [100, 150, 150, 300]
CUSTOMER_AT_COUNTER = [410, 150, 460, 300]
CUSTOMER_OUTSIDE = [200, 150, 250, 300]

BLACK = (10, 10, 10)
GRAY = (120, 120, 120)
RED = (0, 0, 200)
RED_RANGE = UniformColor.parse("170,10,120,80")


def _frame(*items):
    frame = np.zeros((H, W, 3), np.uint8)
    for _, bbox, color in items:
        x1, y1, x2, y2 = bbox
        frame[y1:y2, x1:x2] = color
    return frame


def _tracks(*items):
    return [
        {"track_id": item[0], "bbox": list(item[1]), "conf": 0.9}
        for item in items
    ]


def _update(clf, t, *items):
    return clf.update(_tracks(*items), _frame(*items), t)


def _flag(res, track_id):
    return next(r["is_staff"] for r in res if r["track_id"] == track_id)


def test_staff_keeps_label_after_leaving_zone():
    """Once a track is confirmed staff it must stay staff outside the zone."""
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0)

    last = False
    for i in range(200):  # 20 s
        t = i / FPS
        bbox = STAFF_IN_ZONE if t < 4.0 else STAFF_OUTSIDE
        last = _flag(_update(clf, t, (1, bbox, BLACK)), 1)

    assert last is True


def test_staff_label_survives_a_long_track_gap():
    """A locked staff track must not be forgotten while the tracker misses them."""
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0, forget_after_s=2.0)

    for i in range(35):  # 3.5 s in the zone
        _update(clf, i / FPS, (1, STAFF_IN_ZONE, BLACK))

    # Ten seconds with no detections (occluded / behind counter).
    for i in range(35, 135):
        clf.update([], np.zeros((H, W, 3), np.uint8), i / FPS)

    res = _update(clf, 13.5, (1, STAFF_OUTSIDE, BLACK))
    assert _flag(res, 1) is True


def test_customer_queuing_at_counter_is_not_staff():
    """A customer standing in the overlapping counter area must not become staff."""
    clf = StaffClassifier(
        staff_zone=ZONE, customer_zone=COUNTER, min_seconds=2.0
    )

    last = True
    for i in range(200):  # 20 s at the counter
        last = _flag(_update(clf, i / FPS, (2, CUSTOMER_AT_COUNTER, GRAY)), 2)

    assert last is False


def test_customer_briefly_passing_through_zone_is_not_staff():
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0)

    last = True
    for i in range(200):
        t = i / FPS
        bbox = STAFF_IN_ZONE if t < 2.0 else CUSTOMER_OUTSIDE
        last = _flag(_update(clf, t, (3, bbox, GRAY)), 3)

    assert last is False


def test_staff_standing_in_zone_is_staff():
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0)

    last = False
    for i in range(100):
        last = _flag(_update(clf, i / FPS, (4, STAFF_IN_ZONE, BLACK)), 4)

    assert last is True


def test_solid_uniform_outside_zone_is_staff():
    clf = StaffClassifier(uniform=RED_RANGE, min_seconds=2.0)

    last = False
    for i in range(100):
        last = _flag(_update(clf, i / FPS, (5, STAFF_OUTSIDE, RED)), 5)

    assert last is True


def test_scattered_uniform_colour_on_customer_is_not_staff():
    """Similar colour speckles (patterns/background) must not fake a uniform."""
    clf = StaffClassifier(uniform=RED_RANGE, min_seconds=2.0)
    rng = np.random.default_rng(7)
    bbox = [100, 150, 180, 330]
    x1, y1, x2, y2 = bbox
    tx1, tx2 = x1 + 12, x2 - 12
    ty1, ty2 = y1 + 36, y1 + 99
    roi_shape = (ty2 - ty1, tx2 - tx1)

    last = True
    for i in range(100):
        frame = np.zeros((H, W, 3), np.uint8)
        frame[y1:y2, x1:x2] = GRAY
        speckles = rng.random(roi_shape) < 0.35
        frame[ty1:ty2, tx1:tx2][speckles] = RED
        res = clf.update(_tracks((6, bbox)), frame, i / FPS)
        last = _flag(res, 6)

    assert last is False


def test_staff_uniform_learned_from_zone_is_transferred_to_new_track():
    """Black uniforms cannot be described by a hue range, so learn them from the zone."""
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0)

    for i in range(50):  # 5 s: a black-uniformed staff member behind the counter
        _update(clf, i / FPS, (7, STAFF_IN_ZONE, BLACK))

    # The tracker gives the same person a new id after an occlusion; they are
    # now walking in the dining room, far from the zone.
    last = False
    for i in range(50, 150):
        last = _flag(_update(clf, i / FPS, (8, STAFF_OUTSIDE, BLACK)), 8)

    assert last is True


def test_learned_uniform_does_not_catch_a_differently_coloured_customer():
    clf = StaffClassifier(staff_zone=ZONE, min_seconds=2.0)

    for i in range(50):
        _update(clf, i / FPS, (9, STAFF_IN_ZONE, BLACK))

    last = True
    for i in range(50, 150):
        last = _flag(_update(clf, i / FPS, (10, CUSTOMER_OUTSIDE, GRAY)), 10)

    assert last is False


def test_non_sticky_releases_staff_after_leaving_zone():
    """The opt-out mode must actually release and not immediately re-latch."""
    clf = StaffClassifier(
        staff_zone=ZONE, min_seconds=2.0, sticky=False, release_after_s=2.0
    )

    for i in range(40):  # 4 s in the zone
        _update(clf, i / FPS, (12, STAFF_IN_ZONE, BLACK))

    flags = []
    for i in range(40, 200):  # leave and stay outside for 16 s
        flags.append(_flag(_update(clf, i / FPS, (12, STAFF_OUTSIDE, BLACK)), 12))

    assert not any(flags[60:]), "must stay released while outside the zone"


def test_nothing_is_decided_before_min_seconds():
    clf = StaffClassifier(staff_zone=ZONE, uniform=RED_RANGE, min_seconds=2.0)

    for i in range(15):  # 1.5 s
        res = _update(clf, i / FPS, (11, STAFF_IN_ZONE, RED))
        assert _flag(res, 11) is False
