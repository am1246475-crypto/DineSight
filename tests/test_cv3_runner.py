"""Unit tests for camera configuration and independent worker supervision."""
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "cv"))
from runner import CameraRunner, load_camera_config  # noqa: E402

class FakeWorker:
    def __init__(self, camera):
        self.camera = camera
        self.alive = False
        self.starts = 0
        self.stopped = False
    def start(self): self.alive = True; self.starts += 1
    def is_alive(self): return self.alive
    def stop(self): self.alive = False; self.stopped = True
    def join(self, timeout=None): pass
    def status(self): return {"camera_id": self.camera["camera_id"], "status": "running" if self.alive else "stopped", "last_frame_at": None, "fps": None, "error": None}

def write_config(tmp_path, cameras, retry=None):
    path = tmp_path / "cameras.yaml"
    for camera in cameras:
        camera.setdefault("role", "counting")
    path.write_text(yaml.safe_dump({"cameras": cameras, "retry": retry or {"max_attempts": 2, "backoff_s": 2, "max_backoff_s": 8}}), encoding="utf-8")
    return path

def test_two_cameras_start_independent_workers(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0", "enabled": True, "role": "counting"},
        {"camera_id": "b", "source": "rtsp://b", "enabled": True, "role": "tables"},
    ])
    cfg = load_camera_config(str(path))
    made = []
    def factory(camera):
        w = FakeWorker(camera); made.append(w); return w
    runner = CameraRunner(cfg, worker_factory=factory)
    runner.start()
    assert len(made) == 2 and made[0] is not made[1]
    assert all(w.alive for w in made)
    runner.shutdown()

def test_duplicate_camera_ids_are_rejected(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0"}, {"camera_id": "a", "source": "1"},
    ])
    with pytest.raises(ValueError, match="duplicate camera_id"):
        load_camera_config(str(path))

def test_disabled_camera_is_not_started(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0", "enabled": False},
        {"camera_id": "b", "source": "1", "enabled": True},
    ])
    cfg = load_camera_config(str(path)); made = []
    runner = CameraRunner(cfg, worker_factory=lambda c: made.append(FakeWorker(c)) or made[-1])
    runner.start()
    assert [w.camera["camera_id"] for w in made] == ["b"]
    runner.shutdown()

def test_one_worker_failure_does_not_stop_another(tmp_path):
    path = write_config(tmp_path, [{"camera_id": "a", "source": "0"}, {"camera_id": "b", "source": "1"}])
    cfg = load_camera_config(str(path)); made = {}
    def factory(c): made[c["camera_id"]] = FakeWorker(c); return made[c["camera_id"]]
    runner = CameraRunner(cfg, worker_factory=factory)
    runner.start(); made["a"].alive = False
    runner.monitor_once()
    assert made["b"].alive
    assert runner.restarts["a"] == 1
    runner.shutdown()

def test_failed_workers_restart_according_to_policy(tmp_path):
    path = write_config(tmp_path, [{"camera_id": "a", "source": "0"}], {"max_attempts": 1, "backoff_s": 0, "max_backoff_s": 0})
    cfg = load_camera_config(str(path)); all_workers = []
    def factory(c):
        w = FakeWorker(c); all_workers.append(w); return w
    runner = CameraRunner(cfg, worker_factory=factory)
    runner.start(); all_workers[0].alive = False; runner.monitor_once()
    assert len(all_workers) == 2 and all_workers[1].alive
    all_workers[1].alive = False; runner.monitor_once()
    assert len(all_workers) == 2
    runner.shutdown()

def test_restart_backoff_is_respected(tmp_path):
    path = write_config(tmp_path, [{"camera_id": "a", "source": "0"}], {"max_attempts": 2, "backoff_s": 5, "max_backoff_s": 10})
    cfg = load_camera_config(str(path)); workers = []
    def factory(c):
        w = FakeWorker(c); workers.append(w); return w
    now = [100.0]
    runner = CameraRunner(cfg, worker_factory=factory, clock=lambda: now[0])
    runner.start(); workers[0].alive = False; runner.monitor_once()
    assert len(workers) == 2
    workers[1].alive = False; now[0] = 104; runner.monitor_once()
    assert len(workers) == 2
    now[0] = 105; runner.monitor_once()
    assert len(workers) == 3
    runner.shutdown()

def test_shutdown_terminates_all_workers(tmp_path):
    path = write_config(tmp_path, [{"camera_id": "a", "source": "0"}, {"camera_id": "b", "source": "1"}])
    cfg = load_camera_config(str(path)); made = []
    runner = CameraRunner(cfg, worker_factory=lambda c: made.append(FakeWorker(c)) or made[-1])
    runner.start(); runner.shutdown()
    assert all(w.stopped and not w.alive for w in made)

def test_identical_track_ids_are_camera_local_by_worker_isolation(tmp_path):
    path = write_config(tmp_path, [{"camera_id": "a", "source": "0"}, {"camera_id": "b", "source": "1"}])
    cfg = load_camera_config(str(path)); made = []
    runner = CameraRunner(cfg, worker_factory=lambda c: made.append(FakeWorker(c)) or made[-1])
    runner.start()
    assert made[0] is not made[1]
    assert made[0].camera["camera_id"] != made[1].camera["camera_id"]
    runner.shutdown()

def test_invalid_role_and_missing_enabled_source_rejected(tmp_path):
    bad_role = write_config(tmp_path, [{"camera_id": "a", "source": "0", "role": "unknown"}])
    with pytest.raises(ValueError, match="unsupported role"):
        load_camera_config(str(bad_role))
    missing = write_config(tmp_path, [{"camera_id": "a", "enabled": True}])
    with pytest.raises(ValueError, match="requires a source"):
        load_camera_config(str(missing))

def test_duplicate_table_ownership_rejected(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0", "table_ids": ["T1"]},
        {"camera_id": "b", "source": "1", "table_ids": ["T1"]},
    ])
    with pytest.raises(ValueError, match="assigned to both"):
        load_camera_config(str(path))

def test_camera_start_failure_is_isolated_and_reported_for_retry(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0"}, {"camera_id": "b", "source": "1"},
    ])
    cfg = load_camera_config(str(path)); made = {}
    class StartFailWorker(FakeWorker):
        def start(self):
            if self.camera["camera_id"] == "a":
                raise RuntimeError("camera process could not start")
            super().start()
    def factory(c):
        made[c["camera_id"]] = StartFailWorker(c); return made[c["camera_id"]]
    runner = CameraRunner(cfg, worker_factory=factory)
    runner.start()
    assert not made["a"].alive
    assert made["b"].alive
    assert made["a"].last_error == "camera process could not start"
    runner.shutdown()

def test_max_workers_prevents_unbounded_camera_processes(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "a", "source": "0"},
        {"camera_id": "b", "source": "1"},
    ])
    raw = yaml.safe_load(path.read_text())
    raw["max_workers"] = 1
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="exceed max_workers"):
        load_camera_config(str(path))

def test_worker_command_uses_camera_specific_settings():
    from worker import CameraWorker
    worker = CameraWorker({
        "camera_id": "wide", "source": "rtsp://camera/stream", "role": "tables",
        "tables_file": "tables.json", "table_ids": ["T1"],
        "cv": {"service_monitor": True, "visit_min_s": 2, "behavior": False},
    }, project_root=str(ROOT))
    command = worker.command()
    assert "--camera-id" in command and "wide" in command
    assert "--tables-file" in command and "tables.json" in command
    assert "--events-file" in command and "events_wide.jsonl" in command
    assert "--service-monitor" in command
    assert "--visit-min-s" in command
    assert "--no-behavior" in command

def test_multiple_table_cameras_require_explicit_ownership(tmp_path):
    path = write_config(tmp_path, [
        {"camera_id": "wide_a", "source": "rtsp://a", "role": "tables"},
        {"camera_id": "wide_b", "source": "rtsp://b", "role": "tables", "table_ids": ["T2"]},
    ])
    with pytest.raises(ValueError, match="explicit table_ids ownership"):
        load_camera_config(str(path))

def test_worker_passes_owned_table_ids_to_pipeline():
    from worker import CameraWorker
    worker = CameraWorker({"camera_id": "wide", "source": "0", "role": "tables",
                           "table_ids": ["T1", "T3"], "tables_file": "tables.json"},
                          project_root=str(ROOT))
    command = worker.command()
    assert command.count("--table-ids") == 2
    assert command[command.index("--table-ids") + 1] == "T1"
