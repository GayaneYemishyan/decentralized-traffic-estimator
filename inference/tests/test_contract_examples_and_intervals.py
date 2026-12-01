from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import pytest

import inference.schema_validator as schema_validator
from inference.aggregator import PeerStateObservation, build_regional_state_payload
from inference.ontology import LaneObservation, NodeMetricsSnapshot, TemporalWindow, TrafficState
from inference.rules import RuleEvaluation
from inference.schema_validator import validate_metrics_payload, validate_state_payload
from inference.smoother import TemporalSmoother
from inference.state_builder import process_metrics

_MINIMAL_METRICS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["node_id", "source", "lanes"],
    "properties": {
        "schema_version": {"type": "string"},
        "node_id": {"type": "string"},
        "seq": {"type": "integer"},
        "interval_start": {"type": "string"},
        "interval_end": {"type": "string"},
        "source": {"type": "string"},
        "lanes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["lane_id", "counts_by_class"],
                "properties": {
                    "lane_id": {"type": "string"},
                    "vehicle_count": {"type": "integer"},
                    "flow_rate_vph": {"type": "number"},
                    "avg_occupancy": {"type": "number"},
                    "counts_by_class": {
                        "type": "object",
                        "required": ["car", "motorcycle", "bus", "truck"],
                    },
                },
            },
        },
    },
}

_STATE_SCHEMA_FOR_OUTPUT_CHECK: Dict[str, Any] = {
    "type": "object",
    "required": [
        "schema_version",
        "node_id",
        "seq",
        "timestamp",
        "state",
        "congestion_score",
        "confidence",
        "scope",
        "contributing_peers",
    ],
    "properties": {
        "schema_version": {"type": "string"},
        "node_id": {"type": "string"},
        "seq": {"type": "integer"},
        "timestamp": {"type": "string", "format": "date-time"},
        "state": {"type": "string", "enum": ["free", "moderate", "congested"]},
        "congestion_score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "scope": {"type": "string", "enum": ["local", "regional"]},
        "contributing_peers": {"type": "array"},
    },
}

_FULL_COUNTS = {"car": 2, "motorcycle": 0, "bus": 0, "truck": 0}


def test_process_metrics_supports_interval_start_end_and_schema_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contracts_dir = Path(__file__).resolve().parents[2] / "contracts"
    if not (contracts_dir / "metrics_schema.json").exists():
        monkeypatch.setattr(
            schema_validator,
            "load_schema",
            lambda schema_name, contracts_dir=None: _MINIMAL_METRICS_SCHEMA,
        )

    payload = {
        "schema_version": "0.2.0",
        "node_id": "node-1",
        "seq": 1,
        "interval_start": "2026-11-24T12:00:00.000Z",
        "interval_end": "2026-11-24T12:00:05.000Z",
        "source": "synthetic",
        "lanes": [
            {
                "lane_id": "lane-1",
                "vehicle_count": 2,
                "flow_rate_vph": 1440.0,
                "avg_occupancy": 0.25,
                "counts_by_class": dict(_FULL_COUNTS),
            }
        ],
    }
    smoother = TemporalSmoother()
    state = process_metrics(payload, smoother=smoother, schema_version="0.2.0")

    assert state["schema_version"] == "0.2.0"
    assert state["node_id"] == "node-1"
    assert state["seq"] == 1
    assert state["timestamp"] == "2026-11-24T12:00:05.000Z"


def test_process_metrics_and_regional_payload_validate_against_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_contracts = Path(__file__).resolve().parents[2] / "contracts"
    if (real_contracts / "metrics_schema.json").exists() and (
        real_contracts / "state_schema.json"
    ).exists():
        schema_dir = real_contracts
    else:
        schema_dir = tmp_path
        (schema_dir / "metrics_schema.json").write_text(
            json.dumps(_MINIMAL_METRICS_SCHEMA), encoding="utf-8"
        )
        (schema_dir / "state_schema.json").write_text(
            json.dumps(_STATE_SCHEMA_FOR_OUTPUT_CHECK), encoding="utf-8"
        )

    monkeypatch.setattr(
        schema_validator,
        "load_schema",
        lambda schema_name, contracts_dir=None: json.loads(
            ((contracts_dir or schema_dir) / schema_name).read_text(encoding="utf-8")
        ),
    )

    metrics = {
        "schema_version": "0.2.0",
        "node_id": "node-1",
        "seq": 2,
        "interval_start": "2026-11-24T12:00:00.000Z",
        "interval_end": "2026-11-24T12:00:05.000Z",
        "source": "synthetic",
        "lanes": [
            {
                "lane_id": "lane-1",
                "vehicle_count": 2,
                "flow_rate_vph": 900.0,
                "avg_occupancy": 0.3,
                "counts_by_class": dict(_FULL_COUNTS),
            }
        ],
    }
    local_state = process_metrics(metrics, smoother=TemporalSmoother())
    validate_state_payload(local_state, contracts_dir=schema_dir)

    snap = NodeMetricsSnapshot(
        schema_version="0.2.0",
        node_id="node-1",
        seq=2,
        window=TemporalWindow(
            start=datetime(2026, 11, 24, 12, 0, 0, tzinfo=timezone.utc),
            end=datetime(2026, 11, 24, 12, 0, 5, tzinfo=timezone.utc),
        ),
        source="synthetic",
        lanes=[LaneObservation("lane-1", 2, 900.0, 0.3)],
    )
    regional_payload = build_regional_state_payload(
        snap,
        RuleEvaluation(congestion_score=0.3, confidence=0.85, state=TrafficState.FREE),
        [PeerStateObservation("peer-1", 0.4, 0.8)],
    )
    validate_state_payload(regional_payload, contracts_dir=schema_dir)


def test_contract_examples_if_present() -> None:
    examples_dir = Path(__file__).resolve().parents[2] / "contracts" / "examples"
    if not examples_dir.exists():
        pytest.skip("contracts/examples directory not present in repository yet")

    example_files = sorted(examples_dir.glob("*.json"))
    assert example_files, "Expected example JSON files in contracts/examples"

    for example_path in example_files:
        data = json.loads(example_path.read_text(encoding="utf-8"))
        if "lanes" in data:
            validate_metrics_payload(data, contracts_dir=examples_dir.parent)
        elif "payload_type" in data:
            continue
        else:
            validate_state_payload(data, contracts_dir=examples_dir.parent)