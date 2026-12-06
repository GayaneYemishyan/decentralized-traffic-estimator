"""Analyzer worker: analyzes uploaded videos one at a time.

Watches OBSERVE_DIR/uploads/<id>.mp4 (written by the node's upload endpoint), checks it, runs
`python -m cv_module.analyze_upload` (separate process: a crash or hang cannot take the worker down),
and publishes OBSERVE_DIR/results/<id>.{status.json,detections.json,mp4}. The metrics file goes to
INBOX_DIR, where node 1's feeder picks it up. Only the newest KEEP_JOBS finished jobs are kept.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

OBSERVE = Path(os.environ.get("OBSERVE_DIR", "/observe"))
INBOX = os.environ.get("INBOX_DIR", "/inbox")
CONFIG = os.environ.get("TRAFFIC_CONFIG", "/app/configs/traffic.json")
MAX_SECONDS = float(os.environ.get("MAX_VIDEO_SECONDS", "60"))
TIMEOUT_S = float(os.environ.get("ANALYSIS_TIMEOUT_S", "900"))
KEEP_JOBS = int(os.environ.get("KEEP_JOBS", "5"))
_ID = re.compile(r"^[0-9a-f]{12}$")
UPLOADS, RESULTS = OBSERVE / "uploads", OBSERVE / "results"


def write_status(jid, **fields):
    path = RESULTS / f"{jid}.status.json"
    try:
        cur = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        cur = {}
    cur.update(fields)
    tmp = RESULTS / f"{jid}.status.json.tmp"
    tmp.write_text(json.dumps(cur), encoding="utf-8")
    os.replace(tmp, path)


def probe(path):
    """Return an error message for the user, or None when the video is usable."""
    import cv2
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return "Could not read this video file."
        fps, frames = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not fps or fps <= 0 or not frames or frames <= 0:
            return "Could not read this video file."
        if frames / fps > MAX_SECONDS:
            return f"The video is longer than {int(MAX_SECONDS)} seconds."
        return None
    finally:
        cap.release()


def analyze_cmd(jid, video):
    return [sys.executable, "-u", "-m", "cv_module.analyze_upload", "--video", str(video), "--config", CONFIG,
            "--out-dir", str(RESULTS), "--inbox-dir", INBOX, "--job-id", jid]


def prune():
    rows = sorted(RESULTS.glob("*.status.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in rows[KEEP_JOBS:]:
        jid = p.name[: -len(".status.json")]
        try:
            if json.loads(p.read_text("utf-8")).get("state") not in ("done", "error"):
                continue
        except (OSError, ValueError):
            pass
        for suffix in (".status.json", ".detections.json", ".mp4"):
            (RESULTS / f"{jid}{suffix}").unlink(missing_ok=True)


def process(jid, video, cmd_for=analyze_cmd, probe_fn=probe):
    write_status(jid, state="running", frame=0, total=0)
    problem = probe_fn(video)
    if problem:
        video.unlink(missing_ok=True)
        return write_status(jid, state="error", error=problem)
    proc = subprocess.Popen(cmd_for(jid, video), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    timer = threading.Timer(TIMEOUT_S, proc.kill)
    timer.start()
    try:
        for line in proc.stderr:
            m = re.match(r"progress (\d+) (\d+)", line)
            if m:
                write_status(jid, frame=int(m.group(1)), total=int(m.group(2)))
        rc = proc.wait()
    finally:
        timer.cancel()
    if rc == 0 and (RESULTS / f"{jid}.detections.json").exists():
        os.replace(video, RESULTS / f"{jid}.mp4")  # keep the video so the browser can play it
        write_status(jid, state="done")
    else:
        video.unlink(missing_ok=True)
        write_status(jid, state="error", error="The analysis failed or took too long.")


def run_once(**kw):
    """Process the oldest queued upload. Returns True if there was one."""
    ready = sorted((p for p in UPLOADS.glob("*.mp4") if _ID.match(p.stem)), key=lambda p: p.stat().st_mtime)
    if not ready:
        return False
    process(ready[0].stem, ready[0], **kw)
    prune()
    return True


def main():
    UPLOADS.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    print("analyzer ready", flush=True)
    while True:
        try:
            if not run_once():
                time.sleep(1)
        except Exception as exc:  # the worker must outlive any single video
            print(f"worker error: {exc}", file=sys.stderr, flush=True)
            time.sleep(2)


if __name__ == "__main__":
    main()
