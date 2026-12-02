"""Hand-authored result populations; hashes follow the published wire contract.

This module deliberately imports no production comparison/model/fingerprint code.
The SHA calculation only makes literal fixtures integrity-consistent; expected
counts, deltas, eligibility and ratios remain literal in the reference tests.
"""
import copy
import hashlib
import json


def _wire(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def seal_result(values):
    """Return detached fixture data with independently encoded integrity fields."""
    data = copy.deepcopy(values)
    config = copy.deepcopy(data["configuration"])
    if config is None:
        data["configuration_sha256"] = None
    else:
        config["parameters"].pop("campaign_id", None)
        data["configuration_sha256"] = hashlib.sha256(
            b"PulseBridge-experiment-config-v1\0" + _wire(config)
        ).hexdigest()
    # All fixtures intentionally have no diagnostic findings. Normalized findings
    # are therefore the literal empty list; no implementation helper participates.
    logical = {
        "kind": data["kind"],
        "source": data["source"],
        "configuration_sha256": data["configuration_sha256"],
        "source_counts": data["source_counts"],
        "output_counts": data["output_counts"],
        "execution": data["execution"],
        "output": data["output"],
        "diagnostics": [],
    }
    data["logical_sha256"] = hashlib.sha256(
        b"PulseBridge-experiment-logical-v1\0" + _wire(logical)
    ).hexdigest()
    return data


def three_record_result():
    """Three complete delivered originals, no faults and no measured host data."""
    return seal_result({
        "schema_version": 1,
        "result_id": "11111111-1111-4111-8111-000000000001",
        "experiment_id": "11111111-1111-4111-8111-000000000002",
        "kind": "fault",
        "source": {
            "sha256": "1" * 64,
            "capture_id": "11111111-1111-4111-8111-000000000010",
            "session_id": "literal-capture-session",
            "generation": 1,
            "records": 3,
            "mode": "decoded",
            "protocol_version": 3,
            "clock_domain": "capture_logical_ns",
            "configuration_digest": None,
            "device_provenance": "historical",
            "workload_id": "three-original-records",
        },
        "configuration": {
            "engine": "fault",
            "parameters": {
                "model": "none", "seed": 17,
                "campaign_id": "11111111-1111-4111-8111-000000000003",
            },
        },
        "configuration_sha256": None,
        "source_counts": {
            "eligible": 3, "unvisited": 0, "unmodified": 3,
            "omitted": 0, "altered": 0, "duplicated": 0,
        },
        "output_counts": {
            "eligible": 3, "not_executed": 0, "admitted": 3, "delivered": 3,
            "discarded": 0, "pending": 0, "duplicates": 0,
        },
        "execution": {
            "state": "completed", "complete": True, "exhausted": True,
            "primary_error": None, "shutdown_error": None, "cleanup_error": None,
            "cleanup_complete": True,
        },
        "output": {"sha256": "2" * 64, "observed": 3, "complete": True},
        "diagnostics": {"findings": [], "accounting": {}, "fingerprint": None},
        "measurements": {},
        "sdk_version": "8.2.0",
        "logical_sha256": "",
    })
