"""CV-3 output must satisfy the existing backend event contract (no backend changes)."""
import sys
from pathlib import Path

CV = Path(__file__).resolve().parents[1] / "src" / "cv"
BACKEND = Path(__file__).resolve().parents[1] / "src" / "backend"
sys.path.insert(0, str(CV))
sys.path.insert(0, str(BACKEND))

from app import Event  # noqa: E402
from room_count import RoomCounter  # noqa: E402
from tables import TableMonitor  # noqa: E402

W, H = 1280, 720
TABLES = {
    "T1": [[0.2199, 0.3179], [0.372, 0.3179], [0.372, 0.4877], [0.2199, 0.4877]],
}
T1_FEET = (300, 300)


def trk(tid, staff=False):
    return {"track_id": tid, "bbox": [280, 200, 320, 300], "is_staff": staff}


def test_room_count_event_passes_backend_schema():
    rc = RoomCounter("wide")
    event = rc.update([trk(1), trk(2), trk(9, staff=True)],
                      "2026-11-13T19:00:00Z")[0]
    validated = Event(**event)
    assert validated.event_type == "room_count"
    assert validated.meta["people"] == 2


def test_table_events_pass_backend_schema():
    mon = TableMonitor(TABLES, (W, H), occupy_s=3, vacate_s=10)

    def t(s):
        return f"2026-11-13T19:{s // 60:02d}:{s % 60:02d}Z"

    occupied = mon.update([trk(1)], t(0)) + mon.update([trk(1)], t(4))
    assert [e["event_type"] for e in occupied] == ["table_occupied"]
    Event(**occupied[0])

    mon.update([], t(5))
    free = mon.update([], t(15))
    assert [e["event_type"] for e in free] == ["table_free"]
    validated = Event(**free[0])
    assert validated.meta["table_id"] == "T1"
    assert validated.meta["session_duration_s"] == 4
    assert validated.meta["max_people"] == 1
