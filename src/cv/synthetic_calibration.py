"""Synthetic (non-real) floor-plan calibration support.

This module is intentionally separate from the real-world calibration path in
``calibration.py``. It exists so the plan-space heatmap pipeline can be tested
without a measured floor plan or a physically calibrated camera.

All coordinates are in abstract **synthetic units** (``synthetic_u``). They are
never metres, even when a legacy backend field is named ``grid_cell_m``.

The homography maths is reused from :mod:`src.cv.calibration`; only the schema,
validation and explicit synthetic labelling are new.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import yaml

try:  # package import (src.cv.synthetic_calibration)
    from .calibration import (
        apply_homography,
        calculate_reprojection_errors,
        solve_homography,
        validate_reprojection_error,
    )
except ImportError:  # direct import when running from src/cv
    from calibration import (  # type: ignore
        apply_homography,
        calculate_reprojection_errors,
        solve_homography,
        validate_reprojection_error,
    )


SYNTHETIC_UNITS = "synthetic_u"
SYNTHETIC_CALIBRATION_PREFIX = "synthetic-"
SCHEMA_VERSION = 1
DEFAULT_MAX_REPROJECTION_ERROR_UNITS = 0.5

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_METER_FIELDS = ("plan_size_m", "grid_cell_m", "reprojection_error_m")


class SyntheticCalibrationError(ValueError):
    """Raised when a synthetic fixture or calibration is invalid."""


@dataclass(frozen=True)
class SyntheticCamera:
    camera_id: str
    image_size: Tuple[int, int]
    reference_points: List[Dict[str, Any]]


@dataclass(frozen=True)
class SyntheticFloorPlan:
    path: Path
    plan_id: str
    name: str
    size: Tuple[float, float]
    grid_cell: float
    max_reprojection_error_units: float
    table_camera_id: str
    cameras: Dict[str, SyntheticCamera]
    tables: List[Dict[str, Any]]
    entrance: Dict[str, Any]
    walls: List[Dict[str, Any]]
    disclaimer: str
    raw: Dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class SyntheticCalibration:
    """Homography from camera pixels to synthetic floor-plan units.

    The object deliberately has no ``*_m`` attributes. ``plan_size`` and
    ``grid_cell`` are expressed in :data:`SYNTHETIC_UNITS`.
    """

    camera_id: str
    plan_id: str
    image_size: Tuple[int, int]
    plan_size: Tuple[float, float]
    grid_cell: float
    correspondences: List[Dict[str, Any]]
    H: np.ndarray
    H_inv: np.ndarray
    reprojection_error: Dict[str, Optional[float]]
    calibration_version: str
    calibrated_at: str
    max_reprojection_error_units: float
    fixture: Optional[str] = None
    units: str = SYNTHETIC_UNITS
    synthetic: bool = True

    def image_to_plan(self, point: Sequence[float]) -> Optional[Tuple[float, float]]:
        """Project a camera pixel into synthetic floor-plan coordinates."""
        return apply_homography(self.H, point)

    def plan_to_image(self, point: Sequence[float]) -> Optional[Tuple[float, float]]:
        """Project synthetic floor-plan coordinates into camera pixels."""
        return apply_homography(self.H_inv, point)


def _fail(message: str) -> None:
    raise SyntheticCalibrationError(message)


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(f"{name} must be an object")
    return value


def _sequence(value: Any, name: str) -> Sequence[Any]:
    if not isinstance(value, (list, tuple)):
        _fail(f"{name} must be a list")
    return value


def _number(value: Any, name: str, *, positive: bool = False) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not np.isfinite(value)
    ):
        _fail(f"{name} must be a finite number")
    number = float(value)
    if positive and number <= 0:
        _fail(f"{name} must be greater than zero")
    return number


def _int_pair(value: Any, name: str) -> Tuple[int, int]:
    pair = _sequence(value, name)
    if len(pair) != 2 or any(type(v) is not int or v <= 0 for v in pair):
        _fail(f"{name} must contain two positive integers")
    return int(pair[0]), int(pair[1])


def _float_pair(value: Any, name: str) -> Tuple[float, float]:
    pair = _sequence(value, name)
    if len(pair) != 2:
        _fail(f"{name} must contain two numbers")
    return (
        _number(pair[0], f"{name}[0]", positive=True),
        _number(pair[1], f"{name}[1]", positive=True),
    )


def _point(value: Any, name: str) -> Tuple[float, float]:
    pair = _sequence(value, name)
    if len(pair) != 2:
        _fail(f"{name} must contain two numbers")
    return _number(pair[0], f"{name}[0]"), _number(pair[1], f"{name}[1]")


def _in_bounds(
    point: Tuple[float, float],
    size: Tuple[float, float],
    name: str,
) -> None:
    width, height = size
    x, y = point
    if not (0.0 <= x <= width and 0.0 <= y <= height):
        _fail(f"{name} {list(point)} is outside 0..{width} x 0..{height}")


def _normalized_point(value: Any, name: str) -> Tuple[float, float]:
    point = _point(value, name)
    if not (0.0 <= point[0] <= 1.0 and 0.0 <= point[1] <= 1.0):
        _fail(f"{name} must be normalized to 0..1")
    return point


def _reference_points(
    raw: Any,
    camera_id: str,
    image_size: Tuple[int, int],
    plan_size: Tuple[float, float],
) -> List[Dict[str, Any]]:
    entries = _sequence(raw, f"camera {camera_id}.reference_points")
    if not entries:
        _fail(f"camera {camera_id} needs at least one reference point")

    points: List[Dict[str, Any]] = []
    seen_ids = set()
    fit_count = 0
    holdout_count = 0

    for index, entry in enumerate(entries):
        item = _mapping(entry, f"camera {camera_id} reference point #{index}")
        point_id = item.get("point_id")
        if not isinstance(point_id, str) or not _ID_RE.match(point_id):
            _fail(f"camera {camera_id} has an invalid point_id")
        if point_id in seen_ids:
            _fail(f"camera {camera_id} has duplicate point_id {point_id!r}")
        seen_ids.add(point_id)

        role = item.get("role")
        if role not in ("fit", "holdout"):
            _fail(f"camera {camera_id} point {point_id} role must be fit/holdout")
        if role == "fit":
            fit_count += 1
        else:
            holdout_count += 1

        image = _point(item.get("image"), f"camera {camera_id} point {point_id}.image")
        plan = _point(item.get("plan"), f"camera {camera_id} point {point_id}.plan")
        _in_bounds(image, (float(image_size[0]), float(image_size[1])),
                   f"camera {camera_id} point {point_id} image")
        _in_bounds(plan, plan_size,
                   f"camera {camera_id} point {point_id} plan")

        points.append(
            {
                "point_id": point_id,
                "image": [image[0], image[1]],
                "plan": [plan[0], plan[1]],
                "role": role,
            }
        )

    if fit_count < 4:
        _fail(f"camera {camera_id} needs at least four fit reference points")
    if holdout_count < 1:
        _fail(f"camera {camera_id} needs at least one holdout reference point")

    return points


def _tables(raw: Any, plan_size: Tuple[float, float]) -> List[Dict[str, Any]]:
    entries = _sequence(raw, "tables")
    if not entries:
        _fail("tables must not be empty")

    tables: List[Dict[str, Any]] = []
    seen_ids = set()

    for index, entry in enumerate(entries):
        item = _mapping(entry, f"table #{index}")
        table_id = item.get("table_id")
        if not isinstance(table_id, str) or not _ID_RE.match(table_id):
            _fail(f"table #{index} has an invalid table_id")
        if table_id in seen_ids:
            _fail(f"duplicate table_id {table_id!r}")
        seen_ids.add(table_id)

        seats = item.get("seats")
        if type(seats) is not int or seats <= 0:
            _fail(f"table {table_id} seats must be a positive integer")

        zone = item.get("zone")
        if zone is not None and not isinstance(zone, str):
            _fail(f"table {table_id} zone must be a string")

        polygon_raw = _sequence(item.get("plan_polygon"), f"table {table_id}.plan_polygon")
        if len(polygon_raw) < 3:
            _fail(f"table {table_id}.plan_polygon needs at least three points")
        polygon = [
            _point(point, f"table {table_id}.plan_polygon[{i}]")
            for i, point in enumerate(polygon_raw)
        ]
        for i, point in enumerate(polygon):
            _in_bounds(point, plan_size, f"table {table_id}.plan_polygon[{i}]")

        image_polygon = None
        if "image_polygon_normalized" in item:
            image_polygon_raw = _sequence(
                item["image_polygon_normalized"],
                f"table {table_id}.image_polygon_normalized",
            )
            if len(image_polygon_raw) != len(polygon):
                _fail(
                    f"table {table_id}.image_polygon_normalized must have "
                    "the same number of points as plan_polygon"
                )
            image_polygon = [
                _normalized_point(
                    point,
                    f"table {table_id}.image_polygon_normalized[{i}]",
                )
                for i, point in enumerate(image_polygon_raw)
            ]

        tables.append(
            {
                "table_id": table_id,
                "seats": seats,
                "zone": zone,
                "plan_polygon": [list(point) for point in polygon],
                "image_polygon_normalized": (
                    [list(point) for point in image_polygon]
                    if image_polygon is not None
                    else None
                ),
            }
        )

    return tables


def _entrance(raw: Any, plan_size: Tuple[float, float]) -> Dict[str, Any]:
    item = _mapping(raw, "entrance")
    point_id = item.get("point_id")
    if not isinstance(point_id, str) or not _ID_RE.match(point_id):
        _fail("entrance.point_id is invalid")
    point = _point(item.get("plan_point"), "entrance.plan_point")
    _in_bounds(point, plan_size, "entrance.plan_point")

    result: Dict[str, Any] = {
        "point_id": point_id,
        "plan_point": list(point),
    }
    if "width" in item:
        result["width"] = _number(item["width"], "entrance.width", positive=True)
    return result


def _walls(raw: Any, plan_size: Tuple[float, float]) -> List[Dict[str, Any]]:
    entries = _sequence(raw, "walls")
    if not entries:
        _fail("walls must not be empty")

    walls: List[Dict[str, Any]] = []
    seen_ids = set()

    for index, entry in enumerate(entries):
        item = _mapping(entry, f"wall #{index}")
        wall_id = item.get("wall_id")
        if not isinstance(wall_id, str) or not _ID_RE.match(wall_id):
            _fail(f"wall #{index} has an invalid wall_id")
        if wall_id in seen_ids:
            _fail(f"duplicate wall_id {wall_id!r}")
        seen_ids.add(wall_id)

        line_raw = _sequence(item.get("plan_polyline"), f"wall {wall_id}.plan_polyline")
        if len(line_raw) < 2:
            _fail(f"wall {wall_id}.plan_polyline needs at least two points")
        line = [
            _point(point, f"wall {wall_id}.plan_polyline[{i}]")
            for i, point in enumerate(line_raw)
        ]
        for i, point in enumerate(line):
            _in_bounds(point, plan_size, f"wall {wall_id}.plan_polyline[{i}]")

        walls.append(
            {
                "wall_id": wall_id,
                "plan_polyline": [list(point) for point in line],
            }
        )

    return walls


def load_synthetic_floor_plan(path: str | Path) -> SyntheticFloorPlan:
    """Load and validate a synthetic floor-plan fixture (YAML)."""

    fixture_path = Path(path)
    try:
        with fixture_path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except OSError as exc:
        raise SyntheticCalibrationError(f"Cannot read fixture: {fixture_path}") from exc
    except yaml.YAMLError as exc:
        raise SyntheticCalibrationError(f"Invalid YAML in {fixture_path}") from exc

    root = _mapping(data, "fixture")
    if root.get("schema_version") != SCHEMA_VERSION:
        _fail("Unsupported synthetic fixture schema_version")
    if root.get("synthetic") is not True:
        _fail("Fixture must declare synthetic: true")
    if root.get("units") != SYNTHETIC_UNITS:
        _fail(f"Fixture units must be {SYNTHETIC_UNITS!r}, not metres")

    plan_id = root.get("plan_id")
    if not isinstance(plan_id, str) or not _ID_RE.match(plan_id):
        _fail("plan_id must be a backend-compatible slug")

    name = root.get("name")
    if not isinstance(name, str) or not name.strip():
        _fail("name must be a non-empty string")

    disclaimer = root.get("disclaimer")
    if not isinstance(disclaimer, str) or not disclaimer.strip():
        _fail("disclaimer must explain that the calibration is synthetic")

    plan_size = _float_pair(root.get("size"), "size")
    grid_cell = _number(root.get("grid_cell"), "grid_cell", positive=True)
    max_error = _number(
        root.get("max_reprojection_error_units", DEFAULT_MAX_REPROJECTION_ERROR_UNITS),
        "max_reprojection_error_units",
        positive=True,
    )

    cameras_raw = _sequence(root.get("cameras"), "cameras")
    if not cameras_raw:
        _fail("cameras must not be empty")

    cameras: Dict[str, SyntheticCamera] = {}
    for index, entry in enumerate(cameras_raw):
        item = _mapping(entry, f"camera #{index}")
        camera_id = item.get("camera_id")
        if not isinstance(camera_id, str) or not _ID_RE.match(camera_id):
            _fail(f"camera #{index} has an invalid camera_id")
        if camera_id in cameras:
            _fail(f"duplicate camera_id {camera_id!r}")

        image_size = _int_pair(item.get("image_size"), f"camera {camera_id}.image_size")
        points = _reference_points(
            item.get("reference_points"),
            camera_id,
            image_size,
            plan_size,
        )
        cameras[camera_id] = SyntheticCamera(
            camera_id=camera_id,
            image_size=image_size,
            reference_points=points,
        )

    table_camera_id = root.get("table_camera_id")
    if not isinstance(table_camera_id, str) or table_camera_id not in cameras:
        _fail("table_camera_id must name one of the configured cameras")

    return SyntheticFloorPlan(
        path=fixture_path,
        plan_id=plan_id,
        name=name.strip(),
        size=plan_size,
        grid_cell=grid_cell,
        max_reprojection_error_units=max_error,
        table_camera_id=table_camera_id,
        cameras=cameras,
        tables=_tables(root.get("tables"), plan_size),
        entrance=_entrance(root.get("entrance"), plan_size),
        walls=_walls(root.get("walls"), plan_size),
        disclaimer=disclaimer.strip(),
        raw=dict(root),
    )


def _validate_synthetic_error(
    errors: Mapping[str, Optional[float]],
    threshold: float,
) -> None:
    """Validate with the shared helper but report synthetic units, not metres."""

    try:
        validate_reprojection_error(errors, max_error_m=threshold)
    except ValueError as exc:
        validation_error = errors.get("holdout_rmse")
        if validation_error is None:
            validation_error = errors.get("fit_rmse")
        raise SyntheticCalibrationError(
            "Synthetic reprojection error "
            f"{validation_error} synthetic_u exceeds the allowed threshold "
            f"{threshold} synthetic_u"
        ) from exc


def build_synthetic_calibration(
    plan: SyntheticFloorPlan,
    camera_id: Optional[str] = None,
    *,
    calibrated_at: Optional[str] = None,
    calibration_version: Optional[str] = None,
    max_reprojection_error_units: Optional[float] = None,
) -> SyntheticCalibration:
    """Solve a homography for one camera of a synthetic floor plan."""

    camera_id = camera_id or plan.table_camera_id
    camera = plan.cameras.get(camera_id)
    if camera is None:
        _fail(f"Camera {camera_id!r} is not defined in the fixture")

    points = camera.reference_points
    fit = [point for point in points if point["role"] == "fit"]
    holdout = [point for point in points if point["role"] == "holdout"]
    if len(fit) < 4:
        _fail(f"Camera {camera_id} needs at least four fit points")
    if not holdout:
        _fail(f"Camera {camera_id} needs at least one holdout point")

    image_points = [point["image"] for point in points]
    plan_points = [point["plan"] for point in points]
    roles = [point["role"] for point in points]

    try:
        H = solve_homography(
            [point["image"] for point in fit],
            [point["plan"] for point in fit],
        )
        H_inv = np.linalg.inv(H)
    except (ValueError, np.linalg.LinAlgError) as exc:
        raise SyntheticCalibrationError(
            f"Cannot solve synthetic homography: {exc}"
        ) from exc

    errors = calculate_reprojection_errors(H, image_points, plan_points, roles)
    threshold = (
        plan.max_reprojection_error_units
        if max_reprojection_error_units is None
        else _number(
            max_reprojection_error_units,
            "max_reprojection_error_units",
            positive=True,
        )
    )

    _validate_synthetic_error(errors, threshold)

    version = calibration_version or (
        f"{SYNTHETIC_CALIBRATION_PREFIX}{plan.plan_id}-{camera_id}"
    )
    if not version.startswith(SYNTHETIC_CALIBRATION_PREFIX):
        _fail(
            "Synthetic calibration_version must start with "
            f"{SYNTHETIC_CALIBRATION_PREFIX!r}"
        )

    return SyntheticCalibration(
        camera_id=camera_id,
        plan_id=plan.plan_id,
        image_size=camera.image_size,
        plan_size=plan.size,
        grid_cell=plan.grid_cell,
        correspondences=[dict(point) for point in points],
        H=H,
        H_inv=H_inv,
        reprojection_error=errors,
        calibration_version=version,
        calibrated_at=calibrated_at or datetime.now(timezone.utc).isoformat(),
        max_reprojection_error_units=threshold,
        fixture=str(plan.path),
    )


def save_synthetic_calibration(
    calibration: SyntheticCalibration,
    path: str | Path,
) -> None:
    """Write a synthetic calibration JSON file (never meter-named fields)."""

    if not getattr(calibration, "synthetic", False):
        _fail("Refusing to save a calibration that is not marked synthetic")
    if calibration.units != SYNTHETIC_UNITS:
        _fail(f"Calibration units must be {SYNTHETIC_UNITS!r}")
    if not calibration.calibration_version.startswith(SYNTHETIC_CALIBRATION_PREFIX):
        _fail("Synthetic calibration_version must start with 'synthetic-'")

    H = np.asarray(calibration.H, dtype=np.float64)
    H_inv = np.asarray(calibration.H_inv, dtype=np.float64)
    if H.shape != (3, 3) or H_inv.shape != (3, 3):
        _fail("H and H_inv must have shape (3, 3)")

    data = {
        "schema_version": SCHEMA_VERSION,
        "synthetic": True,
        "units": SYNTHETIC_UNITS,
        "disclaimer": (
            "SYNTHETIC calibration only. Coordinates are abstract synthetic "
            "units, not metres, and must not be used for real-world measurement."
        ),
        "fixture": calibration.fixture,
        "camera_id": calibration.camera_id,
        "plan_id": calibration.plan_id,
        "calibration_version": calibration.calibration_version,
        "calibrated_at": calibration.calibrated_at,
        "image_size": list(calibration.image_size),
        "plan_size": list(calibration.plan_size),
        "grid_cell": calibration.grid_cell,
        "max_reprojection_error_units": (
            calibration.max_reprojection_error_units
        ),
        "correspondences": calibration.correspondences,
        "H": H.tolist(),
        "H_inv": H_inv.tolist(),
        "reprojection_error": calibration.reprojection_error,
    }

    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=4)


def load_synthetic_calibration_payload(
    data: Mapping[str, Any],
    path: Optional[str | Path] = None,
) -> SyntheticCalibration:
    """Validate an already-parsed synthetic calibration object."""

    payload = _mapping(data, "calibration")
    if payload.get("schema_version") != SCHEMA_VERSION:
        _fail("Unsupported synthetic calibration schema_version")
    if payload.get("synthetic") is not True:
        _fail("Synthetic calibration must declare synthetic: true")
    if payload.get("units") != SYNTHETIC_UNITS:
        _fail(f"Synthetic calibration units must be {SYNTHETIC_UNITS!r}")
    if not isinstance(payload.get("disclaimer"), str) or not payload["disclaimer"].strip():
        _fail("Synthetic calibration needs a disclaimer")

    for field_name in _METER_FIELDS:
        if field_name in payload:
            _fail(
                f"Synthetic calibration must not use the metre-named field "
                f"{field_name!r}; use plan_size/grid_cell/reprojection_error"
            )

    required = (
        "camera_id",
        "plan_id",
        "calibration_version",
        "calibrated_at",
        "image_size",
        "plan_size",
        "grid_cell",
        "max_reprojection_error_units",
        "correspondences",
        "H",
        "H_inv",
        "reprojection_error",
    )
    for field_name in required:
        if field_name not in payload:
            _fail(f"Missing synthetic calibration field: {field_name}")

    camera_id = payload["camera_id"]
    plan_id = payload["plan_id"]
    version = payload["calibration_version"]
    calibrated_at = payload["calibrated_at"]
    for name, value in (
        ("camera_id", camera_id),
        ("plan_id", plan_id),
        ("calibration_version", version),
        ("calibrated_at", calibrated_at),
    ):
        if not isinstance(value, str) or not value.strip():
            _fail(f"Invalid {name}")

    if not _ID_RE.match(camera_id):
        _fail("Invalid camera_id")
    if not _ID_RE.match(plan_id):
        _fail("Invalid plan_id")
    if not version.startswith(SYNTHETIC_CALIBRATION_PREFIX):
        _fail("Synthetic calibration_version must start with 'synthetic-'")

    image_size = _int_pair(payload["image_size"], "image_size")
    plan_size = _float_pair(payload["plan_size"], "plan_size")
    grid_cell = _number(payload["grid_cell"], "grid_cell", positive=True)
    threshold = _number(
        payload["max_reprojection_error_units"],
        "max_reprojection_error_units",
        positive=True,
    )

    correspondences_raw = _sequence(payload["correspondences"], "correspondences")
    if not correspondences_raw:
        _fail("correspondences must not be empty")
    correspondences: List[Dict[str, Any]] = []
    seen_ids = set()
    for index, entry in enumerate(correspondences_raw):
        item = _mapping(entry, f"correspondence #{index}")
        point_id = item.get("point_id")
        if not isinstance(point_id, str) or not _ID_RE.match(point_id):
            _fail(f"correspondence #{index} has an invalid point_id")
        if point_id in seen_ids:
            _fail(f"duplicate point_id {point_id!r}")
        seen_ids.add(point_id)
        role = item.get("role")
        if role not in ("fit", "holdout"):
            _fail(f"point {point_id} role must be fit/holdout")
        image = _point(item.get("image"), f"point {point_id}.image")
        plan_point = _point(item.get("plan"), f"point {point_id}.plan")
        _in_bounds(image, (float(image_size[0]), float(image_size[1])),
                   f"point {point_id} image")
        _in_bounds(plan_point, plan_size, f"point {point_id} plan")
        correspondences.append(
            {
                "point_id": point_id,
                "image": [image[0], image[1]],
                "plan": [plan_point[0], plan_point[1]],
                "role": role,
            }
        )

    fit = [point for point in correspondences if point["role"] == "fit"]
    holdout = [point for point in correspondences if point["role"] == "holdout"]
    if len(fit) < 4:
        _fail("Synthetic calibration needs at least four fit points")
    if not holdout:
        _fail("Synthetic calibration needs at least one holdout point")

    H = np.asarray(payload["H"], dtype=np.float64)
    H_inv = np.asarray(payload["H_inv"], dtype=np.float64)
    if H.shape != (3, 3) or H_inv.shape != (3, 3):
        _fail("H and H_inv must have shape (3, 3)")
    if not np.all(np.isfinite(H)) or not np.all(np.isfinite(H_inv)):
        _fail("H and H_inv must contain finite values")
    if np.linalg.matrix_rank(H) < 3 or np.linalg.matrix_rank(H_inv) < 3:
        _fail("H and H_inv must be invertible")
    if not np.allclose(H @ H_inv, np.eye(3), atol=1e-5):
        _fail("H_inv is not the inverse of H")

    try:
        recomputed = solve_homography(
            [point["image"] for point in fit],
            [point["plan"] for point in fit],
        )
    except ValueError as exc:
        raise SyntheticCalibrationError(
            f"Stored correspondences are degenerate: {exc}"
        ) from exc
    if not np.allclose(H, recomputed, atol=1e-6):
        _fail("Stored H does not match the fit correspondences")

    errors = calculate_reprojection_errors(
        H,
        [point["image"] for point in correspondences],
        [point["plan"] for point in correspondences],
        [point["role"] for point in correspondences],
    )
    stored_error = _mapping(payload["reprojection_error"], "reprojection_error")
    for key in ("fit_rmse", "holdout_rmse"):
        if key not in stored_error:
            _fail(f"reprojection_error is missing {key}")
        stored = stored_error[key]
        if stored is not None:
            _number(stored, f"reprojection_error.{key}")
            if errors[key] is None or not np.isclose(
                float(stored), float(errors[key]), atol=1e-6
            ):
                _fail(f"Stored {key} does not match the correspondences")
    _validate_synthetic_error(errors, threshold)

    return SyntheticCalibration(
        camera_id=camera_id,
        plan_id=plan_id,
        image_size=image_size,
        plan_size=plan_size,
        grid_cell=grid_cell,
        correspondences=correspondences,
        H=H,
        H_inv=H_inv,
        reprojection_error={
            "fit_rmse": errors["fit_rmse"],
            "holdout_rmse": errors["holdout_rmse"],
        },
        calibration_version=version,
        calibrated_at=calibrated_at,
        max_reprojection_error_units=threshold,
        fixture=(
            str(payload["fixture"])
            if isinstance(payload.get("fixture"), str)
            else (str(path) if path is not None else None)
        ),
    )


def load_synthetic_calibration(path: str | Path) -> SyntheticCalibration:
    """Load and validate a synthetic calibration JSON file."""

    input_path = Path(path)
    try:
        with input_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise SyntheticCalibrationError(
            f"Cannot read synthetic calibration: {input_path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise SyntheticCalibrationError(
            f"Invalid JSON in {input_path}"
        ) from exc

    return load_synthetic_calibration_payload(data, input_path)
