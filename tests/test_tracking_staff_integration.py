
"""Integration test: Tracker ID recovery preserves staff classification."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from tracking import Tracker
from staff import StaffClassifier, parse_polygon


W, H = 640, 360

STAFF_ZONE = parse_polygon("0.55,0.30;1.0,0.30;1.0,1.0;0.55,1.0")

STAFF_BBOX = [520, 150, 570, 300]
OUTSIDE_BBOX = [100, 150, 150, 300]


class FakeBotSort:
    def __init__(self, outputs):
        self.outputs = iter(outputs)

    def update(self, detections, frame):
        return next(self.outputs)


def make_tracker():
    tracker = Tracker.__new__(Tracker)

    tracker.nms_iou_thresh = 0.55
    tracker.containment_thresh = 0.80
    tracker.recovery_max_frames = 3600
    tracker.recovery_sim_thresh = 0.58

    tracker._frame_idx = 0
    tracker._id_remap = {}
    tracker._seen_raw_ids = set()
    tracker._active_gallery = {}
    tracker._lost_gallery = {}

    # Simulate the same person's appearance before and after disappearance.
    feature = np.array([1.0, 0.0], dtype=np.float32)
    tracker._extract_batch_features = (
        lambda frame, items: [feature.copy() for _ in items]
    )

    outputs = []

    # 35 frames: staff member appears with raw ID 10.
    for _ in range(35):
        outputs.append(
            np.array([[*STAFF_BBOX, 10, 0.95]], dtype=np.float32)
        )

    # 100 frames: person is temporarily missing.
    for _ in range(100):
        outputs.append(np.empty((0, 6), dtype=np.float32))

    # Person returns outside the staff zone with a new raw ID 99.
    outputs.append(
        np.array([[*OUTSIDE_BBOX, 99, 0.95]], dtype=np.float32)
    )

    tracker.tracker = FakeBotSort(outputs)
    return tracker


def test_staff_classification_survives_tracker_id_recovery():
    tracker = make_tracker()
    classifier = StaffClassifier(
        staff_zone=STAFF_ZONE,
        min_seconds=2.0,
        forget_after_s=2.0,
    )

    frame = np.zeros((H, W, 3), dtype=np.uint8)

    # Step 1: Person spends 3.5 seconds in the staff zone.
    for i in range(35):
        tracks = tracker.update(
            [{"bbox": STAFF_BBOX, "conf": 0.95}],
            frame,
        )
        classified = classifier.update(tracks, frame, i / 10.0)

    assert classified[0]["track_id"] == 10
    assert classified[0]["is_staff"] is True

    # Step 2: Person disappears for 10 seconds.
    for i in range(35, 135):
        tracks = tracker.update([], frame)
        classifier.update(tracks, frame, i / 10.0)

    assert 10 in tracker._lost_gallery

    # Step 3: Person returns with raw ID 99, outside the staff zone.
    tracks = tracker.update(
        [{"bbox": OUTSIDE_BBOX, "conf": 0.95}],
        frame,
    )
    classified = classifier.update(tracks, frame, 13.5)

    # Tracker must recover the original ID.
    assert len(classified) == 1
    assert classified[0]["track_id"] == 10

    # StaffClassifier must preserve the staff label.
    assert classified[0]["is_staff"] is True

    assert tracker._id_remap[99] == 10
