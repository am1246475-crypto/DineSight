
"""Verify that CV-3 excludes staff and preserves customer event behavior."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from counting import ZoneCounter, parse_polygon  # noqa: E402

OUTSIDE = parse_polygon("0.0,0.0;0.3,0.0;0.3,1.0;0.0,1.0")
DOOR = parse_polygon("0.3,0.0;0.7,0.0;0.7,1.0;0.3,1.0")
INSIDE = parse_polygon("0.7,0.0;1.0,0.0;1.0,1.0;0.7,1.0")


def test_staff_is_excluded_from_customer_count_and_events():
    counter = ZoneCounter(
        camera_id="entrance",
        outside=OUTSIDE,
        door=DOOR,
        inside=INSIDE,
        stable_frames=1,
    )

    events = []

    # Staff moves from outside through the door into the restaurant.
    for frame, x in enumerate((10, 50, 50, 90, 90)):
        tracks = [{
            "track_id": 1,
            "bbox": [x - 5, 40, x + 5, 60],
            "conf": 0.9,
            "is_staff": True,
        }]
        events.extend(counter.update(tracks, (100, 100), frame_idx=frame))

    assert events == [], f"Staff generated customer events: {events}"
    assert counter.entered == 0
    assert counter.exited == 0


def test_exit_event_keeps_customer_status():
    counter = ZoneCounter(
        camera_id="entrance",
        outside=OUTSIDE,
        door=DOOR,
        inside=INSIDE,
        stable_frames=1,
    )

    events = []

    # Customer moves from inside through the door to outside.
    for frame, x in enumerate((90, 50, 10)):
        tracks = [{
            "track_id": 2,
            "bbox": [x - 5, 40, x + 5, 60],
            "conf": 0.9,
            "is_staff": False,
        }]
        events.extend(counter.update(tracks, (100, 100), frame_idx=frame))

    exit_events = [e for e in events if e["event_type"] == "exit"]

    assert exit_events, f"No customer exit event: {events}"
    assert exit_events[0]["meta"]["is_staff"] is False
    assert counter.exited == 1
