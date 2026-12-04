"""Realistic mock data for MOCK=1 mode.

Simulates a 3-node cluster where node B develops a jam, fires a
congestion_alert, then clears. All data is derived from wall-clock time
so the UI behaves identically to real mode.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

NODE_IDS = [
    "12D3KooWNodeAlpha7xQ2mP4vR8sT1uZ",
    "12D3KooWNodeBravo9yL3nC5wE0kF6hJ",
    "12D3KooWNodeCharlie2bM8rD4sG7vN3x",
]
BOOT_ID = "boot-7f3a9c21e5d4"
CYCLE_S = 300.0  # jam develops, alerts, then clears on a 5-minute loop


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _short(pid: str) -> str:
    return f"{pid[:6]}…{pid[-4:]}"


def _jam_score(phase: float) -> float:
    """phase in [0,1): 0->0.15 ramp up to 0.93, hold, ramp down."""
    if phase < 0.35:
        return round(0.15 + (0.93 - 0.15) * (phase / 0.35), 3)
    if phase < 0.65:
        return 0.93
    return round(0.93 - (0.93 - 0.15) * ((phase - 0.65) / 0.35), 3)


def _phase(now: datetime) -> float:
    return (now.timestamp() % CYCLE_S) / CYCLE_S


def latest_states(now: datetime) -> list[dict[str, Any]]:
    ph = _phase(now)
    jam = _jam_score(ph)
    states = []
    for i, nid in enumerate(NODE_IDS):
        if i == 1:
            score, state = jam, "congested" if jam >= 0.8 else ("moderate" if jam >= 0.35 else "free")
            conf = 0.9 if state == "congested" else 0.75
        else:
            score = round(0.12 + 0.08 * ((now.timestamp() / 37 + i) % 1), 3)
            state, conf = "free", 0.8
        ts = now - timedelta(seconds=2 + i)
        states.append(
            {
                "node_id": nid,
                "node_short": _short(nid),
                "state": state,
                "score": score,
                "confidence": conf,
                "timestamp": ts.isoformat().replace("+00:00", "Z"),
                "age_s": round(2 + i, 1),
                "stale": False,
            }
        )
    return states


def timeline(minutes: int) -> dict[str, Any]:
    now = _now()
    step = max(1, minutes * 60 // 60)  # ~60 points
    series: dict[str, list[dict[str, Any]]] = {nid: [] for nid in NODE_IDS}
    regional: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    for k in range(60):
        t = now - timedelta(seconds=(60 - k) * step)
        ph = _phase(t)
        jam = _jam_score(ph)
        for i, nid in enumerate(NODE_IDS):
            score = jam if i == 1 else round(0.12 + 0.08 * ((t.timestamp() / 37 + i) % 1), 3)
            series[nid].append({"t": t.isoformat().replace("+00:00", "Z"), "score": score})
        regional.append({"t": t.isoformat().replace("+00:00", "Z"), "score": round(jam * 0.85, 3)})
        # markers where the jam crossed thresholds
        prev_ph = _phase(t - timedelta(seconds=step))
        if prev_ph < 0.35 <= ph or prev_ph < 0.65 <= ph:
            kind = "congestion_alert" if ph < 0.5 else "congestion_cleared"
            actions.append(
                {
                    "t": t.isoformat().replace("+00:00", "Z"),
                    "kind": kind,
                    "node_id": NODE_IDS[1],
                    "score": jam,
                }
            )
    return {
        "series": [{"node_id": nid, "node_short": _short(nid), "points": pts} for nid, pts in series.items()],
        "regional": regional,
        "actions": actions,
    }


def recent_actions(limit: int) -> list[dict[str, Any]]:
    now = _now()
    ph = _phase(now)
    out: list[dict[str, Any]] = []
    # most recent alert/clear events within the current cycle
    for frac, kind in ((0.35, "congestion_alert"), (0.65, "congestion_cleared")):
        t = now - timedelta(seconds=(ph - frac) % 1.0 * CYCLE_S)
        if t > now - timedelta(minutes=30):
            score = 0.93 if kind == "congestion_alert" else 0.68
            reason = (
                f"score {score:.4f} >= 0.8 and confidence 0.9000 >= 0.65 for 2 consecutive state(s)"
                if kind == "congestion_alert"
                else f"score {score:.4f} < 0.7 for 2 consecutive state(s)"
            )
            out.append(
                {
                    "time": t.isoformat().replace("+00:00", "Z"),
                    "kind": kind,
                    "node_id": NODE_IDS[1],
                    "node_short": _short(NODE_IDS[1]),
                    "score": score,
                    "confidence": 0.9,
                    "reason": reason,
                }
            )
    out.sort(key=lambda a: a["time"], reverse=True)
    return out[:limit]


def bridge_health() -> dict[str, Any]:
    ph = _phase(_now())
    return {
        "ready": True,
        "peer_id": NODE_IDS[0],
        "peer_count": 2,
        "topic_peers": 2 if ph < 0.65 else 1,
        "boot_id": BOOT_ID,
    }


def ingestion_stats() -> dict[str, int]:
    t = int(time.time())
    return {
        "accepted": 1200 + (t % 97),
        "rejected": 3 + (t % 5),
        "rate_limited": 7 + (t % 11),
        "duplicate": 12 + (t % 7),
        "stale": 1 + (t % 3),
    }