from datetime import datetime, timezone
import numpy as np

from src.cv.calibration import (
    Calibration,
    solve_homography,
    calculate_reprojection_errors,
    validate_reprojection_error,
    save_calibration,
)

camera_points = [
    (223.8, 155.8),
    (592.5, 205.2),
    (392.8, 162.4),
    (162.4, 269.9),
    (545.3, 330.2),
]

plan_points = [
    (2.31, 1.94),
    (7.27, 1.90),
    (5.33, 1.95),
    (2.40, 3.89),
    (7.10, 3.93),
]

point_ids = [
    "table_back_left",
    "table_back_right",
    "table_back_center",
    "table_front_left",
    "table_front_right",
]

roles = ["fit"] * 5

H = solve_homography(camera_points, plan_points)
H_inv = np.linalg.inv(H)

errors = calculate_reprojection_errors(
    H, camera_points, plan_points, roles
)

print("Fit RMSE:", errors["fit_rmse"], "m")
print("Holdout RMSE: Not available (demo only)")

validate_reprojection_error(errors, max_error_m=0.30)

correspondences = [
    {
        "point_id": point_ids[i],
        "image": list(map(float, camera_points[i])),
        "plan_m": list(map(float, plan_points[i])),
        "role": roles[i],
    }
    for i in range(len(roles))
]

calibration = Calibration(
    camera_id="wide",
    plan_id="test_shared_plan",
    image_size=(768, 432),
    plan_size_m=(12.0, 8.0),
    grid_cell_m=0.5,
    plan_px_per_m=100.0,
    correspondences=correspondences,
    H=H,
    H_inv=H_inv,
    reprojection_error_m=errors,
    calibration_version="1.0-demo",
    calibrated_at=datetime.now(timezone.utc).isoformat(),
)

save_calibration(calibration, "calibration/wide_demo.json")
print("DEMO CALIBRATION SAVED")
