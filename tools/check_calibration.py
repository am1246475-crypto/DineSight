import argparse
import sys
from pathlib import Path

import numpy as np

# Add the project root to Python's import path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.cv.calibration import load_calibration, apply_homography


def parse_args():
    parser = argparse.ArgumentParser(
        description="Compare two DineSight camera calibrations."
    )

    parser.add_argument(
        "--calibration-a",
        required=True,
        help="Path to the first camera calibration JSON.",
    )

    parser.add_argument(
        "--calibration-b",
        required=True,
        help="Path to the second camera calibration JSON.",
    )

    parser.add_argument(
        "--tolerance-m",
        type=float,
        default=0.30,
        help="Maximum allowed cross-camera error in meters.",
    )

    return parser.parse_args()


def get_correspondences(calibration):
    """Return valid correspondence records indexed by point_id."""

    result = {}

    for point in calibration.correspondences:
        if not isinstance(point, dict):
            continue

        point_id = point.get("point_id")
        image_point = point.get("image")

        if not isinstance(point_id, str) or not point_id.strip():
            continue

        if not isinstance(image_point, (list, tuple)) or len(image_point) != 2:
            continue

        try:
            image_point = np.asarray(image_point, dtype=float)
        except (TypeError, ValueError):
            continue

        if not np.all(np.isfinite(image_point)):
            continue

        if point_id in result:
            raise ValueError(
                f"Duplicate point_id '{point_id}' in "
                f"camera {calibration.camera_id}."
            )

        result[point_id] = {
            **point,
            "image": image_point.tolist(),
        }

    return result


def compare_calibrations(
    calibration_a,
    calibration_b,
    tolerance_m=0.30,
):
    """Compare projected positions of shared physical landmarks."""

    if tolerance_m <= 0:
        raise ValueError("Tolerance must be positive.")

    if calibration_a.camera_id == calibration_b.camera_id:
        raise ValueError("Two different cameras are required.")

    if calibration_a.plan_id != calibration_b.plan_id:
        raise ValueError(
            "Cannot compare calibrations from different floor plans: "
            f"{calibration_a.plan_id} != {calibration_b.plan_id}"
        )

    if not np.allclose(
        calibration_a.plan_size_m,
        calibration_b.plan_size_m,
    ):
        raise ValueError(
            "Cannot compare calibrations with different floor plan dimensions."
        )

    if not np.isclose(
        calibration_a.grid_cell_m,
        calibration_b.grid_cell_m,
    ):
        raise ValueError("Cannot compare calibrations with different grid cell sizes.")

    points_a = get_correspondences(calibration_a)
    points_b = get_correspondences(calibration_b)

    shared_ids = sorted(set(points_a) & set(points_b))

    print("\n--- Cross-Camera Calibration Check ---")
    print(f"Camera A: {calibration_a.camera_id}")
    print(f"Camera B: {calibration_b.camera_id}")
    print(f"Floor plan: {calibration_a.plan_id}")
    print(f"Shared points found: {len(shared_ids)}")
    print(f"Allowed tolerance: {tolerance_m:.3f} m")

    if len(shared_ids) < 3:
        print("\nNOT VERIFIED: At least 3 shared physical points " "are required.")
        return False

    errors = []

    print("\n--- Per-Point Errors ---")

    for point_id in shared_ids:
        image_a = points_a[point_id]["image"]
        image_b = points_b[point_id]["image"]

        projected_a = apply_homography(
            calibration_a.H,
            image_a,
        )

        projected_b = apply_homography(
            calibration_b.H,
            image_b,
        )

        if projected_a is None or projected_b is None:
            print(f"{point_id}: INVALID PROJECTION")
            continue

        projected_a = np.asarray(projected_a, dtype=float)
        projected_b = np.asarray(projected_b, dtype=float)

        if (
            projected_a.shape != (2,)
            or projected_b.shape != (2,)
            or not np.all(np.isfinite(projected_a))
            or not np.all(np.isfinite(projected_b))
        ):
            print(f"{point_id}: INVALID PROJECTION")
            continue

        error = float(np.linalg.norm(projected_a - projected_b))
        errors.append(error)

        status = "PASS" if error <= tolerance_m else "FAIL"

        print(f"{point_id}: {error:.4f} m - {status}")

    if len(errors) < 3:
        print(
            "\nNOT VERIFIED: Fewer than 3 shared points "
            "could be projected successfully."
        )
        return False

    rmse = float(np.sqrt(np.mean(np.square(errors))))
    maximum_error = max(errors)
    passed_points = sum(error <= tolerance_m for error in errors)

    print("\n--- Summary ---")
    print(f"Valid shared points: {len(errors)}")
    print(f"Points within tolerance: {passed_points}/{len(errors)}")
    print(f"Cross-camera RMSE: {rmse:.4f} m")
    print(f"Maximum error: {maximum_error:.4f} m")

    success = all(error <= tolerance_m for error in errors)

    if success:
        print("\nCROSS-CAMERA CHECK PASSED")
    else:
        print("\nCROSS-CAMERA CHECK FAILED")
        print("Some shared points exceed the allowed tolerance.")

    return success


def main():
    args = parse_args()

    if args.tolerance_m <= 0:
        raise SystemExit("--tolerance-m must be greater than zero.")

    try:
        calibration_a = load_calibration(args.calibration_a)
        calibration_b = load_calibration(args.calibration_b)

        success = compare_calibrations(
            calibration_a,
            calibration_b,
            tolerance_m=args.tolerance_m,
        )

        if not success:
            sys.exit(1)

    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"\nCalibration check error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
