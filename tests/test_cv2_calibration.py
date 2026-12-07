
import json

import numpy as np
import pytest

from src.cv.calibration import (
    Calibration,
    solve_homography,
    apply_homography,
    calculate_reprojection_errors,
    validate_reprojection_error,
    save_calibration,
    load_calibration,
)


# Known transformation: camera coordinates -> meters
SRC = [
    [0, 0],
    [100, 0],
    [100, 100],
    [0, 100],
    [50, 50],
]

DST = [
    [0, 0],
    [10, 0],
    [10, 10],
    [0, 10],
    [5, 5],
]


def test_solve_homography_projects_points_correctly():
    H = solve_homography(SRC, DST)

    result = apply_homography(H, [50, 50])

    assert result is not None
    assert np.allclose(result, [5, 5], atol=1e-6)


def test_solve_homography_rejects_less_than_four_points():
    with pytest.raises(ValueError):
        solve_homography(
            [[0, 0], [100, 0], [100, 100]],
            [[0, 0], [10, 0], [10, 10]],
        )


def test_solve_homography_rejects_collinear_points():
    points = [
        [0, 0],
        [10, 10],
        [20, 20],
        [30, 30],
    ]

    with pytest.raises(ValueError):
        solve_homography(points, points)


def test_solve_homography_rejects_duplicate_points():
    src = [
        [0, 0],
        [100, 0],
        [100, 100],
        [0, 0],
    ]

    dst = [
        [0, 0],
        [10, 0],
        [10, 10],
        [0, 0],
    ]

    with pytest.raises(ValueError):
        solve_homography(src, dst)


def test_solve_homography_rejects_mismatched_point_counts():
    with pytest.raises(ValueError):
        solve_homography(
            SRC,
            DST[:4],
        )


def test_apply_homography_returns_none_for_zero_denominator():
    H = np.array([
        [1, 0, 0],
        [0, 1, 0],
        [1, 0, 0],
    ], dtype=float)

    result = apply_homography(H, [0, 5])

    assert result is None


def test_apply_homography_rejects_invalid_input():
    H = np.eye(3)

    with pytest.raises(ValueError):
        apply_homography(H, [1, 2, 3])

    with pytest.raises(ValueError):
        apply_homography(H, [float("nan"), 2])


def test_calculate_fit_and_holdout_errors():
    H = solve_homography(SRC, DST)

    errors = calculate_reprojection_errors(
        H,
        SRC,
        DST,
        ["fit", "fit", "fit", "fit", "holdout"],
    )

    assert errors["fit_rmse"] == pytest.approx(0, abs=1e-6)
    assert errors["holdout_rmse"] == pytest.approx(0, abs=1e-6)


def test_validation_prefers_holdout_error():
    errors = {
        "fit_rmse": 0.01,
        "holdout_rmse": 0.20,
    }

    with pytest.raises(ValueError):
        validate_reprojection_error(errors, max_error_m=0.15)


def test_validation_uses_fit_when_holdout_is_missing():
    errors = {
        "fit_rmse": 0.05,
        "holdout_rmse": None,
    }

    assert validate_reprojection_error(errors, 0.15) is True


def test_validation_rejects_error_above_threshold():
    errors = {
        "fit_rmse": 0.20,
        "holdout_rmse": None,
    }

    with pytest.raises(ValueError):
        validate_reprojection_error(errors, 0.15)


def test_save_and_load_calibration(tmp_path):
    H = solve_homography(SRC, DST)
    H_inv = np.linalg.inv(H)

    calibration = Calibration(
        camera_id="wide",
        plan_id="restaurant_1",
        image_size=(640, 480),
        plan_size_m=(12.0, 8.0),
        grid_cell_m=0.5,
        plan_px_per_m=100.0,
        correspondences=[
            {
                "image": source,
                "plan_m": target,
                "role": "fit",
            }
            for source, target in zip(SRC, DST)
        ],
        H=H,
        H_inv=H_inv,
        reprojection_error_m={
            "fit_rmse": 0.0,
            "holdout_rmse": 0.0,
        },
        calibration_version="1.0",
        calibrated_at="2026-12-07T12:00:00Z",
    )

    path = tmp_path / "calibration.json"

    save_calibration(calibration, str(path))
    loaded = load_calibration(str(path))

    assert loaded.camera_id == "wide"
    assert loaded.plan_id == "restaurant_1"
    assert loaded.image_size == (640, 480)
    assert loaded.plan_size_m == (12.0, 8.0)
    assert loaded.grid_cell_m == 0.5
    assert np.allclose(loaded.H, H)
    assert np.allclose(loaded.H_inv, H_inv)


def test_load_calibration_rejects_unsupported_schema(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text(
        json.dumps({"schema_version": 99}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_calibration(str(path))


def test_load_calibration_rejects_missing_fields(tmp_path):
    path = tmp_path / "missing.json"
    path.write_text(
        json.dumps({"schema_version": 1}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        load_calibration(str(path))
