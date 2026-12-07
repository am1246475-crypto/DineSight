import argparse
from datetime import datetime, timezone

import cv2
import numpy as np

from .calibration import (
    Calibration,
    solve_homography,
    calculate_reprojection_errors,
    validate_reprojection_error,
    save_calibration,
)


def parse_args():
    parser = argparse.ArgumentParser(
        description="DineSight Interactive Floor Plan Calibration"
    )

    parser.add_argument("--camera-image", required=True)
    parser.add_argument("--floor-plan", required=True)
    parser.add_argument("--camera-id", required=True)
    parser.add_argument("--plan-id", required=True)
    parser.add_argument("--plan-width-m", type=float, required=True)
    parser.add_argument("--plan-height-m", type=float, required=True)
    parser.add_argument("--grid-cell-m", type=float, default=0.5)
    parser.add_argument("--max-error-m", type=float, default=0.15)
    parser.add_argument("--output", default=None)

    return parser.parse_args()


def select_point(image, window_name, max_width=700, max_height=500):
    """Show one static image and wait for one mouse click."""

    image_h, image_w = image.shape[:2]

    scale = min(
        max_width / image_w,
        max_height / image_h,
        1.0,
    )

    display = cv2.resize(
        image,
        (
            max(1, int(image_w * scale)),
            max(1, int(image_h * scale)),
        ),
    )

    selected = {"point": None}

    def mouse_callback(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            selected["point"] = (
                float(x / scale),
                float(y / scale),
            )

    cv2.namedWindow(window_name, cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback(window_name, mouse_callback)

    print(f"\nClick one point on: {window_name}")
    print("Press Q or ESC to cancel.")

    cv2.imshow(window_name, display)

    try:
        while selected["point"] is None:
            key = cv2.waitKey(50) & 0xFF

            if key == ord("q") or key == 27:
                return None

    finally:
        cv2.destroyWindow(window_name)

    return selected["point"]


def main():
    args = parse_args()

    if args.plan_width_m <= 0 or args.plan_height_m <= 0:
        raise ValueError("Plan dimensions must be positive.")

    if args.grid_cell_m <= 0:
        raise ValueError("Grid cell size must be positive.")

    if args.max_error_m <= 0:
        raise ValueError("Maximum error must be positive.")

    camera_image = cv2.imread(args.camera_image)
    floor_plan = cv2.imread(args.floor_plan)

    if camera_image is None:
        raise FileNotFoundError(args.camera_image)

    if floor_plan is None:
        raise FileNotFoundError(args.floor_plan)

    camera_h, camera_w = camera_image.shape[:2]
    plan_h, plan_w = floor_plan.shape[:2]

    scale_x = plan_w / args.plan_width_m
    scale_y = plan_h / args.plan_height_m

    if not np.isclose(scale_x, scale_y, rtol=0.02):
        raise ValueError("Floor plan aspect ratio does not match physical dimensions.")

    plan_px_per_m = float((scale_x + scale_y) / 2.0)

    camera_points = []
    plan_points_m = []
    roles = []
    point_ids = []

    print("\n--- DineSight Calibration Tool ---")
    print("Select corresponding physical points in both images.")
    print("Use the SAME point ID for the same physical landmark")
    print("when calibrating different cameras.")
    print("Example IDs: corner_1, entrance_door, table_5")
    print("You need at least 4 FIT point pairs.")
    print("Enter F for FIT, H for HOLDOUT, S to save, U to undo,")
    print("C to clear all points, or Q to quit.")

    while True:
        command = input("\nCommand (F/H/S/U/C/Q): ").strip().lower()

        if command == "q":
            print("Calibration cancelled.")
            break

        elif command in ("f", "h"):
            camera_point = select_point(
                camera_image,
                "Camera Image",
            )

            if camera_point is None:
                print("Point selection cancelled.")
                continue

            plan_pixel = select_point(
                floor_plan,
                "Floor Plan",
            )

            if plan_pixel is None:
                print("Point selection cancelled.")
                continue

            plan_x_m = plan_pixel[0] / plan_px_per_m
            plan_y_m = plan_pixel[1] / plan_px_per_m

            if not (
                0 <= plan_x_m < args.plan_width_m and 0 <= plan_y_m < args.plan_height_m
            ):
                print("Selected point is outside the floor plan.")
                continue

            point_id = input("Enter a unique ID for this physical point: ").strip()

            if not point_id:
                print("Point ID cannot be empty.")
                continue

            if point_id in point_ids:
                print(f"Point ID '{point_id}' already exists. " "Choose another ID.")
                continue

            role = "fit" if command == "f" else "holdout"

            camera_points.append(camera_point)
            plan_points_m.append((plan_x_m, plan_y_m))
            roles.append(role)
            point_ids.append(point_id)

            print(f"Saved pair #{len(roles)} as {role.upper()}.")
            print(f"Point ID: {point_id}")
            print(f"Camera: ({camera_point[0]:.1f}, " f"{camera_point[1]:.1f})")
            print(f"Plan: ({plan_x_m:.2f}m, {plan_y_m:.2f}m)")

        elif command == "u":
            if roles:
                camera_points.pop()
                plan_points_m.pop()
                roles.pop()
                point_ids.pop()
                print("Last pair removed.")
            else:
                print("No points to undo.")

        elif command == "c":
            camera_points.clear()
            plan_points_m.clear()
            roles.clear()
            point_ids.clear()
            print("All points cleared.")

        elif command == "s":
            fit_indices = [i for i, role in enumerate(roles) if role == "fit"]

            if len(fit_indices) < 4:
                print("ERROR: At least 4 FIT points are required.")
                continue

            fit_src = [camera_points[i] for i in fit_indices]
            fit_dst = [plan_points_m[i] for i in fit_indices]

            try:
                H = solve_homography(fit_src, fit_dst)
                H_inv = np.linalg.inv(H)

                errors = calculate_reprojection_errors(
                    H,
                    camera_points,
                    plan_points_m,
                    roles,
                )

                print("\n--- Reprojection Errors ---")
                print(f"Fit RMSE: {errors['fit_rmse']:.6f} m")

                if errors["holdout_rmse"] is None:
                    print("Holdout RMSE: Not available")
                    print("WARNING: No independent holdout validation.")
                else:
                    print(f"Holdout RMSE: " f"{errors['holdout_rmse']:.6f} m")

                validate_reprojection_error(
                    errors,
                    max_error_m=args.max_error_m,
                )

                correspondences = [
                    {
                        "point_id": point_ids[i],
                        "image": [
                            float(camera_points[i][0]),
                            float(camera_points[i][1]),
                        ],
                        "plan_m": [
                            float(plan_points_m[i][0]),
                            float(plan_points_m[i][1]),
                        ],
                        "role": roles[i],
                    }
                    for i in range(len(roles))
                ]

                calibration = Calibration(
                    camera_id=args.camera_id,
                    plan_id=args.plan_id,
                    image_size=(camera_w, camera_h),
                    plan_size_m=(
                        args.plan_width_m,
                        args.plan_height_m,
                    ),
                    grid_cell_m=args.grid_cell_m,
                    plan_px_per_m=plan_px_per_m,
                    correspondences=correspondences,
                    H=H,
                    H_inv=H_inv,
                    reprojection_error_m=errors,
                    calibration_version="1.0",
                    calibrated_at=datetime.now(timezone.utc).isoformat(),
                )

                output_path = args.output or (f"calibration/{args.camera_id}.json")

                save_calibration(calibration, output_path)

                print(f"\nCalibration saved to: {output_path}")
                print("Calibration completed successfully.")
                break

            except (ValueError, np.linalg.LinAlgError) as exc:
                print(f"\nCalibration rejected: {exc}")

        else:
            print("Unknown command. Use F, H, S, U, C, or Q.")


if __name__ == "__main__":
    main()
