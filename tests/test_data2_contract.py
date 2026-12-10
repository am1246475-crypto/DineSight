"""Cross-component contract tests: CV payloads -> backend validators.

No database is used here. These tests freeze the boundary that the CV process
and the Data-2 backend must share.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "cv"))
sys.path.insert(0, str(ROOT / "src" / "backend"))

from app import Event  # noqa: E402
from src.backend import db  # noqa: E402
from heatmap import HeatmapAggregator  # noqa: E402
from service import ServiceMonitor  # noqa: E402

FRAME = (100, 100, 3)


def test_cv_plan_heatmap_event_satisfies_backend_contract():
    calibration = SimpleNamespace(
        camera_id="wide",
        plan_id="restaurant_1",
        image_size=(100, 100),
        plan_size_m=(12.0, 8.0),
        grid_cell_m=0.5,
        calibration_version="cam-v3",
        H=np.array([
            [0.12, 0.0, 0.0],
            [0.0, 0.08, 0.0],
            [0.0, 0.0, 1.0],
        ]),
    )

    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
    )
    heatmap.update_tracks(
        [{"track_id": 1, "bbox": [45, 60, 55, 80]}],
        100,
        100,
    )

    event = heatmap.create_event(
        60,
        event_timestamp="2026-12-01T12:01:00Z",
        window_start=0,
    )

    assert event["meta"]["grid"] == [24, 16]
    assert event["meta"]["grid_shape"] == [16, 24]

    validated = Event(**event)
    assert validated.event_type == "heatmap"

    grid_w, grid_h, cells = db._validate_heatmap(event["meta"])
    assert (grid_w, grid_h) == (24, 16)
    assert cells == event["meta"]["cells"]

    metadata = db._get_heatmap_metadata(event["meta"])
    assert metadata == {
        "space": "plan",
        "plan_slug": "restaurant_1",
        "grid_cell_m": 0.5,
        "calibration_version": "cam-v3",
    }


def _staff(x=0.4, table_center=(0.4, 0.4)):
    return {
        "track_id": 5,
        "bbox": [x * 100 - 5, 20, x * 100 + 5, table_center[1] * 100],
        "is_staff": True,
        "staff_source": "zone",
        "staff_confidence": 0.9,
    }


def test_cv_staff_visit_event_satisfies_backend_contract():
    tables = {
        "T1": [(0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)],
    }
    monitor = ServiceMonitor(tables, visit_min_s=2, visit_debounce_s=0)

    emitted = []
    emitted += monitor.update(
        [_staff(x=0.1)], ("T1",), FRAME, "2026-12-01T12:00:00Z"
    )
    for second in (1, 2, 3, 4):
        emitted += monitor.update(
            [_staff()],
            ("T1",),
            FRAME,
            f"2026-12-01T12:00:0{second}Z",
        )
    emitted += monitor.update(
        [_staff(x=0.1)], ("T1",), FRAME, "2026-12-01T12:00:05Z"
    )

    assert len(emitted) == 1
    event = emitted[0]

    validated = Event(**event)
    assert validated.event_type == "staff_table_visit"

    visit = db._validate_staff_visit(
        event["meta"],
        event["track_id"],
        event["timestamp"],
    )
    assert visit["table_id"] == "T1"
    assert visit["staff_track_id"] == 5
    assert visit["dwell_s"] >= 2
