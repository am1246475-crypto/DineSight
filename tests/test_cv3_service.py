"""Deterministic unit tests for staff-to-table service monitoring."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "cv"))
from service import ServiceMonitor  # noqa: E402

SHAPE = (100, 100, 3)
TABLES = {
    "T1": [(0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)],
    "T2": [(0.65, 0.2), (0.95, 0.2), (0.95, 0.6), (0.65, 0.6)],
}

def staff(tid, x=0.4, y=0.4, value=True):
    return {"track_id": tid, "bbox": [x * 100 - 5, y * 100 - 20, x * 100 + 5, y * 100],
            "is_staff": value, "staff_source": "zone", "staff_confidence": 0.9}

def ts(seconds):
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    total_minutes, sec = divmod(whole, 60)
    return f"2026-12-08T12:{total_minutes:02d}:{sec:02d}.{millis:03d}Z"

def feed(mon, t, tracks, occupied=("T1", "T2")):
    return mon.update(tracks, occupied, SHAPE, ts(t))

def test_ten_valid_staff_visits_produce_ten_events():
    mon = ServiceMonitor(TABLES, visit_min_s=2, visit_debounce_s=0)
    events = []
    for tid in range(10):
        start = tid * 15
        events += feed(mon, start, [staff(tid, x=0.1)])
        for t in (start + 1, start + 2, start + 3, start + 4):
            events += feed(mon, t, [staff(tid)])
        events += feed(mon, start + 5, [staff(tid, x=0.1)])
    assert len(events) == 10
    assert all(e["event_type"] == "staff_table_visit" for e in events)
    assert all(e["meta"]["dwell_s"] >= 2 for e in events)

def test_staff_passing_without_stationary_dwell_produces_zero_events():
    mon = ServiceMonitor(TABLES)
    events = []
    events += feed(mon, 0, [staff(1, x=0.1)])
    for t, x in enumerate((0.25, 0.35, 0.45, 0.55), start=1):
        events += feed(mon, t, [staff(1, x=x)])
    events += feed(mon, 5, [staff(1, x=0.7)])
    assert events == []

def test_customer_inside_table_produces_no_visit():
    mon = ServiceMonitor(TABLES)
    assert feed(mon, 0, [staff(1, value=False)]) == []
    assert feed(mon, 3, [staff(1, value=False)]) == []

def test_non_occupied_table_produces_no_visit():
    mon = ServiceMonitor(TABLES)
    assert mon.update([staff(1)], [], SHAPE, ts(0)) == []
    assert mon.update([staff(1)], [], SHAPE, ts(4)) == []

def test_repeated_frames_emit_one_event_only():
    mon = ServiceMonitor(TABLES, visit_debounce_s=0)
    events = []
    events += feed(mon, 0, [staff(1, x=0.1)])
    for t in range(1, 5):
        events += feed(mon, t, [staff(1)])
    events += feed(mon, 5, [staff(1, x=0.1)])
    assert len(events) == 1
    assert feed(mon, 6, [staff(1, x=0.1)]) == []

def test_debounce_prevents_duplicate_same_staff_visits():
    mon = ServiceMonitor(TABLES, visit_debounce_s=10)
    events = []
    events += feed(mon, 0, [staff(1, x=0.1)])
    for t in range(1, 5): events += feed(mon, t, [staff(1)])
    events += feed(mon, 5, [staff(1, x=0.1)])
    events += feed(mon, 6, [staff(1, x=0.1)])
    for t in range(7, 11): events += feed(mon, t, [staff(1)])
    events += feed(mon, 11, [staff(1, x=0.1)])
    assert len(events) == 1

def test_multiple_staff_can_visit_same_table_independently():
    mon = ServiceMonitor(TABLES, visit_debounce_s=10)
    events = []
    events += feed(mon, 0, [staff(1, x=0.1), staff(2, x=0.1)])
    for t in range(1, 5): events += feed(mon, t, [staff(1), staff(2, x=0.45)])
    events += feed(mon, 5, [staff(1, x=0.1), staff(2, x=0.1)])
    assert len(events) == 2
    assert {e["meta"]["staff_track_id"] for e in events} == {1, 2}

def test_one_staff_can_visit_multiple_tables():
    mon = ServiceMonitor(TABLES, visit_debounce_s=0)
    events = []
    events += feed(mon, 0, [staff(7, x=0.1)])
    for t in range(1, 5): events += feed(mon, t, [staff(7, x=0.4)])
    events += feed(mon, 5, [staff(7, x=0.1)])
    for t in range(6, 10): events += feed(mon, t, [staff(7, x=0.8)])
    events += feed(mon, 10, [staff(7, x=0.1)])
    assert [e["table_id"] for e in events] == ["T1", "T2"]

def test_track_disappearance_after_valid_dwell_closes_visit():
    mon = ServiceMonitor(TABLES)
    events = []
    events += feed(mon, 0, [staff(1, x=0.1)])
    for t in range(1, 5): events += feed(mon, t, [staff(1)])
    events += feed(mon, 7, [])
    assert len(events) == 1

def test_track_disappearance_before_minimum_dwell_cancels():
    mon = ServiceMonitor(TABLES)
    feed(mon, 0, [staff(1, x=0.1)])
    feed(mon, 1, [staff(1)])
    assert feed(mon, 3, []) == []
    assert mon.active_visits(ts(3)) == []

def test_table_becoming_free_cancels_pending_visit():
    mon = ServiceMonitor(TABLES)
    feed(mon, 0, [staff(1, x=0.1)])
    feed(mon, 1, [staff(1)])
    assert mon.update([staff(1)], [], SHAPE, ts(3)) == []
    assert mon.active_visits(ts(3)) == []

def test_variable_timestamps_and_frame_skipping_use_elapsed_time():
    mon = ServiceMonitor(TABLES, visit_min_s=2, visit_debounce_s=0)
    events = []
    for t, x in ((0, 0.1), (0.2, 0.4), (1.0, 0.4), (2.1, 0.4), (3.0, 0.4)):
        whole = int(t)
        millis = int(round((t - whole) * 1000))
        events += mon.update([staff(1, x=x)], ("T1",), SHAPE,
                             f"2026-12-08T12:00:{whole:02d}.{millis:03d}Z")
    events += feed(mon, 4, [staff(1, x=0.1)], occupied=("T1",))
    assert len(events) == 1

def test_missing_staff_label_is_handled_conservatively():
    mon = ServiceMonitor(TABLES)
    missing = {"track_id": 1, "bbox": [35, 20, 45, 40]}
    assert feed(mon, 0, [missing]) == []
    assert feed(mon, 4, [missing]) == []

def test_event_has_required_fields_and_existing_envelope():
    mon = ServiceMonitor(TABLES, camera_id="wide", visit_debounce_s=0)
    events = []
    events += feed(mon, 0, [staff(8, x=0.1)])
    for t in range(1, 5): events += feed(mon, t, [staff(8)])
    events += feed(mon, 5, [staff(8, x=0.1)])
    event = events[0]
    assert event["camera_id"] == "wide"
    assert event["event_type"] == "staff_table_visit"
    assert event["table_id"] == "T1"
    assert set(("staff_track_id", "started_at", "ended_at", "dwell_s", "confidence", "staff_source")) <= set(event["meta"])

def test_staff_label_turning_false_cancels_active_candidate():
    mon = ServiceMonitor(TABLES)
    feed(mon, 0, [staff(31, x=0.1)])
    feed(mon, 1, [staff(31)])
    assert feed(mon, 3, [staff(31, value=False)]) == []
    assert mon.active_visits(ts(3)) == []

def test_max_visit_duration_emits_once_while_staff_remains():
    mon = ServiceMonitor(TABLES, visit_min_s=2, visit_max_s=3, visit_debounce_s=0)
    events = []
    events += feed(mon, 0, [staff(44, x=0.1)])
    for t in range(1, 8):
        events += feed(mon, t, [staff(44)])
    assert len(events) == 1
    assert events[0]["meta"]["dwell_s"] == pytest.approx(3.0)


def test_table_becoming_free_on_staff_exit_cancels_visit():
    mon = ServiceMonitor(TABLES)
    feed(mon, 0, [staff(55, x=0.1)])
    for t in range(1, 5):
        feed(mon, t, [staff(55)])
    assert mon.update([staff(55, x=0.1)], [], SHAPE, ts(5)) == []


def test_track_first_seen_inside_table_is_not_assumed_to_have_approached():
    mon = ServiceMonitor(TABLES)
    events = []
    for t in range(5):
        events += feed(mon, t, [staff(88)])
    events += feed(mon, 6, [staff(88, x=0.1)])
    assert events == []

def test_track_id_change_starts_a_new_local_candidate_without_cross_id_merge():
    mon = ServiceMonitor(TABLES, visit_debounce_s=0)
    events = []
    events += feed(mon, 0, [staff(91, x=0.1)])
    events += feed(mon, 1, [staff(91)])
    events += feed(mon, 2, [staff(91)])
    events += feed(mon, 3, [staff(91)])
    events += feed(mon, 4, [staff(92)])
    events += feed(mon, 5, [staff(92)])
    events += feed(mon, 6, [staff(92)])
    events += feed(mon, 7, [staff(92)])
    events += feed(mon, 8, [])
    assert len(events) == 1
    assert events[0]["meta"]["staff_track_id"] == 91


def test_missing_staff_label_cancels_even_if_bbox_is_missing():
    mon = ServiceMonitor(TABLES)
    feed(mon, 0, [staff(99, x=0.1)])
    feed(mon, 1, [staff(99)])
    assert feed(mon, 2, [{"track_id": 99, "is_staff": None}]) == []
    assert mon.active_visits(ts(2)) == []
