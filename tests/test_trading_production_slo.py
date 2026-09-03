import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_production_slo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def configure(monkeypatch, module, tmp_path: Path, reference: datetime) -> dict[str, Path]:
    root = tmp_path / "stack"
    paths = {
        "policy": root / "config" / "policy.json",
        "epoch": root / "config" / "trading_production_slo_epoch_v1.json",
        "runtime": root / "config" / "runtime.json",
        "paper": root / "out" / "paper.json",
        "paper_state": root / "out" / "paper_state.json",
        "watchdog": root / "out" / "watchdog.json",
        "queue": root / "out" / "queue.json",
        "security": root / "out" / "security.json",
        "incident": root / "out" / "incident.json",
        "rolling": root / "out" / "rolling.json",
        "history": root / "out" / "history.jsonl",
        "output": root / "out" / "latest.json",
        "review": root / "out" / "review.json",
        "source": root / "code" / "collector.py",
    }
    policy = {
        "schema": "trading_production_slo_policy_v1",
        "sample_interval_seconds": 300,
        "seal_history_on_production_gate": True,
        "source_freshness_seconds": {
            "paper_observation": 900,
            "claim_watchdog": 60,
            "security_review": 86400,
            "incident_drill": 86400,
        },
        "paper_operations_history_gate": {
            "minimum_observation_hours": 24,
            "minimum_samples": 288,
            "minimum_availability_pct": 99,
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
        "claim_boundary": "fixture",
    }
    write_json(paths["policy"], policy)
    write_json(paths["runtime"], {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    })
    write_json(paths["paper"], {
        "generated_utc": reference.isoformat(),
        "status": "PASS",
        "observation_only": True,
        "child_args": ["--no-orders"],
        "execution_authorized": False,
    })
    write_json(paths["paper_state"], {
        "generated_utc": reference.isoformat(),
        "symbols_source": "paper_runtime.symbols+requested_intersect_alpaca_active_assets",
        "symbol_universe_gate_pass": True,
        "symbol_universe_rejected_count": 1,
        "symbol_universe_rejected_sha256": "a" * 64,
        "provider_symbol_count": 100,
        "provider_symbols_sha256": "b" * 64,
        "symbol_count": 3,
    })
    write_json(paths["watchdog"], {
        "checked_utc": reference.isoformat(),
        "claim_safe": True,
        "rolling_claim_safe": True,
        "portal_claim_safe": True,
        "execution_authorized": False,
    })
    write_json(paths["queue"], {
        "schema": "luma_live_operator_queue_v2",
        "queue_enabled": False,
        "queue_status": "DISABLED",
        "queue_count": 0,
        "tickets": [],
    })
    write_json(paths["security"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["incident"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["rolling"], {
        "live_now": False,
        "live_orders_enabled": False,
        "claim_status": "PAPER_ONLY",
        "execution_mode": "paper",
    })
    paths["source"].parent.mkdir(parents=True, exist_ok=True)
    paths["source"].write_text("SAFE = True\n", encoding="utf-8")

    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "POLICY_FILE", paths["policy"])
    monkeypatch.setattr(module, "EPOCH_FILE", paths["epoch"])
    monkeypatch.setattr(module, "RUNTIME_FILE", paths["runtime"])
    monkeypatch.setattr(module, "PAPER_OBSERVATION_FILE", paths["paper"])
    monkeypatch.setattr(module, "PAPER_STATE_FILE", paths["paper_state"])
    monkeypatch.setattr(module, "CLAIM_WATCHDOG_FILE", paths["watchdog"])
    monkeypatch.setattr(module, "QUEUE_FILE", paths["queue"])
    monkeypatch.setattr(module, "SECURITY_REVIEW_FILE", paths["security"])
    monkeypatch.setattr(module, "INCIDENT_DRILL_FILE", paths["incident"])
    monkeypatch.setattr(module, "ROLLING_PERFORMANCE_FILE", paths["rolling"])
    monkeypatch.setattr(module, "HISTORY_FILE", paths["history"])
    monkeypatch.setattr(module, "OUTPUT_FILE", paths["output"])
    monkeypatch.setattr(module, "INDEPENDENT_REVIEW_FILE", paths["review"])
    monkeypatch.setattr(module, "INDEPENDENT_REVIEW_REQUIRED_SOURCES", (paths["source"],))
    monkeypatch.setattr(module, "SOURCE_FILES", (paths["source"], paths["policy"]))
    monkeypatch.setattr(
        module,
        "OBSERVED_FILES",
        (
            paths["runtime"],
            paths["paper"],
            paths["paper_state"],
            paths["watchdog"],
            paths["queue"],
            paths["security"],
            paths["incident"],
            paths["rolling"],
        ),
    )
    return paths


def test_collect_appends_hash_bound_healthy_sample_but_keeps_production_closed(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])

    assert result["sample_appended"] is True
    assert result["status"] == "ACCUMULATING"
    assert result["gate_pass"] is False
    assert result["independent_review_pass"] is False
    assert result["execution_authorized"] is False
    assert result["metrics"]["sample_count"] == 1
    assert rows[0]["healthy"] is True
    assert len(rows[0]["source_receipt_sha256"]) == 8
    assert verification["chain_valid"] is True


def test_current_failed_child_is_distinguished_from_stale_provider_data(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 3, 19, 50, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paper = module.load_object(paths["paper"])
    paper.update(status="BLOCKED", child_return_code=124, error="PRIVATE_ERROR_DO_NOT_COPY")
    write_json(paths["paper"], paper)
    state = module.load_object(paths["paper_state"])
    state["generated_utc"] = (reference - timedelta(minutes=30)).isoformat()
    write_json(paths["paper_state"], state)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])
    checks = {row["id"]: row for row in rows[-1]["checks"]}
    child = checks["paper_observation_current"]
    assert child["passed"] is False
    assert child["conditions"]["within_freshness_limit"] is True
    assert child["conditions"]["status_pass"] is False
    assert child["child_timeout_observed"] is True
    provider = checks["provider_backed_symbol_universe_current"]
    assert provider["passed"] is False
    assert provider["conditions"]["within_freshness_limit"] is False
    assert provider["conditions"]["symbol_gate_pass"] is True
    assert "PRIVATE_ERROR_DO_NOT_COPY" not in json.dumps(rows)
    assert verification["chain_valid"] is True
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False


def test_source_inspection_never_acquires_lock_or_changes_history(monkeypatch, tmp_path, capsys):
    import sys

    module = load_module()
    reference = datetime(2026, 9, 3, 20, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    original_history = paths["history"].read_bytes()
    original_receipt = paths["output"].read_bytes()
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--inspect-sources"])

    def forbidden_lock(**kwargs):
        raise AssertionError("diagnostics attempted collector lock")

    monkeypatch.setattr(module, "acquire_lock", forbidden_lock)
    assert module.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["healthy"] is True
    assert result["history_mutated"] is False
    assert result["production_readiness_assessed"] is False
    assert result["execution_authorized"] is False
    assert paths["history"].read_bytes() == original_history
    assert paths["output"].read_bytes() == original_receipt


def test_collect_is_idempotent_within_same_bucket(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    first = module.collect(reference)
    second = module.collect(reference + timedelta(seconds=30))
    rows, verification = module.read_history(paths["history"])

    assert first["sample_appended"] is True
    assert second["sample_appended"] is False
    assert len(rows) == 1
    assert verification["chain_valid"] is True


def test_collect_marks_unverified_symbol_universe_unhealthy(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paper_state = json.loads(paths["paper_state"].read_text(encoding="utf-8"))
    paper_state["symbol_universe_gate_pass"] = False
    paper_state["provider_symbol_count"] = 0
    write_json(paths["paper_state"], paper_state)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])

    checks = {row["id"]: row for row in rows[0]["checks"]}
    assert result["metrics"]["healthy_sample_count"] == 0
    assert rows[0]["healthy"] is False
    assert checks["provider_backed_symbol_universe_current"]["passed"] is False
    assert verification["chain_valid"] is True


def test_history_terminal_seals_after_production_window_passes(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    policy = json.loads(paths["policy"].read_text(encoding="utf-8"))
    for gate_name in ("paper_operations_history_gate", "production_slo_history_gate"):
        policy[gate_name]["minimum_observation_hours"] = 0
        policy[gate_name]["minimum_observation_days"] = 0
        policy[gate_name]["minimum_samples"] = 2
        policy[gate_name]["minimum_availability_pct"] = 0
        policy[gate_name]["maximum_gap_seconds"] = 300
    write_json(paths["policy"], policy)

    module.collect(reference)
    sealed = module.collect(reference + timedelta(minutes=5))
    after_seal = module.collect(reference + timedelta(minutes=10))
    rows, verification = module.read_history(paths["history"])

    assert sealed["history_sealed"] is True
    assert sealed["sealed_terminal_sha256"] == sealed["history"]["terminal_sha256"]
    assert after_seal["sample_appended"] is False
    assert after_seal["history_sealed"] is True
    assert len(rows) == 2
    assert verification["terminal_sha256"] == sealed["sealed_terminal_sha256"]


def test_collect_blocks_on_tampered_history(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    rows = paths["history"].read_text(encoding="utf-8").splitlines()
    payload = json.loads(rows[0])
    payload["healthy"] = False
    paths["history"].write_text(json.dumps(payload) + "\n", encoding="utf-8")

    result = module.collect(reference + timedelta(minutes=5))

    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["gate_pass"] is False
    assert result["history"]["chain_valid"] is False
    assert result["execution_authorized"] is False


def test_explicit_epoch_anchors_prior_history_without_rewriting_it(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    prior_core = {
        "schema": module.SCHEMA,
        "observed_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "bucket_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "interval_seconds": 300,
        "healthy": False,
        "unsafe_claim_observed": True,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": module.ZERO_HASH,
    }
    prior_row = module.append_sample(paths["history"], prior_core, module.ZERO_HASH)
    prior_bytes = paths["history"].read_bytes()
    active_relative = "out/ops/trading_production_slo_epochs/provider_gate_v1/history.jsonl"
    write_json(
        paths["epoch"],
        {
            "schema": "trading_production_slo_epoch_v1",
            "epoch_id": "provider_gate_v1",
            "started_utc": module.iso_utc(reference),
            "active_history_path": active_relative,
            "genesis_previous_terminal_sha256": prior_row["terminal_sha256"],
            "prior_history_path": module.relative(paths["history"]),
            "prior_history_file_sha256": module.sha256_file(paths["history"]),
            "prior_history_sample_count": 1,
            "prior_history_terminal_sha256": prior_row["terminal_sha256"],
            "control_commit": "fixture",
            "transition_reason": "fixture control boundary",
        },
    )

    result = module.collect(reference)
    active = paths["history"].parents[1] / active_relative
    rows, verification = module.read_history(active, prior_row["terminal_sha256"])

    assert result["status"] == "ACCUMULATING"
    assert result["epoch"]["status"] == "ACTIVE"
    assert result["epoch"]["prior_history"]["disposition"] == "FAILED_PREDECESSOR_ERA_RETAINED"
    assert result["epoch"]["prior_history"]["metrics"]["unsafe_claim_observation_count"] == 1
    assert result["metrics"]["sample_count"] == 1
    assert rows[0]["epoch_id"] == "provider_gate_v1"
    assert rows[0]["previous_terminal_sha256"] == prior_row["terminal_sha256"]
    assert verification["chain_valid"] is True
    assert paths["history"].read_bytes() == prior_bytes


def test_explicit_epoch_fails_closed_if_prior_history_changes(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    prior_core = {
        "schema": module.SCHEMA,
        "observed_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "bucket_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "interval_seconds": 300,
        "healthy": False,
        "unsafe_claim_observed": True,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": module.ZERO_HASH,
    }
    prior_row = module.append_sample(paths["history"], prior_core, module.ZERO_HASH)
    write_json(
        paths["epoch"],
        {
            "schema": "trading_production_slo_epoch_v1",
            "epoch_id": "provider_gate_v1",
            "started_utc": module.iso_utc(reference),
            "active_history_path": "out/ops/trading_production_slo_epochs/provider_gate_v1/history.jsonl",
            "genesis_previous_terminal_sha256": prior_row["terminal_sha256"],
            "prior_history_path": module.relative(paths["history"]),
            "prior_history_file_sha256": module.sha256_file(paths["history"]),
            "prior_history_sample_count": 1,
            "prior_history_terminal_sha256": prior_row["terminal_sha256"],
            "control_commit": "fixture",
            "transition_reason": "fixture control boundary",
        },
    )
    paths["history"].write_bytes(paths["history"].read_bytes() + b"\n")

    result = module.collect(reference)

    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert "prior_history_file_hash_mismatch" in result["epoch"]["errors"]
    assert result["execution_authorized"] is False


def test_malformed_epoch_registry_returns_blocked_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paths["epoch"].parent.mkdir(parents=True, exist_ok=True)
    paths["epoch"].write_text("{not-json", encoding="utf-8")

    result = module.collect(reference)

    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert result["gate_pass"] is False
    assert result["epoch"]["errors"] == ["epoch_config_unreadable:JSONDecodeError"]
    assert result["execution_authorized"] is False


def test_summary_requires_full_window_and_zero_unsafe_observations():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
    ]
    policy = {
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }

    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is True
    assert summary["production_history_gate_pass"] is True

    rows[1]["unsafe_claim_observed"] = True
    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is False
    assert summary["production_history_gate_pass"] is False


def test_recovery_window_exposes_current_streak_without_overriding_failed_history():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": False,
            "unsafe_claim_observed": True,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "a" * 64,
            "terminal_sha256": "b" * 64,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "b" * 64,
            "terminal_sha256": "c" * 64,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=10)),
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

    summary = module.summarize(rows, {"chain_valid": True}, policy, reference=start + timedelta(minutes=10))
    recovery = summary["recovery_window"]

    assert summary["paper_history_gate_pass"] is False
    assert recovery["paper_window_complete"] is True
    assert recovery["authoritative_history_gate_override"] is False
    assert recovery["metrics"]["sample_count"] == 2
    assert recovery["last_unsafe_claim_bucket_utc"] == module.iso_utc(start)
    assert recovery["segment_anchor"] == {
        "first_previous_terminal_sha256": "b" * 64,
        "terminal_sha256": "d" * 64,
    }


def test_recovery_window_breaks_on_gap_and_never_promotes_execution_observation():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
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
            "minimum_observation_days": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": True,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=20)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
    ]

    recovery = module.trailing_recovery_window(rows, {"chain_valid": True}, policy)

    assert recovery["break_reason"] == "EXCESSIVE_GAP"
    assert recovery["metrics"]["sample_count"] == 1
    assert recovery["paper_window_complete"] is False
    assert recovery["production_window_complete"] is False
    assert recovery["last_execution_authorized_bucket_utc"] == module.iso_utc(start)


def test_scheduled_launch_can_exit_cleanly_when_collector_owner_is_active(tmp_path, monkeypatch):
    module = load_module()
    lock = tmp_path / "collector.lock"
    write_json(lock, {"pid": 42})
    monkeypatch.setattr(module, "LOCK_FILE", lock)
    monkeypatch.setattr(module, "process_is_running", lambda pid: pid == 42)

    assert module.acquire_lock(exit_if_active=True) is False

    try:
        module.acquire_lock()
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("active SLO collector owner was not rejected")


def test_independent_review_requires_exact_source_binding(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    terminal = "a" * 64
    receipt = {
        "status": "PASS",
        "independent_review_pass": True,
        "reviewed_history_terminal_sha256": terminal,
        "reviewer_attestation_sha256": "b" * 64,
        "kit_manifest_terminal_sha256": "c" * 64,
        "source_hashes": {
            module.relative(paths["source"]): module.sha256_file(paths["source"]),
        },
    }
    write_json(paths["review"], receipt)

    assert module.independent_review_status(terminal)["independent_review_pass"] is True

    paths["source"].write_text("CHANGED = True\n", encoding="utf-8")
    status = module.independent_review_status(terminal)
    assert status["independent_review_pass"] is False
    assert status["review_receipt_source_bound"] is False
