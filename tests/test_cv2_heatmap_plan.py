
from types import SimpleNamespace

import numpy as np
import pytest

from src.cv.heatmap import HeatmapAggregator, check_compatible


def make_calibration(
    width=12.0,
    height=8.0,
    cell=0.5,
    H=None,
):
    if H is None:
        H = np.array([
            [0.12, 0.0, 0.0],
            [0.0, 0.08, 0.0],
            [0.0, 0.0, 1.0],
        ])

    return SimpleNamespace(
        camera_id="wide",
        plan_id="restaurant_1",
        image_size=(100, 100),
        plan_size_m=(width, height),
        grid_cell_m=cell,
        H=H,
    )


def make_heatmap(**kwargs):
    return HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=make_calibration(),
        **kwargs,
    )


def test_plan_mode_requires_calibration():
    with pytest.raises(ValueError):
        HeatmapAggregator(space="plan")


def test_plan_grid_dimensions_use_width_then_height():
    heatmap = make_heatmap()

    assert heatmap.grid_height == 16
    assert heatmap.grid_width == 24

    event = heatmap.create_event(60)

    assert event["meta"]["grid"] == [24, 16]
    assert event["meta"]["grid_shape"] == [16, 24]


def test_plan_grid_uses_ceil_for_partial_cells():
    calibration = make_calibration(
        width=12.1,
        height=8.1,
    )

    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
    )

    assert heatmap.grid_height == 17
    assert heatmap.grid_width == 25

    event = heatmap.create_event(60)
    assert event["meta"]["grid"] == [25, 17]


def test_plan_projection_maps_point_to_correct_cell():
    heatmap = make_heatmap()

    # Camera point (50, 50) -> plan point (6, 4)
    # Cell size = 0.5m -> column 12, row 8
    assert heatmap.get_plan_grid_cell(50, 50) == (12, 8)


def test_plan_lower_bound_is_inclusive():
    heatmap = make_heatmap()

    assert heatmap.get_plan_grid_cell(0, 0) == (0, 0)


def test_plan_upper_bounds_are_exclusive():
    heatmap = make_heatmap()

    # x = 12m is outside because the upper bound is exclusive.
    assert heatmap.get_plan_grid_cell(100, 50) is None

    # y = 8m is outside because the upper bound is exclusive.
    assert heatmap.get_plan_grid_cell(50, 100) is None

    assert heatmap.out_of_bounds_count == 2


def test_invalid_projection_is_counted():
    H = np.array([
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [1.0, 0.0, 0.0],
    ])

    calibration = make_calibration(H=H)

    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
    )

    assert heatmap.get_plan_grid_cell(0, 50) is None
    assert heatmap.invalid_projection_count == 1


def test_out_of_bounds_points_are_not_added_to_heatmap():
    heatmap = make_heatmap()

    tracks = [
        {"track_id": 1, "bbox": [90, 20, 110, 100]},
    ]

    heatmap.update_tracks(tracks, 100, 100)

    assert heatmap.cell_visits == {}
    assert heatmap.out_of_bounds_count == 1


def test_plan_mode_counts_track_visits_without_duplicates():
    heatmap = make_heatmap()

    tracks = [
        {"track_id": 1, "bbox": [40, 40, 60, 50]},
    ]

    heatmap.update_tracks(tracks, 100, 100)
    heatmap.update_tracks(tracks, 100, 100)

    assert sum(heatmap.cell_visits.values()) == 1

    moved_tracks = [
        {"track_id": 1, "bbox": [60, 40, 80, 50]},
    ]

    heatmap.update_tracks(moved_tracks, 100, 100)

    assert sum(heatmap.cell_visits.values()) == 2


def test_plan_event_contains_required_metadata():
    heatmap = make_heatmap()

    tracks = [
        {"track_id": 1, "bbox": [40, 40, 60, 50]},
    ]

    heatmap.update_tracks(tracks, 100, 100)

    event = heatmap.create_event("2026-12-07T12:00:00Z")

    assert event["camera_id"] == "wide"
    assert event["event_type"] == "heatmap"
    assert event["track_id"] is None
    assert event["timestamp"] == "2026-12-07T12:00:00Z"

    meta = event["meta"]

    assert meta["space"] == "plan"
    assert meta["plan_id"] == "restaurant_1"
    assert meta["grid_cell_m"] == 0.5
    assert meta["grid"] == [24, 16]
    assert meta["window_s"] == 60
    assert isinstance(meta["cells"], list)
    assert meta["invalid_projection_count"] == 0
    assert meta["out_of_bounds_count"] == 0


def test_plan_event_contains_only_nonzero_cells():
    heatmap = make_heatmap()

    event = heatmap.create_event(60)

    assert event["meta"]["cells"] == []


def test_plan_window_uses_elapsed_time_and_resets():
    heatmap = make_heatmap()

    tracks = [
        {"track_id": 1, "bbox": [40, 40, 60, 50]},
    ]

    heatmap.update_tracks(tracks, 100, 100)

    assert heatmap.process_window(0) is None
    assert heatmap.process_window(30) is None
    assert heatmap.process_window(59) is None

    event = heatmap.process_window(60)

    assert event is not None
    assert event["meta"]["window_s"] == 60
    assert event["timestamp"] == "1970-01-01T00:01:00Z"

    assert heatmap.cell_visits == {}
    assert heatmap.track_last_cell == {}
    assert heatmap.invalid_projection_count == 0
    assert heatmap.out_of_bounds_count == 0
    assert heatmap.window_start == 60


def test_compatible_cameras_can_share_same_plan_grid():
    snapshot_a = {
        "plan_id": "restaurant_1",
        "grid_cell_m": 0.5,
        "grid_shape": [16, 24],
        "window_s": 60,
    }

    snapshot_b = dict(snapshot_a)

    assert check_compatible(snapshot_a, snapshot_b) is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("plan_id", "restaurant_2"),
        ("grid_cell_m", 1.0),
        ("grid_shape", [24, 16]),
        ("window_s", 30),
    ],
)
def test_incompatible_camera_snapshots_are_rejected(field, value):
    snapshot_a = {
        "plan_id": "restaurant_1",
        "grid_cell_m": 0.5,
        "grid_shape": [16, 24],
        "window_s": 60,
    }

    snapshot_b = dict(snapshot_a)
    snapshot_b[field] = value

    assert check_compatible(snapshot_a, snapshot_b) is False


def test_compatibility_can_derive_grid_shape_from_plan_dimensions():
    snapshot_a = {
        "plan_id": "restaurant_1",
        "plan_size_m": [12.0, 8.0],
        "grid_cell_m": 0.5,
        "window_s": 60,
    }

    snapshot_b = dict(snapshot_a)

    assert check_compatible(snapshot_a, snapshot_b) is True


def test_missing_compatibility_information_is_rejected():
    snapshot_a = {
        "plan_id": "restaurant_1",
        "grid_cell_m": 0.5,
        "window_s": 60,
    }

    snapshot_b = dict(snapshot_a)

    assert check_compatible(snapshot_a, snapshot_b) is False
