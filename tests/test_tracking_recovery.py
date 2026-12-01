
"""Regression tests for Tracker ID recovery after temporary disappearance."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from tracking import Tracker  # noqa: E402


class FakeBotSort:
    """Return predefined BoT-SORT outputs for each frame."""

    def __init__(self, outputs):
        self.outputs = iter(outputs)

    def update(self, detections, frame):
        return next(self.outputs)


def make_tracker():
    """Create a Tracker without initializing the real BoT-SORT model."""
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

    feature = np.array([1.0, 0.0], dtype=np.float32)

    # Same appearance feature for the same returning person.
    tracker._extract_batch_features = (
        lambda frame, items: [feature.copy() for _ in items]
    )

    tracker.tracker = FakeBotSort([
        # Frame 1: person appears with ID 10.
        np.array([[100, 100, 150, 280, 10, 0.95]], dtype=np.float32),

        # Frame 2: person disappears.
        np.empty((0, 6), dtype=np.float32),

        # Frame 3: same person returns with a new raw ID 99.
        np.array([[100, 100, 150, 280, 99, 0.95]], dtype=np.float32),
    ])

    return tracker


def test_tracker_recovers_old_id_after_temporary_disappearance():
    tracker = make_tracker()
    frame = np.zeros((360, 640, 3), dtype=np.uint8)

    # First frame: ID 10 becomes active.
    first = tracker.update(
        [{"bbox": [100, 100, 150, 280], "conf": 0.95}],
        frame,
    )

    assert len(first) == 1
    assert first[0]["track_id"] == 10
    assert 10 in tracker._active_gallery

    # Second frame: person disappears and moves to lost gallery.
    second = tracker.update([], frame)

    assert second == []
    assert 10 in tracker._lost_gallery
    assert 10 not in tracker._active_gallery

    # Third frame: person returns with raw ID 99.
    third = tracker.update(
        [{"bbox": [100, 100, 150, 280], "conf": 0.95}],
        frame,
    )

    assert len(third) == 1
    assert third[0]["track_id"] == 10
    assert 10 in tracker._active_gallery
    assert 10 not in tracker._lost_gallery
    assert tracker._id_remap[99] == 10
