"""Isolated OS-process worker for one DineSight camera pipeline."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional


class CameraWorker:
    def __init__(self, camera: dict, project_root: Optional[str] = None,
                 python_executable: Optional[str] = None, popen_factory=None):
        self.camera = dict(camera)
        self.project_root = Path(project_root or Path(__file__).resolve().parents[2])
        self.python_executable = python_executable or sys.executable
        self._popen_factory = popen_factory or subprocess.Popen
        self.process = None
        self.started_at = None
        self.last_error = None
        self.last_frame_at = None
        self.fps = None
        self.source_status = "starting"
        self._reader_thread = None

    def command(self) -> list[str]:
        main_file = self.project_root / "src" / "cv" / "main.py"
        cmd = [self.python_executable, "-u", str(main_file), "--source", str(self.camera["source"]),
               "--camera-id", str(self.camera["camera_id"]), "--mode", str(self.camera.get("role", "tables"))]
        cv = dict(self.camera.get("cv") or {})
        safe_camera_id = "".join(ch if ch.isalnum() or ch in "_.-" else "_"
                                  for ch in str(self.camera["camera_id"]))
        cv.setdefault("events_file", f"events_{safe_camera_id}.jsonl")
        if self.camera.get("table_ids"):
            cv.setdefault("tables_file", self.camera.get("tables_file", "tables.json"))
        if self.camera.get("plan_id"):
            cv.setdefault("plan_id", self.camera["plan_id"])
        if self.camera.get("calibration_path"):
            cv.setdefault("calibration", self.camera["calibration_path"])
        for table_id in self.camera.get("table_ids") or []:
            cmd.extend(["--table-ids", str(table_id)])
        boolean_optional = {"behavior", "staff_sticky", "staff_learn", "staff_learn_achromatic", "staff_identity_guard"}
        for key, value in cv.items():
            option = "--" + key.replace("_", "-")
            if isinstance(value, bool):
                if value:
                    cmd.append(option)
                elif key in boolean_optional:
                    cmd.append("--no-" + key.replace("_", "-"))
            elif isinstance(value, list):
                for item in value:
                    cmd.extend([option, str(item)])
            elif value is not None:
                cmd.extend([option, str(value)])
        return cmd

    def start(self) -> None:
        if self.is_alive():
            return
        env = os.environ.copy()
        self.process = self._popen_factory(
            self.command(), cwd=str(self.project_root), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.started_at = time.time()
        self.last_error = None
        self.source_status = "starting"
        self._reader_thread = threading.Thread(target=self._read_output, daemon=True)
        self._reader_thread.start()

    def _read_output(self) -> None:
        stream = getattr(self.process, "stdout", None)
        if stream is None:
            return
        try:
            for line in stream:
                line = line.rstrip("\r\n")
                if line.startswith("[worker-heartbeat]"):
                    try:
                        payload = json.loads(line[len("[worker-heartbeat]"):])
                        self.source_status = payload.get("status", self.source_status)
                        self.last_frame_at = payload.get("last_frame_at")
                        self.fps = payload.get("fps")
                        self.last_error = payload.get("error")
                    except (ValueError, TypeError):
                        self.last_error = "invalid worker heartbeat payload"
                elif line:
                    print(f"[{self.camera['camera_id']}] {line}", flush=True)
        except (OSError, ValueError) as exc:
            self.last_error = str(exc)

    def is_alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @property
    def returncode(self):
        return None if self.process is None else self.process.poll()

    def stop(self, timeout: float = 8.0) -> None:
        if not self.is_alive():
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2.0)
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)

    def join(self, timeout: Optional[float] = None) -> None:
        if self.process is not None:
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)

    def status(self) -> dict:
        alive = self.is_alive()
        if not alive:
            status = "failed" if self.last_error or self.returncode not in (0, None) else "stopped"
        elif self.source_status == "disconnected":
            status = "disconnected"
        else:
            status = self.source_status if self.source_status in ("starting", "connecting", "running", "disconnected") else "running"
        return {"camera_id": self.camera["camera_id"],
                "status": status,
                "last_frame_at": self.last_frame_at, "fps": self.fps,
                "error": self.last_error if self.last_error else (None if alive else self.returncode)}
