import json

from cv_module.validator import validate_metrics


def format_timestamp(dt):
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_metrics_payload(
    node_id,
    seq,
    interval_start,
    interval_end,
    source,
    lanes
):
    return {
        "schema_version": "0.2.0",
        "node_id": node_id,
        "seq": seq,
        "interval_start": format_timestamp(interval_start),
        "interval_end": format_timestamp(interval_end),
        "source": source,
        "lanes": lanes
    }


def emit_metrics(payload):
    validate_metrics(payload)
    print(json.dumps(payload), flush=True)