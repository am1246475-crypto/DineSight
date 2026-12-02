"""CV-3 room counting tests: customers vs staff, changes, invalid ids, publisher."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from common import InMemoryPublisher, KafkaEventPublisher  # noqa: E402
from room_count import RoomCounter  # noqa: E402


def trk(tid, staff=False):
    return {"track_id": tid, "bbox": [100, 100, 140, 200], "is_staff": staff}


def meta_of(events):
    return events[-1]["meta"]


# ---------------------------------------------------------------- basic counting
def test_one_customer_counts_as_one():
    rc = RoomCounter()
    ev = rc.update([trk(1)], "2026-11-13T19:00:00Z")
    assert len(ev) == 1
    assert ev[0]["meta"]["customers"] == 1
    assert ev[0]["meta"]["staff"] == 0
    assert rc.customers == 1


def test_three_customers_plus_two_staff():
    rc = RoomCounter()
    tracks = [trk(1), trk(2), trk(3), trk(101, staff=True), trk(102, staff=True)]
    ev = rc.update(tracks, "2026-11-13T19:00:00Z")
    assert meta_of(ev) == {"customers": 3, "staff": 2, "people": 3}
    assert (rc.customers, rc.staff) == (3, 2)


def test_staff_entering_and_leaving_does_not_change_customer_count():
    rc = RoomCounter()
    base = [trk(1), trk(2)]

    ev = rc.update(base + [trk(9, staff=True)], "2026-11-13T19:00:00Z")
    assert ev[-1]["meta"]["customers"] == 2 and ev[-1]["meta"]["staff"] == 1

    # staff leaves: customer count identical, only the staff field changes
    ev = rc.update(base, "2026-11-13T19:00:01Z")
    assert ev[-1]["meta"]["customers"] == 2 and ev[-1]["meta"]["staff"] == 0

    # two staff enter: still two customers
    ev = rc.update(base + [trk(9, staff=True), trk(10, staff=True)],
                   "2026-11-13T19:00:02Z")
    assert ev[-1]["meta"]["customers"] == 2 and ev[-1]["meta"]["staff"] == 2


def test_customer_entering_and_leaving_updates_count():
    rc = RoomCounter()
    assert rc.update([trk(1)], "2026-11-13T19:00:00Z")[-1]["meta"]["customers"] == 1
    assert rc.update([trk(1), trk(2)], "2026-11-13T19:00:01Z")[-1]["meta"]["customers"] == 2
    assert rc.update([trk(2)], "2026-11-13T19:00:02Z")[-1]["meta"]["customers"] == 1
    assert rc.update([], "2026-11-13T19:00:03Z")[-1]["meta"]["customers"] == 0


def test_missing_and_invalid_track_ids_are_safe():
    rc = RoomCounter()
    tracks = [
        {"bbox": [1, 2, 3, 4], "is_staff": False},        # no track_id key
        {"track_id": None, "bbox": [1, 2, 3, 4]},         # explicit None
        trk(1),
    ]
    ev = rc.update(tracks, "2026-11-13T19:00:00Z")
    assert ev[-1]["meta"]["customers"] == 1          # only the valid id is counted


def test_duplicate_track_id_counted_once():
    rc = RoomCounter()
    ev = rc.update([trk(1), trk(1), trk(1)], "2026-11-13T19:00:00Z")
    assert ev[-1]["meta"]["customers"] == 1


def test_room_polygon_filters_people_outside_when_frame_shape_is_given():
    left_half = [(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)]
    rc = RoomCounter(polygon=left_half)
    tracks = [
        {"track_id": 1, "bbox": [100, 100, 140, 200]},   # left half
        {"track_id": 2, "bbox": [600, 100, 640, 200]},   # right half
    ]
    ev = rc.update(tracks, (432, 768, 3), 0.0)
    assert ev[-1]["meta"]["customers"] == 1
    assert rc.inside_ids(tracks, (432, 768, 3)) == [1]


# ------------------------------------------------------------- event emission rules
def test_no_duplicate_event_when_count_unchanged():
    rc = RoomCounter()
    assert len(rc.update([trk(1)], "2026-11-13T19:00:00Z")) == 1
    assert rc.update([trk(1)], "2026-11-13T19:00:01Z") == []
    assert rc.update([trk(1)], "2026-11-13T19:00:02Z") == []
    assert len(rc.update([trk(1), trk(2)], "2026-11-13T19:00:03Z")) == 1


def test_heartbeat_reemits_reporting_interval():
    rc = RoomCounter(interval_s=10)
    rc.update([trk(1)], "2026-11-13T19:00:00Z")
    assert rc.update([trk(1)], "2026-11-13T19:00:09Z") == []
    assert len(rc.update([trk(1)], "2026-11-13T19:00:10Z")) == 1


def test_sticky_staff_prevents_classifier_flicker():
    rc = RoomCounter()
    rc.update([trk(7, staff=True)], "2026-11-13T19:00:00Z")
    rc.update([trk(7, staff=False)], "2026-11-13T19:00:01Z")   # one-frame flicker
    assert (rc.customers, rc.staff) == (0, 1)


# ----------------------------------------------------------------- event contract
def test_room_count_event_contract():
    rc = RoomCounter("wide")
    e = rc.update([trk(1)], "2026-11-13T19:09:09.134Z")[0]

    assert set(e) == {"camera_id", "track_id", "event_type", "timestamp", "meta"}
    assert e["camera_id"] == "wide"
    assert e["track_id"] is None
    assert e["event_type"] == "room_count"
    assert e["timestamp"] == "2026-11-13T19:09:09.134Z"
    assert e["meta"]["customers"] == 1
    assert e["meta"]["staff"] == 0
    # the existing backend/DB contract requires meta.people
    assert e["meta"]["people"] == 1 and type(e["meta"]["people"]) is int
    json.dumps(e)


def test_room_count_publishes_through_kafka_contract():
    class FakeProducer:
        def __init__(self):
            self.sent = []

        def produce(self, topic, key=None, value=None):
            self.sent.append((topic, key, value))

        def poll(self, _t):
            pass

        def flush(self, _t):
            pass

    prod = FakeProducer()
    rc = RoomCounter(
        "wide",
        publisher=KafkaEventPublisher(topic="dinesight.events", producer=prod),
    )
    rc.update([trk(1), trk(2, staff=True)], "2026-11-13T19:00:00Z")

    topic, key, value = prod.sent[0]
    assert (topic, key) == ("dinesight.events", "wide")
    assert json.loads(value)["meta"] == {"customers": 1, "staff": 1, "people": 1}


def test_in_memory_publisher_receives_event():
    pub = InMemoryPublisher()
    rc = RoomCounter(publisher=pub)
    ev = rc.update([trk(1)], "2026-11-13T19:00:00Z")
    assert pub.events == ev


def test_invalid_polygon_rejected():
    with pytest.raises(ValueError):
        RoomCounter(polygon=[(0, 0), (1, 0)])
