# Inference Module

Traffic state inference and peer aggregation for version 0.2.0 contract payloads.

## Overview

The inference package takes validated 0.2.0 traffic metrics payloads (from CV or synthetic sources), evaluates congestion using deterministic ontology rules, smooths transitions over time with hysteresis, and builds local or regional (0.2.0) traffic state payloads.

## Modules

- schema_validator.py: Validates 0.2.0 metrics and state payloads against contracts/metrics_schema.json and contracts/state_schema.json (with fallback validation when jsonschema is unavailable).
- ontology_rules.py: Computes per-lane and node-level congestion scores (0.0 to 1.0), classification (free, moderate, congested), and confidence from vehicle counts, flow rate, occupancy, and class breakdown.
- smoother.py: Applies exponential moving average (EMA) smoothing and state hysteresis (TemporalSmoother) across intervals.
- aggregator.py: Deduplicates, filters stale observations, and aggregates peer state observations into regional views.
- state_builder.py: Orchestrates metric validation, rule evaluation, smoothing, and peer aggregation into 0.2.0 state outputs (process_metrics and build_regional_state).

## Contract & Integration Notes

- Contract version: Expects 0.2.0 schemas under contracts/.
- Allowed source values: "live", "replay", or "synthetic".
- Stateful smoothing: TemporalSmoother holds state in memory across calls; persist/rehydrate state or enforce out-of-order checks across restarts if needed.

## Running Tests

From the repository root with .venv active, run:

    python -m pytest -v

When contracts/ is not present locally, contract-example tests that require the schema files skip automatically while unit/integration tests still run.
