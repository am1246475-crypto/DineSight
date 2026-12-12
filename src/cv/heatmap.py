from datetime import datetime, timezone, timedelta
from math import ceil
from typing import Any, Dict, List, Optional, Tuple

import cv2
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
        Projects camera foot-points into floor-plan coordinates, then maps
        them into a grid. Real calibrations use metres; synthetic calibrations
        use abstract synthetic units and add ``units``/``synthetic`` metadata
        to the event. The legacy ``grid_cell_m`` event key is retained for
        backend compatibility.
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
            self.calibration_units = None
            self.calibration_is_synthetic = False

        else:
            if calibration is None:
                raise ValueError("Plan heatmap requires a valid calibration")

            required_attributes = (
                "camera_id",
                "plan_id",
                "H",
            )

            for attribute in required_attributes:
                if not hasattr(calibration, attribute):
                    raise ValueError(
                        f"Calibration is missing required field: {attribute}"
                    )

            # Real calibrations expose plan_size_m/grid_cell_m. Synthetic
            # calibrations expose plan_size/grid_cell in synthetic units. Both
            # are accepted; the event keeps the legacy grid_cell_m key.
            plan_size = getattr(calibration, "plan_size", None)
            if plan_size is None:
                plan_size = getattr(calibration, "plan_size_m", None)

            grid_cell = getattr(calibration, "grid_cell", None)
            if grid_cell is None:
                grid_cell = getattr(calibration, "grid_cell_m", None)

            if plan_size is None or grid_cell is None:
                raise ValueError(
                    "Calibration is missing plan size or grid cell size"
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

            self.plan_width_m = float(plan_size[0])
            self.plan_height_m = float(plan_size[1])
            self.grid_cell_m = float(grid_cell)

            self.calibration_units = getattr(calibration, "units", None)
            self.calibration_is_synthetic = bool(
                getattr(calibration, "synthetic", False)
            )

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

        # Public grid convention: [width, height] for every space. Plan mode also
        # exposes grid_shape=[rows, columns] as optional CV-only metadata.
        meta = {
            "space": self.space,
            "grid": [self.grid_width, self.grid_height],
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

            # Additive labels only; real-world events keep their existing shape.
            if self.calibration_units:
                meta["units"] = self.calibration_units
            if self.calibration_is_synthetic:
                meta["synthetic"] = True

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


_COLORMAPS = {
    "jet": cv2.COLORMAP_JET,
    "turbo": cv2.COLORMAP_TURBO,
    "inferno": cv2.COLORMAP_INFERNO,
    "magma": cv2.COLORMAP_MAGMA,
    "plasma": cv2.COLORMAP_PLASMA,
    "rainbow": cv2.COLORMAP_RAINBOW,
}


class CameraViewDensityHeatmap:
    """Smooth foot-traffic heatmap rendered directly on camera pixels.

    This is deliberately separate from :class:`HeatmapAggregator`:

    * ``HeatmapAggregator`` produces the public grid/event contract.
    * ``CameraViewDensityHeatmap`` produces a visual ``float32`` density map
      in camera-image coordinates and never touches floor-plan coordinates.

    Each tracked person contributes a Gaussian stamp at the bottom-centre of
    their bounding box. Density decays exponentially with time so a stationary
    detection reaches a bounded equilibrium instead of accumulating forever.
    """

    def __init__(
        self,
        sigma: float = 14.0,
        footpoint_radius: int = 28,
        opacity: float = 0.55,
        decay_per_second: float = 0.02,
        min_confidence: float = 0.35,
        blur_sigma: float = 10.0,
        colormap: str = "jet",
        normalization_percentile: float = 99.5,
        display_threshold: float = 0.03,
    ):
        if sigma <= 0:
            raise ValueError("sigma must be positive")
        if footpoint_radius < 1:
            raise ValueError("footpoint_radius must be at least 1")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("opacity must be between 0 and 1")
        if decay_per_second < 0:
            raise ValueError("decay_per_second cannot be negative")
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1")
        if blur_sigma < 0:
            raise ValueError("blur_sigma cannot be negative")
        if colormap not in _COLORMAPS:
            raise ValueError(
                f"Unknown colormap {colormap!r}; choose one of "
                f"{sorted(_COLORMAPS)}"
            )
        if not 0.0 < normalization_percentile <= 100.0:
            raise ValueError("normalization_percentile must be in (0, 100]")
        if not 0.0 <= display_threshold < 1.0:
            raise ValueError("display_threshold must be in [0, 1)")

        self.sigma = float(sigma)
        self.footpoint_radius = int(footpoint_radius)
        self.opacity = float(opacity)
        self.decay_per_second = float(decay_per_second)
        self.min_confidence = float(min_confidence)
        self.blur_sigma = float(blur_sigma)
        self.colormap = colormap
        self.normalization_percentile = float(normalization_percentile)
        self.display_threshold = float(display_threshold)

        self._density: Optional[np.ndarray] = None
        self._shape: Optional[Tuple[int, int]] = None
        self._last_timestamp: Optional[float] = None
        self._kernel_cache: Dict[Tuple[int, float], np.ndarray] = {}

        self.samples = 0
        self.skipped_low_confidence = 0
        self.skipped_invalid = 0

    @property
    def density(self) -> Optional[np.ndarray]:
        """Read-only view of the accumulated pixel-space density map."""
        return None if self._density is None else self._density

    @property
    def shape(self) -> Optional[Tuple[int, int]]:
        return self._shape

    def reset(
        self,
        frame_width: Optional[int] = None,
        frame_height: Optional[int] = None,
    ) -> None:
        """Clear density and, optionally, seed the frame dimensions."""
        if frame_width is not None and frame_height is not None:
            self._ensure_density(int(frame_height), int(frame_width))
        else:
            self._density = None
            self._shape = None
        self._last_timestamp = None
        self.samples = 0
        self.skipped_low_confidence = 0
        self.skipped_invalid = 0

    def _ensure_density(self, frame_height: int, frame_width: int) -> None:
        if frame_width <= 0 or frame_height <= 0:
            raise ValueError("Frame dimensions must be positive")

        shape = (int(frame_height), int(frame_width))
        if self._density is None or self._shape != shape:
            # A source-resolution change starts a fresh coordinate system.
            self._density = np.zeros(shape, dtype=np.float32)
            self._shape = shape
            self._last_timestamp = None
            self.samples = 0
            self.skipped_low_confidence = 0
            self.skipped_invalid = 0

    def _kernel(self) -> np.ndarray:
        key = (self.footpoint_radius, self.sigma)
        cached = self._kernel_cache.get(key)
        if cached is not None:
            return cached

        radius = self.footpoint_radius
        coords = np.arange(-radius, radius + 1, dtype=np.float32)
        xx, yy = np.meshgrid(coords, coords)
        kernel = np.exp(-(xx * xx + yy * yy) / (2.0 * self.sigma * self.sigma))
        total = float(kernel.sum())
        if total > 0:
            kernel /= total
        kernel = kernel.astype(np.float32)
        self._kernel_cache[key] = kernel
        return kernel

    def _decay(self, timestamp: Optional[float]) -> None:
        if self._density is None:
            return
        if timestamp is None or not np.isfinite(timestamp):
            return

        now = float(timestamp)
        if self._last_timestamp is not None and self.decay_per_second > 0:
            elapsed = now - self._last_timestamp
            if elapsed > 0:
                self._density *= np.float32(
                    np.exp(-self.decay_per_second * elapsed)
                )
        self._last_timestamp = now

    def _stamp(self, x: int, y: int) -> None:
        if self._density is None:
            return

        kernel = self._kernel()
        radius = self.footpoint_radius
        height, width = self._shape

        x0 = max(0, x - radius)
        x1 = min(width, x + radius + 1)
        y0 = max(0, y - radius)
        y1 = min(height, y + radius + 1)

        kx0 = x0 - (x - radius)
        kx1 = kx0 + (x1 - x0)
        ky0 = y0 - (y - radius)
        ky1 = ky0 + (y1 - y0)

        self._density[y0:y1, x0:x1] += kernel[ky0:ky1, kx0:kx1]

    def update_tracks(
        self,
        tracks: List[Dict[str, Any]],
        frame_width: int,
        frame_height: int,
        timestamp: Optional[float] = None,
    ) -> None:
        """Accumulate Gaussian footpoint samples from tracked people."""
        self._ensure_density(frame_height, frame_width)
        self._decay(timestamp)

        for track in tracks:
            bbox = track.get("bbox")
            if bbox is None:
                continue
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                self.skipped_invalid += 1
                continue

            confidence = track.get("conf", track.get("confidence", 1.0))
            try:
                confidence = float(confidence)
            except (TypeError, ValueError):
                self.skipped_invalid += 1
                continue

            if not np.isfinite(confidence):
                self.skipped_invalid += 1
                continue
            if confidence < self.min_confidence:
                self.skipped_low_confidence += 1
                continue

            try:
                foot_x, foot_y = HeatmapAggregator.get_foot_point(list(bbox))
            except (TypeError, ValueError):
                self.skipped_invalid += 1
                continue

            if not (np.isfinite(foot_x) and np.isfinite(foot_y)):
                self.skipped_invalid += 1
                continue

            x = int(round(foot_x))
            y = int(round(foot_y))
            x = max(0, min(x, frame_width - 1))
            y = max(0, min(y, frame_height - 1))

            self._stamp(x, y)
            self.samples += 1

    def normalized_density(
        self,
        blur_sigma: Optional[float] = None,
    ) -> np.ndarray:
        """Return a robustly normalised, blurred density map in ``[0, 1]``."""
        if self._density is None:
            return np.zeros((1, 1), dtype=np.float32)

        sigma = self.blur_sigma if blur_sigma is None else float(blur_sigma)
        if sigma < 0:
            raise ValueError("blur_sigma cannot be negative")

        density = self._density
        if sigma > 0:
            density = cv2.GaussianBlur(density, (0, 0), sigmaX=sigma)

        peak = float(density.max())
        if peak <= 0:
            return np.zeros_like(density, dtype=np.float32)

        positive = density[density > 0]
        level = float(
            np.percentile(positive, self.normalization_percentile)
        ) if positive.size else peak
        # Prevent a single extreme outlier from making everything else vanish.
        level = max(level, peak * 0.35)
        if level <= 0:
            return np.zeros_like(density, dtype=np.float32)

        # Soft saturation: strictly increasing and asymptotic, so a hot
        # footpoint never produces a flat clipped plateau.
        scaled = density / level
        normalized = 1.0 - np.exp(-1.5 * scaled)

        threshold = self.display_threshold
        if threshold > 0:
            normalized = np.clip(
                (normalized - threshold) / (1.0 - threshold),
                0.0,
                1.0,
            )

        return normalized.astype(np.float32)

    def colorized(
        self,
        normalized: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """Return a BGR heatmap image for the current density."""
        if normalized is None:
            normalized = self.normalized_density()
        color_index = np.clip(normalized * 255.0, 0, 255).astype(np.uint8)
        return cv2.applyColorMap(color_index, _COLORMAPS[self.colormap])

    def apply(
        self,
        frame: np.ndarray,
        opacity: Optional[float] = None,
        blur_sigma: Optional[float] = None,
        colormap: Optional[str] = None,
    ) -> np.ndarray:
        """Alpha-blend the smooth heatmap onto ``frame`` in place."""
        if not isinstance(frame, np.ndarray) or frame.ndim != 3:
            raise ValueError("frame must be a BGR image")

        height, width = frame.shape[:2]
        if self._density is None or self._shape != (height, width):
            return frame

        normalized = self.normalized_density(blur_sigma=blur_sigma)
        if float(normalized.max()) <= 0:
            return frame

        color_name = self.colormap if colormap is None else colormap
        if color_name not in _COLORMAPS:
            raise ValueError(f"Unknown colormap {color_name!r}")

        alpha_value = self.opacity if opacity is None else float(opacity)
        if not 0.0 <= alpha_value <= 1.0:
            raise ValueError("opacity must be between 0 and 1")

        color_index = np.clip(normalized * 255.0, 0, 255).astype(np.uint8)
        heat = cv2.applyColorMap(color_index, _COLORMAPS[color_name])

        alpha = (alpha_value * normalized)[..., None]
        blended = (
            frame.astype(np.float32) * (1.0 - alpha)
            + heat.astype(np.float32) * alpha
        )
        np.copyto(frame, np.clip(blended, 0, 255).astype(np.uint8))
        return frame

    def render(self, frame: np.ndarray, **kwargs: Any) -> np.ndarray:
        """Return a blended copy, leaving the input frame untouched."""
        output = frame.copy()
        return self.apply(output, **kwargs)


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
