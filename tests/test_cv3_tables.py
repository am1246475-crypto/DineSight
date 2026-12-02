"""CV-3 table occupancy + session tests (staff exclusion, no duplicates, durations)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "cv"))

from common import InMemoryPublisher, frame_timestamp  # noqa: E402
from tables import TableMonitor, point_in_polygon  # noqa: E402

W, H = 1280, 720
TABLES = {  # same shape as tables.json (normalised polygons)
    "T1": [[0.2199, 0.3179], [0.372, 0.3179], [0.372, 0.4877], [0.2199, 0.4877]],
    "T2": [[0.4281, 0.3354], [0.5775, 0.3354], [0.5775, 0.462], [0.4281, 0.462]],
}
T1_FEET = (300, 300)    # inside T1
T1_FEET_B = (330, 310)  # inside T1
T1_FEET_C = (350, 305)  # inside T1
T2_FEET = (640, 280)    # inside T2
OUTSIDE = (900, 650)    # no table


def trk(tid, feet, staff=False):
    x, y = feet
    return {"track_id": tid, "bbox": [x - 20, y - 100, x + 20, y], "is_staff": staff}


def mk(**kw):
    pub = InMemoryPublisher()
    kw.setdefault("occupy_s", 3.0)
    kw.setdefault("vacate_s", 10.0)
    kw.setdefault("pending_grace_s", 2.0)
    return TableMonitor(TABLES, (W, H), publisher=pub, **kw), pub


def run(mon, scenario, duration_s, fps=24.0, skip=1, start="2026-11-13T19:00:00Z"):
    """Simulate a stream: scenario(t_seconds) -> tracks. Only every `skip`-th frame
    is processed, but timestamps come from the source frame index (like the pipeline)."""
    events = []
    for idx in range(0, int(duration_s * fps), skip):
        ts = frame_timestamp(start, idx, fps)
        events += mon.update(scenario(idx / fps), ts)
    return events


def by_type(events, etype, table=None):
    return [e for e in events if e["event_type"] == etype
            and (table is None or e.get("table_id") == table)]


# --------------------------------------------------------------- occupancy states
def test_free_to_occupied_generates_one_event():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if t >= 5 else [], 12)
    occ = by_type(ev, "table_occupied", "T1")
    assert len(occ) == 1
    assert occ[0]["meta"]["people"] == 1
    assert mon.occupied_tables() == ["T1"]


def test_occupied_to_free_generates_one_event():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 10 <= t < 30 else [], 60)
    assert len(by_type(ev, "table_occupied", "T1")) == 1
    assert len(by_type(ev, "table_free", "T1")) == 1
    assert mon.occupied_tables() == []


def test_repeated_occupied_frames_do_not_duplicate_events():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)], 60)
    assert len(by_type(ev, "table_occupied", "T1")) == 1
    assert by_type(ev, "table_free") == []


def test_two_tables_work_independently():
    mon, _ = mk()

    def sc(t):
        tracks = []
        if 5 <= t < 25:
            tracks.append(trk(1, T1_FEET))
        if 30 <= t < 50:
            tracks.append(trk(2, T2_FEET))
        return tracks

    ev = run(mon, sc, 80)
    assert {e["table_id"] for e in by_type(ev, "table_occupied")} == {"T1", "T2"}
    assert {e["table_id"] for e in by_type(ev, "table_free")} == {"T1", "T2"}
    t1_free = by_type(ev, "table_free", "T1")[0]
    t2_free = by_type(ev, "table_free", "T2")[0]
    assert t1_free["meta"]["session_duration_s"] == pytest.approx(20, abs=1)
    assert t2_free["meta"]["session_duration_s"] == pytest.approx(20, abs=1)


def test_walkthrough_does_not_open_a_session():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 5 <= t < 6.5 else [], 30)
    assert ev == [] and mon.occupied_tables() == []


# ------------------------------------------------------------ staff exclusion
def test_staff_near_a_table_does_not_occupy_it():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(9, T1_FEET, staff=True), trk(10, T2_FEET, staff=True)], 120)
    assert ev == [] and mon.occupied_tables() == []


def test_staff_does_not_inflate_people_or_session():
    mon, _ = mk()

    def sc(t):
        tracks = [trk(9, T1_FEET_B, staff=True)]     # waiter stays at T1 the whole time
        if 5 <= t < 35:
            tracks += [trk(1, T1_FEET), trk(2, T1_FEET_C)]
        return tracks

    ev = run(mon, sc, 100)
    occ = by_type(ev, "table_occupied", "T1")
    free = by_type(ev, "table_free", "T1")
    assert len(occ) == 1 and occ[0]["meta"]["people"] == 2
    assert len(free) == 1 and free[0]["meta"]["max_people"] == 2
    assert free[0]["meta"]["session_duration_s"] == pytest.approx(30, abs=1)


def test_staff_flag_flicker_does_not_open_session():
    mon, _ = mk()
    sc = lambda t: [trk(9, T1_FEET, staff=(t < 1.0))]
    assert run(mon, sc, 60) == []


def test_missing_is_staff_defaults_to_customer():
    mon, _ = mk()
    sc = lambda t: [{"track_id": 1, "bbox": [280, 200, 320, 300]}]
    assert len(by_type(run(mon, sc, 10), "table_occupied")) == 1


# ----------------------------------------------------------- multiple customers
def test_multiple_customers_at_one_table_counted_correctly():
    mon, _ = mk()

    def sc(t):
        if not (5 <= t < 45):
            return []
        people = [trk(1, T1_FEET)]
        if t >= 15:
            people += [trk(2, T1_FEET_B), trk(3, T1_FEET_C)]
        if t >= 30:
            people += [trk(4, (320, 315))]
        return people

    ev = run(mon, sc, 80)
    occ = by_type(ev, "table_occupied", "T1")[0]
    free = by_type(ev, "table_free", "T1")[0]
    assert occ["meta"]["people"] == 1
    assert free["meta"]["max_people"] == 4


def test_id_switch_does_not_inflate_max_people():
    mon, _ = mk()
    # one customer whose tracker id changes every 5 s
    ev = run(mon, lambda t: [trk(int(t // 5) + 1, T1_FEET)] if 5 <= t < 40 else [], 80)
    assert by_type(ev, "table_free")[0]["meta"]["max_people"] == 1


def test_duplicate_track_ids_at_table_counted_once():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET), trk(1, T1_FEET_B)], 15)
    assert by_type(ev, "table_occupied")[0]["meta"]["people"] == 1


# --------------------------------------------------------------- session tracking
def test_session_starts_with_first_presence():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 5 <= t < 25 else [], 60)
    free = by_type(ev, "table_free", "T1")[0]
    assert free["meta"]["started_at"].startswith("2026-11-13T19:00:05")
    assert free["meta"]["session_duration_s"] == pytest.approx(20, abs=1)
    assert free["meta"]["max_people"] == 1


def test_session_duration_is_calculated_correctly():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 10 <= t < 70 else [], 100)
    free = by_type(ev, "table_free", "T1")[0]
    assert free["meta"]["session_duration_s"] == pytest.approx(60, abs=1)
    assert free["meta"]["ended_at"].startswith("2026-11-13T19:01:09")


def test_max_people_updated_during_session():
    mon, _ = mk()

    def sc(t):
        if not (10 <= t < 60):
            return []
        people = [trk(1, T1_FEET)]
        if 20 <= t < 40:
            people += [trk(2, T1_FEET_B), trk(3, T1_FEET_C)]
        if t >= 40:
            people = people[:1]
        return people

    ev = run(mon, sc, 90)
    free = by_type(ev, "table_free", "T1")[0]
    assert free["meta"]["max_people"] == 3


def test_session_state_resets_and_new_session_starts():
    mon, _ = mk()

    def sc(t):
        if 5 <= t < 25:
            return [trk(1, T1_FEET)]
        if 60 <= t < 75:
            return [trk(1, T1_FEET), trk(2, T1_FEET_B)]
        return []

    ev = run(mon, sc, 100)
    free = by_type(ev, "table_free", "T1")
    assert len(free) == 2
    assert free[0]["meta"]["max_people"] == 1          # not polluted by session 2
    assert free[0]["meta"]["session_duration_s"] == pytest.approx(20, abs=1)
    assert free[1]["meta"]["max_people"] == 2
    assert free[1]["meta"]["session_duration_s"] == pytest.approx(15, abs=1)


def test_short_gap_does_not_split_session():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 5 <= t < 40 and not 20 <= t < 25 else [], 80)
    assert len(by_type(ev, "table_occupied")) == 1
    assert len(by_type(ev, "table_free")) == 1
    assert by_type(ev, "table_free")[0]["meta"]["session_duration_s"] == pytest.approx(35, abs=1)


def test_tracking_loss_does_not_immediately_create_free_event():
    mon, _ = mk()
    # 1 s detection dropouts every 3 s while the customer is actually seated
    ev = run(mon, lambda t: [] if int(t) % 3 == 2 else [trk(1, T1_FEET)], 45)
    assert len(by_type(ev, "table_occupied")) == 1
    assert by_type(ev, "table_free") == []


def test_flush_closes_open_session():
    mon, pub = mk()
    run(mon, lambda t: [trk(1, T1_FEET)], 30)
    ev = mon.flush("2026-11-13T19:00:30Z")
    assert len(ev) == 1
    assert ev[0]["event_type"] == "table_free"
    assert ev[0]["meta"]["session_duration_s"] == pytest.approx(30, abs=1)
    assert pub.events[-1] is ev[0]


def test_direct_timestamps_drive_duration():
    mon, _ = mk()

    def t(s):
        return f"2026-11-13T19:{s // 60:02d}:{s % 60:02d}Z"

    mon.update([trk(1, T1_FEET)], t(0))
    mon.update([trk(1, T1_FEET)], t(4))       # occupied (>= 3 s)
    mon.update([trk(1, T1_FEET)], t(600))     # still there 10 min later
    mon.update([], t(601))
    ev = mon.update([], t(611))
    assert ev[0]["event_type"] == "table_free"
    assert ev[0]["meta"]["session_duration_s"] == 600


# ---------------------------------------------------------------- frame skipping
@pytest.mark.parametrize("skip", [1, 2, 5, 12])
def test_frame_skip_gives_same_duration_and_max_people(skip):
    mon, _ = mk()

    def sc(t):
        if 10 <= t < 70:
            return [trk(1, T1_FEET)] + ([trk(2, T1_FEET_B)] if 30 <= t < 40 else [])
        return []

    ev = run(mon, sc, 110, fps=24.0, skip=skip)
    free = by_type(ev, "table_free")
    assert len(free) == 1
    # frame-count based maths would give 60/skip here
    assert free[0]["meta"]["session_duration_s"] == pytest.approx(60, abs=1)
    assert free[0]["meta"]["max_people"] == 2


def test_duration_independent_of_fps():
    def session(fps):
        mon, _ = mk()
        ev = run(mon, lambda t: [trk(1, T1_FEET)] if 10 <= t < 60 else [], 120, fps=fps)
        return by_type(ev, "table_free")[0]["meta"]["session_duration_s"]

    assert session(24.0) == session(30.0) == session(12.0) == 50


# ----------------------------------------------------------------- event contract
def test_table_event_contract():
    mon, _ = mk()
    ev = run(mon, lambda t: [trk(1, T1_FEET)] if 5 <= t < 25 else [], 60)

    occ = by_type(ev, "table_occupied")[0]
    assert set(occ) == {"camera_id", "track_id", "event_type", "table_id", "timestamp", "meta"}
    assert occ["event_type"] == "table_occupied" and occ["table_id"] == "T1"
    assert occ["track_id"] is None
    # backend contract: meta.table_id + meta.people
    assert occ["meta"]["table_id"] == "T1"
    assert type(occ["meta"]["people"]) is int and occ["meta"]["people"] >= 0

    free = by_type(ev, "table_free")[0]
    assert set(free) == {"camera_id", "track_id", "event_type", "table_id", "timestamp", "meta"}
    assert free["table_id"] == "T1"
    assert free["meta"]["table_id"] == "T1"
    assert free["meta"]["people"] == 0
    assert type(free["meta"]["session_duration_s"]) is int
    assert type(free["meta"]["max_people"]) is int
    assert free["meta"]["started_at"] and free["meta"]["ended_at"]
    json.dumps(free)


# ---------------------------------------------------------------------- geometry
def test_status_since_uses_the_same_units_as_the_pipeline_ts():
    import time as _time

    # video-time seconds
    mon, _ = mk()
    mon.update([trk(1, T1_FEET)], 10.0)
    mon.update([trk(1, T1_FEET)], 20.0)
    assert mon.status()["T1"]["status"] == "occupied"
    assert mon.status()["T1"]["since"] == pytest.approx(10.0)

    # live-stream epoch seconds
    mon, _ = mk()
    now = _time.time()
    mon.update([trk(1, T1_FEET)], now)
    mon.update([trk(1, T1_FEET)], now + 4)
    assert mon.status()["T1"]["since"] == pytest.approx(now, abs=0.05)


def test_point_in_polygon_utils():
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    assert point_in_polygon(0.5, 0.5, sq)
    assert not point_in_polygon(1.5, 0.5, sq)
    assert point_in_polygon(300 / W, 300 / H, TABLES["T1"])
    assert not point_in_polygon(OUTSIDE[0] / W, OUTSIDE[1] / H, TABLES["T1"])
