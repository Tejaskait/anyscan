"""Live detection / segmentation from a webcam index or stream URL (e.g. phone IP camera).

Add --track to keep a stable ID on each object across frames (ByteTrack).

  python scripts/infer_live.py --model weights/best.pt --source 0
  python scripts/infer_live.py --model weights/best.pt --source 0 --track
  python scripts/infer_live.py --model weights/best.pt --source 0 --track --tracker configs/bytetrack_anyscan.yaml
  python scripts/infer_live.py --model weights/best.onnx --task segment --source 0 --imgsz 416
"""
import argparse
import logging
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger("infer_live")
COLORS = [(0, 200, 0), (0, 140, 255), (255, 80, 80), (200, 0, 200), (0, 220, 220), (120, 120, 255)]


def update_trails(trails, last_seen, ids, centers, frame_no, maxlen, prune_after=60):
    """Append each tracked object's center to its trail; forget IDs not seen for a while."""
    for tid, c in zip(ids, centers):
        trails.setdefault(tid, deque(maxlen=maxlen)).append((int(c[0]), int(c[1])))
        last_seen[tid] = frame_no
    for tid in [t for t, f in last_seen.items() if frame_no - f > prune_after]:
        trails.pop(tid, None)
        last_seen.pop(tid, None)


def draw_trails(img, trails):
    for tid, pts in trails.items():
        if len(pts) >= 2:
            cv2.polylines(img, [np.array(pts, np.int32).reshape(-1, 1, 2)], False, COLORS[tid % len(COLORS)], 2)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", type=Path, required=True)
    ap.add_argument("--source", default="0", help="camera index or stream/video URL")
    ap.add_argument("--task", choices=["detect", "segment"], default=None,
                    help="needed for some .onnx files; .pt files know their task")
    ap.add_argument("--conf", type=float, default=0.4)
    ap.add_argument("--imgsz", type=int, default=640, help="smaller (416/320) = faster on CPU")
    ap.add_argument("--hide-boxes", action="store_true", help="show only masks (segmentation)")
    ap.add_argument("--track", action="store_true", help="enable object tracking (stable IDs)")
    ap.add_argument("--tracker", default="bytetrack.yaml", help="tracker config: bytetrack.yaml or your own .yaml")
    ap.add_argument("--trail", type=int, default=30, help="trail length in frames (0 = off); needs --track")
    ap.add_argument("--save", type=Path, default=None, help="optional output .mp4")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not args.model.is_file():
        log.error("Model file not found: %s", args.model)
        return 1
    if args.track and args.tracker.endswith(".yaml") and "/" in args.tracker.replace("\\", "/") \
            and not Path(args.tracker).is_file():
        log.error("Tracker config not found: %s", args.tracker)
        return 1
    from ultralytics import YOLO

    try:
        model = YOLO(str(args.model), task=args.task)
    except Exception as e:  # noqa: BLE001
        log.error("Failed to load model: %s", e)
        return 1

    src = int(args.source) if args.source.isdigit() else args.source
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        log.error("Cannot open source: %s", args.source)
        return 1

    writer = None
    fps_s, last, frame_no = 0.0, time.perf_counter(), 0
    trails, last_seen, seen = {}, {}, defaultdict(set)
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                log.warning("No frame received; stopping")
                break
            frame_no += 1
            kw = dict(conf=args.conf, imgsz=args.imgsz, device="cpu", verbose=False)
            if args.track:
                res = model.track(frame, persist=True, tracker=args.tracker, **kw)[0]
            else:
                res = model.predict(frame, **kw)[0]
            out = res.plot(boxes=not args.hide_boxes)

            if args.track and res.boxes is not None and res.boxes.id is not None:
                ids = res.boxes.id.int().cpu().tolist()
                for tid, c in zip(ids, res.boxes.cls.int().cpu().tolist()):
                    seen[res.names[c]].add(tid)
                if args.trail > 0:
                    update_trails(trails, last_seen, ids, res.boxes.xywh.cpu().numpy()[:, :2], frame_no, args.trail)
                    draw_trails(out, trails)

            now = time.perf_counter()
            inst = 1 / max(now - last, 1e-6)
            fps_s = inst if fps_s == 0 else 0.9 * fps_s + 0.1 * inst
            last = now
            cv2.putText(out, f"{fps_s:.1f} FPS", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
            if args.track:
                txt = "unique IDs: " + (" | ".join(f"{n} {len(s)}" for n, s in sorted(seen.items())) or "none yet")
                cv2.putText(out, txt, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
            if args.save:
                if writer is None:
                    h, w = out.shape[:2]
                    writer = cv2.VideoWriter(str(args.save), cv2.VideoWriter_fourcc(*"mp4v"), 20, (w, h))
                writer.write(out)
            cv2.imshow("AnyScan", out)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    finally:
        cap.release()
        if writer:
            writer.release()
        cv2.destroyAllWindows()
    if args.track:
        log.info("Unique IDs seen: %s", {n: len(s) for n, s in seen.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())