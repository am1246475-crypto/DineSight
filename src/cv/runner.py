"""Validated multi-camera process supervisor for DineSight."""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import yaml
except ImportError:  # pragma: no cover - clear configuration error
    yaml = None

try:
    from .worker import CameraWorker
except ImportError:
    from worker import CameraWorker

SUPPORTED_ROLES = {"counting", "tables", "room", "all"}
_ALLOWED_CV_KEYS = {
    "weights", "conf", "imgsz", "device", "with_reid", "tables_file",
    "occupy_after", "free_after", "gap_tolerance", "staff_zone",
    "customer_zone", "uniform", "staff_min_seconds", "staff_zone_dwell",
    "staff_zone_visits", "staff_sticky", "behavior", "behavior_window",
    "behavior_min_tables", "heatmap_space", "plan_id", "calibration",
    "frame_skip", "width", "api_url", "events_file", "kafka_broker",
    "kafka_topic", "service_monitor", "no_service_monitor", "visit_min_s",
    "visit_max_s", "visit_debounce_s", "service_event_dispatch",
    "staff_learn", "staff_learn_similarity", "staff_learn_margin",
    "staff_learn_achromatic", "staff_evidence_window", "staff_identity_similarity",
    "staff_identity_guard", "staff_color_ratio", "staff_debug", "service_zone",
    "service_corridor", "room", "room_file", "count_window", "count_interval",
    "stable_frames", "door_timeout", "outside", "door", "inside", "anchor",
    "table", "table_ids", "show", "out_video", "realtime", "loop",
    "show_heatmap", "heatmap_sigma", "heatmap_footpoint_radius",
    "heatmap_blur_sigma", "heatmap_opacity", "heatmap_decay",
    "heatmap_min_confidence", "heatmap_colormap", "heatmap_snapshot",
}


def load_camera_config(path: str) -> dict:
    if yaml is None:
        raise RuntimeError("PyYAML is required to load cameras.yaml (pip install pyyaml)")
    config_path = Path(path).resolve()
    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    if not isinstance(raw, dict) or not isinstance(raw.get("cameras"), list):
        raise ValueError("camera config must contain a top-level 'cameras' list")
    cameras = raw["cameras"]
    max_workers = raw.get("max_workers", 4)
    if not isinstance(max_workers, int) or isinstance(max_workers, bool) or max_workers < 1:
        raise ValueError("max_workers must be a positive integer")
    enabled_count = sum(1 for c in cameras if isinstance(c, dict) and c.get("enabled", True))
    if enabled_count > max_workers:
        raise ValueError(f"{enabled_count} enabled cameras exceed max_workers={max_workers}")
    ids, owners = set(), {}
    enabled_table_cameras = []
    for index, camera in enumerate(cameras):
        if not isinstance(camera, dict):
            raise ValueError(f"cameras[{index}] must be a mapping")
        camera_id = str(camera.get("camera_id", "")).strip()
        if not camera_id:
            raise ValueError(f"cameras[{index}] is missing camera_id")
        if camera_id in ids:
            raise ValueError(f"duplicate camera_id: {camera_id}")
        ids.add(camera_id)
        role = camera.get("role", "tables")
        if role not in SUPPORTED_ROLES:
            raise ValueError(f"camera {camera_id}: unsupported role {role!r}")
        enabled = camera.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"camera {camera_id}: enabled must be boolean")
        source = camera.get("source")
        if enabled and (source is None or isinstance(source, bool) or str(source).strip() == ""):
            raise ValueError(f"enabled camera {camera_id} requires a source (non-empty valid source)")
        if enabled and isinstance(source, int) and source < 0:
            raise ValueError(f"camera {camera_id}: webcam source index must be non-negative")
        if enabled and isinstance(source, str) and not source.isdigit() and not source.lower().startswith(("rtsp://", "rtsps://", "rtmp://", "http://", "https://")):
            source_path = Path(source)
            if not source_path.is_absolute():
                source_path = config_path.parent.parent / source_path
            if not source_path.is_file():
                raise ValueError(f"camera {camera_id}: source file not found: {source_path}")
        cv = camera.get("cv") or {}
        if not isinstance(cv, dict):
            raise ValueError(f"camera {camera_id}: cv must be a mapping")
        unknown = set(cv) - _ALLOWED_CV_KEYS
        if unknown:
            raise ValueError(f"camera {camera_id}: unsupported cv options: {sorted(unknown)}")
        if cv.get("heatmap_space") == "plan":
            calibration = camera.get("calibration_path") or cv.get("calibration")
            plan_id = camera.get("plan_id") or cv.get("plan_id")
            if not calibration or not plan_id:
                raise ValueError(f"camera {camera_id}: plan-space processing requires calibration_path and plan_id")
            calibration_path = Path(calibration)
            if not calibration_path.is_absolute():
                calibration_path = config_path.parent.parent / calibration_path
            if not calibration_path.is_file():
                raise ValueError(f"camera {camera_id}: calibration file not found: {calibration_path}")
        table_ids = camera.get("table_ids", []) or []
        if enabled and role in ("tables", "all"):
            enabled_table_cameras.append((camera_id, bool(table_ids)))
        if not isinstance(table_ids, list):
            raise ValueError(f"camera {camera_id}: table_ids must be a list")
        for table_id in table_ids:
            if not isinstance(table_id, str) or not table_id.strip():
                raise ValueError(f"camera {camera_id}: table_ids entries must be non-empty strings")
            if table_id in owners:
                raise ValueError(f"table {table_id!r} is assigned to both {owners[table_id]} and {camera_id}")
            owners[table_id] = camera_id
        camera.setdefault("enabled", True)
        camera.setdefault("role", "tables")
        camera["camera_id"] = camera_id
    if len(enabled_table_cameras) > 1 and any(not has_ownership for _, has_ownership in enabled_table_cameras):
        missing_owners = [cid for cid, has_ownership in enabled_table_cameras if not has_ownership]
        raise ValueError(f"multiple table cameras require explicit table_ids ownership: {missing_owners}")
    return {**raw, "cameras": cameras, "retry": raw.get("retry") or {}}


class CameraRunner:
    """Supervise independent camera workers with bounded exponential backoff."""
    def __init__(self, config: dict, worker_factory: Callable[..., Any] = CameraWorker,
                 heartbeat_callback: Optional[Callable[[dict], None]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.config = config
        self.max_workers = int(config.get("max_workers", 4))
        enabled_count = sum(1 for c in config["cameras"] if c.get("enabled", True))
        if enabled_count > self.max_workers:
            raise ValueError(f"{enabled_count} enabled cameras exceed max_workers={self.max_workers}")
        retry = config.get("retry") or {}
        self.max_restarts = int(retry.get("max_attempts", 3))
        self.backoff_s = float(retry.get("backoff_s", 2.0))
        self.max_backoff_s = float(retry.get("max_backoff_s", 30.0))
        self.poll_interval_s = float(retry.get("poll_interval_s", 1.0))
        if self.max_restarts < 0 or min(self.backoff_s, self.max_backoff_s, self.poll_interval_s) < 0:
            raise ValueError("retry limits and intervals must be non-negative")
        self.worker_factory = worker_factory
        self.heartbeat_callback = heartbeat_callback
        self.clock, self.sleep = clock, sleep
        self.workers: dict[str, Any] = {}
        self.restarts: dict[str, int] = {}
        self.next_restart: dict[str, float] = {}
        self._stopping = False

    def start(self) -> None:
        for camera in self.config["cameras"]:
            if not camera.get("enabled", True):
                continue
            cid = camera["camera_id"]
            worker = self.worker_factory(camera)
            self.workers[cid] = worker
            self.restarts[cid] = 0
            try:
                worker.start()
            except Exception as exc:
                worker.last_error = str(exc)
                self.next_restart[cid] = self.clock() + self.backoff_s
            self._report(worker)

    def _report(self, worker: Any) -> None:
        if self.heartbeat_callback is not None:
            try:
                self.heartbeat_callback(worker.status())
            except Exception as exc:
                print(f"[runner] heartbeat callback failed: {exc}")

    def monitor_once(self) -> None:
        now = self.clock()
        camera_by_id = {c["camera_id"]: c for c in self.config["cameras"]}
        for cid, worker in list(self.workers.items()):
            if worker.is_alive():
                self._report(worker)
                continue
            attempts = self.restarts[cid]
            if attempts >= self.max_restarts:
                self._report(worker)
                continue
            due = self.next_restart.get(cid, now)
            if now < due:
                continue
            worker.join(timeout=0)
            replacement = self.worker_factory(camera_by_id[cid])
            self.workers[cid] = replacement
            try:
                replacement.start()
            except Exception as exc:
                replacement.last_error = str(exc)
            attempts += 1
            self.restarts[cid] = attempts
            delay = min(self.backoff_s * (2 ** (attempts - 1)), self.max_backoff_s)
            self.next_restart[cid] = now + delay
            self._report(replacement)

    def run_forever(self) -> None:
        self.start()
        try:
            while not self._stopping:
                self.monitor_once()
                self.sleep(self.poll_interval_s)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self._stopping = True
        for worker in self.workers.values():
            try:
                worker.stop()
                worker.join(timeout=2.0)
            except Exception as exc:
                print(f"[runner] worker shutdown failed: {exc}")
            finally:
                self._report(worker)


def post_camera_heartbeat(status: dict) -> None:
    """Best-effort POST of a worker heartbeat to the Data-2 API.

    Disabled unless ``DINESIGHT_API_URL`` is set. Runs in a daemon thread so a
    slow or unreachable API never stalls camera supervision.
    """
    api_url = os.getenv("DINESIGHT_API_URL", "").rstrip("/")
    if not api_url:
        return

    camera_id = status.get("camera_id")
    if not camera_id:
        return

    payload = {
        "status": status.get("status", "unknown"),
        "last_frame_at": status.get("last_frame_at"),
        "fps": status.get("fps"),
        "error": (
            str(status.get("error"))
            if status.get("error") is not None
            else None
        ),
    }

    url = (
        f"{api_url}/cameras/"
        f"{urllib.parse.quote(str(camera_id), safe='')}/heartbeat"
    )

    def _send() -> None:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                response.read()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"[runner] camera heartbeat failed for {camera_id}: {exc}")

    threading.Thread(target=_send, daemon=True).start()


def main(config_path: str) -> None:
    config = load_camera_config(config_path)
    enabled = [c for c in config["cameras"] if c.get("enabled", True)]
    if not enabled:
        raise SystemExit("camera configuration has no enabled cameras")
    print(f"[runner] starting {len(enabled)} independent camera worker(s)")

    def heartbeat_callback(status: dict) -> None:
        print(f"[camera-health] {status}")
        post_camera_heartbeat(status)

    runner = CameraRunner(config, heartbeat_callback=heartbeat_callback)
    runner.run_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    main(parser.parse_args().config)
