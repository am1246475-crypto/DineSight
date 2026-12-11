
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np


@dataclass
class Calibration:
    camera_id: str
    plan_id: str
    image_size: Tuple[int, int]
    plan_size_m: Tuple[float, float]
    grid_cell_m: float
    plan_px_per_m: float
    correspondences: List[Dict[str, Any]]
    H: np.ndarray
    H_inv: np.ndarray
    reprojection_error_m: Dict[str, Optional[float]]
    calibration_version: str
    calibrated_at: str


def _normalize_points(points: np.ndarray):
    centroid = np.mean(points, axis=0)
    shifted = points - centroid

    mean_distance = np.mean(
        np.sqrt(np.sum(shifted ** 2, axis=1))
    )

    if mean_distance < 1e-10:
        raise ValueError("Degenerate point configuration")

    scale = np.sqrt(2.0) / mean_distance

    T = np.array([
        [scale, 0.0, -scale * centroid[0]],
        [0.0, scale, -scale * centroid[1]],
        [0.0, 0.0, 1.0]
    ])

    homogeneous = np.column_stack([
        points,
        np.ones(len(points))
    ])

    normalized = (T @ homogeneous.T).T

    return normalized[:, :2], T


def _validate_points(points, name: str) -> np.ndarray:
    try:
        array = np.asarray(points, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must contain numeric points") from exc

    if array.ndim != 2 or array.shape[1] != 2:
        raise ValueError(f"{name} must have shape (N, 2)")

    if len(array) < 4:
        raise ValueError("At least four point pairs are required")

    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} contains invalid coordinates")

    if len(np.unique(array, axis=0)) != len(array):
        raise ValueError(f"{name} contains duplicate points")

    centered = array - np.mean(array, axis=0)

    if np.linalg.matrix_rank(centered) < 2:
        raise ValueError(f"{name} points are collinear or degenerate")

    return array


def solve_homography(
    src_points: Sequence[Sequence[float]],
    dst_points: Sequence[Sequence[float]]
) -> np.ndarray:
    """Calculate a homography using normalized DLT and SVD."""

    src = _validate_points(src_points, "src_points")
    dst = _validate_points(dst_points, "dst_points")

    if len(src) != len(dst):
        raise ValueError("Source and destination point counts must match")

    src_norm, T_src = _normalize_points(src)
    dst_norm, T_dst = _normalize_points(dst)

    rows = []

    for (x, y), (u, v) in zip(src_norm, dst_norm):
        rows.append([
            -x, -y, -1, 0, 0, 0, u * x, u * y, u
        ])
        rows.append([
            0, 0, 0, -x, -y, -1, v * x, v * y, v
        ])

    A = np.asarray(rows, dtype=np.float64)

    _, singular_values, Vt = np.linalg.svd(
        A,
        full_matrices=True
    )

    if np.linalg.matrix_rank(A) < 8:
        raise ValueError("Correspondences are degenerate")
    
    if singular_values[-2] < 1e-12:
        raise ValueError("Homography solution is ill-conditioned")

    H_normalized = Vt[-1].reshape(3, 3)

    H = np.linalg.inv(T_dst) @ H_normalized @ T_src

    if not np.all(np.isfinite(H)):
        raise ValueError("Calculated homography is invalid")

    if abs(H[2, 2]) > 1e-12:
        H = H / H[2, 2]
    else:
        norm = np.linalg.norm(H)
        if norm < 1e-12:
            raise ValueError("Homography matrix is invalid")
        H = H / norm

    if np.linalg.matrix_rank(H) < 3:
        raise ValueError("Homography matrix is singular")

    return H


def apply_homography(
    H: np.ndarray,
    point: Sequence[float]
) -> Optional[Tuple[float, float]]:
    """Project one camera point into floor-plan coordinates."""

    matrix = np.asarray(H, dtype=np.float64)

    if matrix.shape != (3, 3):
        raise ValueError("Homography must have shape (3, 3)")

    coordinates = np.asarray(point, dtype=np.float64)

    if coordinates.shape != (2,) or not np.all(np.isfinite(coordinates)):
        raise ValueError("Point must contain two valid coordinates")

    if not np.all(np.isfinite(matrix)):
        raise ValueError("Homography contains invalid values")

    x, y = coordinates
    projected = matrix @ np.array([x, y, 1.0])

    denominator = projected[2]

    if abs(denominator) < 1e-10:
        return None

    result_x = projected[0] / denominator
    result_y = projected[1] / denominator

    if not np.isfinite(result_x) or not np.isfinite(result_y):
        return None

    return float(result_x), float(result_y)

def calculate_reprojection_errors(
    H: np.ndarray,
    src_points: Sequence[Sequence[float]],
    dst_points: Sequence[Sequence[float]],
    roles: Sequence[str]
) -> Dict[str, Optional[float]]:
    """
    Calculate reprojection RMSE in meters.

    roles:
        "fit"     -> points used to calculate H
        "holdout" -> points reserved for validation
    """

    src = np.asarray(src_points, dtype=np.float64)
    dst = np.asarray(dst_points, dtype=np.float64)

    if src.ndim != 2 or src.shape[1] != 2:
        raise ValueError("src_points must have shape (N, 2)")

    if dst.ndim != 2 or dst.shape[1] != 2:
        raise ValueError("dst_points must have shape (N, 2)")

    if len(src) != len(dst) or len(src) != len(roles):
        raise ValueError("Points and roles must have matching lengths")

    if not np.all(np.isfinite(src)) or not np.all(np.isfinite(dst)):
        raise ValueError("Points contain invalid coordinates")

    errors = {
        "fit": [],
        "holdout": []
    }

    for source, target, role in zip(src, dst, roles):
        if role not in ("fit", "holdout"):
            raise ValueError(f"Invalid point role: {role}")

        projected = apply_homography(H, source)

        if projected is None:
            raise ValueError("Invalid homography projection")

        distance = np.linalg.norm(
            np.asarray(projected) - target
        )

        errors[role].append(float(distance))

    fit_rmse = None
    holdout_rmse = None

    if errors["fit"]:
        fit_rmse = float(
            np.sqrt(np.mean(np.square(errors["fit"])))
        )

    if errors["holdout"]:
        holdout_rmse = float(
            np.sqrt(np.mean(np.square(errors["holdout"])))
        )

    return {
        "fit_rmse": fit_rmse,
        "holdout_rmse": holdout_rmse
    }


def validate_reprojection_error(
    reprojection_error_m: Dict[str, Optional[float]],
    max_error_m: float = 0.15
) -> bool:
    """
    Validate calibration using holdout RMSE when available.
    Otherwise, use fit RMSE.
    """

    if max_error_m <= 0:
        raise ValueError("max_error_m must be greater than zero")

    holdout_error = reprojection_error_m.get("holdout_rmse")
    fit_error = reprojection_error_m.get("fit_rmse")

    validation_error = (
        holdout_error
        if holdout_error is not None
        else fit_error
    )

    if validation_error is None:
        raise ValueError("No reprojection error available")

    if not np.isfinite(validation_error):
        raise ValueError("Reprojection error is invalid")

    if validation_error > max_error_m:
        raise ValueError(
            f"Calibration error {validation_error:.4f}m "
            f"exceeds allowed threshold {max_error_m:.4f}m"
        )

    return True

import json
from pathlib import Path
from datetime import datetime, timezone


def save_calibration(calibration: Calibration, path: str) -> None:
    """Save calibration data to a JSON file."""

    H = np.asarray(calibration.H, dtype=np.float64)
    H_inv = np.asarray(calibration.H_inv, dtype=np.float64)

    if H.shape != (3, 3) or H_inv.shape != (3, 3):
        raise ValueError("H and H_inv must have shape (3, 3)")

    if not np.all(np.isfinite(H)) or not np.all(np.isfinite(H_inv)):
        raise ValueError("H and H_inv must contain finite values")

    data = {
        "schema_version": 1,
        "camera_id": calibration.camera_id,
        "plan_id": calibration.plan_id,
        "calibration_version": calibration.calibration_version,
        "calibrated_at": calibration.calibrated_at,
        "image_size": list(calibration.image_size),
        "plan_size_m": list(calibration.plan_size_m),
        "plan_px_per_m": calibration.plan_px_per_m,
        "grid_cell_m": calibration.grid_cell_m,
        "correspondences": calibration.correspondences,
        "H": H.tolist(),
        "H_inv": H_inv.tolist(),
        "reprojection_error_m": calibration.reprojection_error_m
    }

    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)


def load_calibration(path: str) -> Any:
    """Load and validate a calibration JSON file.

    Real-world calibrations use the metre-based schema below. If the file is
    marked ``synthetic: true`` it is delegated to
    :mod:`src.cv.synthetic_calibration` and returned as a
    ``SyntheticCalibration`` (synthetic units, never metres).
    """

    input_path = Path(path)

    with input_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Calibration JSON must contain an object")

    if data.get("synthetic") is True:
        try:
            from .synthetic_calibration import (
                load_synthetic_calibration_payload,
            )
        except ImportError:  # direct import from src/cv
            from synthetic_calibration import (  # type: ignore
                load_synthetic_calibration_payload,
            )

        return load_synthetic_calibration_payload(data, input_path)

    required_fields = [
        "schema_version",
        "camera_id",
        "plan_id",
        "image_size",
        "plan_size_m",
        "plan_px_per_m",
        "grid_cell_m",
        "correspondences",
        "H",
        "H_inv",
        "reprojection_error_m",
        "calibration_version",
        "calibrated_at"
    ]

    for field in required_fields:
        if field not in data:
            raise ValueError(f"Missing calibration field: {field}")

    if data["schema_version"] != 1:
        raise ValueError("Unsupported calibration schema version")

    if not isinstance(data["camera_id"], str) or not data["camera_id"].strip():
        raise ValueError("Invalid camera_id")

    if not isinstance(data["plan_id"], str) or not data["plan_id"].strip():
        raise ValueError("Invalid plan_id")

    image_size = data["image_size"]
    plan_size_m = data["plan_size_m"]

    if (
        not isinstance(image_size, list)
        or len(image_size) != 2
        or any(type(v) is not int or v <= 0 for v in image_size)
    ):
        raise ValueError("image_size must contain two positive integers")

    if (
        not isinstance(plan_size_m, list)
        or len(plan_size_m) != 2
        or any(
            not isinstance(v, (int, float))
            or isinstance(v, bool)
            or not np.isfinite(v)
            or v <= 0
            for v in plan_size_m
        )
    ):
        raise ValueError("plan_size_m must contain two positive numbers")

    grid_cell_m = data["grid_cell_m"]
    plan_px_per_m = data["plan_px_per_m"]

    for name, value in [
        ("grid_cell_m", grid_cell_m),
        ("plan_px_per_m", plan_px_per_m)
    ]:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not np.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"{name} must be a positive finite number")

    H = np.asarray(data["H"], dtype=np.float64)
    H_inv = np.asarray(data["H_inv"], dtype=np.float64)

    if H.shape != (3, 3) or H_inv.shape != (3, 3):
        raise ValueError("H and H_inv must have shape (3, 3)")

    if not np.all(np.isfinite(H)) or not np.all(np.isfinite(H_inv)):
        raise ValueError("H and H_inv must contain finite values")

    if np.linalg.matrix_rank(H) < 3 or np.linalg.matrix_rank(H_inv) < 3:
        raise ValueError("H and H_inv must be invertible")

    if not np.allclose(H @ H_inv, np.eye(3), atol=1e-5):
        raise ValueError("H_inv is not the inverse of H")

    correspondences = data["correspondences"]
    if not isinstance(correspondences, list):
        raise ValueError("correspondences must be a list")

    errors = data["reprojection_error_m"]
    if not isinstance(errors, dict):
        raise ValueError("reprojection_error_m must be an object")

    for key in ("fit_rmse", "holdout_rmse"):
        value = errors.get(key)
        if value is not None and (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not np.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"Invalid {key}")

    calibration = Calibration(
        camera_id=data["camera_id"],
        plan_id=data["plan_id"],
        image_size=tuple(image_size),
        plan_size_m=tuple(float(v) for v in plan_size_m),
        grid_cell_m=float(grid_cell_m),
        plan_px_per_m=float(plan_px_per_m),
        correspondences=correspondences,
        H=H,
        H_inv=H_inv,
        reprojection_error_m=errors,
        calibration_version=str(data["calibration_version"]),
        calibrated_at=str(data["calibrated_at"])
    )

    return calibration
