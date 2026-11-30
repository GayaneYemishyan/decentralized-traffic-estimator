from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Dict, Optional

from inference.ontology import NodeMetricsSnapshot, TrafficState
from inference.rules import (
    DEFAULT_RULE_CONFIG,
    RuleConfig,
    RuleEvaluation,
    _clamp01,
    _ensure_finite,
    classify_state,
    evaluate_snapshot,
)

logger = logging.getLogger(__name__)


@dataclass
class TemporalSmoother:
    """EMA smoother keyed by node_id with optional hysteresis, dwell, and bounded state.

    Default method parameters: exponential moving average with ``0 < alpha <= 1``
    (default ``0.5``), symmetric/asymmetric threshold hysteresis margin ``hysteresis``
    (default ``0.0``), and minimum dwell steps ``min_dwell_steps`` (default ``1``).
    Per-node dictionaries are bounded to ``max_nodes`` entries by evicting the
    oldest-inserted node key.
    """

    alpha: float = 0.5
    capacity_vph: float = 2000.0
    hysteresis: float = 0.0
    min_dwell_steps: int = 1
    max_nodes: int = 1024
    rule_config: RuleConfig = DEFAULT_RULE_CONFIG
    _last_score: Dict[str, float] = field(default_factory=dict)
    _last_confidence: Dict[str, float] = field(default_factory=dict)
    _last_state: Dict[str, TrafficState] = field(default_factory=dict)
    _dwell_count: Dict[str, int] = field(default_factory=dict)
    _last_seq: Dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        alpha_val = _ensure_finite(self.alpha, "alpha")
        if alpha_val <= 0.0 or alpha_val > 1.0:
            raise ValueError("alpha must be in (0.0, 1.0]")
        _ensure_finite(self.capacity_vph, "capacity_vph")
        hyst = _ensure_finite(self.hysteresis, "hysteresis")
        if hyst < 0.0 or hyst >= 0.5:
            raise ValueError("hysteresis must be in [0.0, 0.5)")
        if not math.isfinite(self.min_dwell_steps):
            raise ValueError("min_dwell_steps must be finite")
        if self.min_dwell_steps < 1:
            raise ValueError("min_dwell_steps must be >= 1")
        if self.max_nodes < 1:
            raise ValueError("max_nodes must be >= 1")

    def _evict_if_needed(self, node: str) -> None:
        if node in self._last_score:
            return
        while len(self._last_score) >= self.max_nodes:
            oldest_node = next(iter(self._last_score))
            self._last_score.pop(oldest_node, None)
            self._last_confidence.pop(oldest_node, None)
            self._last_state.pop(oldest_node, None)
            self._dwell_count.pop(oldest_node, None)
            self._last_seq.pop(oldest_node, None)

    def _next_state_with_hysteresis(self, node: str, score: float) -> TrafficState:
        candidate = classify_state(score, config=self.rule_config)
        prev_state = self._last_state.get(node)
        if prev_state is None:
            self._last_state[node] = candidate
            self._dwell_count[node] = 1
            return candidate

        if candidate == prev_state:
            self._dwell_count[node] = self._dwell_count.get(node, 0) + 1
            return prev_state

        if self._dwell_count.get(node, 1) < self.min_dwell_steps:
            self._dwell_count[node] = self._dwell_count.get(node, 0) + 1
            return prev_state

        mod_t = self.rule_config.moderate_threshold
        cong_t = self.rule_config.congested_threshold
        h = self.hysteresis

        allowed = False
        if prev_state == TrafficState.FREE:
            allowed = score >= (mod_t + h)
        elif prev_state == TrafficState.MODERATE:
            if candidate == TrafficState.FREE:
                allowed = score <= (mod_t - h)
            elif candidate == TrafficState.CONGESTED:
                allowed = score >= (cong_t + h)
        elif prev_state == TrafficState.CONGESTED:
            allowed = score <= (cong_t - h)

        if allowed:
            self._last_state[node] = candidate
            self._dwell_count[node] = 1
            return candidate

        self._dwell_count[node] = self._dwell_count.get(node, 0) + 1
        return prev_state

    def update(self, snapshot: NodeMetricsSnapshot) -> RuleEvaluation:
        raw = evaluate_snapshot(
            snapshot,
            capacity_vph=self.capacity_vph,
            config=self.rule_config,
        )
        node = snapshot.node_id

        prev_seq: Optional[int] = self._last_seq.get(node)
        if prev_seq is not None and snapshot.seq < prev_seq and node in self._last_score:
            logger.debug(
                "Ignoring out-of-order snapshot for node %r: seq=%s < last_seq=%s",
                node,
                snapshot.seq,
                prev_seq,
            )
            return RuleEvaluation(
                congestion_score=self._last_score[node],
                confidence=self._last_confidence[node],
                state=self._last_state.get(node, raw.state),
            )

        self._evict_if_needed(node)

        if node not in self._last_score:
            smoothed_score = _clamp01(raw.congestion_score, "congestion_score")
            smoothed_conf = _clamp01(raw.confidence, "confidence")
        else:
            a = _clamp01(self.alpha, "alpha")
            prev_score = _clamp01(self._last_score[node], "last_score")
            prev_conf = _clamp01(self._last_confidence[node], "last_confidence")
            smoothed_score = round(
                _clamp01(a * raw.congestion_score + (1.0 - a) * prev_score, "smoothed_score"),
                4,
            )
            smoothed_conf = round(
                _clamp01(a * raw.confidence + (1.0 - a) * prev_conf, "smoothed_confidence"),
                4,
            )

        self._last_score[node] = smoothed_score
        self._last_confidence[node] = smoothed_conf
        self._last_seq[node] = snapshot.seq
        state = self._next_state_with_hysteresis(node, smoothed_score)

        return RuleEvaluation(
            congestion_score=smoothed_score,
            confidence=smoothed_conf,
            state=state,
        )