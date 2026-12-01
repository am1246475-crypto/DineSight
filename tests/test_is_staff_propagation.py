"""Verify that CV-3 (ZoneCounter) keeps the staff flag from CV-2/staff output."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from counting import ZoneCounter, parse_polygon  # noqa: E402

OUTSIDE = parse_polygon("0.0,0.0;0.3,0.0;0.3,1.0;0.0,1.0")
DOOR = parse_polygon("0.3,0.0;0.7,0.0;0.7,1.0;0.3,1.0")
INSIDE = parse_polygon("0.7,0.0;1.0,0.0;1.0,1.0;0.7,1.0")


def test_enter_event_keeps_is_staff():
    counter = ZoneCounter(
        camera_id="entrance",
        outside=OUTSIDE,
        door=DOOR,
        inside=INSIDE,
        stable_frames=1,
    )
    events = []
    # x = 10 -> outside, 50 -> door, 90 -> inside
    for frame, x in enumerate((10, 50, 50, 90, 90)):
        tracks = [{"track_id": 1, "bbox": [x - 5, 40, x + 5, 60], "conf": 0.9, "is_staff": True}]
        events.extend(counter.update(tracks, (100, 100), frame_idx=frame))

    enter = [e for e in events if e["event_type"] == "enter"]
    assert enter, f"no enter event: {events}"
    assert enter[0]["meta"]["is_staff"] is True


def test_exit_event_keeps_customer_status():
    counter = ZoneCounter(
        camera_id="entrance",
        outside=OUTSIDE,
        door=DOOR,
        inside=INSIDE,
        stable_frames=1,
    )
    events = []
    # inside -> door -> outside
    for frame, x in enumerate((90, 50, 10)):
        tracks = [{"track_id": 2, "bbox": [x - 5, 40, x + 5, 60], "conf": 0.9, "is_staff": False}]
        events.extend(counter.update(tracks, (100, 100), frame_idx=frame))

    exit_ = [e for e in events if e["event_type"] == "exit"]
    assert exit_, f"no exit event: {events}"
    assert exit_[0]["meta"]["is_staff"] is False
