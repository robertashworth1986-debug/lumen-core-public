import copy
import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py"
EVALUATOR_VALIDATOR = ROOT / "code" / "ops" / "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py"
EVALUATOR_TEMPLATE = ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json"


def load_module(monkeypatch, root: Path):
    monkeypatch.setenv("LUMA_STACK_ROOT", str(root))
    spec = importlib.util.spec_from_file_location("trading_prospective_after_cost_alpha", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_evaluator_validator():
    spec = importlib.util.spec_from_file_location(
        "trading_independent_evaluator_acceptance_validator_for_test",
        EVALUATOR_VALIDATOR,
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def seed_blocked_workspace(root: Path) -> None:
    policy = json.loads((ROOT / "config" / "trading_prospective_after_cost_policy_v1.json").read_text(encoding="utf-8"))
    protocol = json.loads((ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json").read_text(encoding="utf-8"))
    protocol["status"] = "BLOCKED_NO_QUALIFIED_CANDIDATE"
    protocol["protocol_id"] = None
    protocol["candidate"]["candidate_id"] = None
    write_json(root / "config" / "trading_prospective_after_cost_policy_v1.json", policy)
    write_json(root / "config" / "trading_prospective_after_cost_protocol_v1.json", protocol)
    write_json(
        root / "out" / "ops" / "alpha_edge_lock" / "alpha_edge_lock_engine_latest.json",
        {
            "preregistered_candidate_queue": [
                {
                    "candidate_id": "qualified_test_candidate_v1",
                    "domain": "financial_alpha_research",
                    "current_status": "QUALIFIED_FOR_PROSPECTIVE_FREEZE",
                    "current_alpha_proven": False,
                }
            ]
        },
    )
    write_json(
        root / "config" / "runtime_control.json",
        {"mode": "paper", "allow_live_orders": False, "kill_switch": True},
    )
    write_json(
        root / "out" / "paper_trade_state.json",
        {
            "symbol_universe_gate_pass": True,
            "execution_intent_manifest_valid": True,
            "execution_intent_gate": "VERIFIED_PAPER_EXECUTION_INTENT",
        },
    )
    write_json(
        root / "out" / "execution" / "paper_ledger_reconciliation.json",
        {"status": "PASS", "raw_evidence_preserved": True},
    )
    ledger = root / "out" / "execution" / "paper_trade_real_api_ledger_canonical.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        json.dumps(
            {
                "event_type": "alpaca_fill",
                "mode": "ALPACA_PAPER",
                "timestamp": "2026-01-01T00:00:00Z",
                "side": "buy",
                "symbol": "TEST",
            }
        )
        + "\n",
        encoding="utf-8",
    )


def test_draft_protocol_excludes_legacy_fills_and_fails_closed(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    seed_blocked_workspace(root)
    module = load_module(monkeypatch, root)

    receipt = module.build_receipt(datetime(2026, 8, 23, tzinfo=timezone.utc))

    assert receipt["status"] == "BLOCKED_NO_QUALIFIED_CANDIDATE"
    assert receipt["gate_pass"] is False
    assert receipt["after_cost"] is False
    assert receipt["prospective"] is False
    assert receipt["evaluation_complete"] is False
    assert receipt["execution_authorized"] is False
    assert receipt["capital_movement_allowed"] is False
    assert receipt["legacy_evidence_boundary"]["legacy_fill_count"] == 1
    assert receipt["legacy_evidence_boundary"]["forward_fill_count"] == 0
    assert receipt["legacy_evidence_boundary"]["legacy_fills_counted_as_prospective"] is False
    failed_ids = {row["id"] for row in receipt["missing_gates"]}
    assert "protocol_status_frozen" in failed_ids
    assert "candidate_qualified_for_freeze" in failed_ids
    assert "Qualify one strictly causal financial candidate" in receipt["safest_next_action"]


def test_ledger_summary_uses_locked_forward_start(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module = load_module(monkeypatch, root)
    ledger = root / "ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"event_type": "alpaca_fill", "mode": "ALPACA_PAPER", "timestamp": "2026-01-01T00:00:00Z"},
        {"event_type": "alpaca_fill", "mode": "ALPACA_PAPER", "timestamp": "2026-02-01T00:00:00Z"},
    ]
    ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    summary = module.ledger_summary(ledger, datetime(2026, 1, 15, tzinfo=timezone.utc))

    assert summary["fill_count"] == 2
    assert summary["legacy_fill_count"] == 1
    assert summary["forward_fill_count"] == 1


def test_path_validation_rejects_escape(monkeypatch, tmp_path):
    module = load_module(monkeypatch, tmp_path / "stack")

    passed, detail = module.validate_hash_bound_path("../outside.json", "0" * 64)

    assert passed is False
    assert "invalid" in detail


def seed_settled_workspace(monkeypatch, root):
    seed_blocked_workspace(root)
    module = load_module(monkeypatch, root)
    candidate = root / "code" / "candidate.py"
    parameters = root / "config" / "candidate_parameters.json"
    universe = root / "out" / "provider_universe.json"
    intended_universe = root / "config" / "intended_universe.json"
    baseline = root / "out" / "passive_baseline.json"
    cost_contract = root / "config" / "cost_contract.json"
    evaluator_acceptance = root / "out" / "evaluator_acceptance.json"
    evaluator_authority = root / "out" / "evaluator_authority.txt"
    evaluator_signature = root / "out" / "evaluator_signature.txt"
    for path, content in (
        (candidate, "CANDIDATE = 'locked'\n"),
        (parameters, "{}\n"),
        (intended_universe, '{"symbols":["TEST"]}\n'),
        (
            universe,
            json.dumps(
                {
                    "schema": "fblh_provider_universe_snapshot_v1",
                    "candidate_id": "qualified_test_candidate_v1",
                    "venue": "ALPACA_PAPER",
                    "expected_symbols": ["TEST"],
                    "accepted_assets": [{"symbol": "TEST"}],
                    "rejected_assets": [],
                    "gate_pass": True,
                }
            )
            + "\n",
        ),
        (baseline, '{"baseline":"passive"}\n'),
        (cost_contract, '{"cost_model":"locked"}\n'),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    ledger = root / "out" / "execution" / "paper_trade_real_api_ledger_canonical.jsonl"
    ledger.write_text(
        json.dumps(
            {
                "event_type": "alpaca_fill",
                "mode": "ALPACA_PAPER",
                "timestamp": "2026-01-03T00:00:00Z",
                "side": "buy",
                "symbol": "TEST",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    protocol_path = root / "config" / "trading_prospective_after_cost_protocol_v1.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    protocol.update(
        {
            "protocol_id": "qualified_test_protocol_v1",
            "status": "FROZEN",
            "freeze_approved": True,
            "frozen_utc": "2026-01-01T00:00:00Z",
            "candidate": {
                "candidate_id": "qualified_test_candidate_v1",
                "domain": "financial_alpha_research",
                "venue": "ALPACA_PAPER",
                "implementation_entrypoint": "code/candidate.py",
                "parameter_manifest_path": "config/candidate_parameters.json",
                "parameter_manifest_sha256": module.sha256_file(parameters),
                "source_hashes": {"code/candidate.py": module.sha256_file(candidate)},
            },
            "universe": {
                "symbols": ["TEST"],
                "intended_manifest_path": "config/intended_universe.json",
                "intended_manifest_sha256": module.sha256_file(intended_universe),
                "provider_backed_snapshot_path": "out/provider_universe.json",
                "provider_backed_snapshot_sha256": module.sha256_file(universe),
            },
            "baseline": {
                "baseline_id": "passive_test",
                "method": "buy_and_hold",
                "source_path": "out/passive_baseline.json",
                "source_sha256": module.sha256_file(baseline),
            },
            "cost_model": {
                "fee_bps_per_side": 1.0,
                "spread_bps_per_side": 1.0,
                "slippage_bps_per_side": 1.0,
                "impact_bps_per_side": 1.0,
                "roundtrip_floor_bps": 10.0,
                "source_path": "config/cost_contract.json",
                "source_sha256": module.sha256_file(cost_contract),
            },
            "forward_window": {
                "start_utc": "2026-01-02T00:00:00Z",
                "end_utc": "2026-07-03T00:00:00Z",
                "never_before_scored": True,
                "minimum_forward_weeks": 26,
                "minimum_completed_round_trips": 100,
            },
            "statistics": {
                "primary_metric": "net_excess_return",
                "risk_adjusted_metric": "deflated_sharpe",
                "confidence_level": 0.95,
                "multiplicity_method": "white_reality_check",
                "rejection_threshold": 0.05,
            },
            "settlement": {
                "receipt_path": "out/ops/negative_settlement.json",
                "independent_replay_required": True,
            },
        }
    )
    evaluator_authority.write_text(
        "evaluator-controlled authority evidence", encoding="utf-8"
    )
    evaluator_signature.write_text(
        "evaluator-controlled signed acceptance", encoding="utf-8"
    )
    protocol["independent_evaluator"].update(
        {
            "status": "ACCEPTED_BEFORE_FREEZE",
            "acceptance_receipt_path": "out/evaluator_acceptance.json",
            "acceptance_receipt_sha256": None,
            "authority_artifact_path": "out/evaluator_authority.txt",
            "authority_artifact_sha256": module.sha256_file(evaluator_authority),
            "signature_artifact_path": "out/evaluator_signature.txt",
            "signature_artifact_sha256": module.sha256_file(evaluator_signature),
            "accepted_utc": "2025-12-31T00:00:00Z",
        }
    )
    evaluator_validator = load_evaluator_validator()
    evaluator_receipt = copy.deepcopy(
        json.loads(EVALUATOR_TEMPLATE.read_text(encoding="utf-8"))
    )
    evaluator_receipt.update(
        {
            "status": "ACCEPTED_BEFORE_FREEZE",
            "protocol_id": protocol["protocol_id"],
            "candidate_id": "qualified_test_candidate_v1",
            "venue": "ALPACA_PAPER",
            "accepted_utc": "2025-12-31T00:00:00Z",
            "outcome_access_before_acceptance": False,
            "evaluation_independence_attested": True,
        }
    )
    evaluator_receipt["protocol_commitment"] = {
        "sha256": evaluator_validator.protocol_commitment_sha256(protocol),
        "source_artifacts": evaluator_validator.source_artifact_manifest(protocol),
    }
    evaluator_receipt["evaluator"].update(
        {
            "name": "Independent Evaluator",
            "organization": "Independent Review Organization",
            "technical_role": "Quantitative protocol evaluator",
            "contact_channel": "private evaluator-controlled record",
            "conflict_of_interest_disclosure": "No undisclosed conflict.",
            "compensation_disclosure": "Compensation disclosed privately.",
            "authority_evidence_sha256": module.sha256_file(evaluator_authority),
        }
    )
    evaluator_receipt["acceptance"].update(
        {
            "evaluation_scope": "Protocol custody, boundary verification, settlement review, and independent replay.",
            "operator_filled_evaluator_fields": False,
        }
    )
    for field in evaluator_validator.ACCEPTANCE_ATTESTATIONS:
        evaluator_receipt["acceptance"][field] = True
    evaluator_receipt["signature"]["method"] = "signed_pdf"
    evaluator_receipt["signature"]["detached_signature_artifact_sha256"] = (
        module.sha256_file(evaluator_signature)
    )
    evaluator_receipt["signature"]["signed_payload_sha256"] = (
        evaluator_validator.signing_payload_sha256(evaluator_receipt)
    )
    write_json(evaluator_acceptance, evaluator_receipt)
    protocol["independent_evaluator"]["acceptance_receipt_sha256"] = (
        module.sha256_file(evaluator_acceptance)
    )
    write_json(protocol_path, protocol)
    settlement_path = root / "out" / "ops" / "negative_settlement.json"
    settlement = {
        "schema": "trading_prospective_after_cost_settlement_v1",
        "generated_utc": "2026-07-04T00:00:00Z",
        "protocol_sha256": module.sha256_file(protocol_path),
        "candidate_id": "qualified_test_candidate_v1",
        "venue": "ALPACA_PAPER",
        "forward_start_utc": "2026-01-02T00:00:00Z",
        "forward_end_utc": "2026-07-03T00:00:00Z",
        "forward_weeks": 26.0,
        "completed_round_trips": 100,
        "net_excess_return": -0.01,
        "risk_adjusted_lower_confidence_bound": -0.02,
        "after_cost": True,
        "prospective": True,
        "multiplicity_correction_passed": False,
        "capacity_and_liquidity_passed": False,
        "independent_replay_complete": False,
        "null_and_failed_results_retained": True,
        "gate_pass": False,
        "execution_authorized": False,
        "source_hashes": {
            "code/candidate.py": module.sha256_file(candidate),
            "out/execution/paper_trade_real_api_ledger_canonical.jsonl": module.sha256_file(ledger),
            "out/passive_baseline.json": module.sha256_file(baseline),
        },
    }
    write_json(settlement_path, settlement)
    return module, protocol, settlement


def test_completed_negative_settlement_is_complete_but_not_promoted(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["protocol_frozen"] is True
    assert receipt["prospective"] is True
    assert receipt["evaluation_complete"] is True
    assert receipt["after_cost"] is True
    assert receipt["gate_pass"] is False
    assert receipt["status"] == "PROSPECTIVE_AFTER_COST_GATE_FAIL"
    assert receipt["public_performance_claim_allowed"] is False
    checks = {row["id"]: row for row in receipt["protocol_checks"]}
    assert checks["independent_evaluator_receipt_valid"]["passed"] is True
    assert receipt["independent_evaluator_validation"]["gate_pass"] is True

    (root / "out/evaluator_signature.txt").write_text(
        "tampered after acceptance", encoding="utf-8"
    )
    tampered = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    tampered_checks = {row["id"]: row for row in tampered["protocol_checks"]}

    assert tampered["protocol_frozen"] is False
    assert tampered["prospective"] is False
    assert tampered_checks[
        "independent_evaluator_signature_artifact_hash_bound"
    ]["passed"] is False
    assert tampered_checks["independent_evaluator_receipt_valid"]["passed"] is False


def make_positive_settlement(settlement):
    settlement.update(
        net_excess_return=0.01,
        risk_adjusted_lower_confidence_bound=0.005,
        multiplicity_correction_passed=True,
        capacity_and_liquidity_passed=True,
        independent_replay_complete=True,
        gate_pass=True,
    )


@pytest.mark.parametrize("reference", ["2026-03-01T00:00:00+00:00", "2026-07-03T12:00:00+00:00"])
def test_future_settlement_cannot_complete_or_promote(monkeypatch, tmp_path, reference):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime.fromisoformat(reference))

    assert receipt["evaluation_complete"] is False
    assert receipt["after_cost"] is False
    assert receipt["gate_pass"] is False
    assert "settlement_not_future_dated" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize("field", ["net_excess_return", "risk_adjusted_lower_confidence_bound", "forward_weeks", "completed_round_trips"])
@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_nonfinite_settlement_values_fail_closed(monkeypatch, tmp_path, field, value):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    settlement[field] = value
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["evaluation_complete"] is False
    assert receipt["gate_pass"] is False
    assert receipt["execution_authorized"] is False


@pytest.mark.parametrize("value", [100.5, True, "100", -1])
def test_completed_round_trips_must_be_a_nonnegative_integer(monkeypatch, tmp_path, value):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    settlement["completed_round_trips"] = value
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["evaluation_complete"] is False
    assert "settlement_minimum_round_trips" in {row["id"] for row in receipt["missing_gates"]}


def test_settlement_cannot_overstate_elapsed_window(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    settlement["forward_weeks"] = 52.0
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["evaluation_complete"] is False
    assert "settlement_duration_within_window" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize(
    ("timestamp", "excluded_counter"),
    [("2026-07-03T00:00:01Z", "post_window_fill_count"),
     ("2026-07-05T00:00:00Z", "future_fill_count"),
     (None, "undated_fill_count"),
     ("2026-01-03T00:00:00", "undated_fill_count")],
)
def test_excluded_fill_cannot_establish_prospective_evidence(monkeypatch, tmp_path, timestamp, excluded_counter):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    ledger = root / "out/execution/paper_trade_real_api_ledger_canonical.jsonl"
    ledger.write_text(json.dumps({"event_type": "alpaca_fill", "mode": "ALPACA_PAPER", "timestamp": timestamp}) + "\n", encoding="utf-8")
    settlement["source_hashes"]["out/execution/paper_trade_real_api_ledger_canonical.jsonl"] = module.sha256_file(ledger)
    make_positive_settlement(settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["ledger_observation"][excluded_counter] == 1
    assert receipt["ledger_observation"]["forward_fill_count"] == 0
    assert receipt["prospective"] is False
    assert receipt["evaluation_complete"] is False
    assert receipt["gate_pass"] is False


def test_exact_end_boundary_remains_eligible(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    ledger = root / "out/execution/paper_trade_real_api_ledger_canonical.jsonl"
    ledger.write_text(json.dumps({"event_type": "alpaca_fill", "mode": "ALPACA_PAPER", "timestamp": "2026-07-03T00:00:00Z"}) + "\n", encoding="utf-8")
    settlement["source_hashes"]["out/execution/paper_trade_real_api_ledger_canonical.jsonl"] = module.sha256_file(ledger)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["ledger_observation"]["forward_fill_count"] == 1
    assert receipt["evaluation_complete"] is True
    assert receipt["gate_pass"] is False


def test_valid_positive_fixture_passes_without_execution_authority(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["gate_pass"] is True
    assert receipt["evaluation_complete"] is True
    assert receipt["execution_authorized"] is False
    assert receipt["capital_movement_allowed"] is False
    assert receipt["public_performance_claim_allowed"] is False


@pytest.mark.parametrize("field", ["minimum_forward_weeks", "minimum_completed_round_trips"])
@pytest.mark.parametrize("value", [float("inf"), float("nan"), True, "100", 0, -1])
def test_invalid_policy_minima_fail_closed(monkeypatch, tmp_path, field, value):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    policy_path = root / "config/trading_prospective_after_cost_policy_v1.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    policy[field] = value
    write_json(policy_path, policy)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["protocol_frozen"] is False
    assert receipt["gate_pass"] is False
    assert f"policy_locked:{field}" in {row["id"] for row in receipt["missing_gates"]}


def test_stricter_protocol_round_trip_minimum_is_enforced(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    protocol["forward_window"]["minimum_completed_round_trips"] = 200
    write_json(root / "config/trading_prospective_after_cost_protocol_v1.json", protocol)
    settlement["protocol_sha256"] = module.sha256_file(module.PROTOCOL_FILE)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert "settlement_minimum_round_trips" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize("value", [float("inf"), float("nan"), "bad", True, -1])
def test_invalid_cost_components_fail_closed(monkeypatch, tmp_path, value):
    root = tmp_path / "stack"
    module, protocol, _ = seed_settled_workspace(monkeypatch, root)
    protocol["cost_model"]["slippage_bps_per_side"] = value
    write_json(root / "config/trading_prospective_after_cost_protocol_v1.json", protocol)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["protocol_frozen"] is False
    assert "cost_locked:slippage_bps_per_side" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize("value", [True, 1.0, 2.0, float("inf"), float("nan")])
def test_invalid_confidence_level_fails_closed(monkeypatch, tmp_path, value):
    root = tmp_path / "stack"
    module, protocol, _ = seed_settled_workspace(monkeypatch, root)
    protocol["statistics"]["confidence_level"] = value
    write_json(root / "config/trading_prospective_after_cost_protocol_v1.json", protocol)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["protocol_frozen"] is False
    assert "statistic_locked:confidence_level" in {row["id"] for row in receipt["missing_gates"]}


def test_naive_settlement_timestamp_is_not_assumed_utc(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    settlement["generated_utc"] = "2026-07-04T00:00:00"
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["evaluation_complete"] is False
    assert "settlement_not_future_dated" in {row["id"] for row in receipt["missing_gates"]}


def test_canonical_protocol_is_machine_bound_but_not_frozen(monkeypatch):
    protocol_path = ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))

    assert protocol["status"] == "DRAFT_AWAITING_HUMAN_FREEZE"
    assert protocol["freeze_approved"] is False
    assert protocol["frozen_utc"] is None
    assert protocol["candidate"]["candidate_id"] == "fblh_lagged_daily_forward_net_alpha_v1"
    assert protocol["universe"]["symbols"] == ["SPY", "QQQ", "IWM", "DIA", "GLD", "TLT"]
    assert protocol["forward_window"]["start_utc"] is None
    assert protocol["forward_window"]["end_utc"] is None
    assert protocol["forward_window"]["never_before_scored"] is False
    assert protocol["independent_evaluator"]["status"] == "UNASSIGNED_NOT_ACCEPTED"
    assert protocol["independent_evaluator"]["acceptance_receipt_schema"] == (
        "trading_independent_evaluator_acceptance_v1"
    )
    assert len(protocol["independent_evaluator"]["acceptance_requirements"]) == 5
    assert "48 hours" in protocol["forward_window"]["proposal_rule"]
    assert protocol["human_approval_gate"]["status"] == "REQUIRED_NOT_GRANTED"
    for section, path_key, hash_key in (
        (protocol["candidate"], "parameter_manifest_path", "parameter_manifest_sha256"),
        (protocol["universe"], "intended_manifest_path", "intended_manifest_sha256"),
        (protocol["universe"], "provider_backed_snapshot_path", "provider_backed_snapshot_sha256"),
        (protocol["baseline"], "source_path", "source_sha256"),
        (protocol["cost_model"], "source_path", "source_sha256"),
    ):
        source = ROOT / section[path_key]
        assert source.exists()
        assert hashlib.sha256(source.read_bytes()).hexdigest() == section[hash_key]

    module = load_module(monkeypatch, ROOT)
    receipt = module.build_receipt(datetime(2026, 8, 23, tzinfo=timezone.utc))
    assert receipt["status"] == "BLOCKED_PROTOCOL_NOT_FROZEN"
    assert receipt["draft_readiness"]["status"] == "MACHINE_BOUND_AWAITING_HUMAN_GATES"
    assert receipt["draft_readiness"]["machine_bound_gate_pass"] is True
    assert receipt["draft_readiness"]["machine_bound_missing"] == []
    assert receipt["protocol_frozen"] is False
    assert receipt["prospective"] is False


def test_frozen_protocol_rejects_provider_snapshot_symbol_drift(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    seed_blocked_workspace(root)
    module = load_module(monkeypatch, root)
    snapshot = root / "out" / "provider_universe.json"
    write_json(
        snapshot,
        {
            "candidate_id": "qualified_test_candidate_v1",
            "venue": "ALPACA_PAPER",
            "expected_symbols": ["OTHER"],
            "accepted_assets": [{"symbol": "OTHER"}],
            "rejected_assets": [],
            "gate_pass": True,
        },
    )
    protocol_path = root / "config" / "trading_prospective_after_cost_protocol_v1.json"
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    protocol["universe"] = {
        "symbols": ["TEST"],
        "provider_backed_snapshot_path": "out/provider_universe.json",
        "provider_backed_snapshot_sha256": module.sha256_file(snapshot),
    }
    write_json(protocol_path, protocol)

    receipt = module.build_receipt(datetime(2026, 8, 23, tzinfo=timezone.utc))
    checks = {row["id"]: row for row in receipt["protocol_checks"]}

    assert checks["universe_provider_snapshot_hash_bound"]["passed"] is True
    assert checks["universe_matches_provider_snapshot"]["passed"] is False
    assert receipt["protocol_frozen"] is False
