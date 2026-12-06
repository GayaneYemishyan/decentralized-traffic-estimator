"""Read-only status server for the node UI (stdlib only).

GET /              the page            GET /api/status   JSON snapshot of this node
GET /app.css, /app.js                  GET /api/verify   re-checks the ledger hash chain (cached 3 s)

Observe (only with observe_dir): GET /api/observe, /api/jobs, /api/jobs/<id>, /api/jobs/<id>/detections,
/media/<id>.mp4 (Range supported).
Nodes (only with `nodes`): GET /api/overview, /api/nodes, /api/nodes/<self|p1|p2..>/status|verify. This node reads the
other nodes' own read-only status endpoints server-side (addresses come from configuration, never from the URL),
so one page can show every node without cross-origin requests. POST /api/upload exists only with allow_upload=True (STATUS_UPLOAD=1):
the one write path. It stores one video under a random name, never the user's filename.

Everything else is read-only: other methods get 405, UI files come from a fixed whitelist, job ids must
match 12 hex characters before they touch a path, and the ledger is only read.
Bind to 127.0.0.1 unless a container port mapping needs 0.0.0.0.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger(__name__)

_ID = re.compile(r"^[0-9a-f]{12}$")
_BUSY = ("uploading", "queued", "running")
_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/observe.js": ("observe.js", "application/javascript; charset=utf-8"),
}
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                               "connect-src 'self'; img-src 'self' data:; media-src 'self'; base-uri 'none'; form-action 'none'",
}


class StatusServer:
    def __init__(self, service, ledger, *, host: str = "127.0.0.1", port: int = 8090,
                 ui_dir: str | Path | None = None, observe_dir: str | Path | None = None,
                 allow_upload: bool = False, max_upload_mb: int = 80, max_seconds: int = 60,
                 label: str = "This node", nodes=()) -> None:
        self._service, self._ledger = service, ledger
        self._label = label
        self._nodes = {f"p{i}": (lab, url.rstrip("/")) for i, (lab, url) in enumerate(nodes, 1) if i < 10}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # ignore proxy env vars
        self._allow_upload = bool(observe_dir) and allow_upload
        self._max_bytes, self._max_seconds = max_upload_mb << 20, max_seconds
        self._lock = threading.Lock()
        self._uploads = self._results = None
        if observe_dir:
            self._uploads, self._results = Path(observe_dir) / "uploads", Path(observe_dir) / "results"
            self._uploads.mkdir(parents=True, exist_ok=True)
            self._results.mkdir(parents=True, exist_ok=True)
            for job in self._jobs():  # an upload cut short by a restart must not block new ones
                if job["state"] == "uploading":
                    self._drop(job["id"])
        self._ui = Path(ui_dir) if ui_dir else Path(__file__).resolve().parents[1] / "ui"
        self._verify_lock = threading.Lock()
        self._verify_cache: tuple[float, dict] | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "node-status"
            timeout = 30  # a stalled upload must not hold a thread forever

            def log_message(self, *args) -> None:  # keep stderr for the service's own logs
                pass

            def _send(self, status: int, body: bytes, ctype: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in _HEADERS.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, obj) -> None:
                self._send(status, json.dumps(obj, allow_nan=False).encode(), "application/json")

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                try:
                    if path == "/api/status":
                        return self._json(200, outer._service.status_snapshot(outer._ledger_info()))
                    if path == "/api/verify":
                        return self._json(200, outer._verify())
                    if outer._node_get(self, path):
                        return
                    if outer._results is not None and outer._observe_get(self, path):
                        return
                    if path in _STATIC:
                        name, ctype = _STATIC[path]
                        return self._send(200, (outer._ui / name).read_bytes(), ctype)
                    self._json(404, {"error": "not found"})
                except Exception:  # never leak internals to the page
                    log.exception("status request failed: %s", path)
                    self._json(500, {"error": "internal error"})

            def _refuse(self) -> None:
                self._json(405, {"error": "read-only"})

            def do_POST(self) -> None:
                if self.path.split("?", 1)[0] == "/api/upload" and outer._allow_upload:
                    try:
                        return outer._upload(self)
                    except Exception:
                        log.exception("upload failed")
                        return self._json(500, {"error": "internal error"})
                self._refuse()

            do_PUT = do_DELETE = do_PATCH = _refuse

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="status-http", daemon=True)

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    def start(self) -> "StatusServer":
        self._thread.start()
        log.info("status UI on http://%s:%d", *self._httpd.server_address[:2])
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    # ---- nodes: one page, every node
    def _fetch(self, url: str):
        """GET a JSON object from another node; None on any problem (it is simply 'not reachable')."""
        try:
            with self._opener.open(url, timeout=2) as r:
                raw = r.read((1 << 20) + 1)
            obj = json.loads(raw) if len(raw) <= 1 << 20 else None
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def _own_status(self) -> dict:
        return self._service.status_snapshot(self._ledger_info())

    @staticmethod
    def _summary(key: str, label: str, st) -> dict:
        """Small, type-checked summary. Remote data is untrusted: every field is validated."""
        down = {"key": key, "label": label, "reachable": False, "id": "", "short": "", "source": None,
                "state": None, "score": None, "alert": False, "age_s": None}
        try:
            reg = st.get("regional") or st.get("local") or {}
            score = reg.get("congestion_score")
            state = reg.get("state")
            source = st["node"].get("source")
            age = st.get("age_s")
            return {"key": key, "label": label, "reachable": True,
                    "id": str(st["node"]["id"])[:80], "short": str(st["node"].get("short", ""))[:8],
                    "source": source if source in ("synthetic", "replay", "live") else None,
                    "state": state if state in ("free", "moderate", "congested") else None,
                    "score": float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                    "alert": st["alert"].get("active") is True,
                    "age_s": float(age) if isinstance(age, (int, float)) and not isinstance(age, bool) else None}
        except (AttributeError, KeyError, TypeError, ValueError):
            return down

    def _overview(self) -> list[dict]:
        def one(item):
            key, (label, url) = item
            return self._summary(key, label, self._fetch(url + "/api/status"))
        with ThreadPoolExecutor(max_workers=max(1, len(self._nodes))) as pool:
            others = list(pool.map(one, self._nodes.items()))
        return [self._summary("self", self._label, self._own_status())] + others

    def _node_get(self, h, path: str) -> bool:
        if not path.startswith("/api/") or not (path == "/api/overview" or path.startswith("/api/nodes")):
            return False
        if path == "/api/overview":
            h._json(200, {"nodes": self._overview()})
        elif path == "/api/nodes":
            h._json(200, {"nodes": [{"key": "self", "label": self._label}] +
                          [{"key": k, "label": v[0]} for k, v in self._nodes.items()]})
        elif m := re.fullmatch(r"/api/nodes/(self|p[1-9])/(status|verify)", path):
            key, what = m.groups()
            if key == "self":
                data = self._own_status() if what == "status" else self._verify()
            elif key in self._nodes:
                data = self._fetch(f"{self._nodes[key][1]}/api/{what}")
            else:
                return h._json(404, {"error": "not found"}) or True
            h._json(200, data) if data is not None else h._json(502, {"error": "node not reachable"})
        else:
            return False
        return True

    # ---- observe: jobs live as files in <observe_dir>/results/<id>.status.json (written by us and the analyzer)
    def _status(self, jid: str) -> dict | None:
        try:
            return json.loads((self._results / f"{jid}.status.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def _write_status(self, jid: str, obj: dict) -> None:
        tmp = self._results / f"{jid}.status.json.tmp"
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        os.replace(tmp, self._results / f"{jid}.status.json")

    @staticmethod
    def _public(jid: str, st: dict) -> dict:
        return {"id": jid, "state": str(st.get("state", "error")), "frame": int(st.get("frame", 0) or 0),
                "total": int(st.get("total", 0) or 0), "error": str(st.get("error") or "")[:200],
                "created": str(st.get("created") or "")}

    def _jobs(self) -> list[dict]:
        rows = []
        for p in self._results.glob("*.status.json"):
            jid = p.name[: -len(".status.json")]
            st = self._status(jid) if _ID.match(jid) else None
            if st:
                rows.append((p.stat().st_mtime, self._public(jid, st)))
        return [job for _, job in sorted(rows, key=lambda r: r[0], reverse=True)[:20]]

    def _drop(self, jid: str) -> None:
        for p in (self._results / f"{jid}.status.json", self._uploads / f"{jid}.part"):
            try:
                p.unlink()
            except OSError:
                pass

    def _observe_get(self, h, path: str) -> bool:
        """Serve an observe route; False when the path is not one."""
        if path == "/api/observe":
            h._json(200, {"upload": self._allow_upload, "max_mb": self._max_bytes >> 20,
                          "max_seconds": self._max_seconds})
        elif path == "/api/jobs":
            h._json(200, {"jobs": self._jobs()})
        elif m := re.fullmatch(r"/api/jobs/([0-9a-f]{12})(/detections)?", path):
            jid = m.group(1)
            if m.group(2):
                self._file(h, self._results / f"{jid}.detections.json", "application/json")
            else:
                st = self._status(jid)
                h._json(200, self._public(jid, st)) if st else h._json(404, {"error": "not found"})
        elif m := re.fullmatch(r"/media/([0-9a-f]{12})\.mp4", path):
            self._media(h, self._results / f"{m.group(1)}.mp4")
        else:
            return False
        return True

    def _file(self, h, path: Path, ctype: str) -> None:
        try:
            h._send(200, path.read_bytes(), ctype)
        except OSError:
            h._json(404, {"error": "not found"})

    def _media(self, h, path: Path) -> None:
        """Video with HTTP Range support (browsers need it to seek)."""
        try:
            size = path.stat().st_size
        except OSError:
            return h._json(404, {"error": "not found"})
        start, end, status = 0, size - 1, 200
        rng = h.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if not m or not (m.group(1) or m.group(2)):
                return h._json(416, {"error": "bad range"})
            if m.group(1) == "":
                start = max(0, size - int(m.group(2)))
            else:
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            if start > end or start >= size:
                return h._json(416, {"error": "bad range"})
            status = 206
        h.send_response(status)
        h.send_header("Content-Type", "video/mp4")
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        for k, v in _HEADERS.items():
            h.send_header(k, v)
        h.end_headers()
        with path.open("rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                h.wfile.write(chunk)
                left -= len(chunk)

    def _upload(self, h) -> None:
        length = h.headers.get("Content-Length", "")
        if not length.isdigit():
            return h._json(411, {"error": "Content-Length required"})
        n = int(length)
        if n < 1024:
            return h._json(400, {"error": "file too small to be a video"})
        if n > self._max_bytes:
            return h._json(413, {"error": f"file is larger than {self._max_bytes >> 20} MB"})
        jid = uuid.uuid4().hex[:12]
        with self._lock:  # one video at a time; reserve the slot before reading the body
            if any(j["state"] in _BUSY for j in self._jobs()):
                return h._json(409, {"error": "Another video is still being analyzed. Please wait."})
            self._write_status(jid, {"state": "uploading", "created": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        part = self._uploads / f"{jid}.part"
        try:
            left, first = n, True
            with part.open("wb") as fh:
                while left > 0:
                    chunk = h.rfile.read(min(65536, left))
                    if not chunk:
                        raise ValueError("upload interrupted")
                    if first:
                        if chunk[4:8] != b"ftyp":  # MP4/MOV container signature, not just the extension
                            raise ValueError("this does not look like an MP4 video")
                        first = False
                    fh.write(chunk)
                    left -= len(chunk)
        except (ValueError, OSError) as exc:
            part.unlink(missing_ok=True)
            self._drop(jid)
            return h._json(400, {"error": str(exc) if isinstance(exc, ValueError) else "upload failed"})
        st = self._status(jid) or {}
        self._write_status(jid, {**st, "state": "queued"})  # status first: the analyzer never sees a video without one
        os.replace(part, self._uploads / f"{jid}.mp4")
        h._json(200, {"id": jid})

    def _ledger_info(self) -> dict:
        seq, head = self._ledger.head()
        return {"entries": self._ledger.count(), "head_seq": seq, "head_hash": head}

    def _verify(self) -> dict:
        with self._verify_lock:
            now = time.monotonic()
            if self._verify_cache and now - self._verify_cache[0] < 3.0:
                return self._verify_cache[1]
            res = self._ledger.verify_chain()
            out = {"ok": bool(res), "entries_checked": res.entries_checked, "bad_seq": res.bad_seq,
                   "error": res.error}
            self._verify_cache = (now, out)
            return out
