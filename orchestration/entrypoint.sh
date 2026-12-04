#!/usr/bin/env bash
# Container entrypoint. METRICS_SOURCE: synthetic (default) | stdin | file | inbox
#   file:  replays NDJSON (e.g. saved output of `cv_module --mode detect`) one line per INTERVAL seconds.
#   inbox: waits for *.ndjson files in $INBOX_DIR (written by the dashboard's video upload), replays each one
#          line per INTERVAL seconds with fresh timestamps and a continuous seq, then moves it to $INBOX_DIR/done/.
#          Idle = no metrics, so the node shows as stale until a video is uploaded.
set -euo pipefail

FEEDER=$(cat <<'PY'
import json, os, shutil, time
from datetime import datetime, timedelta, timezone

inbox = os.environ.get("INBOX_DIR", "/inbox")
step = float(os.environ.get("INTERVAL", "5"))
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"
os.makedirs(os.path.join(inbox, "done"), exist_ok=True)
seq = 0  # continuous across files: the smoother ignores a seq lower than the last one it saw
while True:
    names = sorted(n for n in os.listdir(inbox) if n.endswith(".ndjson"))
    if not names:
        time.sleep(1)
        continue
    path = os.path.join(inbox, names[0])
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            end = datetime.now(timezone.utc)
            m["seq"], seq = seq, seq + 1
            m["interval_end"], m["interval_start"] = iso(end), iso(end - timedelta(seconds=step))
            print(json.dumps(m), flush=True)
            time.sleep(step)
    shutil.move(path, os.path.join(inbox, "done", names[0]))
PY
)

case "${METRICS_SOURCE:-synthetic}" in
  stdin)
    exec python -m src.microservice "$@" ;;
  file)
    : "${METRICS_FILE:?METRICS_FILE is required when METRICS_SOURCE=file}"
    exec python -m src.microservice "$@" < <(
      while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line"
        sleep "${INTERVAL:-5}"
      done < "$METRICS_FILE"
    ) ;;
  inbox)
    exec python -m src.microservice "$@" < <(exec python -u -c "$FEEDER") ;;
  synthetic)
    exec python -m src.microservice "$@" < <(
      exec python -m cv_module --mode synthetic \
        --scenario "${SCENARIO:-free}" --lanes "${LANES:-4}" --interval "${INTERVAL:-5}"
    ) ;;
  *)
    echo "unknown METRICS_SOURCE=${METRICS_SOURCE}" >&2; exit 64 ;;
esac