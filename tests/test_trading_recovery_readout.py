import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_RECOVERY_READOUT.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_recovery_readout", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_readout_is_visibility_only_and_preserves_failed_epoch():
    module = load_module()
    collector = module.load_collector()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": collector.iso_utc(start),
            "healthy": False,
            "unsafe_claim_observed": True,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "a" * 64,
            "terminal_sha256": "b" * 64,
        },
        {
            "bucket_utc": collector.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "b" * 64,
            "terminal_sha256": "c" * 64,
        },
        {
            "bucket_utc": collector.iso_utc(start + timedelta(minutes=10)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "c" * 64,
            "terminal_sha256": "d" * 64,
        },
    ]
    policy = {
        "sample_interval_seconds": 300,
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 30,
            "minimum_samples": 8640,
            "minimum_availability_pct": 99.9,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }
    result = module.assemble_readout(
        collector,
        policy,
        {
            "valid": True,
            "epoch_id": "fixture_epoch",
            "genesis_previous_terminal_sha256": "a" * 64,
        },
        ROOT / "fixture-history.jsonl",
        rows,
        {"chain_valid": True, "terminal_sha256": "d" * 64},
        reference=start + timedelta(minutes=10),
    )

    assert result["schema"] == "trading_recovery_window_readout_v1"
    assert result["authoritative_history_gate_override"] is False
    assert result["execution_authorized"] is False
    assert result["claim_status"] == "RECOVERY_VISIBILITY_ONLY"
    assert result["authoritative_paper_history_gate_pass"] is False
    assert result["authoritative_production_history_gate_pass"] is False
    assert result["recovery_window"]["visibility_only"] is True
    assert result["recovery_window"]["authoritative_history_gate_override"] is False
    assert result["history_terminal_sha256"] == "d" * 64
    assert result["recovery_window"]["segment_anchor"]["terminal_sha256"] == "d" * 64
    assert result["recovery_window"]["paper_window_complete"] is True
    assert result["recovery_window"]["last_unsafe_claim_bucket_utc"] == collector.iso_utc(start)


@pytest.mark.parametrize("age, status, complete", [
    (0, "PRODUCTION_LENGTH_RECOVERY_WINDOW_OBSERVED", True),
    (600, "PRODUCTION_LENGTH_RECOVERY_WINDOW_OBSERVED", True),
    (601, "STALE_RECOVERY_OBSERVATION", False),
    (-1, "INVALID_RECOVERY_OBSERVATION_TIME", False),
])
def test_freshness_boundaries_preserve_history_without_false_current_recovery(age, status, complete):
    module = load_module()
    collector = module.load_collector()
    latest = datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc)
    rows = [{
        "bucket_utc": collector.iso_utc(latest - timedelta(seconds=offset)),
        "healthy": True,
        "unsafe_claim_observed": False,
        "execution_authorized_observed": False,
        "terminal_sha256": "d" * 64,
    } for offset in (300, 0)]
    policy = {
        "sample_interval_seconds": 300,
        "paper_operations_history_gate": {"minimum_samples": 2, "maximum_gap_seconds": 600},
        "production_slo_history_gate": {"minimum_samples": 2, "maximum_gap_seconds": 600},
    }
    result = module.assemble_readout(
        collector, policy, {"epoch_id": "fixture"}, ROOT / "fixture-history.jsonl",
        rows, {"chain_valid": True, "terminal_sha256": "d" * 64},
        reference=latest + timedelta(seconds=age),
    )
    recovery = result["recovery_window"]
    assert result["status"] == status
    assert recovery["observation_fresh"] is complete
    assert recovery["paper_window_complete"] is complete
    assert recovery["production_window_complete"] is complete
    assert recovery["latest_observation_age_seconds"] == age
    assert recovery["metrics"]["sample_count"] == 2
    assert result["history_terminal_sha256"] == "d" * 64
    assert result["authoritative_epoch_metrics"]["sample_count"] == 2
    assert result["execution_authorized"] is False
    assert result["authoritative_history_gate_override"] is False


@pytest.mark.parametrize("field", ["unsafe_claim_observed", "execution_authorized_observed"])
@pytest.mark.parametrize("value", [None, "false", 0])
def test_unknown_safety_flags_cannot_count_as_healthy_recovery(field, value):
    collector = load_module().load_collector()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row = {"bucket_utc": collector.iso_utc(now), "healthy": True,
           "unsafe_claim_observed": False, "execution_authorized_observed": False}
    row[field] = value
    result = collector.trailing_recovery_window([row], {"chain_valid": True}, {}, reference=now)
    assert result["status"] == "CURRENTLY_UNHEALTHY"
    assert result["metrics"]["sample_count"] == 0
    assert result["paper_window_complete"] is False


def test_naive_reference_is_rejected():
    collector = load_module().load_collector()
    with pytest.raises(ValueError, match="timezone-aware"):
        collector.trailing_recovery_window([], {"chain_valid": True}, {}, reference=datetime(2026, 1, 1))


def test_invalid_chain_cannot_be_labeled_currently_healthy():
    collector = load_module().load_collector()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    row = {"bucket_utc": collector.iso_utc(now), "healthy": True,
           "unsafe_claim_observed": False, "execution_authorized_observed": False}
    result = collector.trailing_recovery_window([row], {"chain_valid": False}, {}, reference=now)
    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["paper_window_complete"] is False
