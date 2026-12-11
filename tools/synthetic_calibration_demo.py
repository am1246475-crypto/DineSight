"""Reproducible synthetic calibration demo (no camera, video or database).

It loads the synthetic fixture, solves the camera-to-plan homography, prints the
known reference mappings, optionally writes a synthetic calibration JSON, and
produces one plan-space heatmap event by walking a virtual track over the
synthetic table centres.

All coordinates are synthetic units — never metres.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cv.heatmap import HeatmapAggregator  # noqa: E402
from src.cv.synthetic_calibration import (  # noqa: E402
    build_synthetic_calibration,
    load_synthetic_floor_plan,
    save_synthetic_calibration,
)

DEFAULT_FIXTURE = PROJECT_ROOT / "config" / "synthetic_floor_plan.yaml"


def _centroid(points):
    return (
        sum(point[0] for point in points) / len(points),
        sum(point[1] for point in points) / len(points),
    )


def run_demo(
    fixture: str | Path,
    camera_id: Optional[str] = None,
    output: Optional[str] = None,
) -> dict:
    plan = load_synthetic_floor_plan(fixture)
    calibration = build_synthetic_calibration(plan, camera_id)

    print("SYNTHETIC CALIBRATION DEMO — coordinates are synthetic units, not metres")
    print(f"fixture           : {plan.path}")
    print(f"plan_id           : {plan.plan_id}")
    print(f"plan size         : {plan.size[0]} x {plan.size[1]} synthetic_u")
    print(f"grid cell         : {plan.grid_cell} synthetic_u")
    print(f"camera            : {calibration.camera_id}")
    print(f"image size        : {calibration.image_size[0]} x {calibration.image_size[1]} px")
    print(f"calibration_version: {calibration.calibration_version}")
    print(
        "reprojection error: "
        f"fit={calibration.reprojection_error['fit_rmse']:.6f}, "
        f"holdout={calibration.reprojection_error['holdout_rmse']:.6f} "
        "synthetic_u"
    )

    for point in calibration.correspondences:
        projected = calibration.image_to_plan(point["image"])
        assert projected is not None
        print(
            f"  {point['role']:<7} {point['point_id']}: "
            f"image {point['image']} -> plan "
            f"({projected[0]:.6f}, {projected[1]:.6f})"
        )

    if output:
        save_synthetic_calibration(calibration, output)
        print(f"calibration JSON   : {output}")

    heatmap = HeatmapAggregator(
        camera_id=calibration.camera_id,
        space="plan",
        calibration=calibration,
        window_seconds=60,
    )

    walk = []
    for index, table in enumerate(plan.tables, start=1):
        plan_point = _centroid(table["plan_polygon"])
        image_point = calibration.plan_to_image(plan_point)
        if image_point is None:
            continue
        width, height = calibration.image_size
        if not (0 <= image_point[0] < width and 0 <= image_point[1] < height):
            continue

        walk.append(
            {
                "table_id": table["table_id"],
                "plan_point": [round(plan_point[0], 3), round(plan_point[1], 3)],
                "image_point": [round(image_point[0], 3), round(image_point[1], 3)],
            }
        )
        x, y = image_point
        track = {
            "track_id": 1,
            "bbox": [x - 10, y - 20, x + 10, y],
        }
        heatmap.update_tracks([track], width, height)

    event = heatmap.create_event(
        timestamp="2026-12-11T12:00:00Z",
        window_start="2026-12-11T12:00:00Z",
    )

    print("\nvirtual walk over synthetic table centres:")
    for step in walk:
        print(
            f"  {step['table_id']}: plan {step['plan_point']} -> "
            f"image {step['image_point']}"
        )

    print("\nplan-space heatmap event:")
    print(json.dumps(event, indent=2, sort_keys=True))

    return {
        "calibration": calibration,
        "heatmap_event": event,
        "walk": walk,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", default=str(DEFAULT_FIXTURE))
    parser.add_argument(
        "--camera-id",
        default=None,
        help="Camera from the fixture (default: table_camera_id)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional path to write a synthetic calibration JSON",
    )
    args = parser.parse_args(argv)

    run_demo(args.fixture, args.camera_id, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
