from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from inference.ontology import LaneObservation, NodeMetricsSnapshot, TrafficState


def _ensure_finite(value: float, name: str = "value") -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be a finite number, got {value!r}")
    return val


@dataclass(frozen=True)
class RuleConfig:
    """Configurable thresholds, scoring weights, and jam/buildup boost parameters."""

    moderate_threshold: float = 0.35
    congested_threshold: float = 0.70
    occupancy_weight: float = 0.70
    flow_weight: float = 0.30
    buildup_occupancy_threshold: float = 0.50
    buildup_boost_max: float = 0.18
    buildup_flow_factor: float = 0.35
    jam_occupancy_threshold: float = 0.75
    jam_flow_ratio_max: float = 0.35
    jam_boost_gain: float = 0.12

    def __post_init__(self) -> None:
        _ensure_finite(self.moderate_threshold, "moderate_threshold")
        _ensure_finite(self.congested_threshold, "congested_threshold")
        _ensure_finite(self.occupancy_weight, "occupancy_weight")
        _ensure_finite(self.flow_weight, "flow_weight")
        _ensure_finite(self.buildup_occupancy_threshold, "buildup_occupancy_threshold")
        _ensure_finite(self.buildup_boost_max, "buildup_boost_max")
        _ensure_finite(self.buildup_flow_factor, "buildup_flow_factor")
        _ensure_finite(self.jam_occupancy_threshold, "jam_occupancy_threshold")
        _ensure_finite(self.jam_flow_ratio_max, "jam_flow_ratio_max")
        _ensure_finite(self.jam_boost_gain, "jam_boost_gain")

        if self.moderate_threshold < 0.0 or self.congested_threshold > 1.0:
            raise ValueError("thresholds must lie within [0.0, 1.0]")
        if self.moderate_threshold > self.congested_threshold:
            raise ValueError("moderate_threshold must not exceed congested_threshold")
        if self.occupancy_weight < 0.0 or self.flow_weight < 0.0:
            raise ValueError("weights must be non-negative")
        if (self.occupancy_weight + self.flow_weight) <= 0.0:
            raise ValueError("sum of occupancy_weight and flow_weight must be positive")
        if not (0.0 <= self.buildup_occupancy_threshold < 1.0):
            raise ValueError("buildup_occupancy_threshold must lie in [0.0, 1.0)")
        if self.buildup_boost_max < 0.0 or self.jam_boost_gain < 0.0:
            raise ValueError("boost parameters must be non-negative")
        if not (0.0 <= self.jam_flow_ratio_max <= 1.0):
            raise ValueError("jam_flow_ratio_max must lie in [0.0, 1.0]")


DEFAULT_RULE_CONFIG = RuleConfig()


@dataclass(frozen=True)
class RuleEvaluation:
    congestion_score: float
    confidence: float
    state: TrafficState


def _clamp01(value: float, name: str = "value") -> float:
    val = _ensure_finite(value, name)
    if val < 0.0:
        return 0.0
    if val > 1.0:
        return 1.0
    return val


def score_lane(
    lane: LaneObservation,
    capacity_vph: float = 2000.0,
    config: RuleConfig = DEFAULT_RULE_CONFIG,
) -> float:
    cap = _ensure_finite(capacity_vph, "capacity_vph")
    occ = _ensure_finite(lane.avg_occupancy, "avg_occupancy")
    flow = _ensure_finite(lane.flow_rate_vph, "flow_rate_vph")

    occ_clamped = _clamp01(occ, "avg_occupancy")
    flow_ratio = _clamp01(flow / cap, "flow_rate_vph") if cap > 0 else 0.0

    # When occupancy is elevated (>= 0.5), falling flow indicates breakdown/jam rather than free flow.
    jam_slowdown_factor = max(0.0, (occ_clamped - 0.5) * 2.0)
    effective_flow_component = (
        (1.0 - flow_ratio) * jam_slowdown_factor + flow_ratio * (1.0 - jam_slowdown_factor)
    )

    total_w = config.occupancy_weight + config.flow_weight
    w_occ = config.occupancy_weight / total_w
    w_flow = config.flow_weight / total_w

    combined = w_occ * occ_clamped + w_flow * effective_flow_component

    denom = max(1e-9, 1.0 - config.buildup_occupancy_threshold)
    if occ_clamped >= config.buildup_occupancy_threshold:
        buildup_boost = (
            config.buildup_boost_max
            * ((occ_clamped - config.buildup_occupancy_threshold) / denom)
            * (1.0 - config.buildup_flow_factor * flow_ratio)
        )
        combined = min(1.0, combined + buildup_boost)

    if occ_clamped >= config.jam_occupancy_threshold and flow_ratio <= config.jam_flow_ratio_max:
        jam_boost = occ_clamped + config.jam_boost_gain * (1.0 - flow_ratio)
        combined = max(combined, min(1.0, jam_boost))

    return _clamp01(combined, "lane_score")


def classify_state(
    congestion_score: float,
    config: RuleConfig = DEFAULT_RULE_CONFIG,
) -> TrafficState:
    score = _clamp01(congestion_score, "congestion_score")
    if score < config.moderate_threshold:
        return TrafficState.FREE
    if score < config.congested_threshold:
        return TrafficState.MODERATE
    return TrafficState.CONGESTED


def compute_confidence(lanes: Sequence[LaneObservation], window_seconds: float) -> float:
    win_sec = _ensure_finite(window_seconds, "window_seconds")
    if not lanes:
        return 0.0
    for lane in lanes:
        _ensure_finite(lane.avg_occupancy, "avg_occupancy")
        _ensure_finite(lane.flow_rate_vph, "flow_rate_vph")

    lane_coverage = min(1.0, 0.75 + 0.25 * (len(lanes) / 4.0))
    window_factor = 1.0 if win_sec > 0 else 0.5
    total_vehicles = sum(max(lane.vehicle_count, 0) for lane in lanes)
    max_occ = max(_clamp01(lane.avg_occupancy, "avg_occupancy") for lane in lanes)
    evidence_factor = 1.0 if (total_vehicles > 0 or max_occ >= 0.5) else 0.75

    confidence = lane_coverage * window_factor * evidence_factor
    return round(_clamp01(confidence, "confidence"), 4)


def evaluate_snapshot(
    snapshot: NodeMetricsSnapshot,
    capacity_vph: float = 2000.0,
    config: RuleConfig = DEFAULT_RULE_CONFIG,
) -> RuleEvaluation:
    _ensure_finite(capacity_vph, "capacity_vph")
    if not snapshot.lanes:
        return RuleEvaluation(congestion_score=0.0, confidence=0.0, state=TrafficState.FREE)

    lane_scores = [
        score_lane(lane, capacity_vph=capacity_vph, config=config) for lane in snapshot.lanes
    ]
    avg_score = round(_clamp01(sum(lane_scores) / len(lane_scores), "avg_score"), 4)
    confidence = compute_confidence(snapshot.lanes, snapshot.window.duration_seconds)
    state = classify_state(avg_score, config=config)
    return RuleEvaluation(congestion_score=avg_score, confidence=confidence, state=state)