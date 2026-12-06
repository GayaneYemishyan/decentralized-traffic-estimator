"""Analyze one video for the dashboard.

    python -m cv_module.analyze_upload --video v.mp4 --config configs/traffic.json --out-dir out [--inbox-dir /inbox]

Writes (both atomically, so a reader never sees half a file):
  <inbox-dir>/<id>.ndjson          metrics, one line per interval: the node's inbox feeder replays it
  <out-dir>/<id>.detections.json   per-frame boxes for the browser overlay (coordinates 0..1 of the frame)
Progress goes to stderr as "progress <frame> <total>"; stdout prints the job id.
"""
import argparse
import json
import os
import re
import sys
import uuid
from contextlib import redirect_stdout

CLASSES = ["car", "motorcycle", "bus", "truck"]
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"), allow_nan=False)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--inbox-dir", default=None, help="default: same as --out-dir")
    ap.add_argument("--job-id", default=None)
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--node-id", default="node-a")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--imgsz", type=int, default=960)
    args = ap.parse_args(argv)

    job = args.job_id or uuid.uuid4().hex[:12]
    if not _ID.match(job):
        ap.error("--job-id may only contain letters, digits, - and _ (max 64)")
    inbox = args.inbox_dir or args.out_dir
    os.makedirs(args.out_dir, exist_ok=True)
    os.makedirs(inbox, exist_ok=True)

    from cv_module.config import load_config
    from cv_module.replay import analyze_video

    cfg = load_config(args.config) if args.config else None
    frames, meta = [], {}

    def on_frame(info):
        w, h = info["width"], info["height"]
        meta.update(fps=info["fps"], width=w, height=h, total_frames=info["total_frames"])
        frames.append([
            round(info["t"], 3),
            [[v.track_id, CLASSES.index(v.vehicle_class),
              round(v.bbox[0] / w, 4), round(v.bbox[1] / h, 4), round(v.bbox[2] / w, 4), round(v.bbox[3] / h, 4)]
             for v in info["vehicles"]],
            [e["track_id"] for e in info["events"]],
        ])
        if len(frames) % 25 == 0:
            print(f"progress {info['frame']} {info['total_frames']}", file=sys.stderr, flush=True)

    ndjson = os.path.join(inbox, f"{job}.ndjson")
    tmp = ndjson + ".tmp"  # does not end in .ndjson, so the feeder ignores it until the rename
    try:
        with open(tmp, "w", encoding="utf-8") as fh, redirect_stdout(fh):
            analyze_video(video_path=args.video, interval=args.interval, device=args.device,
                          image_size=args.imgsz, config_path=args.config, node_id=args.node_id,
                          on_frame=on_frame)
    except Exception as exc:
        if os.path.exists(tmp):
            os.remove(tmp)
        print(f"analysis failed: {exc}", file=sys.stderr)
        return 1

    roi = cfg["roi_polygon"] if cfg else [[0, 0], [1, 0], [1, 1], [0, 1]]
    line = cfg["counting_line"] if cfg else {"line_id": "lane-1", "start": [0, 0.6], "end": [1, 0.6], "direction": "both"}
    _atomic_json(os.path.join(args.out_dir, f"{job}.detections.json"), {
        "job_id": job, "classes": CLASSES, **meta,
        "roi": roi, "line": {"start": line["start"], "end": line["end"]},
        "frames": frames,  # [t_seconds, [[track_id, class_idx, x1, y1, x2, y2], ...], [crossed_track_ids]]
    })
    os.replace(tmp, ndjson)  # last: the node starts replaying only when everything else exists
    print(job)
    return 0


if __name__ == "__main__":
    sys.exit(main())
