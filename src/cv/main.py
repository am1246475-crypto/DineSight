"""
cv/main.py  --  CV pipeline for ONE camera:
source (file / RTSP / webcam) -> detect() -> Tracker.update() -> BehaviorTracker -> StaffClassifier -> analyzer -> events -> API

--mode counting  (default)  entrance camera: ZoneCounter  -> "enter" / "exit" events
--mode tables               wide camera:     TableMonitor -> "table_occupied" / "table_free" events
--mode room                 wide camera:     RoomCounter  -> "room_count" event every ~10 s (people in the hall)
--mode all                  all-in-one:      runs entry/exit, room count, and table occupancy simultaneously

Run it from inside the cv/ folder (it imports detection.py, tracking.py, counting.py, tables.py):

# test on a video file, no backend yet (events are printed and saved to events.jsonl)
python main.py --source test.mp4 --show --realtime

# set your own zones (normalized 0..1, quote the value because of the ';')
python main.py --source test.mp4 --show \
--outside "0,0;0.3,0;0.3,1;0,1" --door "0.3,0;0.7,0;0.7,1;0.3,1" --inside "0.7,0;1,0;1,1;0.7,1"

# wide camera: table occupancy (tables.json = {"T1": [[x, y], ...], ...}, normalized 0..1)
python main.py --mode tables --source hall.mp4 --tables-file tables.json --show --realtime
python main.py --mode tables --source hall.mp4 --table "T1=0.4,0.4;0.6,0.4;0.6,0.7;0.4,0.7" --show

# wide camera: people in the room (hall polygon normalized 0..1, default = the whole frame)
python main.py --mode room --source hall.mp4 --show --realtime
python main.py --mode room --source hall.mp4 --room "0.05,0.1;0.95,0.1;0.95,0.95;0.05,0.95" --show

# all-in-one: entrance count + room count + table occupancy on a single video
python main.py --mode all --source hall.mp4 --tables-file tables.json --show

# staff vs customers (draw an exclusive staff-only area + optional customer queue)
python main.py --mode room --source hall.mp4 --show --staff-debug \
--staff-zone "0.47,0.0;0.69,0.0;0.69,0.24;0.47,0.24" \
--customer-zone "0.47,0.24;0.72,0.24;0.72,0.38;0.47,0.38"

# RTSP camera (or the local MediaMTX test stream), send events to the backend
python main.py --source rtsp://localhost:8554/entrance --camera-id entrance \
--api-url http://localhost:8000/events --frame-skip 2

Keys: press 'q' in the preview window to stop (or Ctrl+C in the terminal).
"""

from __future__ import annotations
from datetime import datetime, timezone

import argparse
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

# Ensure root and backend paths are in sys.path regardless of execution directory
_ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))
_BACKEND_DIR = _ROOT_DIR / "src" / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


try:
    from .behavior import BehaviorTracker
    from .counting import (
        DEFAULT_DOOR,
        DEFAULT_INSIDE,
        DEFAULT_OUTSIDE,
        ZoneCounter,
        parse_polygon,
    )
    from .detection import detect, load_model
    from .room_count import DEFAULT_ROOM, RoomCounter, load_room_file
    from .staff import (
        StaffClassifier,
        UniformColor,
        annotate as annotate_staff,
        parse_polygon as parse_staff_polygon,
    )
    from .tables import TableMonitor, load_tables_file, parse_table
    from .tracking import Tracker
    from .heatmap import HeatmapAggregator
    from .heatmap import CameraViewDensityHeatmap
    from .calibration import load_calibration

except ImportError:
    from behavior import BehaviorTracker
    from counting import (
        DEFAULT_DOOR,
        DEFAULT_INSIDE,
        DEFAULT_OUTSIDE,
        ZoneCounter,
        parse_polygon,
    )
    from detection import detect, load_model
    from room_count import DEFAULT_ROOM, RoomCounter, load_room_file
    from staff import (
        StaffClassifier,
        UniformColor,
        annotate as annotate_staff,
        parse_polygon as parse_staff_polygon,
    )
    from tables import TableMonitor, load_tables_file, parse_table
    from tracking import Tracker
    from heatmap import HeatmapAggregator
    from heatmap import CameraViewDensityHeatmap
    from calibration import load_calibration


try:
    from src.backend.kafka.producer import DineSightKafkaProducer
except ImportError:
    try:
        from kafka.producer import DineSightKafkaProducer
    except ImportError:
        DineSightKafkaProducer = None


# ====================================================================== resize
def resize_frame(frame, target_width: int):
    """Shrink a frame to `target_width` (keeping the aspect ratio). Never enlarges.
    Detection, tracking, counting and drawing all use this SAME resized frame, so the
    line, the boxes and the pixel margins always live in one coordinate system."""
    h, w = frame.shape[:2]
    if target_width <= 0 or w <= target_width:
        return frame
    scale = target_width / float(w)
    return cv2.resize(
        frame,
        (target_width, max(1, int(round(h * scale)))),
        interpolation=cv2.INTER_AREA,
    )


# ====================================================================== frame source
class FrameSource:
    """Video file, webcam index, or RTSP/HTTP stream.

    * Files   : every frame is returned, in order (optionally paced to the real fps).
    * Streams : a reader thread always keeps only the LATEST frame, so a slow model
      never builds up delay, and the connection is reopened if it drops.
    """

    STREAM_PREFIXES = ("rtsp://", "rtmp://", "http://", "https://")

    def __init__(
        self,
        source: str,
        realtime: bool = False,
        loop: bool = False,
        reconnect_delay: float = 2.0,
    ):
        self.source: Any = int(source) if source.isdigit() else source
        self.is_stream = isinstance(self.source, int) or str(source).lower().startswith(
            self.STREAM_PREFIXES
        )
        self.realtime = realtime and not self.is_stream
        self.loop = loop and not self.is_stream
        self.reconnect_delay = reconnect_delay

        self._cap: Optional[cv2.VideoCapture] = None
        self._next_t: Optional[float] = None
        self._cond = threading.Condition()
        self._latest = None
        self._seq = 0
        self._returned = 0
        self._stopped = False
        self._thread: Optional[threading.Thread] = None
        self.connected = False
        self.last_frame_at: Optional[float] = None
        self.source_error: Optional[str] = None

        opened = self._open()
        if self.is_stream:
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()
        elif not opened:
            raise RuntimeError(f"Could not open video file: {source}")

    @property
    def fps(self) -> float:
        fps = self._cap.get(cv2.CAP_PROP_FPS) if self._cap is not None else 0.0
        return fps if fps and fps > 1 else 25.0

    def _open(self) -> bool:
        if self._cap is not None:
            self._cap.release()
        if self.is_stream and isinstance(self.source, str):
            cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)
        else:
            cap = cv2.VideoCapture(self.source)
        if self.is_stream:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap
        self.connected = bool(cap.isOpened())
        self.source_error = None if self.connected else "source is not opened"
        return self.connected

    def _reader(self) -> None:
        while not self._stopped:
            if self._cap is None or not self._cap.isOpened():
                print(f"[source] (re)connecting to {self.source} ...")
                time.sleep(self.reconnect_delay)
                self._open()
                continue
            ok, frame = self._cap.read()
            if not ok:
                self.connected = False
                self.source_error = "frame read failed; reconnecting"
                print("[source] read failed, will reconnect", flush=True)
                self._cap.release()
                continue
            self.connected = True
            self.source_error = None
            self.last_frame_at = time.time()
            with self._cond:
                self._latest = frame
                self._seq += 1
                self._cond.notify_all()

    def read(self) -> Tuple[bool, Any]:
        """Returns (ok, frame). ok=False means the source ended / was stopped.
        For streams frame can be None when no new frame arrived in 1 second."""
        if self.is_stream:
            with self._cond:
                if self._seq == self._returned:
                    self._cond.wait(timeout=1.0)
                if self._stopped:
                    return False, None
                if self._seq == self._returned:
                    return True, None
                self._returned = self._seq
                return True, self._latest

        assert self._cap is not None
        ok, frame = self._cap.read()
        if not ok and self.loop:
            self._open()
            ok, frame = self._cap.read()
        if not ok:
            self.connected = False
            self.source_error = "end of file or frame read failed"
            return False, None
        self.connected = True
        self.source_error = None
        self.last_frame_at = time.time()
        if self.realtime:
            now = time.time()
            if self._next_t is None:
                self._next_t = now
            delay = self._next_t - now
            if delay > 0:
                time.sleep(delay)
            self._next_t += 1.0 / self.fps
        return True, frame

    def close(self) -> None:
        self._stopped = True
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._cap is not None:
            self._cap.release()


# ====================================================================== event sender
class EventSender:
    """Sends events to POST /events from a background thread, so a slow or dead API
    never blocks the video processing.

    * Every event is appended to a .jsonl file first (nothing is lost if the API is down).
    * If api_url is None: dry-run mode (only print + .jsonl).
    * Network errors / 5xx  -> retry with backoff (1s, 2s, ... max 10s).
    * 4xx (API rejected the event) -> logged and dropped, no endless retry.
    """

    def __init__(
        self,
        api_url: Optional[str],
        jsonl_path: Optional[str],
        kafka_broker: Optional[str] = None,
        kafka_topic: str = "dinesight.events.raw",
        max_queue: int = 1000,
        timeout: float = 10.0,
    ):
        self.api_url = api_url
        self.jsonl_path = jsonl_path
        self.timeout = timeout
        self.sent = 0
        self.rejected = 0
        self._file_lock = threading.Lock()
        self._q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()

        self.kafka_producer = None
        if kafka_broker and DineSightKafkaProducer is not None:
            self.kafka_producer = DineSightKafkaProducer(
                bootstrap_servers=kafka_broker,
                default_topic=kafka_topic,
            )
            print(f"[init] Kafka Producer active -> {kafka_broker} ({kafka_topic})")

        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def write_local(self, event: Dict[str, Any]) -> None:
        """Append an event to the configured JSONL audit file without transport."""
        if self.jsonl_path:
            with self._file_lock, open(self.jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event) + "\n")

    def send(self, event: Dict[str, Any]) -> None:
        self.write_local(event)
        if self.kafka_producer:
            self.kafka_producer.send_event(event)
        if not self.api_url:
            return
        try:
            self._q.put_nowait(event)
        except queue.Full:
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self._q.put_nowait(event)
            print(
                "[sender] queue full: dropped the oldest event (it is still in the .jsonl file)"
            )

    def _post(self, event: Dict[str, Any]) -> bool:
        """True = done (sent or permanently rejected), False = retry."""
        req = urllib.request.Request(
            self.api_url,
            data=json.dumps(event).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if 200 <= resp.status < 300:
                    self.sent += 1
                    return True
                print(f"[sender] unexpected status {resp.status}; will retry")
                return False
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                self.rejected += 1
                print(
                    f"[sender] API rejected the event ({e.code}); dropped. Check the Event schema."
                )
                return True
            print(f"[sender] API error {e.code}; will retry")
            return False
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"[sender] POST failed ({e}); will retry")
            return False

    def _run(self) -> None:
        while not (self._stop.is_set() and self._q.empty()):
            try:
                event = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            delay, tries = 1.0, 0
            while True:
                tries += 1
                if self._post(event):
                    break
                if self._stop.is_set() and tries >= 2:
                    break
                time.sleep(delay)
                delay = min(delay * 2, 10.0)

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=8.0)
        if self.kafka_producer:
            self.kafka_producer.close()


# ====================================================================== drawing
def _color(track_id: int) -> Tuple[int, int, int]:
    return (
        int((track_id * 37) % 255),
        int((track_id * 17 + 80) % 255),
        int((track_id * 97 + 40) % 255),
    )


ZONE_COLORS = {
    "outside": (70, 70, 255),
    "door": (0, 215, 255),
    "inside": (70, 220, 70),
}  # BGR


def draw_overlay(
    frame, tracks: List[Dict[str, Any]], counter: ZoneCounter, fps: float
) -> None:
    h, w = frame.shape[:2]

    layer = frame.copy()
    polys = {}
    for name, poly in counter.polygons.items():
        pts = np.array([(int(x * w), int(y * h)) for x, y in poly], dtype=np.int32)
        polys[name] = pts
        cv2.fillPoly(layer, [pts], ZONE_COLORS[name])
    cv2.addWeighted(layer, 0.25, frame, 0.75, 0, frame)
    for name, pts in polys.items():
        cv2.polylines(frame, [pts], True, ZONE_COLORS[name], 2)
        x0, y0 = pts.min(axis=0)
        cv2.putText(
            frame,
            name.upper(),
            (int(x0) + 6, int(y0) + 48),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            ZONE_COLORS[name],
            2,
        )

    for trk in tracks:
        x1, y1, x2, y2 = [int(round(v)) for v in trk["bbox"]]
        tid = int(trk["track_id"])
        col = _color(tid)
        zone = counter._state.get(tid, {}).get("stable_zone") or "?"
        cv2.rectangle(frame, (x1, y1), (x2, y2), col, 2)
        label = f"ID {tid} [{zone}]"
        (tw, _th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        cv2.putText(
            frame,
            label,
            (max(0, min(x1, w - tw - 2)), max(44, y1 - 5)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            col,
            2,
        )
        ax_pt, ay_pt = counter._anchor_point(trk["bbox"])
        cv2.circle(frame, (int(ax_pt), int(ay_pt)), 4, (0, 0, 255), -1)

    text = f"IN {counter.entered}   OUT {counter.exited}   NOW {counter.current}   FPS {fps:.1f}"
    cv2.rectangle(frame, (0, 0), (w, 28), (0, 0, 0), -1)
    cv2.putText(frame, text, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)


STATUS_COLORS = {
    "occupied": (60, 60, 255),
    "free": (70, 200, 70),
    "available": (70, 200, 70),
}  # BGR: red / green


def draw_tables_overlay(
    frame, tracks: List[Dict[str, Any]], monitor: TableMonitor, fps: float, ts: float
) -> None:
    h, w = frame.shape[:2]
    status = monitor.status()

    layer = frame.copy()
    polys = {}
    for name, poly in monitor.polygons.items():
        pts = np.array([(int(x * w), int(y * h)) for x, y in poly], dtype=np.int32)
        polys[name] = pts
        cv2.fillPoly(layer, [pts], STATUS_COLORS[status[name]["status"]])
    cv2.addWeighted(layer, 0.30, frame, 0.70, 0, frame)

    for name, pts in polys.items():
        st = status[name]
        col = STATUS_COLORS[st["status"]]
        cv2.polylines(frame, [pts], True, col, 2)
        x0, y0 = pts.min(axis=0)
        if st["status"] == "occupied":
            label = f"{name} OCCUPIED {int(ts - st['since'])}s ({st['people']})"
        else:
            label = f"{name} FREE ({st['people']})"
        cv2.putText(
            frame,
            label,
            (int(x0) + 4, max(44, int(y0) + 18)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            col,
            2,
        )

    for trk in tracks:
        x1, y1, x2, y2 = [int(round(v)) for v in trk["bbox"]]
        cv2.rectangle(frame, (x1, y1), (x2, y2), (230, 230, 230), 1)
        ax_pt, ay_pt = monitor._anchor_point(trk["bbox"])
        cv2.circle(frame, (int(ax_pt), int(ay_pt)), 4, (0, 0, 255), -1)

    text = f"TABLES occupied {monitor.occupied_count}/{len(status)}   FPS {fps:.1f}"
    cv2.rectangle(frame, (0, 0), (w, 28), (0, 0, 0), -1)
    cv2.putText(frame, text, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)


ROOM_COLOR = (255, 160, 40)  # BGR


def draw_room_overlay(
    frame, tracks: List[Dict[str, Any]], room: RoomCounter, fps: float
) -> None:
    h, w = frame.shape[:2]
    pts = np.array([(int(x * w), int(y * h)) for x, y in room.polygon], dtype=np.int32)
    layer = frame.copy()
    cv2.fillPoly(layer, [pts], ROOM_COLOR)
    cv2.addWeighted(layer, 0.15, frame, 0.85, 0, frame)
    cv2.polylines(frame, [pts], True, ROOM_COLOR, 2)

    inside = set(room.inside_ids(tracks, frame.shape))
    for trk in tracks:
        x1, y1, x2, y2 = [int(round(v)) for v in trk["bbox"]]
        is_in = trk.get("track_id") in inside
        col = (70, 220, 70) if is_in else (150, 150, 150)
        cv2.rectangle(frame, (x1, y1), (x2, y2), col, 2 if is_in else 1)
        ax_pt, ay_pt = room._anchor_point(trk["bbox"])
        cv2.circle(frame, (int(ax_pt), int(ay_pt)), 4, (0, 0, 255), -1)

    text = f"ROOM people {room.stable_count}  (raw {room.raw_count})   FPS {fps:.1f}"
    cv2.rectangle(frame, (0, 0), (w, 28), (0, 0, 0), -1)
    cv2.putText(frame, text, (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)


def draw_all_overlay(
    frame,
    tracks: List[Dict[str, Any]],
    counter: Optional[ZoneCounter],
    monitor: Optional[TableMonitor],
    room: Optional[RoomCounter],
    fps: float,
    ts: float,
) -> None:
    h, w = frame.shape[:2]

    if room is not None:
        pts = np.array(
            [(int(x * w), int(y * h)) for x, y in room.polygon], dtype=np.int32
        )
        layer = frame.copy()
        cv2.fillPoly(layer, [pts], ROOM_COLOR)
        cv2.addWeighted(layer, 0.10, frame, 0.90, 0, frame)
        cv2.polylines(frame, [pts], True, ROOM_COLOR, 1)

    if counter is not None:
        layer = frame.copy()
        polys = {}
        for name, poly in counter.polygons.items():
            pts = np.array([(int(x * w), int(y * h)) for x, y in poly], dtype=np.int32)
            polys[name] = pts
            cv2.fillPoly(layer, [pts], ZONE_COLORS[name])
        cv2.addWeighted(layer, 0.20, frame, 0.80, 0, frame)
        for name, pts in polys.items():
            cv2.polylines(frame, [pts], True, ZONE_COLORS[name], 2)
            x0, y0 = pts.min(axis=0)
            cv2.putText(
                frame,
                name.upper(),
                (int(x0) + 4, max(44, int(y0) + 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                ZONE_COLORS[name],
                1,
            )

    if monitor is not None:
        status = monitor.status()
        layer = frame.copy()
        polys = {}
        for name, poly in monitor.polygons.items():
            pts = np.array([(int(x * w), int(y * h)) for x, y in poly], dtype=np.int32)
            polys[name] = pts
            cv2.fillPoly(layer, [pts], STATUS_COLORS[status[name]["status"]])
        cv2.addWeighted(layer, 0.25, frame, 0.75, 0, frame)
        for name, pts in polys.items():
            st = status[name]
            col = STATUS_COLORS[st["status"]]
            cv2.polylines(frame, [pts], True, col, 2)
            x0, y0 = pts.min(axis=0)
            label = (
                f"{name} ({st['people']})"
                if st["status"] == "occupied"
                else f"{name} FREE"
            )
            cv2.putText(
                frame,
                label,
                (int(x0) + 4, max(44, int(y0) + 16)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                col,
                1,
            )

    for trk in tracks:
        x1, y1, x2, y2 = [int(round(v)) for v in trk["bbox"]]
        tid = int(trk["track_id"])
        col = _color(tid)
        cv2.rectangle(frame, (x1, y1), (x2, y2), col, 1)
        cx, cy = int((x1 + x2) / 2), int((y1 + y2) / 2)
        cv2.circle(frame, (cx, cy), 3, (0, 0, 255), -1)

    bar_items = []
    if counter is not None:
        bar_items.append(f"IN {counter.entered}  OUT {counter.exited}")
    if room is not None:
        bar_items.append(f"ROOM {room.stable_count}")
    if monitor is not None:
        bar_items.append(f"TABLES {monitor.occupied_count}/{len(monitor.polygons)}")
    bar_items.append(f"FPS {fps:.1f}")
    text = "   |   ".join(bar_items)

    cv2.rectangle(frame, (0, 0), (w, 30), (0, 0, 0), -1)
    cv2.putText(
        frame, text, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2
    )



def draw_heatmap_overlay(
    frame,
    heatmap: HeatmapAggregator,
    camera_heatmap: Optional[CameraViewDensityHeatmap] = None,
) -> None:
    """Draw a smooth camera-view heatmap, or the plan-space inset.

    Image mode is rendered from the pixel-space density map: Gaussian
    footpoints, Gaussian blur, colormap, and soft alpha blending. Plan mode
    intentionally keeps the existing plan-grid inset because it is a different
    coordinate system and event contract.
    """
    if getattr(heatmap, "space", "image") == "image":
        if camera_heatmap is not None:
            camera_heatmap.apply(frame)
        return

    h, w = frame.shape[:2]
    gw, gh = int(heatmap.grid_width), int(heatmap.grid_height)
    if gw <= 0 or gh <= 0 or not heatmap.cell_visits:
        return

    grid = np.zeros((gh, gw), dtype=np.float32)
    for (cx, cy), visits in heatmap.cell_visits.items():
        if 0 <= cx < gw and 0 <= cy < gh and visits > 0:
            grid[cy, cx] = float(visits)
    max_v = float(grid.max())
    if max_v <= 0:
        return

    norm = (grid / max_v * 255.0).astype(np.uint8)

    inset_w = min(240, max(120, w // 3))
    inset_h = max(80, int(round(inset_w * (gh / gw))))
    if inset_h > h - 40:
        inset_h = max(80, h - 40)
        inset_w = max(80, int(round(inset_h * (gw / gh))))
    x0, y0 = w - inset_w - 10, h - inset_h - 10
    heat_small = cv2.resize(norm, (inset_w, inset_h), interpolation=cv2.INTER_NEAREST)
    heat_color = cv2.applyColorMap(heat_small, cv2.COLORMAP_JET)
    bg = np.full((inset_h, inset_w, 3), 25, dtype=np.uint8)
    mask = (heat_small > 0)[..., None]
    panel = np.where(mask, heat_color, bg)
    cv2.rectangle(frame, (x0 - 2, y0 - 20), (x0 + inset_w + 2, y0 + inset_h + 2), (20, 20, 20), -1)
    cv2.putText(
        frame,
        f"PLAN HEATMAP ({len(heatmap.cell_visits)} cells)",
        (x0 + 2, y0 - 5),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        (255, 255, 255),
        1,
    )
    frame[y0 : y0 + inset_h, x0 : x0 + inset_w] = panel


def draw_service_overlay(frame, service_monitor, ts) -> None:
    """Optional debug-only overlay; it never changes service event decisions."""
    active = service_monitor.active_visits(ts)
    y = 48
    cv2.rectangle(frame, (0, 32), (min(frame.shape[1], 520), 38 + 24 * max(1, len(active))), (0, 0, 0), -1)
    cv2.putText(frame, "STAFF TABLE INTERACTIONS", (8, y),
                cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1)
    y += 22
    for item in active:
        label = (f"{item['table_id']} staff#{item['staff_track_id']} "
                 f"{item['dwell_s']:.1f}s")
        cv2.putText(frame, label, (8, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.45, (0, 220, 255), 1)
        y += 20
    for event in service_monitor.last_confirmed:
        label = f"CONFIRMED {event['table_id']} staff#{event['meta']['staff_track_id']}"
        cv2.putText(frame, label, (8, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.45, (80, 255, 80), 1)
        y += 20


def emit_worker_heartbeat(source, camera_id: str, fps: float) -> None:
    """Emit an isolated process-health line; the runner consumes it, not the API."""
    last_frame = source.last_frame_at
    payload = {
        "camera_id": camera_id,
        "status": ("disconnected" if not source.connected else
                   "running" if last_frame else "connecting"),
        "last_frame_at": datetime.fromtimestamp(last_frame, timezone.utc).isoformat().replace("+00:00", "Z") if last_frame else None,
        "fps": round(float(fps), 2) if fps > 0 else None,
        "error": source.source_error,
    }
    print("[worker-heartbeat]" + json.dumps(payload, separators=(",", ":")), flush=True)


# ====================================================================== main loop
def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="CV pipeline for one camera: entry/exit counting or table occupancy"
    )
    p.add_argument(
        "--source",
        default=None,
        help="video file, rtsp://... URL, or webcam index (0); omit when using --cameras-config",
    )
    p.add_argument(
        "--cameras-config",
        default=None,
        help="YAML file defining multiple independent camera workers",
    )
    p.add_argument(
        "--mode",
        choices=["counting", "tables", "room", "all"],
        default="counting",
        help="counting = entrance camera, tables = wide camera (table occupancy), room = wide camera (people in the hall), all = all features together",
    )

    p.add_argument(
        "--camera-id",
        default=None,
        help="camera_id written in every event (default: entrance, or wide in tables / room mode)",
    )
    p.add_argument(
        "--entrance-camera-id",
        default=None,
        help="mode=all only: camera_id for the entrance counter (default: --camera-id or entrance)",
    )
    p.add_argument(
        "--table-camera-id",
        default=None,
        help="mode=all only: camera_id for the room/table camera (default: --camera-id or wide)",
    )
    p.add_argument(
        "--heatmap-space",
        choices=["image", "plan"],
        default="image",
        help="Heatmap coordinate space: image or restaurant floor plan",
    )
    p.add_argument(
        "--plan-id",
        default=None,
        help="Floor plan identifier required for plan heatmap",
    )
    p.add_argument(
        "--calibration",
        default=None,
        help="Path to camera calibration JSON required for plan heatmap",
    )
    p.add_argument(
        "--outside",
        type=parse_polygon,
        default=DEFAULT_OUTSIDE,
        help="outside zone: 'x1,y1;x2,y2;x3,y3;...' normalized 0..1",
    )
    p.add_argument(
        "--door",
        type=parse_polygon,
        default=DEFAULT_DOOR,
        help="door zone (the area people must pass through)",
    )
    p.add_argument(
        "--inside", type=parse_polygon, default=DEFAULT_INSIDE, help="inside zone"
    )
    p.add_argument(
        "--anchor",
        choices=["bottom", "center"],
        default=None,
        help="which point of the box is tested (default: bottom for counting, center for tables / room)",
    )
    p.add_argument(
        "--tables-file",
        default=None,
        help='tables mode: JSON file {"T1": [[x, y], ...], ...} (normalized 0..1)',
    )
    p.add_argument(
        "--table",
        type=parse_table,
        action="append",
        help="tables mode: one table 'T1=x1,y1;x2,y2;x3,y3' (repeat for more)",
    )
    p.add_argument(
        "--table-ids", action="append", default=None,
        help="restrict this camera worker to the listed table IDs (repeat for more)",
    )
    p.add_argument(
        "--occupy-after",
        type=float,
        default=5.0,
        help="tables mode: seconds someone must stay before a table is OCCUPIED",
    )
    p.add_argument(
        "--free-after",
        type=float,
        default=20.0,
        help="tables mode: seconds a table must be empty before it is FREE",
    )
    p.add_argument(
        "--gap-tolerance",
        type=float,
        default=2.0,
        help="tables mode: missed-detection gaps shorter than this (s) are ignored",
    )
    p.add_argument(
        "--service-monitor", dest="service_monitor", action="store_true",
        help="enable staff-to-occupied-table visit detection",
    )
    p.add_argument(
        "--no-service-monitor", dest="service_monitor", action="store_false",
        help="disable staff-to-table visit detection",
    )
    p.set_defaults(service_monitor=False)
    p.add_argument("--visit-min-s", type=float, default=2.0,
                   help="minimum stationary staff dwell before a visit can be confirmed")
    p.add_argument("--visit-max-s", type=float, default=120.0,
                   help="maximum duration of one staff-table visit")
    p.add_argument("--visit-debounce-s", type=float, default=10.0,
                   help="minimum separation between confirmed visits to the same table")
    p.add_argument(
        "--service-event-dispatch", action="store_true",
        help="dispatch staff_table_visit through EventSender/Kafka/API (Data-2 contract is validated)",
    )
    p.add_argument(
        "--room",
        type=parse_polygon,
        default=None,
        help="room mode: hall polygon 'x1,y1;x2,y2;x3,y3;...' normalized 0..1 (default: the whole frame)",
    )
    p.add_argument(
        "--room-file",
        default=None,
        help='room mode: JSON file [[x, y], ...] or {"room": [[x, y], ...]} (normalized 0..1)',
    )
    p.add_argument(
        "--count-window",
        type=float,
        default=4.0,
        help="room mode: seconds of readings the median is taken over (3-5)",
    )
    p.add_argument(
        "--count-interval",
        type=float,
        default=10.0,
        help="room mode: seconds between room_count events",
    )
    p.add_argument(
        "--stable-frames",
        type=int,
        default=3,
        help="frames a track must stay in a zone before the zone change is accepted",
    )
    p.add_argument(
        "--door-timeout",
        type=int,
        default=90,
        help="frames after which an unfinished door crossing is cancelled",
    )
    p.add_argument(
        "--width",
        type=int,
        default=768,
        help="resize every frame to this width before processing (0 = no resize, never enlarges)",
    )
    p.add_argument("--weights", default="rtdetr-l.pt", help="detector weights")
    p.add_argument("--conf", type=float, default=0.4, help="detection confidence")
    p.add_argument("--imgsz", type=int, default=640, help="detector input size")
    p.add_argument(
        "--device", default=None, help="device for the tracker (auto if omitted)"
    )
    p.add_argument(
        "--with-reid",
        action="store_true",
        help="enable appearance Re-ID in the tracker (slower)",
    )
    p.add_argument(
        "--staff-zone",
        default=None,
        help="staff-only zone polygon: 'x1,y1;x2,y2;...' normalized 0..1 (behind the bar / kitchen door)",
    )
    p.add_argument(
        "--customer-zone",
        default=None,
        help="customer queue polygon (overlaps staff zone, e.g. counter front); presence there never counts as staff evidence",
    )
    p.add_argument(
        "--uniform",
        default=None,
        help="staff uniform HSV range: 'h_lo,h_hi,s_min,v_min'",
    )
    p.add_argument(
        "--staff-min-seconds",
        type=float,
        default=2.0,
        help="seconds of observation before classifying staff",
    )
    p.add_argument(
        "--staff-zone-dwell",
        type=float,
        default=3.0,
        help="seconds spent in the staff zone before marking staff",
    )
    p.add_argument(
        "--staff-zone-visits",
        type=int,
        default=1,
        help="separate confirmed zone visits required (raise to 2 for ambiguous zones)",
    )
    p.add_argument(
        "--staff-sticky",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="keep the staff label after leaving the zone (default: on)",
    )
    p.add_argument(
        "--staff-learn",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="learn the uniform appearance from zone-confirmed staff (default: on)",
    )
    p.add_argument(
        "--staff-learn-similarity",
        type=float,
        default=0.85,
        help="appearance similarity needed to inherit a learned staff uniform (0-1)",
    )
    p.add_argument(
        "--staff-learn-margin",
        type=float,
        default=0.04,
        help="learned staff appearance must beat the closest customer appearance by this margin",
    )
    p.add_argument(
        "--staff-learn-achromatic",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="allow learned colour transfer for black/white/grey uniforms (default: off; needs a customer zone)",
    )
    p.add_argument(
        "--staff-evidence-window",
        type=float,
        default=6.0,
        help="seconds of recent evidence used for colour/learned ratios (never lifetime)",
    )
    p.add_argument(
        "--staff-identity-similarity",
        type=float,
        default=0.72,
        help="deep-ReID similarity needed to inherit a staff identity (0-1)",
    )
    p.add_argument(
        "--staff-identity-guard",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="release a sticky label when the track's identity visibly changes (default: on)",
    )
    p.add_argument(
        "--staff-color-ratio",
        type=float,
        default=0.6,
        help="fraction of samples that must match --uniform",
    )
    p.add_argument(
        "--staff-debug",
        action="store_true",
        help="print why a track was classified as staff",
    )
    p.add_argument(
        "--behavior",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable temporal behavior features for staff classification (default: on)",
    )
    p.add_argument(
        "--behavior-window",
        type=float,
        default=600.0,
        help="sliding time window (seconds) for behavior features",
    )
    p.add_argument(
        "--behavior-min-tables",
        type=int,
        default=2,
        help="minimum distinct tables visited before behavior-based staff classification",
    )
    p.add_argument(
        "--service-zone",
        action="append",
        default=None,
        help="service-only zone polygon for behavior tracking (repeatable)",
    )
    p.add_argument(
        "--service-corridor",
        action="append",
        default=None,
        help="service corridor polygon for behavior tracking (repeatable)",
    )
    p.add_argument(
        "--frame-skip", type=int, default=1, help="process every Nth frame (1 = all)"
    )
    p.add_argument(
        "--api-url",
        default=None,
        help="e.g. http://localhost:8000/events (omit = dry run)",
    )
    p.add_argument(
        "--kafka-broker",
        default=None,
        help="Kafka broker address (e.g. localhost:9092) to stream events via Kafka",
    )
    p.add_argument(
        "--kafka-topic", default="dinesight.events.raw", help="Kafka topic for events"
    )
    p.add_argument(
        "--events-file",
        default="events.jsonl",
        help="local copy of every event ('' to disable)",
    )
    p.add_argument("--show", action="store_true", help="show a preview window")
    p.add_argument(
        "--show-heatmap",
        action="store_true",
        help="draw live heatmap overlay on --show / --out-video",
    )
    p.add_argument(
        "--heatmap-sigma",
        type=float,
        default=14.0,
        help="Gaussian sigma (pixels) used for each footpoint sample",
    )
    p.add_argument(
        "--heatmap-footpoint-radius",
        type=int,
        default=28,
        help="pixel radius of the Gaussian footprint around each footpoint",
    )
    p.add_argument(
        "--heatmap-blur-sigma",
        type=float,
        default=10.0,
        help="Gaussian blur sigma applied to the accumulated density map",
    )
    p.add_argument(
        "--heatmap-opacity",
        type=float,
        default=0.55,
        help="heatmap alpha blend strength (0..1)",
    )
    p.add_argument(
        "--heatmap-decay",
        type=float,
        default=0.02,
        help="exponential density decay per second (0 disables decay)",
    )
    p.add_argument(
        "--heatmap-min-confidence",
        type=float,
        default=0.35,
        help="ignore tracks below this confidence in the camera-view heatmap",
    )
    p.add_argument(
        "--heatmap-colormap",
        default="jet",
        choices=["jet", "turbo", "inferno", "magma", "plasma", "rainbow"],
        help="OpenCV colormap used for the camera-view heatmap",
    )
    p.add_argument(
        "--heatmap-snapshot",
        default=None,
        help="save a JPG snapshot of the final camera-view heatmap overlay",
    )
    p.add_argument(
        "--out-video", default=None, help="save the annotated video (e.g. out.avi)"
    )
    p.add_argument(
        "--realtime",
        action="store_true",
        help="file input: play at the video's real speed",
    )
    p.add_argument(
        "--loop", action="store_true", help="file input: restart when the video ends"
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if args.cameras_config:
        try:
            from .runner import main as run_camera_config
        except ImportError:
            from runner import main as run_camera_config
        run_camera_config(args.cameras_config)
        return
    if not args.source:
        raise SystemExit("--source is required unless --cameras-config is supplied")
    args.frame_skip = max(1, args.frame_skip)
    explicit_camera_id = args.camera_id
    if args.camera_id is None:
        args.camera_id = "wide" if args.mode in ("tables", "room") else "entrance"
    if args.anchor is None:
        args.anchor = "center" if args.mode in ("tables", "room") else "bottom"

    counter: Optional[ZoneCounter] = None
    monitor: Optional[TableMonitor] = None
    service_monitor = None
    room: Optional[RoomCounter] = None
    tables: Dict[str, Any] = {}
    calibration = None

    if args.mode == "all":
        entrance_cam = args.entrance_camera_id or explicit_camera_id or "entrance"
        wide_cam = args.table_camera_id or explicit_camera_id or "wide"

        counter = ZoneCounter(
            camera_id=entrance_cam,
            outside=args.outside,
            door=args.door,
            inside=args.inside,
            anchor="bottom",
            stable_frames=args.stable_frames,
            door_timeout=args.door_timeout,
        )
        tables_path = args.tables_file or (
            "tables.json" if os.path.exists("tables.json") else None
        )
        if tables_path and os.path.exists(tables_path):
            tables.update(load_tables_file(tables_path))
        for name, poly in args.table or []:
            tables[name] = poly
        if args.table_ids:
            requested_ids = set(args.table_ids)
            missing_ids = requested_ids - set(tables)
            if missing_ids:
                raise SystemExit(f"camera {args.camera_id}: unknown table_ids: {sorted(missing_ids)}")
            tables = {name: poly for name, poly in tables.items() if name in requested_ids}
        if tables:
            monitor = TableMonitor(
                tables,
                camera_id=wide_cam,
                anchor="center",
                occupy_after_s=args.occupy_after,
                free_after_s=args.free_after,
                gap_tolerance_s=args.gap_tolerance,
                sticky_staff=args.staff_sticky,
            )
            print(f"[init] mode=all  tables loaded: {sorted(tables.keys())}")
        else:
            print("[init] mode=all  tables: none (pass --tables-file to track tables)")
        polygon = (
            load_room_file(args.room_file)
            if args.room_file
            else (args.room or DEFAULT_ROOM)
        )
        room = RoomCounter(
            polygon,
            camera_id=wide_cam,
            anchor="center",
            window_s=args.count_window,
            interval_s=args.count_interval,
            sticky_staff=args.staff_sticky,
        )
        print(
            f"[init] mode=all  counter=active ({entrance_cam})  room={len(polygon)}pts ({wide_cam})  tables={'active' if monitor else 'none'}"
        )
    elif args.mode == "tables":
        if args.tables_file:
            tables.update(load_tables_file(args.tables_file))
        for name, poly in args.table or []:
            tables[name] = poly
        if args.table_ids:
            requested_ids = set(args.table_ids)
            missing_ids = requested_ids - set(tables)
            if missing_ids:
                raise SystemExit(f"camera {args.camera_id}: unknown table_ids: {sorted(missing_ids)}")
            tables = {name: poly for name, poly in tables.items() if name in requested_ids}
        if not tables:
            raise SystemExit(
                "--mode tables needs --tables-file tables.json or at least one --table T1=x,y;x,y;x,y"
            )
        monitor = TableMonitor(
            tables,
            camera_id=args.camera_id,
            anchor=args.anchor,
            occupy_after_s=args.occupy_after,
            free_after_s=args.free_after,
            gap_tolerance_s=args.gap_tolerance,
            sticky_staff=args.staff_sticky,
        )
        print(f"[init] mode=tables  tables={sorted(tables)}")
    elif args.mode == "room":
        if args.tables_file and os.path.exists(args.tables_file):
            tables.update(load_tables_file(args.tables_file))
        for name, poly in args.table or []:
            tables[name] = poly
        polygon = (
            load_room_file(args.room_file)
            if args.room_file
            else (args.room or DEFAULT_ROOM)
        )
        room = RoomCounter(
            polygon,
            camera_id=args.camera_id,
            anchor=args.anchor,
            window_s=args.count_window,
            interval_s=args.count_interval,
            sticky_staff=args.staff_sticky,
        )
        print(
            f"[init] mode=room  polygon={len(polygon)} points  window={args.count_window}s  every={args.count_interval}s"
        )
    else:
        counter = ZoneCounter(
            camera_id=args.camera_id,
            outside=args.outside,
            door=args.door,
            inside=args.inside,
            anchor=args.anchor,
            stable_frames=args.stable_frames,
            door_timeout=args.door_timeout,
        )

        calibration = None

    if args.service_monitor:
        if monitor is None:
            raise SystemExit("--service-monitor requires table monitoring (use --mode tables or --mode all with configured tables)")
        try:
            from .service import ServiceMonitor
        except ImportError:
            from service import ServiceMonitor
        service_monitor = ServiceMonitor(
            monitor.polygons,
            camera_id=monitor.camera_id,
            visit_min_s=args.visit_min_s,
            visit_max_s=args.visit_max_s,
            visit_debounce_s=args.visit_debounce_s,
        )
        print(
            f"[init] service monitor active (min={args.visit_min_s}s, "
            f"max={args.visit_max_s}s, debounce={args.visit_debounce_s}s)"
        )
        if args.service_event_dispatch:
            print("[init] staff_table_visit dispatch is enabled (Data-2 persistence active)")
        else:
            print("[init] staff_table_visit events are local-only; enable --service-event-dispatch to persist them")

    if args.heatmap_space == "plan":
        if not args.plan_id:
            raise SystemExit("--heatmap-space plan requires --plan-id")

        if not args.calibration:
            raise SystemExit("--heatmap-space plan requires --calibration")

        try:
            calibration = load_calibration(args.calibration)
        except Exception as e:
            raise SystemExit(f"[calibration] Failed to load calibration: {e}")

        if calibration.camera_id != args.camera_id:
            raise SystemExit(
                f"[calibration] Camera mismatch: "
                f"file={calibration.camera_id}, requested={args.camera_id}"
            )

        if calibration.plan_id != args.plan_id:
            raise SystemExit(
                f"[calibration] Plan mismatch: "
                f"file={calibration.plan_id}, requested={args.plan_id}"
            )

        print(
            f"[calibration] loaded camera={calibration.camera_id} "
            f"plan={calibration.plan_id}"
        )

    heatmap = HeatmapAggregator(
        camera_id=args.camera_id,
        space=args.heatmap_space,
        calibration=calibration,
    )

    # The camera-view heatmap is purely visual: it lives in image pixels and
    # does not affect the HeatmapAggregator event/grid contract.
    render_heatmap = bool(args.show_heatmap or args.heatmap_snapshot)
    camera_heatmap: Optional[CameraViewDensityHeatmap] = None
    if render_heatmap and args.heatmap_space == "image":
        camera_heatmap = CameraViewDensityHeatmap(
            sigma=args.heatmap_sigma,
            footpoint_radius=args.heatmap_footpoint_radius,
            opacity=args.heatmap_opacity,
            decay_per_second=args.heatmap_decay,
            min_confidence=args.heatmap_min_confidence,
            blur_sigma=args.heatmap_blur_sigma,
            colormap=args.heatmap_colormap,
        )

    print("[init] loading detector ...")
    load_model(args.weights)
    tracker = Tracker(device=args.device, with_reid=args.with_reid)

    service_zones = [parse_staff_polygon(z) for z in (args.service_zone or [])]
    service_corridors = [parse_staff_polygon(c) for c in (args.service_corridor or [])]
    customer_zones = (
        [parse_staff_polygon(args.customer_zone)] if args.customer_zone else []
    )

    behavior_tracker: Optional[BehaviorTracker] = None
    if args.behavior and (
        tables or service_zones or service_corridors or args.staff_zone or args.uniform
    ):
        behavior_tracker = BehaviorTracker(
            tables=tables or None,
            service_zones=service_zones
            or ([parse_staff_polygon(args.staff_zone)] if args.staff_zone else None),
            service_corridors=service_corridors or None,
            customer_zones=customer_zones or None,
            window_s=args.behavior_window,
        )
        print(
            f"[init] behavior tracker active (window={args.behavior_window}s, "
            f"min_tables={args.behavior_min_tables}, tables={len(tables)}, "
            f"service_zones={len(service_zones)}, corridors={len(service_corridors)})"
        )

    staff_clf: Optional[StaffClassifier] = None
    if args.staff_zone or args.uniform or behavior_tracker is not None:
        staff_clf = StaffClassifier(
            staff_zone=(
                parse_staff_polygon(args.staff_zone) if args.staff_zone else None
            ),
            customer_zone=(
                parse_staff_polygon(args.customer_zone) if args.customer_zone else None
            ),
            uniform=UniformColor.parse(args.uniform) if args.uniform else None,
            min_seconds=args.staff_min_seconds,
            zone_dwell_s=args.staff_zone_dwell,
            zone_min_visits=args.staff_zone_visits,
            uniform_ratio=args.staff_color_ratio,
            learn_uniform=args.staff_learn,
            learn_similarity=args.staff_learn_similarity,
            learn_margin=args.staff_learn_margin,
            learn_achromatic=args.staff_learn_achromatic,
            evidence_window_s=args.staff_evidence_window,
            identity_similarity=args.staff_identity_similarity,
            identity_guard=args.staff_identity_guard,
            behavior_enabled=args.behavior,
            behavior_window_s=args.behavior_window,
            behavior_min_tables=args.behavior_min_tables,
            sticky=args.staff_sticky,
            debug=args.staff_debug,
        )
        print(
            f"[init] staff classifier active (zone={'yes' if args.staff_zone else 'no'}, "
            f"customer_zone={'yes' if args.customer_zone else 'no'}, "
            f"uniform={'yes' if args.uniform else 'no'}, "
            f"behavior={'yes' if args.behavior else 'no'}, "
            f"min_seconds={args.staff_min_seconds}s, "
            f"sticky={'yes' if args.staff_sticky else 'no'})"
        )

    sender = EventSender(
        args.api_url,
        args.events_file or None,
        kafka_broker=args.kafka_broker,
        kafka_topic=args.kafka_topic,
    )

    # Sync table polygons with the backend (best effort)
    if args.api_url and monitor is not None and monitor.polygons:
        try:
            base_url = args.api_url.rsplit("/events", 1)[0]
            tables_url = f"{base_url}/tables"
            payload = json.dumps(
                {
                    "camera_id": args.camera_id or "wide",
                    "source": "automatic",
                    "tables": monitor.polygons,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                tables_url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=5.0):
                print(
                    f"[init] synced {len(monitor.polygons)} tables with backend: {tables_url}"
                )
        except Exception as e:
            print(f"[init] note: tables sync with backend skipped ({e})")

    source = FrameSource(args.source, realtime=args.realtime, loop=args.loop)
    print(
        f"[init] source={args.source}  camera_id={args.camera_id}  "
        f"api={'OFF (dry run)' if not args.api_url else args.api_url}"
    )

    writer: Optional[cv2.VideoWriter] = None
    writer_size: Tuple[int, int] = (0, 0)
    fps_ema = 0.0
    idx = -1
    last_ts = None
    calibration_size_checked = False
    last_heartbeat_at = 0.0
    snapshot_frame: Optional[np.ndarray] = None
    try:
        while True:
            ok, frame = source.read()
            if not ok:
                break
            if frame is None:
                if source.is_stream and time.time() - last_heartbeat_at >= 2.0:
                    emit_worker_heartbeat(source, args.camera_id, fps_ema)
                    last_heartbeat_at = time.time()
                if args.show and (cv2.waitKey(1) & 0xFF) == ord("q"):
                    break
                continue

            idx += 1
            if idx % args.frame_skip:
                continue

            frame = resize_frame(frame, args.width)

            if calibration is not None and not calibration_size_checked:
                actual_size = (frame.shape[1], frame.shape[0])
                expected_size = tuple(calibration.image_size)

                if actual_size != expected_size:
                    raise SystemExit(
                        f"[calibration] Image size mismatch: "
                        f"calibration={expected_size}, video={actual_size}. "
                        f"Use the same frame dimensions used during calibration."
                    )

                calibration_size_checked = True
                print(f"[calibration] image size verified: {actual_size}")

            t0 = time.time()
            # 1. Detection
            dets = detect(frame, conf=args.conf, imgsz=args.imgsz)
            # 2. Tracking
            tracks = tracker.update(dets, frame)
            ts = time.time() if source.is_stream else idx / source.fps
            last_ts = ts
            # 3. BehaviorTracker update
            if behavior_tracker is not None:
                tracks = behavior_tracker.update(tracks, frame.shape, ts)
            # 4. StaffClassifier update
            if staff_clf is not None:
                tracks = staff_clf.update(tracks, frame, ts)
            new_events = []

            frame_height, frame_width = frame.shape[:2]

            # 5. Counting / Room counting / Table monitoring / Heatmap
            heatmap.update_tracks(tracks, frame_width, frame_height)
            if args.heatmap_space == "plan" and idx % 100 == 0:
                print(
                    f"[heatmap-debug] "
                    f"tracks={len(tracks)} "
                    f"cells={len(heatmap.cell_visits)} "
                    f"invalid={heatmap.invalid_projection_count} "
                    f"out_of_bounds={heatmap.out_of_bounds_count}"
                )

            event_timestamp = ts if source.is_stream else datetime.now(timezone.utc)
            heatmap_event = heatmap.process_window(
                ts,
                event_timestamp=event_timestamp,
            )
            if heatmap_event is not None:
                new_events.append(heatmap_event)

            if args.mode == "all":
                if counter is not None:
                    new_events.extend(
                        counter.update(tracks, frame.shape, frame_idx=idx)
                    )
                if monitor is not None:
                    new_events.extend(monitor.update(tracks, frame.shape, ts))
                if room is not None:
                    new_events.extend(room.update(tracks, frame.shape, ts))
            elif monitor is not None:
                new_events.extend(monitor.update(tracks, frame.shape, ts))
            elif room is not None:
                new_events.extend(room.update(tracks, frame.shape, ts))
            elif counter is not None:
                new_events.extend(counter.update(tracks, frame.shape, frame_idx=idx))

            # Service monitoring runs only after staff classification and table occupancy.
            service_events = []
            if service_monitor is not None and monitor is not None:
                service_events = service_monitor.update(
                    tracks, monitor.occupied_tables(), frame.shape, ts
                )
                new_events.extend(service_events)

            # 6. Event generation
            for ev in new_events:
                et = ev.get("event_type", "")
                if et == "staff_table_visit" and not args.service_event_dispatch:
                    sender.write_local(ev)
                    print(
                        f"[event-local] staff_table_visit table={ev.get('table_id')} "
                        f"staff={ev.get('meta', {}).get('staff_track_id')} "
                        f"dwell={ev.get('meta', {}).get('dwell_s')}s (dispatch disabled)"
                    )
                    continue
                sender.send(ev)
                meta = ev.get("meta") or {}

                if et == "heatmap":
                    cells = meta.get("cells", [])
                    total_visits = sum(cell[2] for cell in cells if len(cell) >= 3)
                    print(
                        f"[event] heatmap       cells={len(cells)} "
                        f"visits={total_visits}  (video {ts:.1f}s)"
                    )
                elif et == "room_count":
                    print(
                        f"[event] {et:14s} customers={meta.get('customers')} "
                        f"staff={meta.get('staff')}  (video {ts:.1f}s)"
                    )
                elif et in ("table_occupied", "table_free"):
                    print(
                        f"[event] {et:14s} table={meta.get('table_id')}  "
                        f"people={meta.get('people')}  (video {meta.get('video_s', ts)}s)"
                    )
                elif et in ("enter", "exit"):
                    if counter is not None:
                        print(
                            f"[event] {et:14s} track={ev.get('track_id')}  "
                            f"({meta.get('transition', et)})  "
                            f"IN={counter.entered} OUT={counter.exited}"
                        )
                    else:
                        print(
                            f"[event] {et:14s} track={ev.get('track_id')}  "
                            f"({meta.get('transition', et)})"
                        )
                else:
                    print(f"[event] {et or 'unknown':14s} track={ev.get('track_id')}")

            dt = time.time() - t0
            inst = 1.0 / dt if dt > 0 else 0.0
            fps_ema = inst if fps_ema == 0 else 0.9 * fps_ema + 0.1 * inst
            if time.time() - last_heartbeat_at >= 2.0:
                emit_worker_heartbeat(source, args.camera_id, fps_ema)
                last_heartbeat_at = time.time()

            if args.show or args.out_video or args.heatmap_snapshot:
                if args.mode == "all":
                    draw_all_overlay(frame, tracks, counter, monitor, room, fps_ema, ts)
                elif monitor is not None:
                    draw_tables_overlay(frame, tracks, monitor, fps_ema, ts)
                elif room is not None:
                    draw_room_overlay(frame, tracks, room, fps_ema)
                else:
                    draw_overlay(frame, tracks, counter, fps_ema)
                if staff_clf is not None:
                    annotate_staff(
                        frame,
                        tracks,
                        zone=staff_clf.staff_zone,
                        customer_zone=staff_clf.customer_zone,
                    )
                if render_heatmap:
                    if camera_heatmap is not None:
                        camera_heatmap.update_tracks(
                            tracks,
                            frame_width,
                            frame_height,
                            timestamp=ts,
                        )
                    draw_heatmap_overlay(frame, heatmap, camera_heatmap)
                if service_monitor is not None:
                    draw_service_overlay(frame, service_monitor, ts)
                if args.heatmap_snapshot:
                    snapshot_frame = frame.copy()
                if args.out_video:
                    if writer is None:
                        h, w = frame.shape[:2]
                        writer_size = (w, h)
                        writer = cv2.VideoWriter(
                            args.out_video,
                            cv2.VideoWriter_fourcc(*"MJPG"),
                            max(1.0, source.fps / args.frame_skip),
                            writer_size,
                        )
                    out_frame = (
                        frame
                        if (frame.shape[1], frame.shape[0]) == writer_size
                        else cv2.resize(frame, writer_size)
                    )
                    writer.write(out_frame)
                if args.show:
                    win_title = (
                        "DineSight (All Modes)"
                        if args.mode == "all"
                        else (
                            "tables"
                            if monitor is not None
                            else "room" if room is not None else "entry/exit"
                        )
                    )
                    cv2.imshow(win_title, frame)
                    if (cv2.waitKey(1) & 0xFF) == ord("q"):
                        break
    except KeyboardInterrupt:
        print("\n[main] stopped by user")
    finally:
        source.close()
        if writer is not None:
            writer.release()
        if args.heatmap_snapshot:
            if snapshot_frame is None:
                print("[heatmap] snapshot skipped: no frames were processed")
            else:
                saved = cv2.imwrite(args.heatmap_snapshot, snapshot_frame)
                if saved:
                    print(f"[heatmap] snapshot saved to {args.heatmap_snapshot}")
                else:
                    print(
                        f"[heatmap] snapshot failed to write {args.heatmap_snapshot}"
                    )
        if args.show:
            cv2.destroyAllWindows()
        if monitor is not None and last_ts is not None:
            try:
                for ev in monitor.flush(last_ts):
                    sender.send(ev)
                    print(
                        f"[event] {ev['event_type']:14s} table={ev['meta'].get('table_id')}  "
                        f"duration={ev['meta'].get('session_duration_s')}s  "
                        f"max_people={ev['meta'].get('max_people')}  (flush)"
                    )
            except Exception as e:
                print(f"[main] session flush skipped ({e})")
        sender.stop()
        if args.mode == "all":
            tab_str = (
                f"  tables occupied now={monitor.occupied_count}/{len(monitor.polygons)}"
                if monitor
                else ""
            )
            room_str = f"  people in room={room.stable_count}" if room else ""
            print(
                f"[done] frames read={idx + 1}  entered={counter.entered}  exited={counter.exited}{room_str}{tab_str}  "
                f"sent={sender.sent}  rejected={sender.rejected}"
            )
        elif room is not None:
            print(
                f"[done] frames read={idx + 1}  people now={room.stable_count}  "
                f"sent={sender.sent}  rejected={sender.rejected}"
            )
        elif monitor is not None:
            print(
                f"[done] frames read={idx + 1}  tables occupied now={monitor.occupied_count}/{len(monitor.polygons)}  "
                f"sent={sender.sent}  rejected={sender.rejected}"
            )
        else:
            print(
                f"[done] frames read={idx + 1}  entered={counter.entered}  exited={counter.exited}  "
                f"sent={sender.sent}  rejected={sender.rejected}"
            )


if __name__ == "__main__":
    main()
