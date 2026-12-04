"""Monitoring dashboard for the decentralized congestion estimator.

Serves a static UI and a small JSON API that reads the node's
tamper-evident SQLite ledger (read-only), an actions file, and an
optional libp2p bridge. Every endpoint degrades gracefully: on any
failure it returns empty data plus an `error` string and never 500s.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import urllib.parse
import urllib.request

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

try:
    from . import mock
except ImportError:  # pragma: no cover
    import mock

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

LEDGER_PATH = os.environ.get("LEDGER_PATH", "./traffic_ledger.db")
ACTIONS_FILE = os.environ.get("ACTIONS_FILE", "./actions.jsonl")
BRIDGE_ADDR = os.environ.get("BRIDGE_ADDR", "127.0.0.1:8080")
PORT = int(os.environ.get("PORT", "9000"))
MOCK = os.environ.get("MOCK", "0") == "1"

STATIC_DIR = Path(__file__).parent / "static"

STATE_TTL_S = 30.0          # a node is stale if its last state is older
ENTER_SCORE = 0.80
EXIT_SCORE = 0.70
LEDGER_VERIFY_CACHE_S = 10.0

# Video upload / analysis. In Docker, CV_ROOT=/app (cv_module/, contracts/, configs/ live there);
# locally it is the repo root, one level above dashboard/.
CV_ROOT = Path(os.environ.get("CV_ROOT", Path(__file__).resolve().parent.parent))
CV_CONFIG = os.environ.get("CV_CONFIG", str(CV_ROOT / "configs" / "traffic.json"))
INBOX_DIR = Path(os.environ.get("INBOX_DIR", "./inbox"))      # NDJSON the node replays
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", "./uploads"))  # raw videos (deleted after analysis)
CV_INTERVAL = float(os.environ.get("INTERVAL", "5"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "500"))
ANALYSIS_TIMEOUT_S = int(os.environ.get("ANALYSIS_TIMEOUT_S", "3600"))
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".webm"}

app = FastAPI(title="congestion-estimator dashboard", docs_url=None, redoc_url=None)

# Rolling in-memory history of topic_peers, sampled on every /api/network call.
_topic_peers_history: deque[dict[str, Any]] = deque(maxlen=120)
_net_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(ts: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp; return None on failure."""
    if not ts:
        return None
    try:
        t = ts.strip()
        if t.endswith("Z"):
            t = t[:-1] + "+00:00"
        dt = datetime.fromisoformat(t)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, AttributeError):
        return None


def _short_id(pid: str | None) -> str:
    if not pid:
        return "—"
    return pid if len(pid) <= 14 else f"{pid[:6]}…{pid[-4:]}"


def _open_ledger() -> sqlite3.Connection:
    """Open the ledger read-only via URI."""
    uri = f"file:{os.path.abspath(LEDGER_PATH)}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _read_actions(limit: int) -> list[dict[str, Any]]:
    """Read the newest `limit` action entries from the actions file (JSONL)."""
    path = Path(ACTIONS_FILE)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out: list[dict[str, Any]] = []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Accept both the ledger-entry shape and a bare action payload.
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else rec
        if not isinstance(payload, dict) or "kind" not in payload:
            continue
        ts = payload.get("state_timestamp") or rec.get("ts") or ""
        out.append(
            {
                "time": ts,
                "kind": payload.get("kind", ""),
                "node_id": payload.get("node_id", ""),
                "node_short": _short_id(payload.get("node_id")),
                "score": payload.get("congestion_score"),
                "confidence": payload.get("confidence"),
                "reason": payload.get("reason", ""),
            }
        )
        if len(out) >= limit:
            break
    return out


def _bridge_get(path: str, timeout: float = 1.5) -> dict[str, Any]:
    url = f"http://{BRIDGE_ADDR}{path}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _ledger_rows(
    conn: sqlite3.Connection,
    entry_type: str | None = None,
    since: datetime | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT seq, ts, entry_type, origin_node_id, message_id, payload, prev_hash, entry_hash FROM entries"
    cond, params = [], []
    if entry_type:
        cond.append("entry_type = ?")
        params.append(entry_type)
    if since:
        cond.append("ts >= ?")
        params.append(since.strftime("%Y-%m-%dT%H:%M:%S"))
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    sql += " ORDER BY seq ASC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return conn.execute(sql, params).fetchall()


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    try:
        p = json.loads(row["payload"])
        return p if isinstance(p, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


# ---------------------------------------------------------------------------
# Ledger hash-chain verification (cached)
# ---------------------------------------------------------------------------

_verify_cache: dict[str, Any] = {"t": 0.0, "result": {}}
_verify_lock = threading.Lock()
GENESIS_HASH = "0" * 64


def _canonical_hash(fields: dict[str, Any]) -> str:
    blob = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def verify_ledger() -> dict[str, Any]:
    now = time.monotonic()
    with _verify_lock:
        if now - _verify_cache["t"] < LEDGER_VERIFY_CACHE_S and _verify_cache["result"]:
            return dict(_verify_cache["result"])

        result: dict[str, Any] = {"ok": False, "entries_checked": 0, "head_seq": None,
                                  "head_hash": None, "bad_seq": None, "error": None}
        try:
            conn = _open_ledger()
            try:
                rows = conn.execute(
                    "SELECT seq, ts, entry_type, origin_node_id, message_id, payload, prev_hash, entry_hash "
                    "FROM entries ORDER BY seq ASC").fetchall()
            finally:
                conn.close()

            prev_hash, prev_seq = GENESIS_HASH, 0
            for row in rows:
                err = None
                if row["seq"] != prev_seq + 1:
                    err = f"seq gap (expected {prev_seq + 1})"
                elif row["prev_hash"] != prev_hash:
                    err = "prev_hash link broken"
                else:
                    try:
                        payload = json.loads(row["payload"])
                    except (TypeError, ValueError):
                        payload = None
                        err = "payload is not valid JSON"
                    if err is None and _canonical_hash({
                        "seq": row["seq"], "ts": row["ts"], "entry_type": row["entry_type"],
                        "origin_node_id": row["origin_node_id"], "message_id": row["message_id"],
                        "payload": payload, "prev_hash": row["prev_hash"],
                    }) != row["entry_hash"]:
                        err = "entry_hash mismatch"
                if err:
                    result.update(head_seq=prev_seq, head_hash=prev_hash, bad_seq=row["seq"], error=err)
                    break
                prev_hash = row["entry_hash"]
                prev_seq = row["seq"]
                result["entries_checked"] += 1
            else:
                result.update(ok=True)
            result.update(head_seq=prev_seq, head_hash=prev_hash) if result["ok"] else None
        except Exception as exc:
            result["error"] = f"ledger unavailable: {exc}"

        _verify_cache.update(t=now, result=result)
        return dict(result)


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------


@app.get("/api/nodes")
def api_nodes() -> JSONResponse:
    now = _utcnow()
    try:
        if MOCK:
            nodes = mock.latest_states(now)
        else:
            conn = _open_ledger()
            try:
                rows = _ledger_rows(conn, entry_type="state", since=now - timedelta(hours=1))
            finally:
                conn.close()
            latest: dict[str, dict[str, Any]] = {}
            for row in rows:
                p = _payload(row)
                if p.get("scope", "local") != "local":
                    continue
                node_id = row["origin_node_id"]
                dt = _parse_ts(p.get("timestamp")) or _parse_ts(row["ts"])
                if node_id not in latest or (dt and dt > latest[node_id]["_dt"]):
                    latest[node_id] = {
                        "_dt": dt or datetime.min.replace(tzinfo=timezone.utc),
                        "node_id": node_id,
                        "node_short": _short_id(node_id),
                        "state": p.get("state", "unknown"),
                        "score": p.get("congestion_score"),
                        "confidence": p.get("confidence"),
                        "timestamp": (p.get("timestamp") or row["ts"]),
                    }
            nodes = []
            for v in latest.values():
                dt = v.pop("_dt")
                age = (now - dt).total_seconds() if dt else None
                v["age_s"] = round(age, 1) if age is not None else None
                v["stale"] = bool(age is None or age > STATE_TTL_S)
                nodes.append(v)
        return JSONResponse({"nodes": nodes, "error": None})
    except Exception as exc:
        return JSONResponse({"nodes": [], "error": str(exc)})


@app.get("/api/timeline")
def api_timeline(minutes: int = Query(15, ge=1, le=1440)) -> JSONResponse:
    try:
        if MOCK:
            data = mock.timeline(minutes)
        else:
            conn = _open_ledger()
            try:
                since = _utcnow().timestamp() - minutes * 60
                # ts is stored ISO; compare lexicographically via datetime filter
                since_dt = datetime.fromtimestamp(since, tz=timezone.utc)
                rows = _ledger_rows(conn, since=since_dt)
            finally:
                conn.close()

            series: dict[str, list[dict[str, Any]]] = {}
            regional: list[dict[str, Any]] = []
            actions: list[dict[str, Any]] = []
            for row in rows:
                p = _payload(row)
                ts = p.get("timestamp") or row["ts"]
                if row["entry_type"] == "state":
                    pt = {"t": ts, "score": p.get("congestion_score")}
                    if p.get("scope") == "regional":
                        regional.append(pt)
                    else:
                        series.setdefault(row["origin_node_id"], []).append(pt)
                elif row["entry_type"] == "action":
                    ts = p.get("state_timestamp") or p.get("timestamp") or row["ts"]
                    actions.append(
                        {
                            "t": ts,
                            "kind": p.get("kind"),
                            "node_id": p.get("node_id", row["origin_node_id"]),
                            "score": p.get("congestion_score"),
                        }
                    )
            data = {
                "series": [
                    {"node_id": nid, "node_short": _short_id(nid), "points": pts}
                    for nid, pts in series.items()
                ],
                "regional": regional,
                "actions": actions,
            }
        return JSONResponse({**data, "error": None})
    except Exception as exc:
        return JSONResponse({"series": [], "regional": [], "actions": [], "error": str(exc)})


@app.get("/api/actions")
def api_actions(limit: int = Query(50, ge=1, le=500)) -> JSONResponse:
    try:
        if MOCK:
            actions = mock.recent_actions(limit)
        else:
            actions = _read_actions(limit)
        return JSONResponse({"actions": actions, "error": None})
    except Exception as exc:
        return JSONResponse({"actions": [], "error": str(exc)})


@app.get("/api/network")
def api_network() -> JSONResponse:
    try:
        if MOCK:
            health = mock.bridge_health()
        else:
            health = _bridge_get("/health")
        with _net_lock:
            _topic_peers_history.append({"t": _utcnow().isoformat(), "v": health.get("topic_peers", 0)})
            history = list(_topic_peers_history)
        return JSONResponse(
            {
                "peer_id": health.get("peer_id"),
                "peer_id_short": _short_id(health.get("peer_id")),
                "peer_count": health.get("peer_count", 0),
                "topic_peers": health.get("topic_peers", 0),
                "boot_id": health.get("boot_id"),
                "history": history,
                "error": None,
            }
        )
    except Exception as exc:
        with _net_lock:
            history = list(_topic_peers_history)
        return JSONResponse(
            {
                "peer_id": None,
                "peer_id_short": "—",
                "peer_count": 0,
                "topic_peers": 0,
                "boot_id": None,
                "history": history,
                "error": str(exc),
            }
        )


@app.get("/api/ledger")
def api_ledger() -> JSONResponse:
    result = verify_ledger()
    if result.get("head_hash"):
        h = result["head_hash"]
        result["head_hash_short"] = f"{h[:12]}…{h[-6:]}" if len(h) > 20 else h
    return JSONResponse(result)


@app.get("/api/stats")
def api_stats() -> JSONResponse:
    try:
        if MOCK:
            return JSONResponse({**mock.ingestion_stats(), "error": None})
        conn = _open_ledger()
        try:
            rows = conn.execute("SELECT entry_type, COUNT(*) AS n FROM entries GROUP BY entry_type").fetchall()
        finally:
            conn.close()
        counts = {r["entry_type"]: r["n"] for r in rows}
        return JSONResponse(
            {
                "accepted": counts.get("state", 0),
                "rejected": None,
                "rate_limited": None,
                "duplicate": None,
                "stale": None,
                "error": None,
            }
        )
    except Exception as exc:
        return JSONResponse(
            {"accepted": 0, "rejected": None, "rate_limited": None, "duplicate": None, "stale": None, "error": str(exc)}
        )


# ---------------------------------------------------------------------------
# Video upload -> cv_module detect -> NDJSON inbox (replayed by node1)
# ---------------------------------------------------------------------------

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_analysis_slot = threading.Semaphore(1)  # one YOLO run at a time


class _UploadError(Exception):
    def __init__(self, msg: str, status: int = 400) -> None:
        super().__init__(msg)
        self.status = status


def _set_job(job_id: str, **fields: Any) -> None:
    with _jobs_lock:
        _jobs[job_id].update(fields)


def _analyze(job_id: str, video: Path) -> None:
    with _analysis_slot:
        _set_job(job_id, status="analyzing")
        tmp = INBOX_DIR / f"{job_id}.ndjson.tmp"
        try:
            INBOX_DIR.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as out:
                proc = subprocess.run(
                    [sys.executable, "-m", "cv_module", "--mode", "detect", "--video", str(video),
                     "--config", CV_CONFIG, "--interval", str(CV_INTERVAL), "--node-id", "upload"],
                    cwd=CV_ROOT, stdout=out, stderr=subprocess.PIPE, text=True, timeout=ANALYSIS_TIMEOUT_S,
                )
            lines = sum(1 for ln in tmp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
            if proc.returncode != 0 or lines == 0:
                tail = (proc.stderr or "").strip().splitlines()[-1:] or ["no metrics produced"]
                _set_job(job_id, status="failed", detail=tail[0][:300])
            else:
                os.replace(tmp, INBOX_DIR / f"{job_id}.ndjson")  # atomic: the node never sees a partial file
                _set_job(job_id, status="queued", messages=lines, detail="waiting for / replaying on node1")
        except Exception as exc:  # noqa: BLE001
            _set_job(job_id, status="failed", detail=str(exc)[:300])
        finally:
            tmp.unlink(missing_ok=True)
            video.unlink(missing_ok=True)


@app.post("/api/upload")
async def api_upload(request: Request) -> JSONResponse:
    """Raw-body upload (no multipart dependency): POST the file bytes, name in the X-Filename header."""
    name = urllib.parse.unquote(request.headers.get("x-filename", ""))[:120]
    dest: Path | None = None
    try:
        ext = Path(name).suffix.lower()
        if ext not in VIDEO_EXTS:
            raise _UploadError(f"unsupported file type {ext or '(none)'}; use one of {sorted(VIDEO_EXTS)}")
        job_id = f"{int(time.time())}-{uuid.uuid4().hex[:4]}"
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        dest = UPLOAD_DIR / f"{job_id}{ext}"
        limit, size = MAX_UPLOAD_MB << 20, 0
        with dest.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise _UploadError(f"file exceeds {MAX_UPLOAD_MB} MB", 413)
                out.write(chunk)
        if size == 0:
            raise _UploadError("empty upload")
    except _UploadError as exc:
        if dest:
            dest.unlink(missing_ok=True)
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    except Exception as exc:  # noqa: BLE001
        if dest:
            dest.unlink(missing_ok=True)
        return JSONResponse({"error": f"upload failed: {exc}"}, status_code=500)

    with _jobs_lock:
        _jobs[job_id] = {"id": job_id, "name": name, "status": "analyzing", "messages": None,
                         "detail": "", "size_mb": round(size / 1048576, 1)}
    threading.Thread(target=_analyze, args=(job_id, dest), name=f"analyze-{job_id}", daemon=True).start()
    return JSONResponse({"id": job_id, "error": None})


@app.get("/api/jobs")
def api_jobs() -> JSONResponse:
    with _jobs_lock:
        jobs = [dict(j) for j in _jobs.values()]
    for j in jobs:
        if j["status"] == "queued" and (INBOX_DIR / "done" / f"{j['id']}.ndjson").exists():
            j["status"], j["detail"] = "done", "replayed on node1"
    jobs.sort(key=lambda j: j["id"], reverse=True)
    return JSONResponse({"jobs": jobs[:20], "error": None})


# ---------------------------------------------------------------------------
# Static UI
# ---------------------------------------------------------------------------


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=PORT)