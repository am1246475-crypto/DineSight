
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


class HeatmapAggregator:
    """
    Aggregate person movement into a 32x18 heatmap.

    Each cell counts how many times a tracked person enters it.
    A new heatmap event is generated every 60 seconds.
    """

    def __init__(self, camera_id: str = "hall"):
        self.camera_id = camera_id

        self.grid_width = 32
        self.grid_height = 18

        self.cell_visits: Dict[Tuple[int, int], int] = {}
        self.track_last_cell: Dict[int, Tuple[int, int]] = {}

        self.window_seconds = 60
        self.window_start: Optional[float] = None

    @staticmethod
    def get_foot_point(
        bbox: List[float]
    ) -> Tuple[float, float]:
        """Return the bottom-center point of a bounding box."""

        if len(bbox) != 4:
            raise ValueError("Bounding box must contain 4 values")

        x1, y1, x2, y2 = bbox

        foot_x = (x1 + x2) / 2
        foot_y = y2

        return foot_x, foot_y

    def get_grid_cell(
        self,
        foot_x: float,
        foot_y: float,
        frame_width: int,
        frame_height: int
    ) -> Tuple[int, int]:
        """Convert a pixel coordinate into a normalized grid cell."""

        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Frame dimensions must be positive")

        normalized_x = foot_x / frame_width
        normalized_y = foot_y / frame_height

        # Keep coordinates inside the grid boundaries.
        normalized_x = max(0.0, min(normalized_x, 0.999999))
        normalized_y = max(0.0, min(normalized_y, 0.999999))

        cell_x = int(normalized_x * self.grid_width)
        cell_y = int(normalized_y * self.grid_height)

        return cell_x, cell_y

    def update_tracks(
        self,
        tracks: List[Dict[str, Any]],
        frame_width: int,
        frame_height: int
    ) -> None:
        """
        Update heatmap using tracker output.

        A visit is counted only when a track enters a different cell.
        Repeated frames in the same cell do not increase the count.
        """

        for track in tracks:
            track_id = track.get("track_id")
            bbox = track.get("bbox")

            if track_id is None or bbox is None:
                continue

            foot_x, foot_y = self.get_foot_point(bbox)

            cell = self.get_grid_cell(
                foot_x,
                foot_y,
                frame_width,
                frame_height
            )

            previous_cell = self.track_last_cell.get(track_id)

            if previous_cell != cell:
                self.cell_visits[cell] = (
                    self.cell_visits.get(cell, 0) + 1
                )

            self.track_last_cell[track_id] = cell

    def create_event(self, timestamp: float) -> Dict[str, Any]:
        """Create a Heatmap event using the current aggregation data."""

        cells = [
            [cell_x, cell_y, visits]
            for (cell_x, cell_y), visits in sorted(
                self.cell_visits.items()
            )
            if visits > 0
        ]

        return {
            "camera_id": self.camera_id,
            "event_type": "heatmap",
            "track_id": None,
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat().replace("+00:00", "Z"),
            "meta": {
                "grid": [self.grid_width, self.grid_height],
                "window_s": self.window_seconds,
                "cells": cells
            }
        }

    def process_window(
        self,
        timestamp: float
    ) -> Optional[Dict[str, Any]]:
        """
        Check whether 60 seconds have elapsed.

        Uses elapsed timestamps, not frame counts.
        Generates an event and resets aggregation after each window.
        """

        if self.window_start is None:
            self.window_start = timestamp
            return None

        elapsed = timestamp - self.window_start

        if elapsed < self.window_seconds:
            return None

        event = self.create_event(timestamp)

        # Reset data for the next aggregation window.
        self.cell_visits.clear()
        self.track_last_cell.clear()

        self.window_start = timestamp

        return event


def run_selftest() -> None:
    """Run Heatmap tests without requiring a camera or Kafka."""

    # 1. Foot-point calculation
    foot = HeatmapAggregator.get_foot_point(
        [100, 50, 200, 250]
    )
    assert foot == (150, 250), f"Wrong foot point: {foot}"

    # 2. Coordinate-to-grid conversion
    heatmap = HeatmapAggregator(camera_id="hall")

    cell = heatmap.get_grid_cell(
        foot[0], foot[1], 640, 360
    )
    assert cell == (7, 12), f"Wrong grid cell: {cell}"

    # 3. Aggregation and duplicate suppression
    tracks = [
        {"track_id": 1, "bbox": [100, 50, 200, 250]}
    ]

    heatmap.update_tracks(tracks, 640, 360)
    heatmap.update_tracks(tracks, 640, 360)

    assert heatmap.cell_visits == {
        (7, 12): 1
    }, f"Duplicate visit detected: {heatmap.cell_visits}"

    # Moving to another cell should count a new visit.
    moved_tracks = [
        {"track_id": 1, "bbox": [300, 50, 400, 250]}
    ]

    heatmap.update_tracks(moved_tracks, 640, 360)

    assert heatmap.cell_visits.get((17, 12)) == 1

    # 4. Time window and sparse-frame simulation.
    heatmap = HeatmapAggregator(camera_id="hall")
    event = None

    sparse_timestamps = [0, 15, 30, 45, 59, 60]

    for ts in sparse_timestamps:
        heatmap.update_tracks(tracks, 640, 360)
        result = heatmap.process_window(ts)

        if result is not None:
            event = result

        if ts < 60:
            assert result is None, (
                f"Event generated too early at {ts}s"
            )

    assert event is not None, "No event generated at 60 seconds"
    assert event["meta"]["window_s"] == 60

    # 5. Empty cells must be excluded.
    empty_heatmap = HeatmapAggregator(camera_id="hall")
    empty_event = empty_heatmap.create_event(60)

    assert empty_event["meta"]["cells"] == []

    # 6. Event contract.
    assert event["camera_id"] == "hall"
    assert event["event_type"] == "heatmap"
    assert event["track_id"] is None
    assert event["meta"]["grid"] == [32, 18]
    assert event["meta"]["cells"] == [[7, 12, 1]]
    assert event["timestamp"].endswith("Z")

    # 7. Window reset.
    assert heatmap.cell_visits == {}, (
        "Cell visits were not reset"
    )
    assert heatmap.track_last_cell == {}, (
        "Track cell history was not reset"
    )
    assert heatmap.window_start == 60

    print("PASS: foot-point calculation")
    print("PASS: coordinate-to-grid conversion")
    print("PASS: cell aggregation and duplicate suppression")
    print("PASS: 60-second aggregation window")
    print("PASS: sparse frames / frame-skip simulation")
    print("PASS: empty cells excluded")
    print("PASS: Heatmap event contract")
    print("PASS: aggregation reset")
    print("HEATMAP SELFTEST PASSED")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="DineSight Heatmap"
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Run Heatmap tests without camera or Kafka"
    )

    args = parser.parse_args()

    if args.selftest:
        run_selftest()
    else:
        parser.print_help()
