"""Synthetic floor-plan calibration and plan-heatmap tests (no database)."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src" / "cv"))
sys.path.insert(0, str(ROOT / "src" / "backend"))

from app import Event  # noqa: E402
from src.backend import db  # noqa: E402
from src.cv.calibration import load_calibration
from src.cv.heatmap import HeatmapAggregator
from src.cv.synthetic_calibration import (
    SYNTHETIC_UNITS,
    SyntheticCalibration,
    SyntheticCalibrationError,
    build_synthetic_calibration,
    load_synthetic_calibration,
    load_synthetic_floor_plan,
    save_synthetic_calibration,
)

FIXTURE = ROOT / "config" / "synthetic_floor_plan.yaml"


def raw_fixture() -> dict:
    with FIXTURE.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def write_fixture(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "synthetic_fixture.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def wide_calibration(**kwargs) -> SyntheticCalibration:
    plan = load_synthetic_floor_plan(FIXTURE)
    return build_synthetic_calibration(
        plan,
        "wide",
        calibrated_at="2026-12-11T00:00:00+00:00",
        **kwargs,
    )


def test_fixture_loads_with_explicit_synthetic_units():
    plan = load_synthetic_floor_plan(FIXTURE)

    assert plan.raw["synthetic"] is True
    assert plan.raw["units"] == SYNTHETIC_UNITS
    assert "synthetic" in plan.disclaimer.lower()
    assert plan.size == (240.0, 160.0)
    assert plan.grid_cell == 5.0
    assert plan.cameras["wide"].image_size == (640, 360)
    assert plan.entrance["point_id"] == "main_entrance"
    assert {wall["wall_id"] for wall in plan.walls} >= {"north_wall", "south_wall"}


def test_fixture_table_ids_match_existing_restaurant_tables_contract():
    existing = json.loads((ROOT / "tables.json").read_text(encoding="utf-8"))
    plan = load_synthetic_floor_plan(FIXTURE)

    fixture_ids = [table["table_id"] for table in plan.tables]
    assert set(fixture_ids) == set(existing)
    assert len(fixture_ids) == len(set(fixture_ids))


def test_fixture_has_no_meter_named_dimension_fields():
    raw = raw_fixture()

    assert "plan_size_m" not in raw
    assert "grid_cell_m" not in raw
    assert raw["units"] == SYNTHETIC_UNITS


def test_known_reference_points_map_to_their_synthetic_plan_points():
    calibration = wide_calibration()
    plan = load_synthetic_floor_plan(FIXTURE)
    reference = plan.cameras["wide"].reference_points

    assert isinstance(calibration, SyntheticCalibration)
    assert calibration.units == SYNTHETIC_UNITS
    assert not hasattr(calibration, "plan_size_m")
    assert not hasattr(calibration, "grid_cell_m")

    for point in reference:
        projected = calibration.image_to_plan(point["image"])
        assert projected is not None
        assert projected == pytest.approx(tuple(point["plan"]), abs=1e-5)


def test_holdout_reference_round_trips_between_image_and_plan():
    calibration = wide_calibration()
    holdout = next(
        point
        for point in calibration.correspondences
        if point["role"] == "holdout"
    )

    plan_point = calibration.image_to_plan(holdout["image"])
    image_point = calibration.plan_to_image(plan_point)

    assert plan_point == pytest.approx(tuple(holdout["plan"]), abs=1e-5)
    assert image_point == pytest.approx(tuple(holdout["image"]), abs=1e-3)


def test_second_camera_uses_its_own_reference_points():
    plan = load_synthetic_floor_plan(FIXTURE)
    calibration = build_synthetic_calibration(
        plan,
        "entrance",
        calibrated_at="2026-12-11T00:00:00+00:00",
    )
    holdout = next(
        point
        for point in calibration.correspondences
        if point["role"] == "holdout"
    )

    assert calibration.camera_id == "entrance"
    assert calibration.image_size == (640, 480)
    assert calibration.image_to_plan(holdout["image"]) == pytest.approx(
        tuple(holdout["plan"]),
        abs=1e-5,
    )


def test_saved_calibration_round_trips_and_auto_dispatches(tmp_path):
    calibration = wide_calibration()
    path = tmp_path / "synthetic_wide.json"
    save_synthetic_calibration(calibration, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["synthetic"] is True
    assert payload["units"] == SYNTHETIC_UNITS
    assert "plan_size" in payload and "plan_size_m" not in payload
    assert "grid_cell" in payload and "grid_cell_m" not in payload
    assert "reprojection_error" in payload
    assert "reprojection_error_m" not in payload

    loaded = load_synthetic_calibration(path)
    auto = load_calibration(str(path))

    assert isinstance(loaded, SyntheticCalibration)
    assert isinstance(auto, SyntheticCalibration)
    assert auto.camera_id == calibration.camera_id
    assert auto.plan_id == calibration.plan_id
    assert auto.plan_size == calibration.plan_size
    assert auto.grid_cell == calibration.grid_cell
    assert auto.calibration_version.startswith("synthetic-")
    assert np.allclose(auto.H, calibration.H)
    assert np.allclose(auto.H_inv, calibration.H_inv)
    assert auto.reprojection_error["holdout_rmse"] == pytest.approx(
        calibration.reprojection_error["holdout_rmse"]
    )


def test_real_calibration_loader_still_works(tmp_path):
    from src.cv.calibration import Calibration, solve_homography, save_calibration

    src = [[0, 0], [100, 0], [100, 100], [0, 100]]
    dst = [[0, 0], [10, 0], [10, 10], [0, 10]]
    H = solve_homography(src, dst)
    real = Calibration(
        camera_id="wide",
        plan_id="real_plan",
        image_size=(100, 100),
        plan_size_m=(10.0, 10.0),
        grid_cell_m=0.5,
        plan_px_per_m=100.0,
        correspondences=[],
        H=H,
        H_inv=np.linalg.inv(H),
        reprojection_error_m={"fit_rmse": 0.0, "holdout_rmse": None},
        calibration_version="1.0",
        calibrated_at="2026-12-11T00:00:00+00:00",
    )
    path = tmp_path / "real.json"
    save_calibration(real, str(path))

    loaded = load_calibration(str(path))

    assert not hasattr(loaded, "synthetic")
    assert loaded.plan_size_m == (10.0, 10.0)


@pytest.mark.parametrize("units", ["m", "meters", "metre", "px"])
def test_reject_non_synthetic_units(tmp_path, units):
    data = raw_fixture()
    data["units"] = units
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="synthetic_u"):
        load_synthetic_floor_plan(path)


def test_reject_missing_synthetic_marker(tmp_path):
    data = raw_fixture()
    data["synthetic"] = False
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="synthetic: true"):
        load_synthetic_floor_plan(path)


def test_reject_meter_named_fields_in_calibration_json(tmp_path):
    calibration = wide_calibration()
    path = tmp_path / "synthetic_wide.json"
    save_synthetic_calibration(calibration, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["plan_size_m"] = [1.0, 1.0]
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SyntheticCalibrationError, match="metre-named"):
        load_synthetic_calibration(path)


def test_reject_insufficient_fit_points(tmp_path):
    data = raw_fixture()
    points = data["cameras"][0]["reference_points"]
    points[:] = [point for point in points if point["role"] != "fit"][:3] + [
        point for point in points if point["role"] == "fit"
    ][:3]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="four fit"):
        load_synthetic_floor_plan(path)


def test_reject_missing_holdout_point(tmp_path):
    data = raw_fixture()
    data["cameras"][0]["reference_points"] = [
        point
        for point in data["cameras"][0]["reference_points"]
        if point["role"] != "holdout"
    ]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="holdout"):
        load_synthetic_floor_plan(path)


def test_reject_duplicate_point_id(tmp_path):
    data = raw_fixture()
    data["cameras"][0]["reference_points"][1]["point_id"] = data["cameras"][0][
        "reference_points"
    ][0]["point_id"]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="duplicate point_id"):
        load_synthetic_floor_plan(path)


def test_reject_out_of_bounds_reference_point(tmp_path):
    data = raw_fixture()
    data["cameras"][0]["reference_points"][0]["plan"] = [999, 0]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="outside"):
        load_synthetic_floor_plan(path)


def test_reject_out_of_bounds_table_polygon(tmp_path):
    data = raw_fixture()
    data["tables"][0]["plan_polygon"][0] = [999, 20]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="outside"):
        load_synthetic_floor_plan(path)


def test_reject_duplicate_table_id(tmp_path):
    data = raw_fixture()
    data["tables"][1]["table_id"] = data["tables"][0]["table_id"]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="duplicate table_id"):
        load_synthetic_floor_plan(path)


def test_reject_invalid_wall(tmp_path):
    data = raw_fixture()
    data["walls"][0]["plan_polyline"] = [[0, 0]]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="two points"):
        load_synthetic_floor_plan(path)


def test_reject_out_of_bounds_entrance(tmp_path):
    data = raw_fixture()
    data["entrance"]["plan_point"] = [999, 0]
    path = write_fixture(tmp_path, data)

    with pytest.raises(SyntheticCalibrationError, match="entrance"):
        load_synthetic_floor_plan(path)


def test_build_rejects_unknown_camera():
    plan = load_synthetic_floor_plan(FIXTURE)

    with pytest.raises(SyntheticCalibrationError, match="not defined"):
        build_synthetic_calibration(plan, "camera_that_does_not_exist")


def test_build_rejects_non_synthetic_version_prefix():
    plan = load_synthetic_floor_plan(FIXTURE)

    with pytest.raises(SyntheticCalibrationError, match="synthetic-"):
        build_synthetic_calibration(
            plan,
            "wide",
            calibration_version="1.0-real-looking",
        )


def test_build_rejects_reprojection_error_above_threshold():
    plan = load_synthetic_floor_plan(FIXTURE)

    with pytest.raises(SyntheticCalibrationError, match="reprojection"):
        build_synthetic_calibration(
            plan,
            "wide",
            max_reprojection_error_units=1e-12,
        )


def test_tampered_homography_is_rejected(tmp_path):
    calibration = wide_calibration()
    path = tmp_path / "synthetic_wide.json"
    save_synthetic_calibration(calibration, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["H"][0][0] += 0.1
    payload["H_inv"] = np.linalg.inv(np.asarray(payload["H"])).tolist()
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SyntheticCalibrationError, match="does not match"):
        load_synthetic_calibration(path)


def test_tampered_stored_error_is_rejected(tmp_path):
    calibration = wide_calibration()
    path = tmp_path / "synthetic_wide.json"
    save_synthetic_calibration(calibration, path)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["reprojection_error"]["holdout_rmse"] = 999.0
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SyntheticCalibrationError, match="does not match"):
        load_synthetic_calibration(path)


def _table_track(calibration: SyntheticCalibration, plan_point, track_id=1):
    image_point = calibration.plan_to_image(plan_point)
    assert image_point is not None
    x, y = image_point
    return {
        "track_id": track_id,
        "bbox": [x - 10, y - 10, x + 10, y],
    }


def test_real_plan_heatmap_event_has_no_synthetic_labels():
    from src.cv.calibration import Calibration, solve_homography

    src = [[0, 0], [100, 0], [100, 100], [0, 100]]
    dst = [[0, 0], [10, 0], [10, 10], [0, 10]]
    H = solve_homography(src, dst)
    calibration = Calibration(
        camera_id="wide",
        plan_id="real_plan",
        image_size=(100, 100),
        plan_size_m=(10.0, 10.0),
        grid_cell_m=0.5,
        plan_px_per_m=10.0,
        correspondences=[],
        H=H,
        H_inv=np.linalg.inv(H),
        reprojection_error_m={"fit_rmse": 0.0, "holdout_rmse": None},
        calibration_version="1.0",
        calibrated_at="2026-12-11T00:00:00+00:00",
    )

    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
    )
    heatmap.update_tracks([{"track_id": 1, "bbox": [45, 60, 55, 80]}], 100, 100)
    event = heatmap.create_event("2026-12-11T12:00:00Z")

    assert event["meta"]["grid"] == [20, 20]
    assert event["meta"]["grid_cell_m"] == 0.5
    assert "units" not in event["meta"]
    assert "synthetic" not in event["meta"]


def test_plan_heatmap_generation_uses_synthetic_mapping():
    calibration = wide_calibration()
    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
        window_seconds=60,
    )

    tracks = [
        _table_track(calibration, (42.5, 37.5), 1),    # inside cell (8, 7)
        _table_track(calibration, (197.5, 112.5), 2),  # inside cell (39, 22)
    ]
    heatmap.update_tracks(tracks, *calibration.image_size)

    event = heatmap.create_event("2026-12-11T12:00:00Z")
    meta = event["meta"]

    assert event["camera_id"] == "wide"
    assert event["event_type"] == "heatmap"
    assert meta["space"] == "plan"
    assert meta["plan_id"] == "synthetic_demo_plan"
    assert meta["grid"] == [48, 32]
    assert meta["grid_shape"] == [32, 48]
    assert meta["grid_cell_m"] == 5.0  # legacy key; value is synthetic units
    assert meta["units"] == SYNTHETIC_UNITS
    assert meta["synthetic"] is True
    assert meta["calibration_version"].startswith("synthetic-")
    assert [8, 7, 1] in meta["cells"]
    assert [39, 22, 1] in meta["cells"]
    assert meta["dropped_invalid"] == 0
    assert meta["dropped_out_of_bounds"] == 0


def test_image_space_heatmap_contract_is_unchanged():
    heatmap = HeatmapAggregator(camera_id="wide", space="image")
    heatmap.update_tracks([{"track_id": 1, "bbox": [100, 50, 200, 250]}], 640, 360)

    event = heatmap.create_event("2026-12-11T12:00:00Z")
    meta = event["meta"]

    assert meta["space"] == "image"
    assert meta["grid"] == [32, 18]
    assert "units" not in meta
    assert "synthetic" not in meta
    assert "plan_id" not in meta
    assert "grid_cell_m" not in meta
    assert meta["cells"] == [[7, 12, 1]]
    assert Event(**event).event_type == "heatmap"


def test_synthetic_event_satisfies_backend_contract():
    calibration = wide_calibration()
    heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=calibration,
    )
    heatmap.update_tracks(
        [_table_track(calibration, (40.0, 35.0))],
        *calibration.image_size,
    )
    event = heatmap.create_event("2026-12-11T12:00:00Z")

    validated = Event(**event)
    grid_w, grid_h, cells = db._validate_heatmap(event["meta"])
    metadata = db._get_heatmap_metadata(event["meta"])

    assert validated.event_type == "heatmap"
    assert validated.meta["units"] == SYNTHETIC_UNITS
    assert (grid_w, grid_h) == (48, 32)
    assert cells == event["meta"]["cells"]
    assert metadata == {
        "space": "plan",
        "plan_slug": "synthetic_demo_plan",
        "grid_cell_m": 5.0,
        "calibration_version": "synthetic-synthetic_demo_plan-wide",
    }


def test_copy_helper_is_independent():
    # Guard the fixture-mutation tests against accidental shared state.
    first = copy.deepcopy(raw_fixture())
    second = raw_fixture()
    first["cameras"][0]["reference_points"][0]["plan"][0] = -1
    assert second["cameras"][0]["reference_points"][0]["plan"][0] == 0


def test_synthetic_seed_refuses_non_test_databases():
    from src.backend.seed_synthetic_floor_plan import _require_test_database

    for url in (
        "postgresql://user:pass@example.com:5432/production",
        "postgresql://user:pass@example.com:5432/dinesight",
        "postgresql://user:pass@example.com:5432/postgres",
    ):
        with pytest.raises(ValueError, match="dinesight_test"):
            _require_test_database(url)


def test_synthetic_seed_accepts_only_test_database_name():
    from src.backend.seed_synthetic_floor_plan import _require_test_database

    url = "postgresql://user:pass@127.0.0.1:55432/dinesight_test"
    assert _require_test_database(url) == url


def test_fixture_frame_size_matches_ai_generated_demo_video():
    cv2 = pytest.importorskip("cv2")
    video = ROOT / "cv3_demo" / "tables_demo.avi"
    if not video.is_file():
        pytest.skip("AI-generated demo video is not available")

    plan = load_synthetic_floor_plan(FIXTURE)
    capture = cv2.VideoCapture(str(video))
    try:
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        ok, frame = capture.read()
    finally:
        capture.release()

    assert ok is True
    assert frame is not None
    assert (frame.shape[1], frame.shape[0]) == plan.cameras["wide"].image_size
    assert (width, height) == plan.cameras["wide"].image_size

    calibration = build_synthetic_calibration(plan, "wide")

    # A pixel from a real AI-generated frame maps onto the fixture table polygon.
    table = plan.tables[0]
    normalized = table["image_polygon_normalized"][0]
    pixel = [normalized[0] * width, normalized[1] * height]
    projected = calibration.image_to_plan(pixel)
    assert projected == pytest.approx(tuple(table["plan_polygon"][0]), abs=1e-3)

    video_point = plan.cameras["wide"].reference_points[0]["image"]
    projected = calibration.image_to_plan(video_point)
    assert projected == pytest.approx((0.0, 0.0), abs=1e-5)
