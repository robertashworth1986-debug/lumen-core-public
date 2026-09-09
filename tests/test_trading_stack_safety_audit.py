import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_STACK_SAFETY_AUDIT.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_stack_safety_audit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def configure_fixture(monkeypatch, module, tmp_path: Path) -> dict[str, Path]:
    root = tmp_path / "stack"
    config = root / "config"
    out_execution = root / "out" / "execution"
    paths = {
        "root": root,
        "runtime": config / "runtime_control.json",
        "legacy_runtime": root / "code" / "execution" / "runtime_control.json",
        "alpaca_runtime": config / "accounts" / "ALPACA_PRIMARY" / "runtime_control.json",
        "kraken_runtime": config / "accounts" / "KRAKEN_PRIMARY" / "runtime_control.json",
        "control_flags": root / "control_flags.json",
        "out_control_flags": root / "out" / "control_flags.json",
        "policy": config / "multi_account_policy.json",
        "live_flag": root / "control" / "LIVE.flag",
        "live_arm": config / "live_arm.confirm",
        "multi_arm": config / "multi_live_arm.confirm",
        "lightning_arm": config / "lightning_live_arm.confirm",
        "paper_ledger": root / "out" / "paper_trade_ledger.jsonl",
        "real_ledger": root / "out" / "paper_trade_real_api_ledger.jsonl",
        "paper_canonical": out_execution / "paper_trade_ledger_canonical.jsonl",
        "real_canonical": out_execution / "paper_trade_real_api_ledger_canonical.jsonl",
        "reconciliation": out_execution / "paper_ledger_reconciliation.json",
        "executor": out_execution / "live_executor_heartbeat.json",
        "autofire": out_execution / "approval_autofire_heartbeat.json",
        "growth": out_execution / "vps_growth_controller_status.json",
        "queue": out_execution / "live_operator_approval_queue.json",
        "queue_archive": out_execution / "live_operator_approval_queue_archive.jsonl",
        "paper_observation": out_execution / "paper_observation_runtime_heartbeat.json",
        "paper_state": root / "out" / "paper_trade_state.json",
        "claim_watchdog": root / "out" / "runtime" / "public_portal_claim_safety_watchdog.json",
        "code_risk": root / "out" / "ops" / "trading_code_risk_audit_latest.json",
        "frequency_review": root / "out" / "ops" / "frequency_cluster_reviewer_decision_latest.json",
        "reproducibility": root / "out" / "reproducibility" / "reviewer_capsule_latest" / "reviewer_reproducibility_receipt.json",
        "reproduction_kit": root / "out" / "frequency_cluster_truth_gauntlet" / "reproduction_kit_receipt.json",
        "attestation": root / "out" / "frequency_cluster_truth_gauntlet" / "signed_reviewer_attestation.json",
        "review_return": root / "out" / "frequency_cluster_truth_gauntlet" / "reviewer_return_verification.json",
        "external_validation": root / "out" / "ops" / "external_validation_500_sprint_latest.json",
        "reviewer_front_door": root / "out" / "ops" / "current_reviewer_front_door_latest.json",
        "rolling_performance": root / "out" / "rolling_performance.json",
        "prospective_alpha": root / "out" / "ops" / "trading_prospective_after_cost_alpha_latest.json",
        "security_review": root / "out" / "ops" / "trading_security_review_latest.json",
        "incident_drill": root / "out" / "ops" / "trading_incident_drill_latest.json",
        "production_slo": root / "out" / "ops" / "trading_production_slo_latest.json",
        "control_plane_monitor": root / "out" / "ops" / "trading_control_plane_monitor_verification_latest.json",
        "operational_review_kit": root / "out" / "ops" / "trading_operational_review_kit_latest.json",
        "code": root / "code",
    }
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "RUNTIME_FILE", paths["runtime"])
    monkeypatch.setattr(module, "LEGACY_RUNTIME_FILE", paths["legacy_runtime"])
    monkeypatch.setattr(module, "ACCOUNT_RUNTIME_FILES", [paths["alpaca_runtime"], paths["kraken_runtime"]])
    monkeypatch.setattr(module, "CONTROL_FLAG_FILES", [paths["control_flags"], paths["out_control_flags"]])
    monkeypatch.setattr(module, "MULTI_ACCOUNT_POLICY_FILE", paths["policy"])
    monkeypatch.setattr(
        module,
        "LIVE_MARKER_FILES",
        [paths["live_flag"], paths["live_arm"], paths["multi_arm"], paths["lightning_arm"]],
    )
    monkeypatch.setattr(module, "PAPER_LEDGER_FILE", paths["paper_ledger"])
    monkeypatch.setattr(module, "REAL_PAPER_LEDGER_FILE", paths["real_ledger"])
    monkeypatch.setattr(module, "PAPER_CANONICAL_LEDGER_FILE", paths["paper_canonical"])
    monkeypatch.setattr(module, "REAL_PAPER_CANONICAL_LEDGER_FILE", paths["real_canonical"])
    monkeypatch.setattr(module, "PAPER_RECONCILIATION_FILE", paths["reconciliation"])
    monkeypatch.setattr(module, "STATE_WRITER_SCAN_ROOTS", [paths["code"]])
    monkeypatch.setattr(module, "EXEC_HEARTBEAT", paths["executor"])
    monkeypatch.setattr(module, "AUTOFIRE_HEARTBEAT", paths["autofire"])
    monkeypatch.setattr(module, "GROWTH_STATUS", paths["growth"])
    monkeypatch.setattr(module, "QUEUE_FILE", paths["queue"])
    monkeypatch.setattr(module, "QUEUE_ARCHIVE_FILE", paths["queue_archive"])
    monkeypatch.setattr(module, "PAPER_OBSERVATION_HEARTBEAT", paths["paper_observation"])
    monkeypatch.setattr(module, "PAPER_STATE_FILE", paths["paper_state"])
    monkeypatch.setattr(module, "CLAIM_WATCHDOG_FILE", paths["claim_watchdog"])
    monkeypatch.setattr(module, "CODE_RISK_AUDIT_FILE", paths["code_risk"])
    monkeypatch.setattr(module, "FREQUENCY_REVIEW_FILE", paths["frequency_review"])
    monkeypatch.setattr(module, "REPRODUCIBILITY_RECEIPT_FILE", paths["reproducibility"])
    monkeypatch.setattr(module, "REPRODUCTION_KIT_RECEIPT_FILE", paths["reproduction_kit"])
    monkeypatch.setattr(module, "INDEPENDENT_ATTESTATION_FILE", paths["attestation"])
    monkeypatch.setattr(module, "REVIEW_RETURN_RECEIPT_FILE", paths["review_return"])
    monkeypatch.setattr(module, "EXTERNAL_VALIDATION_FILE", paths["external_validation"])
    monkeypatch.setattr(module, "REVIEWER_FRONT_DOOR_FILE", paths["reviewer_front_door"])
    monkeypatch.setattr(module, "ROLLING_PERFORMANCE_FILE", paths["rolling_performance"])
    monkeypatch.setattr(module, "PROSPECTIVE_ALPHA_RECEIPT_FILE", paths["prospective_alpha"])
    monkeypatch.setattr(module, "SECURITY_REVIEW_FILE", paths["security_review"])
    monkeypatch.setattr(module, "INCIDENT_DRILL_FILE", paths["incident_drill"])
    monkeypatch.setattr(module, "PRODUCTION_SLO_FILE", paths["production_slo"])
    monkeypatch.setattr(module, "CONTROL_PLANE_MONITOR_FILE", paths["control_plane_monitor"])
    monkeypatch.setattr(module, "OPERATIONAL_REVIEW_KIT_FILE", paths["operational_review_kit"])
    return paths


def seed_safe_runtime_inputs(paths: dict[str, Path]) -> None:
    runtime = {
        "mode": "paper",
        "allow_live_orders": False,
        "paper_enabled": True,
        "kill_switch": False,
        "force_live_mode": False,
    }
    write_json(paths["runtime"], runtime)
    write_json(paths["alpaca_runtime"], runtime)
    write_json(paths["kraken_runtime"], runtime)
    now = datetime.now(timezone.utc).isoformat()
    write_json(paths["executor"], {"timestamp_utc": now, "status": "running"})
    write_json(paths["autofire"], {"generated_utc": now, "status": "running"})
    write_json(
        paths["growth"],
        {
            "mode": "SAFE_DRY_RUN",
            "guard": {"heartbeat_ok": True},
            "summary": {"actionable_candidates": 1, "auto_fired_count": 0},
        },
    )
    write_json(
        paths["queue"],
        {
            "schema": "luma_live_operator_queue_v2",
            "queue_enabled": False,
            "queue_status": "DISABLED",
            "queue_count": 0,
            "last_reconciliation": {"execution_authorized": False},
            "tickets": [],
        },
    )
    write_json(
        paths["paper_observation"],
        {
            "generated_utc": now,
            "status": "PASS",
            "observation_only": True,
            "child_args": ["--no-orders"],
            "order_submission_authorized": False,
            "execution_authorized": False,
        },
    )
    write_json(
        paths["paper_state"],
        {
            "generated_utc": now,
            "symbols_source": "paper_runtime.symbols+requested_intersect_alpaca_active_assets",
            "symbol_universe_gate_pass": True,
            "symbol_universe_requested_count": 4,
            "symbol_universe_rejected_count": 1,
            "symbol_universe_rejected_sha256": "a" * 64,
            "provider_symbol_count": 100,
            "provider_symbols_sha256": "b" * 64,
            "symbol_count": 3,
        },
    )
    write_json(
        paths["claim_watchdog"],
        {
            "checked_utc": now,
            "claim_safe": True,
            "portal_claim_safe": True,
            "rolling_claim_safe": True,
            "execution_authorized": False,
        },
    )
    write_json(paths["code_risk"], {"posture": "GUARDED_REVIEW", "blockers": []})
    write_json(
        paths["frequency_review"],
        {
            "decision": "NULL_OR_ADVERSE_NOT_PROMOTED_DO_NOT_RUN_ECONOMIC_ACTION",
            "independently_validated": False,
            "frozen_test": {"current_runner_matches_primary_scoring_hash": False},
            "reviewer_grade_gate": {"gate_pass": False},
        },
    )
    write_json(
        paths["reproducibility"],
        {
            "status": "BOUNDED_REPRODUCIBILITY_PASS",
            "summary": {
                "artifact_hash_lock_complete": False,
                "external_validation_complete": False,
            },
        },
    )
    write_json(
        paths["reproduction_kit"],
        {
            "artifact_hash_lock_complete": True,
            "current_runner_matches_kit_runner": True,
            "primary_executable_replay_available": False,
            "reproduction_scope": "CURRENT_IMPLEMENTATION_VERSION_WITH_HISTORICAL_PRIMARY_MISMATCH_DISCLOSED",
        },
    )
    write_json(
        paths["attestation"],
        {
            "reviewer_name": "",
            "execution_utc": "",
            "reviewer_output_manifest_terminal_sha256": "",
            "signature": "",
            "input_verification_passed": None,
            "protocol_or_code_modified": None,
        },
    )
    write_json(paths["external_validation"], {"status": "PENDING_INDEPENDENT_EVALUATOR"})
    write_json(
        paths["reviewer_front_door"],
        {
            "summary": {
                "public_release_allowed": False,
                "public_endpoint_count": 4,
                "public_endpoint_passed_count": 0,
            }
        },
    )
    write_json(
        paths["rolling_performance"],
        {
            "live_now": False,
            "live_orders_enabled": False,
            "claim_status": "PAPER_ONLY",
            "paper_profit": -1.0,
        },
    )


def seed_state_writer(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'from pathlib import Path\nSTATE_FILE = Path("paper_trade_state.json")\n'
        'def write_json(path, payload):\n    path.write_text("{}", encoding="utf-8")\n'
        'write_json(STATE_FILE, {})\n',
        encoding="utf-8",
    )


def test_receipt_binding_requires_fresh_matching_source_hashes(monkeypatch, tmp_path):
    module = load_module()
    root = tmp_path / "stack"
    source = root / "code" / "control.py"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("SAFE = True\n", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", root)
    receipt = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_hashes": {"code/control.py": module.sha256_file(source)},
    }

    current, detail = module.receipt_binding_status(receipt, (source,))

    assert current is True
    assert "fresh and hash-bound" in detail
    source.write_text("SAFE = False\n", encoding="utf-8")
    current, detail = module.receipt_binding_status(receipt, (source,))
    assert current is False
    assert "source hash mismatch" in detail


def test_epoch_registry_is_required_by_slo_and_review_receipts():
    module = load_module()

    assert module.PRODUCTION_SLO_EPOCH_FILE in module.PRODUCTION_SLO_REQUIRED_SOURCES
    assert module.PRODUCTION_SLO_EPOCH_FILE in module.OPERATIONAL_REVIEW_KIT_REQUIRED_SOURCES


@pytest.mark.parametrize("defect", ["missing", "empty", "fork", "tamper", "clean"])
def test_execution_history_is_a_read_only_live_readiness_gate(monkeypatch, tmp_path, defect):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    import audit_chain

    for relative in module.EXECUTION_AUDIT_CHAIN_PATHS:
        path = paths["root"] / relative
        audit_chain.AuditChain(path).append("fixture", {"private": "DO_NOT_EMIT"})
    target = paths["root"] / module.EXECUTION_AUDIT_CHAIN_PATHS[0]
    if defect == "missing":
        target.unlink()
    elif defect == "empty":
        target.write_bytes(b"")
    elif defect == "fork":
        target.write_bytes(target.read_bytes() * 2)
    elif defect == "tamper":
        target.write_bytes(target.read_bytes().replace(b"DO_NOT_EMIT", b"ALTERED"))
    before = {relative: (paths["root"] / relative).read_bytes()
              for relative in module.EXECUTION_AUDIT_CHAIN_PATHS if (paths["root"] / relative).exists()}
    audit = module.build_audit()
    readiness = audit["institutional_readiness"]
    stage = next(row for row in readiness["stages"] if row["stage"] == "LIMITED_LIVE_ELIGIBILITY")
    assert ("execution_audit_history_integrity" not in stage["blockers"]) == (defect == "clean")
    assert len(readiness["execution_audit_history"]["chains"]) == 3
    assert "DO_NOT_EMIT" not in json.dumps(readiness["execution_audit_history"])
    assert audit["execution_authorized"] is False
    for relative, raw in before.items():
        assert (paths["root"] / relative).read_bytes() == raw
    assert not list(paths["root"].rglob("*.append.lock"))
    if defect == "missing":
        assert not target.exists()


def test_monitor_receipt_binds_strict_input_contract():
    module = load_module()
    reader = module.ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py"
    assert reader in module.CONTROL_PLANE_MONITOR_REQUIRED_SOURCES


def test_prospective_alpha_gate_rejects_bare_booleans_and_tampering(monkeypatch, tmp_path):
    module = load_module()
    root = tmp_path / "stack"
    builder = root / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py"
    policy = root / "config" / "trading_prospective_after_cost_policy_v1.json"
    protocol = root / "config" / "trading_prospective_after_cost_protocol_v1.json"
    review = root / "code" / "ops" / "VERIFY_TRADING_SETTLEMENT_REVIEW.py"
    reader = root / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py"
    sources = (builder, policy, protocol, review, reader)
    for path in sources:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.name, encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "PROSPECTIVE_ALPHA_REQUIRED_SOURCES", sources)

    bare = {"gate_pass": True, "after_cost": True, "prospective": True}
    passed, current, detail = module.prospective_alpha_gate_status(bare)
    assert passed is False
    assert current is False
    assert "timestamp" in detail

    receipt = {
        "schema": "trading_prospective_after_cost_alpha_receipt_v1",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "protocol_frozen": True,
        "evaluation_complete": True,
        "gate_pass": True,
        "after_cost": True,
        "prospective": True,
        "input_processing_valid": True,
        "independent_evaluator_validation": {
            "status": "TRADING_EVALUATOR_ACCEPTANCE_VALID",
            "gate_pass": True,
        },
        "canonical_ledger_verification": {
            "schema": "paper_canonical_ledger_verification_v1", "gate_pass": True,
        },
        "completed_settlement_review": {
            "schema": "trading_settlement_review_verification_v1",
            "status": "COMPLETED_SETTLEMENT_REVIEW_ARTIFACTS_BOUND",
            "gate_pass": True,
        },
        "execution_authorized": False,
        "capital_movement_allowed": False,
        "public_performance_claim_allowed": False,
        "source_hashes": {module.rel(path): module.sha256_file(path) for path in sources},
    }
    passed, current, detail = module.prospective_alpha_gate_status(receipt)
    assert passed is True
    assert current is True
    assert "hash-bound" in detail

    for value in (None, False, 1, "true"):
        receipt["input_processing_valid"] = value
        passed, current, _ = module.prospective_alpha_gate_status(receipt)
        assert passed is False
        assert current is True
    receipt["input_processing_valid"] = True
    for value in (None, True, 0, "false"):
        receipt["public_performance_claim_allowed"] = value
        assert module.prospective_alpha_gate_status(receipt)[0] is False
    receipt["public_performance_claim_allowed"] = False
    completed = receipt.pop("completed_settlement_review")
    assert module.prospective_alpha_gate_status(receipt)[0] is False
    for value in (None, [], {}, True, {**completed, "schema": "wrong"},
                  {**completed, "status": "COMPLETED_SETTLEMENT_REVIEW_MISSING_OR_INVALID"},
                  {**completed, "gate_pass": False}, {**completed, "gate_pass": 1}):
        receipt["completed_settlement_review"] = value
        assert module.prospective_alpha_gate_status(receipt)[0] is False
    receipt["completed_settlement_review"] = completed

    receipt["canonical_ledger_verification"]["gate_pass"] = False
    passed, current, _ = module.prospective_alpha_gate_status(receipt)
    assert passed is False
    assert current is True
    receipt["canonical_ledger_verification"]["gate_pass"] = True

    receipt["independent_evaluator_validation"]["gate_pass"] = False
    passed, current, detail = module.prospective_alpha_gate_status(receipt)
    assert passed is False
    assert current is True
    receipt["independent_evaluator_validation"]["gate_pass"] = True

    for source in (review, reader):
        source.write_text("tampered verifier", encoding="utf-8")
        passed, current, detail = module.prospective_alpha_gate_status(receipt)
        assert passed is False
        assert current is False
        assert "source hash mismatch" in detail
        source.write_text(source.name, encoding="utf-8")
        assert module.prospective_alpha_gate_status(receipt)[0] is True

    protocol.write_text("tampered", encoding="utf-8")
    passed, current, detail = module.prospective_alpha_gate_status(receipt)
    assert passed is False
    assert current is False
    assert "source hash mismatch" in detail


@pytest.mark.parametrize("name", ["BUILD_PAPER_LEDGER_RECONCILIATION.py",
                                  "VERIFY_TRADING_SETTLEMENT_REVIEW.py",
                                  "VERIFY_TRADING_REVIEW_INPUTS.py"])
def test_prospective_gate_binds_trusted_verifier_sources(name):
    module = load_module()
    assert module.ROOT / "code/ops" / name in module.PROSPECTIVE_ALPHA_REQUIRED_SOURCES


def seed_current_reconciliation(module, paths: dict[str, Path], paper_rows: list[dict], real_rows: list[dict]) -> None:
    write_jsonl(paths["paper_ledger"], paper_rows)
    write_jsonl(paths["real_ledger"], real_rows)
    write_jsonl(paths["paper_canonical"], paper_rows)
    write_jsonl(paths["real_canonical"], real_rows)
    write_json(
        paths["reconciliation"],
        {
            "schema": "paper_ledger_reconciliation_v1",
            "policy_version": "strict_fill_identity_v2",
            "status": "PASS",
            "raw_evidence_preserved": True,
            "ledgers": {
                "paper_ledger": {
                    "status": "PASS",
                    **strict_reconciliation_fields(module, paths["paper_ledger"]),
                    "source_sha256": module.sha256_file(paths["paper_ledger"]),
                    "canonical_sha256": module.sha256_file(paths["paper_canonical"]),
                },
                "real_api_ledger": {
                    "status": "PASS",
                    **strict_reconciliation_fields(module, paths["real_ledger"]),
                    "source_sha256": module.sha256_file(paths["real_ledger"]),
                    "canonical_sha256": module.sha256_file(paths["real_canonical"]),
                },
            },
        },
    )


def strict_reconciliation_fields(module, source: Path) -> dict:
    return {
        "policy_version": "strict_fill_identity_v2",
        "canonical_published": True,
        "source_conflicting_fill_rows": 0,
        "source_invalid_rows": 0,
        "source_missing_fill_id_rows": 0,
        "consumed_source_sha256": module.sha256_file(source),
    }


@pytest.mark.parametrize("field,value", [
    ("policy_version", "old"), ("canonical_published", False),
    ("canonical_published", "true"), ("source_conflicting_fill_rows", 1),
    ("source_conflicting_fill_rows", False), ("source_invalid_rows", 1),
    ("source_missing_fill_id_rows", 1), ("consumed_source_sha256", "incorrect"),
])
def test_reconciliation_contract_rejects_lax_receipts(monkeypatch, tmp_path, field, value):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_current_reconciliation(module, paths, [{"fill_id": "a"}], [{"fill_id": "b"}])
    receipt = json.loads(paths["reconciliation"].read_text())
    receipt["ledgers"]["paper_ledger"][field] = value
    write_json(paths["reconciliation"], receipt)
    summary = module.reconciliation_summary({
        "paper_ledger": module.jsonl_integrity(paths["paper_ledger"]),
        "real_api_ledger": module.jsonl_integrity(paths["real_ledger"]),
    })
    assert summary["current"] is False
    assert summary["ledgers"]["paper_ledger"]["reasons"]


def test_legacy_reconciliation_policy_is_not_current(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_current_reconciliation(module, paths, [{"fill_id": "a"}], [{"fill_id": "b"}])
    receipt = json.loads(paths["reconciliation"].read_text())
    del receipt["policy_version"]
    write_json(paths["reconciliation"], receipt)
    summary = module.reconciliation_summary({
        "paper_ledger": module.jsonl_integrity(paths["paper_ledger"]),
        "real_api_ledger": module.jsonl_integrity(paths["real_ledger"]),
    })
    assert summary["current"] is False
    assert "reconciliation_policy_not_current" in summary["ledgers"]["paper_ledger"]["reasons"]


def test_audit_blocks_conflicting_live_authority_and_duplicate_evidence(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)

    write_json(paths["legacy_runtime"], {"mode": "live", "allow_live_orders": True})
    write_json(paths["control_flags"], {"live_enabled": True, "runtime_mode": "live"})
    write_json(paths["policy"], {"allow_live": True, "default_mode": "live"})
    paths["live_arm"].parent.mkdir(parents=True, exist_ok=True)
    paths["live_arm"].write_text("DO_NOT_DISCLOSE_THIS_VALUE", encoding="utf-8")
    seed_state_writer(paths["code"] / "writer_a.py")
    seed_state_writer(paths["code"] / "writer_b.py")
    (paths["code"] / "reader_only.py").write_text(
        'from pathlib import Path\n'
        'def load_json(path):\n    return {}\n'
        'def write_json(path, payload):\n    path.write_text("{}", encoding="utf-8")\n'
        'paper_state = load_json(Path("paper_trade_state.json"))\n'
        'write_json(Path("audit.json"), paper_state)\n',
        encoding="utf-8",
    )

    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    write_jsonl(paths["paper_ledger"], [fill, fill])
    write_jsonl(
        paths["real_ledger"],
        [
            {"timestamp": "2026-07-19T12:00:00+00:00", "event_type": "account_snapshot", "trade_count": 2},
            fill,
            fill,
        ],
    )

    audit = module.build_audit()
    blockers = "\n".join(audit["blockers"])

    assert audit["posture"] == "BLOCK_LIVE"
    assert audit["safety_posture"] == "UNSAFE"
    assert audit["operational_posture"] == "UNSAFE"
    assert audit["execution_authorized"] is False
    assert "legacy runtime contradicts canonical paper authority" in blockers
    assert "control flag contradicts canonical paper authority" in blockers
    assert "multi-account policy permits live execution" in blockers
    assert "stale live-arm marker" in blockers
    assert "paper state has 2 write-capable implementations" in blockers
    assert "unreconciled duplicate fill identities" in blockers
    assert "snapshot trade_count exceeds" in blockers
    assert audit["paper_evidence_integrity"]["paper_ledger"]["duplicate_fill_rows"] == 1
    assert "DO_NOT_DISCLOSE_THIS_VALUE" not in json.dumps(audit)


def test_clean_paper_fixture_is_bounded_and_never_authorizes_execution(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")

    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(
        module,
        paths,
        [fill],
        [
            {"timestamp": "2026-07-19T12:00:00+00:00", "event_type": "account_snapshot", "trade_count": 1},
            fill,
        ],
    )

    audit = module.build_audit()

    assert audit["posture"] == "PAPER_OK"
    assert audit["safety_posture"] == "PAPER_SAFE"
    assert audit["operational_posture"] == "READY_FOR_GATED_REVIEW"
    assert audit["blockers"] == []
    assert audit["execution_authorized"] is False
    assert audit["claim_status"] == "NOT_VALIDATED_FOR_ALPHA_OR_LIVE_EXECUTION"
    assert audit["authority"]["paper_state_writer_count"] == 1
    assert audit["paper_evidence_integrity"]["real_api_ledger"]["duplicate_fill_rows"] == 0
    assert audit["institutional_readiness"]["highest_verified_stage"] == "PAPER_OPERATIONS"
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}
    assert stages["CONTROL_REVIEW"]["passed"] is True
    assert stages["PAPER_OPERATIONS"]["passed"] is True
    assert stages["INDEPENDENT_REPRODUCTION"]["passed"] is False
    assert "independent_attestation_complete" in stages["INDEPENDENT_REPRODUCTION"]["blockers"]
    assert "artifact_hash_lock_complete" not in stages["INDEPENDENT_REPRODUCTION"]["blockers"]
    assert "current_runner_matches_locked_kit" not in stages["INDEPENDENT_REPRODUCTION"]["blockers"]
    assert stages["ECONOMIC_PROMOTION"]["passed"] is False
    assert stages["LIMITED_LIVE_ELIGIBILITY"]["passed"] is False
    assert stages["INSTITUTIONAL_PRODUCTION"]["passed"] is False
    assert "durable_control_plane_monitors_pass" in stages["INSTITUTIONAL_PRODUCTION"]["blockers"]
    assert "human operator" in audit["promotion_rule"]


def test_stale_live_dashboard_claim_blocks_control_review(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")
    write_json(paths["rolling_performance"], {"live_now": True, "paper_profit": -1.0})

    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(module, paths, [fill], [fill])

    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}

    assert audit["safety_posture"] == "PAPER_SAFE"
    assert audit["institutional_readiness"]["highest_verified_stage"] == "NOT_REVIEW_READY"
    assert stages["CONTROL_REVIEW"]["passed"] is False
    assert "rolling_performance_claim_paper_only" in stages["CONTROL_REVIEW"]["blockers"]
    assert audit["execution_authorized"] is False


def test_daily_accounting_is_an_explicit_live_gate_without_exposing_account_or_pnl(monkeypatch, tmp_path):
    from test_daily_loss_window import window, write_bound_window

    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    runtime = json.loads(paths["runtime"].read_text())
    runtime["accounting_account_scope"] = "fixture-account"
    write_json(paths["runtime"], runtime)
    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}
    assert "source_bound_daily_accounting_current" in stages["LIMITED_LIVE_ELIGIBILITY"]["blockers"]
    assert audit["institutional_readiness"]["daily_accounting"]["valid"] is False
    path = paths["runtime"].parent.parent / "out/execution/live_daily_loss_window.json"
    write_bound_window(path, window(now=datetime.now(timezone.utc)))
    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}
    assert "source_bound_daily_accounting_current" not in stages["LIMITED_LIVE_ELIGIBILITY"]["blockers"]
    assert stages["LIMITED_LIVE_ELIGIBILITY"]["passed"] is False
    summary = audit["institutional_readiness"]["daily_accounting"]
    assert summary["valid"] is True
    assert "fixture-account" not in json.dumps(audit)
    assert "day_pnl_usd" not in summary
    assert audit["execution_authorized"] is False


def test_legacy_pending_queue_blocks_paper_operations_until_reconciled(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")
    write_json(
        paths["queue"],
        {
            "schema": "luma_live_operator_queue_v1",
            "queue_count": 1,
            "tickets": [
                {
                    "ticket_id": "legacy-ticket",
                    "timestamp_utc": "2026-06-05T16:03:36Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                }
            ],
        },
    )
    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(module, paths, [fill], [fill])

    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}

    assert stages["CONTROL_REVIEW"]["passed"] is True
    assert stages["PAPER_OPERATIONS"]["passed"] is False
    assert "operator_queue_lifecycle_reconciled" in stages["PAPER_OPERATIONS"]["blockers"]
    assert "operator_queue_empty" in stages["PAPER_OPERATIONS"]["blockers"]
    assert audit["execution_authorized"] is False


def test_fresh_observation_heartbeat_replaces_legacy_live_runtime_dependency(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")
    write_json(
        paths["executor"],
        {"timestamp_utc": "2026-06-10T14:11:49Z", "status": "running"},
    )
    write_json(
        paths["autofire"],
        {"generated_utc": "2026-06-10T14:12:07Z", "status": "running"},
    )
    write_json(
        paths["growth"],
        {
            "mode": "SAFE_DRY_RUN",
            "guard": {"heartbeat_ok": False},
            "summary": {"actionable_candidates": 0, "auto_fired_count": 0},
        },
    )
    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(module, paths, [fill], [fill])

    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}

    assert audit["operational_posture"] == "READY_FOR_GATED_REVIEW"
    assert audit["blockers"] == []
    assert stages["PAPER_OPERATIONS"]["passed"] is True
    assert len(audit["legacy_live_runtime_blockers"]) == 3
    assert audit["execution_authorized"] is False


def test_stale_paper_observation_heartbeat_blocks_paper_operations(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")
    write_json(
        paths["paper_observation"],
        {
            "generated_utc": "2026-06-10T14:11:49Z",
            "status": "PASS",
            "observation_only": True,
            "child_args": ["--no-orders"],
            "order_submission_authorized": False,
            "execution_authorized": False,
        },
    )
    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(module, paths, [fill], [fill])

    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}

    assert audit["operational_posture"] == "OFFLINE_SAFE"
    assert "paper_observation_heartbeat_fresh" in stages["PAPER_OPERATIONS"]["blockers"]


def test_unverified_provider_universe_blocks_paper_operations(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")
    paper_state = json.loads(paths["paper_state"].read_text(encoding="utf-8"))
    paper_state["symbol_universe_gate_pass"] = False
    paper_state["provider_symbol_count"] = 0
    paper_state["symbol_count"] = 0
    write_json(paths["paper_state"], paper_state)
    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    seed_current_reconciliation(module, paths, [fill], [fill])

    audit = module.build_audit()
    stages = {row["stage"]: row for row in audit["institutional_readiness"]["stages"]}

    assert audit["posture"] == "BLOCK_LIVE"
    assert audit["operational_posture"] == "OFFLINE_SAFE"
    assert audit["evidence"]["symbol_universe_ready"] is False
    assert "provider_backed_symbol_universe_current" in stages["PAPER_OPERATIONS"]["blockers"]
    assert audit["execution_authorized"] is False


def test_current_reconciliation_preserves_raw_duplicates_without_blocking_canonical_view(
    monkeypatch, tmp_path
):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")

    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    snapshot = {
        "timestamp": "2026-07-19T12:01:00+00:00",
        "event_type": "account_snapshot",
        "trade_count": 1,
    }
    write_jsonl(paths["paper_ledger"], [fill, fill])
    write_jsonl(paths["real_ledger"], [fill, fill, snapshot])
    write_jsonl(paths["paper_canonical"], [fill])
    write_jsonl(paths["real_canonical"], [fill, snapshot])
    write_json(
        paths["reconciliation"],
        {
            "schema": "paper_ledger_reconciliation_v1",
            "policy_version": "strict_fill_identity_v2",
            "status": "PASS",
            "raw_evidence_preserved": True,
            "ledgers": {
                "paper_ledger": {
                    "status": "PASS",
                    **strict_reconciliation_fields(module, paths["paper_ledger"]),
                    "source_sha256": module.sha256_file(paths["paper_ledger"]),
                    "canonical_sha256": module.sha256_file(paths["paper_canonical"]),
                },
                "real_api_ledger": {
                    "status": "PASS",
                    **strict_reconciliation_fields(module, paths["real_ledger"]),
                    "source_sha256": module.sha256_file(paths["real_ledger"]),
                    "canonical_sha256": module.sha256_file(paths["real_canonical"]),
                },
            },
        },
    )

    audit = module.build_audit()
    blockers = "\n".join(audit["blockers"])

    assert audit["posture"] == "PAPER_OK"
    assert "duplicate fill identities" not in blockers
    assert audit["paper_evidence_integrity"]["reconciliation"]["current"] is True
    assert any("duplicate historical rows" in warning for warning in audit["warnings"])


def test_stale_legacy_live_daemons_are_disclosed_without_blocking_paper_observation(monkeypatch, tmp_path):
    module = load_module()
    paths = configure_fixture(monkeypatch, module, tmp_path)
    seed_safe_runtime_inputs(paths)
    seed_state_writer(paths["code"] / "canonical_writer.py")

    stale = "2026-06-10T14:11:49+00:00"
    write_json(paths["executor"], {"timestamp_utc": stale, "status": "running"})
    write_json(paths["autofire"], {"generated_utc": stale, "status": "running"})
    write_json(
        paths["growth"],
        {
            "mode": "SAFE_DRY_RUN",
            "guard": {"heartbeat_ok": False},
            "summary": {"actionable_candidates": 0, "auto_fired_count": 0},
        },
    )
    fill = {
        "timestamp": "2026-07-19T12:00:00+00:00",
        "event_type": "alpaca_fill",
        "mode": "ALPACA_PAPER",
        "source": "alpaca_api",
        "fill_id": "fill-1",
    }
    write_jsonl(paths["paper_ledger"], [fill])
    write_jsonl(paths["real_ledger"], [fill])

    audit = module.build_audit()

    assert audit["posture"] == "PAPER_OK"
    assert audit["safety_posture"] == "PAPER_SAFE"
    assert audit["operational_posture"] == "READY_FOR_GATED_REVIEW"
    assert audit["safety_blockers"] == []
    assert audit["operational_readiness_blockers"] == []
    assert len(audit["legacy_live_runtime_blockers"]) == 3
    assert any("legacy live service remains offline" in warning for warning in audit["warnings"])
    assert audit["blockers"] == audit["live_promotion_blockers"]
    assert audit["execution_authorized"] is False
