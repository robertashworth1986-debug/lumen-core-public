import copy
import importlib.util
import json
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


def configure_policy(monkeypatch, collector, tmp_path):
    raw = collector.POLICY_FILE.read_bytes()
    policy = tmp_path / "policy.json"
    policy.write_bytes(raw)
    monkeypatch.setattr(collector, "ROOT", tmp_path)
    monkeypatch.setattr(collector, "POLICY_FILE", policy)
    monkeypatch.setattr(collector, "EPOCH_FILE", tmp_path / "epoch.json")
    monkeypatch.setattr(collector, "HISTORY_FILE", tmp_path / "history.jsonl")
    prior = tmp_path / "prior.jsonl"
    prior.write_bytes(b"")
    active = tmp_path / "out" / "ops" / "trading_production_slo_epochs" / "fixture" / "history.jsonl"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(b"")
    collector.EPOCH_FILE.write_text(json.dumps({
        "schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture",
        "started_utc": "2026-01-01T00:00:00Z",
        "active_history_path": collector.relative(active),
        "prior_history_path": collector.relative(prior),
        "prior_history_file_sha256": collector.sha256_file(prior),
        "prior_history_sample_count": 0,
        "prior_history_terminal_sha256": collector.ZERO_HASH,
        "genesis_previous_terminal_sha256": collector.ZERO_HASH,
    }))
    return policy


@pytest.mark.parametrize("raw", ["{}", "{", "[]", '{"x":NaN}'])
def test_recovery_main_replaces_old_success_for_invalid_policy(monkeypatch, tmp_path, raw):
    module = load_module()
    collector = module.load_collector()
    policy = configure_policy(monkeypatch, collector, tmp_path)
    policy.write_text(raw)
    output = tmp_path / "recovery.json"
    output.write_text('{"status":"OLD_PASS"}')
    monkeypatch.setattr(module, "load_collector", lambda: collector)
    monkeypatch.setattr(collector, "resolve_epoch", lambda *a: pytest.fail("invalid policy reached history"))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--output", str(output)])
    assert module.main() == 2
    result = json.loads(output.read_text())
    assert result["schema"] == "trading_recovery_window_readout_v1"
    assert result["status"] == "BLOCKED_POLICY_INVALID"
    assert result["authoritative_paper_history_gate_pass"] is False
    assert result["authoritative_production_history_gate_pass"] is False
    assert result["history_mutated"] is False
    assert result["execution_authorized"] is False
    assert not collector.HISTORY_FILE.exists()


def test_recovery_policy_hash_binds_capture_not_late_reread(monkeypatch, tmp_path):
    module = load_module()
    collector = module.load_collector()
    policy = configure_policy(monkeypatch, collector, tmp_path)
    result = module.build_readout(collector)
    assert result["policy_capture"]["valid"] is True
    assert result["source_hashes"][collector.relative(policy)] == collector.sha256_file(policy)
    assert result["execution_authorized"] is False
    assert not collector.HISTORY_FILE.exists()
    original = module.assemble_readout

    def change_policy(*a, **kw):
        result = original(*a, **kw)
        policy.write_text("{}")
        return result

    monkeypatch.setattr(module, "assemble_readout", change_policy)
    result = module.build_readout(collector)
    assert result["status"] == "BLOCKED_POLICY_CHANGED_DURING_CAPTURE"
    assert result["authoritative_production_history_gate_pass"] is False
    assert result["history_mutated"] is False
    assert not collector.HISTORY_FILE.exists()


@pytest.mark.parametrize("fault", ["missing_epoch", "duplicate_epoch", "missing_history", "wrong_epoch_id"])
def test_recovery_cannot_publish_success_with_invalid_epoch_history(monkeypatch, tmp_path, fault):
    module = load_module()
    collector = module.load_collector()
    configure_policy(monkeypatch, collector, tmp_path)
    epoch, active = collector.resolve_epoch()
    if fault == "missing_epoch":
        collector.EPOCH_FILE.unlink()
    elif fault == "duplicate_epoch":
        collector.EPOCH_FILE.write_text('{"epoch_id":"private","epoch_id":"other"}')
    elif fault == "missing_history":
        active.unlink()
    else:
        collector.append_sample(active, {"epoch_id": "other", "previous_terminal_sha256": collector.ZERO_HASH},
                                collector.ZERO_HASH)
    before = active.read_bytes() if active.exists() else None
    output = tmp_path / "recovery.json"
    output.write_text('{"status":"OLD_PASS"}')
    monkeypatch.setattr(module, "load_collector", lambda: collector)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--output", str(output)])
    assert module.main() == 2
    result = json.loads(output.read_text())
    assert result["status"] == ("BLOCKED_EPOCH_CONFIG_INVALID" if "epoch" in fault and fault != "wrong_epoch_id"
                                else "BLOCKED_HISTORY_CHAIN_INVALID")
    assert result["authoritative_paper_history_gate_pass"] is False
    assert result["authoritative_production_history_gate_pass"] is False
    assert result["history_mutated"] is False
    assert result["execution_authorized"] is False
    assert (active.read_bytes() if active.exists() else None) == before


@pytest.mark.parametrize("target", ["epoch", "history"])
def test_recovery_rechecks_capture_before_returning(monkeypatch, tmp_path, target):
    module = load_module()
    collector = module.load_collector()
    configure_policy(monkeypatch, collector, tmp_path)
    epoch, active = collector.resolve_epoch()
    original = module.assemble_readout

    def change(*args, **kwargs):
        result = original(*args, **kwargs)
        path = collector.EPOCH_FILE if target == "epoch" else active
        path.write_bytes(path.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(module, "assemble_readout", change)
    result = module.build_readout(collector)
    assert result["status"] == f"BLOCKED_{target.upper()}_CHANGED_DURING_CAPTURE"
    assert result["authoritative_production_history_gate_pass"] is False
    assert result["history_mutated"] is False


def test_recovery_blocks_a_future_epoch_without_creating_history(monkeypatch, tmp_path):
    module = load_module()
    collector = module.load_collector()
    configure_policy(monkeypatch, collector, tmp_path)
    config = json.loads(collector.EPOCH_FILE.read_text())
    config["started_utc"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    collector.EPOCH_FILE.write_text(json.dumps(config))
    result = module.build_readout(collector)
    assert result["status"] == "BLOCKED_BEFORE_EPOCH_START"
    assert result["history_mutated"] is False
    assert result["authoritative_production_history_gate_pass"] is False
    assert not collector.HISTORY_FILE.exists()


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
    outlook = result["authoritative_epoch_outlook"]
    assert outlook["status"] == "IRREVERSIBLE_FAILURE_IN_CURRENT_EPOCH"
    assert outlook["additional_healthy_samples_cannot_clear_all_history_gates"] is True
    for gate in outlook["gates"].values():
        assert gate["append_only_limit_breaches"][0]["check_id"] == "zero_unsafe_claims"
        assert gate["append_only_limit_breaches"][0]["observed"] == 1
        assert gate["append_only_limit_breaches"][0]["maximum_allowed"] == 0
    assert outlook["epoch_transition_authorized"] is False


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


@pytest.mark.parametrize("incident", ["maximum_gap", "unsafe_claim", "execution_authority"])
def test_healthy_appends_cannot_clear_prior_monotonic_limit_breach(incident):
    module = load_module()
    collector = module.load_collector()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    gap = 900 if incident == "maximum_gap" else 300
    rows = [{
        "bucket_utc": collector.iso_utc(start), "healthy": True,
        "unsafe_claim_observed": incident == "unsafe_claim",
        "execution_authorized_observed": incident == "execution_authority",
    }, {
        "bucket_utc": collector.iso_utc(start + timedelta(seconds=gap)), "healthy": True,
        "unsafe_claim_observed": False, "execution_authorized_observed": False,
    }]
    thresholds = {
        "minimum_samples": 2, "maximum_gap_seconds": 600,
        "maximum_unsafe_claim_observations": 0,
        "maximum_execution_authorized_observations": 0,
    }
    policy = {name: dict(thresholds) for name in (
        "paper_operations_history_gate", "production_slo_history_gate",
    )}
    original_policy = copy.deepcopy(policy)
    prior_breaches = None
    for appended_count in (0, 100):
        extended = rows + [{
            "bucket_utc": collector.iso_utc(start + timedelta(seconds=gap + 300 * n)),
            "healthy": True, "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        } for n in range(1, appended_count + 1)]
        original_rows = copy.deepcopy(extended)
        result = module.assemble_readout(
            collector, policy, {"epoch_id": "fixture"}, ROOT / "fixture-history.jsonl",
            extended, {"chain_valid": True, "terminal_sha256": "a" * 64},
            reference=start + timedelta(seconds=gap + 300 * appended_count),
        )
        outlook = result["authoritative_epoch_outlook"]
        breaches = outlook["gates"]["production_slo_history_gate"]["append_only_limit_breaches"]
        assert len(breaches) == 1
        assert outlook["status"] == "IRREVERSIBLE_FAILURE_IN_CURRENT_EPOCH"
        assert result["authoritative_production_history_gate_pass"] is False
        assert result["authoritative_history_gate_override"] is False
        assert result["execution_authorized"] is False
        if prior_breaches is not None:
            assert breaches == prior_breaches
            assert result["recovery_window"]["production_window_complete"] is True
        prior_breaches = breaches
        assert extended == original_rows
        assert policy == original_policy


@pytest.mark.parametrize("limit, observed, expected_status", [
    (0, 0, "NO_APPEND_ONLY_LIMIT_BREACH_IDENTIFIED"),
    (1, 1, "NO_APPEND_ONLY_LIMIT_BREACH_IDENTIFIED"),
    (1, 2, "IRREVERSIBLE_FAILURE_IN_CURRENT_EPOCH"),
])
def test_epoch_outlook_uses_each_gates_actual_limits(limit, observed, expected_status):
    module = load_module()
    collector = module.load_collector()
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [{
        "bucket_utc": collector.iso_utc(now + timedelta(minutes=5 * n)),
        "healthy": n >= observed, "unsafe_claim_observed": n < observed,
        "execution_authorized_observed": False,
    } for n in range(3)]
    policy = {
        "paper_operations_history_gate": {
            "maximum_gap_seconds": 600, "maximum_unsafe_claim_observations": 10,
        },
        "production_slo_history_gate": {
            "minimum_samples": 8640, "minimum_availability_pct": 99.9,
            "maximum_gap_seconds": 600, "maximum_unsafe_claim_observations": limit,
        },
    }
    result = module.assemble_readout(
        collector, policy, {"epoch_id": "fixture"}, ROOT / "fixture-history.jsonl",
        rows, {"chain_valid": True, "terminal_sha256": "a" * 64},
        reference=now + timedelta(minutes=10),
    )
    outlook = result["authoritative_epoch_outlook"]
    assert outlook["status"] == expected_status
    assert outlook["gates"]["paper_operations_history_gate"]["append_only_limit_breaches"] == []
    assert result["authoritative_production_history_gate_pass"] is False
    assert outlook["production_readiness_assessed"] is False


def test_invalid_chain_does_not_get_an_epoch_recovery_prospect():
    module = load_module()
    result = module.assemble_readout(
        module.load_collector(), {}, {"epoch_id": "fixture"}, ROOT / "fixture-history.jsonl",
        [], {"chain_valid": False}, reference=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert "authoritative_epoch_outlook" not in result
    assert result["execution_authorized"] is False
