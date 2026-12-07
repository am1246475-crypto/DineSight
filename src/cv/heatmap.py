from datetime import datetime, timezone, timedelta
from math import ceil
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    from .calibration import apply_homography
except ImportError:
    from calibration import apply_homography


def _get_value(snapshot: Any, key: str, default=None):
    """Read a value from either a dictionary or an object."""
    if isinstance(snapshot, dict):
        return snapshot.get(key, default)
    return getattr(snapshot, key, default)


def _snapshot_grid_shape(snapshot: Any):
    """Return grid shape as [rows, columns]."""
    shape = _get_value(snapshot, "grid_shape")

    if shape is not None:
        return list(shape)

    plan_size = _get_value(snapshot, "plan_size_m")
    cell_size = _get_value(snapshot, "grid_cell_m")

    if plan_size is None or cell_size is None or cell_size <= 0:
        return None

    width_m, height_m = plan_size

    return [
        ceil(height_m / cell_size),
        ceil(width_m / cell_size),
    ]


def _snapshot_window(snapshot: Any):
    """Read window size with backward compatibility."""
    return _get_value(
        snapshot,
        "window_s",
        _get_value(snapshot, "window_seconds"),
    )


def check_compatible(snapshot_a: Any, snapshot_b: Any) -> bool:
    """Return True when two plan heatmaps can be merged."""
    plan_a = _get_value(snapshot_a, "plan_id")
    plan_b = _get_value(snapshot_b, "plan_id")

    cell_a = _get_value(snapshot_a, "grid_cell_m")
    cell_b = _get_value(snapshot_b, "grid_cell_m")

    window_a = _snapshot_window(snapshot_a)
    window_b = _snapshot_window(snapshot_b)

    shape_a = _snapshot_grid_shape(snapshot_a)
    shape_b = _snapshot_grid_shape(snapshot_b)

    if any(
        value is None
        for value in (
            plan_a,
            plan_b,
            cell_a,
            cell_b,
            window_a,
            window_b,
            shape_a,
            shape_b,
        )
    ):
        return False

    try:
        return bool(
            plan_a == plan_b
            and np.isclose(float(cell_a), float(cell_b))
            and shape_a == shape_b
            and window_a == window_b
        )
    except (TypeError, ValueError):
        return False


def validate_compatible(snapshot_a: Any, snapshot_b: Any) -> None:
    """Raise ValueError with the reason when snapshots are incompatible."""
    fields = (
        "plan_id",
        "grid_cell_m",
        "grid_shape",
        "window_s",
    )

    for field in fields:
        if field == "grid_shape":
            value_a = _snapshot_grid_shape(snapshot_a)
            value_b = _snapshot_grid_shape(snapshot_b)
        elif field == "window_s":
            value_a = _snapshot_window(snapshot_a)
            value_b = _snapshot_window(snapshot_b)
        else:
            value_a = _get_value(snapshot_a, field)
            value_b = _get_value(snapshot_b, field)

        if value_a is None or value_b is None:
            raise ValueError(f"Incompatible heatmaps: missing {field}")

        if field == "grid_cell_m":
            try:
                matches = np.isclose(
                    float(value_a),
                    float(value_b),
                )
            except (TypeError, ValueError):
                matches = False
        else:
            matches = value_a == value_b

        if not matches:
            raise ValueError(
                f"Incompatible heatmaps: {field} mismatch "
                f"({value_a!r} != {value_b!r})"
            )


class HeatmapAggregator:
    """
    Aggregate tracked-person movement into a heatmap.

    Image mode:
        Uses the original normalized 32x18 grid.

    Plan mode:
        Projects camera foot-points into restaurant coordinates
        measured in meters, then maps them into a meter-based grid.
    """

    def __init__(
        self,
        camera_id: str = "hall",
        space: str = "image",
        calibration: Any = None,
        window_seconds: int = 60,
    ):
        if space not in ("image", "plan"):
            raise ValueError("space must be 'image' or 'plan'")

        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")

        self.camera_id = camera_id
        self.space = space
        self.calibration = calibration
        self.window_seconds = window_seconds

        self.cell_visits: Dict[Tuple[int, int], int] = {}
        self.track_last_cell: Dict[int, Tuple[int, int]] = {}

        self.window_start: Optional[float] = None

        self.invalid_projection_count = 0
        self.out_of_bounds_count = 0

        if self.space == "image":
            self.grid_width = 32
            self.grid_height = 18

            self.plan_id = None
            self.grid_cell_m = None
            self.plan_width_m = None
            self.plan_height_m = None
            self.calibration_version = None

        else:
            if calibration is None:
                raise ValueError("Plan heatmap requires a valid calibration")

            required_attributes = (
                "camera_id",
                "plan_id",
                "plan_size_m",
                "grid_cell_m",
                "H",
            )

            for attribute in required_attributes:
                if not hasattr(calibration, attribute):
                    raise ValueError(
                        f"Calibration is missing required field: {attribute}"
                    )

            self.calibration_version = getattr(
                calibration,
                "calibration_version",
                None,
            )

            # Backward compatibility for older test fixtures/calibrations.
            if self.calibration_version is None:
                self.calibration_version = "legacy-unknown"

            if (
                not isinstance(self.calibration_version, str)
                or not self.calibration_version.strip()
            ):
                raise ValueError("Invalid calibration_version")

            if not calibration.camera_id or not calibration.plan_id:
                raise ValueError("Calibration camera_id and plan_id are required")

            self.plan_id = calibration.plan_id

            self.plan_width_m = float(calibration.plan_size_m[0])
            self.plan_height_m = float(calibration.plan_size_m[1])
            self.grid_cell_m = float(calibration.grid_cell_m)

            if (
                not np.isfinite(self.plan_width_m)
                or not np.isfinite(self.plan_height_m)
                or not np.isfinite(self.grid_cell_m)
                or self.plan_width_m <= 0
                or self.plan_height_m <= 0
                or self.grid_cell_m <= 0
            ):
                raise ValueError("Invalid plan dimensions or grid size")

            self.grid_width = ceil(self.plan_width_m / self.grid_cell_m)
            self.grid_height = ceil(self.plan_height_m / self.grid_cell_m)

    @staticmethod
    def get_foot_point(
        bbox: List[float],
    ) -> Tuple[float, float]:
        """Return the bottom-center point of a bounding box."""
        if len(bbox) != 4:
            raise ValueError("Bounding box must contain 4 values")

        x1, y1, x2, y2 = bbox

        return (x1 + x2) / 2, y2

    def get_grid_cell(
        self,
        foot_x: float,
        foot_y: float,
        frame_width: int,
        frame_height: int,
    ) -> Tuple[int, int]:
        """Convert camera pixel coordinates into image grid cells."""
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Frame dimensions must be positive")

        normalized_x = foot_x / frame_width
        normalized_y = foot_y / frame_height

        normalized_x = max(
            0.0,
            min(normalized_x, 0.999999),
        )
        normalized_y = max(
            0.0,
            min(normalized_y, 0.999999),
        )

        cell_x = int(normalized_x * self.grid_width)
        cell_y = int(normalized_y * self.grid_height)

        return cell_x, cell_y

    def get_plan_grid_cell(
        self,
        foot_x: float,
        foot_y: float,
    ) -> Optional[Tuple[int, int]]:
        """Project a camera foot-point into the floor-plan grid."""
        projected = apply_homography(
            self.calibration.H,
            (foot_x, foot_y),
        )

        if projected is None:
            self.invalid_projection_count += 1
            return None

        plan_x, plan_y = projected

        if not (0 <= plan_x < self.plan_width_m and 0 <= plan_y < self.plan_height_m):
            self.out_of_bounds_count += 1
            return None

        cell_x = int(plan_x // self.grid_cell_m)
        cell_y = int(plan_y // self.grid_cell_m)

        if not (0 <= cell_x < self.grid_width and 0 <= cell_y < self.grid_height):
            self.out_of_bounds_count += 1
            return None

        return cell_x, cell_y

    def update_tracks(
        self,
        tracks: List[Dict[str, Any]],
        frame_width: int,
        frame_height: int,
    ) -> None:
        """Update heatmap visits from tracker output."""
        for track in tracks:
            track_id = track.get("track_id")
            bbox = track.get("bbox")

            if track_id is None or bbox is None:
                continue

            foot_x, foot_y = self.get_foot_point(bbox)

            if self.space == "image":
                cell = self.get_grid_cell(
                    foot_x,
                    foot_y,
                    frame_width,
                    frame_height,
                )
            else:
                cell = self.get_plan_grid_cell(
                    foot_x,
                    foot_y,
                )

            if cell is None:
                continue

            previous_cell = self.track_last_cell.get(track_id)

            if previous_cell != cell:
                self.cell_visits[cell] = self.cell_visits.get(cell, 0) + 1

            self.track_last_cell[track_id] = cell

    @staticmethod
    def _format_timestamp(timestamp: Any) -> str:
        """Convert a timestamp into ISO-8601 UTC."""
        if isinstance(timestamp, datetime):
            value = timestamp

        elif isinstance(timestamp, str):
            value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))

        elif isinstance(timestamp, (int, float)):
            value = datetime.fromtimestamp(
                timestamp,
                tz=timezone.utc,
            )

        else:
            raise ValueError("Unsupported timestamp type")

        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)

        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    def _get_window_start_iso(
        self,
        timestamp: Any,
        event_timestamp: Any,
        window_start: Any,
    ) -> str:
        """Calculate the UTC start timestamp of the aggregation window."""
        if window_start is None:
            return self._format_timestamp(
                event_timestamp if event_timestamp is not None else timestamp
            )

        if event_timestamp is None:
            return self._format_timestamp(window_start)

        end_dt = datetime.fromisoformat(
            self._format_timestamp(event_timestamp).replace("Z", "+00:00")
        )

        elapsed = float(timestamp) - float(window_start)

        if elapsed < 0:
            raise ValueError("Window start cannot be after event timestamp")

        start_dt = end_dt - timedelta(seconds=elapsed)

        return self._format_timestamp(start_dt)

    def create_event(
        self,
        timestamp: Any,
        event_timestamp: Any = None,
        window_start: Any = None,
    ) -> Dict[str, Any]:
        """Create a heatmap event."""
        cells = [
            [cell_x, cell_y, visits]
            for (cell_x, cell_y), visits in sorted(self.cell_visits.items())
            if visits > 0
        ]

        # Preserve the existing image-space metadata.
        meta = {
            "space": self.space,
            "grid": (
                [self.grid_height, self.grid_width]
                if self.space == "plan"
                else [self.grid_width, self.grid_height]
            ),
            "window_s": self.window_seconds,
            "cells": cells,
        }

        if self.space == "plan":
            meta.update(
                {
                    "plan_id": self.plan_id,
                    "grid_cell_m": self.grid_cell_m,
                    "calibration_version": self.calibration_version,
                    "grid_shape": [
                        self.grid_height,
                        self.grid_width,
                    ],
                    "window_start": self._get_window_start_iso(
                        timestamp,
                        event_timestamp,
                        window_start,
                    ),
                    "dropped_invalid": self.invalid_projection_count,
                    "dropped_out_of_bounds": self.out_of_bounds_count,
                    # Backward-compatible counter names.
                    "invalid_projection_count": self.invalid_projection_count,
                    "out_of_bounds_count": self.out_of_bounds_count,
                }
            )

        final_timestamp = event_timestamp if event_timestamp is not None else timestamp

        return {
            "camera_id": self.camera_id,
            "event_type": "heatmap",
            "track_id": None,
            "timestamp": self._format_timestamp(final_timestamp),
            "meta": meta,
        }

    def process_window(
        self,
        timestamp: float,
        event_timestamp: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Generate an event when the elapsed-time window is complete."""
        if self.window_start is None:
            self.window_start = timestamp
            return None

        elapsed = timestamp - self.window_start

        if elapsed < self.window_seconds:
            return None

        event = self.create_event(
            timestamp=timestamp,
            event_timestamp=event_timestamp,
            window_start=self.window_start,
        )

        self.cell_visits.clear()
        self.track_last_cell.clear()

        self.invalid_projection_count = 0
        self.out_of_bounds_count = 0

        self.window_start = timestamp

        return event


def run_selftest() -> None:
    """Run basic heatmap checks without camera, GPU, or Kafka."""

    # Foot point.
    foot = HeatmapAggregator.get_foot_point([100, 50, 200, 250])
    assert foot == (150, 250)

    # Image grid.
    heatmap = HeatmapAggregator(camera_id="hall")
    cell = heatmap.get_grid_cell(150, 250, 640, 360)
    assert cell == (7, 12)

    # Duplicate suppression.
    tracks = [{"track_id": 1, "bbox": [100, 50, 200, 250]}]

    heatmap.update_tracks(tracks, 640, 360)
    heatmap.update_tracks(tracks, 640, 360)
    assert heatmap.cell_visits == {(7, 12): 1}

    # Movement to another cell.
    moved_tracks = [{"track_id": 1, "bbox": [300, 50, 400, 250]}]
    heatmap.update_tracks(moved_tracks, 640, 360)
    assert heatmap.cell_visits.get((17, 12)) == 1

    # Window timing.
    heatmap = HeatmapAggregator(camera_id="hall")
    event = None

    for ts in [0, 15, 30, 45, 59, 60]:
        heatmap.update_tracks(tracks, 640, 360)
        result = heatmap.process_window(ts)

        if result is not None:
            event = result

        if ts < 60:
            assert result is None

    assert event is not None
    assert event["meta"]["window_s"] == 60
    assert event["meta"]["cells"] == [[7, 12, 1]]
    assert event["timestamp"] == "1970-01-01T00:01:00Z"

    # Empty cells.
    empty_heatmap = HeatmapAggregator(camera_id="hall")
    empty_event = empty_heatmap.create_event(60)
    assert empty_event["meta"]["cells"] == []

    # Reset after window.
    assert heatmap.cell_visits == {}
    assert heatmap.track_last_cell == {}
    assert heatmap.window_start == 60

    # Fake calibration for plan tests.
    class FakeCalibration:
        camera_id = "wide"
        plan_id = "test_plan"
        image_size = (100, 100)
        plan_size_m = (12.0, 8.0)
        grid_cell_m = 0.5
        calibration_version = "test-version-001"

        H = np.array(
            [
                [0.12, 0.0, 0.0],
                [0.0, 0.08, 0.0],
                [0.0, 0.0, 1.0],
            ]
        )

    plan_heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=FakeCalibration(),
    )

    assert plan_heatmap.grid_width == 24
    assert plan_heatmap.grid_height == 16
    assert plan_heatmap.get_plan_grid_cell(50, 50) == (12, 8)

    # Upper bounds are exclusive.
    assert plan_heatmap.get_plan_grid_cell(100, 100) is None
    assert plan_heatmap.out_of_bounds_count == 1

    # Invalid projection.
    class InvalidCalibration(FakeCalibration):
        H = np.zeros((3, 3))

    invalid_heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=InvalidCalibration(),
    )

    assert invalid_heatmap.get_plan_grid_cell(50, 50) is None
    assert invalid_heatmap.invalid_projection_count == 1

    # Compatibility.
    snapshot_a = {
        "plan_id": "restaurant",
        "grid_cell_m": 0.5,
        "grid_shape": [16, 24],
        "window_s": 60,
    }
    snapshot_b = dict(snapshot_a)

    assert check_compatible(snapshot_a, snapshot_b)
    validate_compatible(snapshot_a, snapshot_b)

    snapshot_b["plan_id"] = "another_restaurant"
    assert not check_compatible(snapshot_a, snapshot_b)

    try:
        validate_compatible(snapshot_a, snapshot_b)
    except ValueError:
        pass
    else:
        raise AssertionError("Expected incompatible snapshots to raise ValueError")

    # Plan event contract.
    event_heatmap = HeatmapAggregator(
        camera_id="wide",
        space="plan",
        calibration=FakeCalibration(),
    )

    event_heatmap.cell_visits[(12, 8)] = 3

    plan_event = event_heatmap.create_event(
        timestamp=60,
        event_timestamp=60,
        window_start=0,
    )

    plan_meta = plan_event["meta"]

    assert plan_meta["space"] == "plan"
    assert plan_meta["plan_id"] == "test_plan"
    assert plan_meta["grid_cell_m"] == 0.5
    assert plan_meta["calibration_version"] == "test-version-001"
    assert plan_meta["grid_shape"] == [16, 24]
    assert plan_meta["window_start"] == "1970-01-01T00:00:00Z"
    assert plan_meta["dropped_invalid"] == 0
    assert plan_meta["dropped_out_of_bounds"] == 0
    assert plan_meta["cells"] == [[12, 8, 3]]

    print("PASS: foot-point calculation")
    print("PASS: image grid conversion")
    print("PASS: duplicate suppression")
    print("PASS: movement between cells")
    print("PASS: elapsed-time window")
    print("PASS: empty cells excluded")
    print("PASS: window reset")
    print("PASS: plan projection")
    print("PASS: plan grid dimensions")
    print("PASS: out-of-bounds handling")
    print("PASS: invalid projection handling")
    print("PASS: compatibility validation")
    print("PASS: plan event metadata")
    print("HEATMAP SELFTEST PASSED")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="DineSight Heatmap")
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Run heatmap tests",
    )

    args = parser.parse_args()

    if args.selftest:
        run_selftest()
    else:
        parser.print_help()
