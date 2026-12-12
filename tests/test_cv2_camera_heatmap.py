from types import SimpleNamespace

import numpy as np
import pytest

from src.cv.heatmap import (
    CameraViewDensityHeatmap,
    HeatmapAggregator,
    check_compatible,
)


def make_camera_heatmap(**kwargs):
    defaults = dict(
        sigma=14.0,
        footpoint_radius=28,
        opacity=0.55,
        decay_per_second=0.0,
        min_confidence=0.35,
        blur_sigma=10.0,
        colormap="jet",
    )
    defaults.update(kwargs)
    return CameraViewDensityHeatmap(**defaults)


def track(bbox, conf=0.9, track_id=1):
    return {"track_id": track_id, "bbox": bbox, "conf": conf}


def plan_calibration():
    return SimpleNamespace(
        camera_id="wide",
        plan_id="restaurant_1",
        image_size=(100, 100),
        plan_size_m=(12.0, 8.0),
        grid_cell_m=0.5,
        H=np.array(
            [
                [0.12, 0.0, 0.0],
                [0.0, 0.08, 0.0],
                [0.0, 0.0, 1.0],
            ]
        ),
    )


def test_footpoint_uses_bottom_center_of_bbox():
    heatmap = make_camera_heatmap(blur_sigma=0.0)

    heatmap.update_tracks([track([100, 50, 200, 250])], 640, 360, timestamp=0.0)

    density = heatmap.density
    assert density is not None
    peak_y, peak_x = np.unravel_index(np.argmax(density), density.shape)
    assert abs(int(peak_x) - 150) <= 1
    assert abs(int(peak_y) - 250) <= 1
    assert heatmap.samples == 1


def test_accumulation_increases_density_at_footpoint():
    heatmap = make_camera_heatmap(blur_sigma=0.0)
    bbox = [100, 50, 200, 250]

    heatmap.update_tracks([track(bbox)], 640, 360, timestamp=0.0)
    first = float(heatmap.density[250, 150])

    heatmap.update_tracks([track(bbox)], 640, 360, timestamp=0.0)
    second = float(heatmap.density[250, 150])

    assert first > 0
    assert second > first
    assert second == pytest.approx(first * 2.0, rel=1e-5)


def test_time_decay_reduces_accumulated_density():
    heatmap = make_camera_heatmap(blur_sigma=0.0, decay_per_second=0.5)

    heatmap.update_tracks([track([100, 50, 200, 250])], 640, 360, timestamp=0.0)
    before = float(heatmap.density[250, 150])

    heatmap.update_tracks([], 640, 360, timestamp=1.0)
    after = float(heatmap.density[250, 150])

    assert before > 0
    assert after == pytest.approx(before * np.exp(-0.5), rel=1e-5)


def test_stationary_detection_reaches_bounded_equilibrium():
    heatmap = make_camera_heatmap(blur_sigma=0.0, decay_per_second=0.02)
    bbox = [100, 50, 200, 250]

    for second in range(200):
        heatmap.update_tracks([track(bbox)], 640, 360, timestamp=float(second))
    at_200 = float(heatmap.density[250, 150])

    for second in range(200, 300):
        heatmap.update_tracks([track(bbox)], 640, 360, timestamp=float(second))
    at_300 = float(heatmap.density[250, 150])

    # Decay balances the per-frame stamp instead of growing without bound.
    assert at_300 == pytest.approx(at_200, rel=0.05)


def test_density_is_smooth_not_blocky():
    heatmap = make_camera_heatmap(blur_sigma=10.0, footpoint_radius=28)

    heatmap.update_tracks([track([280, 140, 360, 260])], 640, 360, timestamp=0.0)
    normalized = heatmap.normalized_density()

    assert normalized.dtype == np.float32
    assert normalized.min() >= 0.0
    assert normalized.max() <= 1.0
    # Soft saturation: hot pixels approach one without a flat clipped plateau.
    assert 0.5 < normalized.max() < 1.0

    positive = normalized[normalized > 0]
    # A hard grid or nearest-neighbour resize produces very few levels.
    assert np.unique(np.round(positive, 3)).size > 20

    # Neighbouring pixels stay close, which is the opposite of block edges.
    vertical = np.abs(np.diff(normalized, axis=0)).max()
    horizontal = np.abs(np.diff(normalized, axis=1)).max()
    assert vertical < 0.2
    assert horizontal < 0.2

    peak_y, peak_x = np.unravel_index(
        np.argmax(heatmap.density), heatmap.density.shape
    )
    assert abs(int(peak_x) - 320) <= 2
    assert abs(int(peak_y) - 260) <= 2


def test_alpha_blending_uses_configured_opacity():
    heatmap = make_camera_heatmap(opacity=0.4, blur_sigma=4.0)

    heatmap.update_tracks([track([280, 140, 360, 260])], 640, 360, timestamp=0.0)
    frame = np.full((360, 640, 3), 255, dtype=np.uint8)

    normalized = heatmap.normalized_density()
    heat_color = heatmap.colorized(normalized)
    assert normalized.max() > 0

    heatmap.apply(frame)

    alpha = (0.4 * normalized)[..., None]
    expected = np.clip(
        255.0 * (1.0 - alpha) + heat_color.astype(np.float32) * alpha,
        0,
        255,
    ).astype(np.uint8)

    changed = normalized > 0
    assert changed.any()
    np.testing.assert_allclose(frame[changed], expected[changed], atol=1)


def test_empty_density_leaves_frame_untouched():
    heatmap = make_camera_heatmap()
    frame = np.full((40, 60, 3), 17, dtype=np.uint8)
    original = frame.copy()

    result = heatmap.apply(frame)

    np.testing.assert_array_equal(result, original)


def test_render_returns_copy_and_keeps_input():
    heatmap = make_camera_heatmap()
    heatmap.update_tracks([track([280, 140, 360, 260])], 640, 360, timestamp=0.0)

    frame = np.full((360, 640, 3), 200, dtype=np.uint8)
    original = frame.copy()

    rendered = heatmap.render(frame)

    np.testing.assert_array_equal(frame, original)
    assert rendered.shape == frame.shape
    assert not np.array_equal(rendered, frame)


def test_confidence_filtering_skips_low_confidence_tracks():
    heatmap = make_camera_heatmap(min_confidence=0.35)

    heatmap.update_tracks(
        [track([100, 50, 200, 250], conf=0.2)], 640, 360, timestamp=0.0
    )

    assert heatmap.samples == 0
    assert heatmap.skipped_low_confidence == 1
    assert float(heatmap.density.max()) == 0.0

    # Missing confidence is treated as fully confident, matching tracker output.
    heatmap.update_tracks([{"track_id": 2, "bbox": [100, 50, 200, 250]}], 640, 360)
    assert heatmap.samples == 1


def test_invalid_bbox_is_counted_and_ignored():
    heatmap = make_camera_heatmap()

    heatmap.update_tracks(
        [{"track_id": 1, "bbox": [1, 2, 3], "conf": 0.9}], 640, 360
    )
    heatmap.update_tracks(
        [{"track_id": 2, "bbox": [10, 20, 30, 40], "conf": "bad"}], 640, 360
    )

    assert heatmap.samples == 0
    assert heatmap.skipped_invalid == 2


def test_resolution_change_resets_coordinate_space():
    heatmap = make_camera_heatmap()
    heatmap.update_tracks([track([10, 10, 50, 90])], 640, 360, timestamp=0.0)
    assert heatmap.shape == (360, 640)
    assert heatmap.samples == 1

    heatmap.update_tracks([], 320, 180, timestamp=1.0)

    assert heatmap.shape == (180, 320)
    assert heatmap.samples == 0
    assert heatmap.density.shape == (180, 320)


def test_plan_heatmap_contract_is_unchanged():
    plan = HeatmapAggregator(
        camera_id="wide", space="plan", calibration=plan_calibration()
    )
    camera = make_camera_heatmap()

    tracks = [track([10, 10, 50, 90])]
    plan.update_tracks(tracks, 100, 100)
    camera.update_tracks(tracks, 100, 100, timestamp=0.0)

    event = plan.create_event(60)

    assert plan.grid_width == 24
    assert plan.grid_height == 16
    assert event["meta"]["grid"] == [24, 16]
    assert event["meta"]["grid_shape"] == [16, 24]
    assert event["meta"]["space"] == "plan"
    assert plan.cell_visits
    assert camera.samples == 1

    # Camera-view density never mutates the plan aggregator.
    assert event["meta"]["cells"] == [
        [cell_x, cell_y, visits]
        for (cell_x, cell_y), visits in sorted(plan.cell_visits.items())
    ]


def test_plan_snapshots_still_compare_after_camera_heatmap_use():
    plan = HeatmapAggregator(
        camera_id="wide", space="plan", calibration=plan_calibration()
    )
    camera = make_camera_heatmap()
    camera.update_tracks([track([10, 10, 50, 90])], 100, 100, timestamp=0.0)

    first = plan.create_event(60)
    second = plan.create_event(120)

    assert check_compatible(first["meta"], second["meta"])


def test_unknown_colormap_is_rejected():
    with pytest.raises(ValueError):
        CameraViewDensityHeatmap(colormap="not-a-colormap")


def test_invalid_parameters_are_rejected():
    with pytest.raises(ValueError):
        CameraViewDensityHeatmap(sigma=0)
    with pytest.raises(ValueError):
        CameraViewDensityHeatmap(footpoint_radius=0)
    with pytest.raises(ValueError):
        CameraViewDensityHeatmap(opacity=1.5)
    with pytest.raises(ValueError):
        CameraViewDensityHeatmap(decay_per_second=-1)
