import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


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
