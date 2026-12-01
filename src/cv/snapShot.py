#!/usr/bin/env python3
"""snapshot.py - save still frames from a camera/video (CV-1).

Used for two things:
  1) Heatmap background: one clean frame per camera (Frontend draws the colors on top).
  2) Test images for staff/uniform calibration (20-30 frames with staff and customers).

Frames are resized to width 768 (never upscaled), same as the pipeline, so the
normalized zones/heatmap cells line up with the saved image.

Examples:
    python snapshot.py --source rtsp://... --camera-id hall --out snaps          # 1 background frame
    python snapshot.py --source video.mp4 --camera-id hall --out snaps --count 30 --every 5
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="file, RTSP url, or webcam index")
    ap.add_argument("--camera-id", default="cam")
    ap.add_argument("--out", default="snaps")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--every", type=float, default=5.0, help="seconds between saved frames")
    ap.add_argument("--width", type=int, default=768)
    a = ap.parse_args()

    src = int(a.source) if a.source.isdigit() else a.source
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        print(f"cannot open source: {a.source}", file=sys.stderr)
        return 1
    is_file = isinstance(src, str) and Path(src).is_file()
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, int(a.every * fps))

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved, n, last = 0, 0, 0.0
    while saved < a.count:
        ok, frame = cap.read()
        if not ok:
            break
        take = False
        if a.count == 1:
            take = n >= 5  # skip first frames (auto-exposure)
        elif is_file:
            take = n % step == 0
        else:
            now = time.monotonic()
            take = now - last >= a.every
            if take:
                last = now
        n += 1
        if not take:
            continue
        h, w = frame.shape[:2]
        if w > a.width:
            frame = cv2.resize(frame, (a.width, int(h * a.width / w)))
        path = out_dir / f"{a.camera_id}_{saved:03d}.jpg"
        cv2.imwrite(str(path), frame)
        print(path)
        saved += 1
    cap.release()
    if saved < a.count:
        print(f"only saved {saved}/{a.count} frames (source ended)", file=sys.stderr)
    return 0 if saved else 1


if __name__ == "__main__":
    sys.exit(main())