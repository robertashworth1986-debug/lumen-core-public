import copy
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py"
EVALUATOR_VALIDATOR = ROOT / "code" / "ops" / "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py"
EVALUATOR_TEMPLATE = ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json"
RECONCILIATION_BUILDER = ROOT / "code/ops/BUILD_PAPER_LEDGER_RECONCILIATION.py"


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


def refresh_fixture_reconciliation(root):
    spec = importlib.util.spec_from_file_location("fixture_reconciliation", RECONCILIATION_BUILDER)
    reconciler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reconciler)
    reconciler.ROOT = root
    canonical = root / "out/execution/paper_trade_real_api_ledger_canonical.jsonl"
    raw = root / "out/paper_trade_real_api_ledger.jsonl"
    raw.write_bytes(canonical.read_bytes())
    record = reconciler.reconcile_ledger(raw, canonical)
    assert record["status"] == "PASS"
    receipt = {
        "schema": "paper_ledger_reconciliation_v1",
        "policy_version": reconciler.POLICY_VERSION,
        "generated_utc": "2026-01-01T00:00:00Z",
        "status": "PASS", "raw_evidence_preserved": True,
        "ledgers": {"real_api_ledger": record},
    }
    write_json(root / "out/execution/paper_ledger_reconciliation.json", receipt)
    return receipt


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
                "fill_id": "test-fill-1",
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
    ledger.write_text("".join(json.dumps({
        "event_type": "alpaca_fill", "fill_id": f"test-fill-{index}",
        "mode": "ALPACA_PAPER", "symbol": "TEST", "qty": "1", "price": "100",
        "side": "buy" if index % 2 == 0 else "sell",
        "timestamp": (datetime(2026, 1, 3, tzinfo=timezone.utc)
                      + timedelta(seconds=index)).isoformat(),
    }) + "\n" for index in range(200)), encoding="utf-8")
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
    refresh_fixture_reconciliation(root)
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
        "independent_replay_complete": True,
        "null_and_failed_results_retained": True,
        "gate_pass": False,
        "execution_authorized": False,
        "source_hashes": {
            "code/candidate.py": module.sha256_file(candidate),
            "out/execution/paper_trade_real_api_ledger_canonical.jsonl": module.sha256_file(ledger),
            "out/passive_baseline.json": module.sha256_file(baseline),
            "config/candidate_parameters.json": module.sha256_file(parameters),
            "config/intended_universe.json": module.sha256_file(intended_universe),
            "out/provider_universe.json": module.sha256_file(universe),
            "config/cost_contract.json": module.sha256_file(cost_contract),
        },
    }
    attach_completed_review_fixture(module, protocol, settlement)
    write_json(settlement_path, settlement)
    return module, protocol, settlement


def attach_completed_review_fixture(module, protocol, settlement):
    """Synthetic evaluator documents only, never an actual independent review."""
    validator = module.SETTLEMENT_REVIEW
    root = module.ROOT
    acceptance = json.loads((root / "out/evaluator_acceptance.json").read_text())
    review = {
        "schema": validator.SCHEMA, "status": "COMPLETED",
        "completed_utc": "2026-07-04T00:00:00Z",
        "operator_filled_evaluator_fields": False,
        "protocol_sha256": settlement["protocol_sha256"],
        "settlement_payload_sha256": validator.settlement_payload_sha256(settlement),
        "evaluator_acceptance_sha256": protocol["independent_evaluator"]["acceptance_receipt_sha256"],
        "evaluator_identity_sha256": validator.canonical_sha256(acceptance["evaluator"]),
        "attestations": {name: True for name in validator.ATTESTATIONS},
        "observed_results": {name: settlement[name] for name in validator.RESULT_FIELDS},
        "artifacts": {},
        "signature": {"method": "signed_pdf", "artifact_path": "out/completed_review_signature.txt",
                      "artifact_sha256": None, "signed_payload_sha256": None},
    }
    for role in validator.ARTIFACT_ROLES:
        path = root / f"out/review_{role}.txt"
        path.write_text(f"SYNTHETIC TEST ONLY: {role}\n", encoding="utf-8")
        review["artifacts"][role] = {"path": path.relative_to(root).as_posix(),
                                     "sha256": module.sha256_file(path)}
    return store_completed_review_fixture(module, settlement, review)


def store_completed_review_fixture(module, settlement, review):
    validator = module.SETTLEMENT_REVIEW
    signature = review["signature"]
    signature["signed_payload_sha256"] = validator.signing_payload_sha256(review)
    path = module.ROOT / signature["artifact_path"]
    path.write_text("SYNTHETIC SIGNATURE FIXTURE ONLY\n" + signature["signed_payload_sha256"], encoding="utf-8")
    signature["artifact_sha256"] = module.sha256_file(path)
    review_path = module.ROOT / "out/completed_settlement_review.json"
    write_json(review_path, review)
    settlement["independent_review"] = {"path": "out/completed_settlement_review.json",
                                       "sha256": module.sha256_file(review_path)}
    return review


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
    ledger.write_text(json.dumps({"event_type": "alpaca_fill", "fill_id": "test-fill-1", "mode": "ALPACA_PAPER", "timestamp": timestamp}) + "\n", encoding="utf-8")
    refresh_fixture_reconciliation(root)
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
    ledger.write_text(json.dumps({"event_type": "alpaca_fill", "fill_id": "test-fill-1", "mode": "ALPACA_PAPER", "timestamp": "2026-07-03T00:00:00Z"}) + "\n", encoding="utf-8")
    refresh_fixture_reconciliation(root)
    settlement["source_hashes"]["out/execution/paper_trade_real_api_ledger_canonical.jsonl"] = module.sha256_file(ledger)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["ledger_observation"]["forward_fill_count"] == 1
    assert receipt["prospective"] is True
    assert receipt["evaluation_complete"] is False
    assert "review_settlement_bound" in receipt["completed_settlement_review"]["failed_checks"]
    assert receipt["gate_pass"] is False


def test_valid_positive_fixture_passes_without_execution_authority(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    attach_completed_review_fixture(module, protocol, settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["gate_pass"] is True
    assert receipt["evaluation_complete"] is True
    assert receipt["execution_authorized"] is False
    assert receipt["capital_movement_allowed"] is False
    assert receipt["public_performance_claim_allowed"] is False
    assert receipt["completed_settlement_review"]["gate_pass"] is True
    assert receipt["completed_settlement_review"]["independent_identity_authenticated"] is False
    assert receipt["completed_settlement_review"]["statistics_recomputed_by_this_verifier"] is False


def test_summary_only_with_one_fill_cannot_claim_100_completed_trips(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    ledger = module.CANONICAL_LEDGER_FILE
    ledger.write_text(json.dumps({"event_type": "alpaca_fill", "fill_id": "one-buy",
        "mode": "ALPACA_PAPER", "timestamp": "2026-01-03T00:00:00Z",
        "side": "buy", "symbol": "TEST", "qty": "1", "price": "100"}) + "\n")
    refresh_fixture_reconciliation(root)
    settlement["source_hashes"]["out/execution/paper_trade_real_api_ledger_canonical.jsonl"] = module.sha256_file(ledger)
    make_positive_settlement(settlement)
    settlement.pop("independent_review")
    write_json(root / "out/ops/negative_settlement.json", settlement)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["ledger_observation"]["forward_fill_count"] == 1
    assert settlement["completed_round_trips"] == 100
    assert result["evaluation_complete"] is False
    assert result["gate_pass"] is False
    assert "settlement_completed_evaluator_review_bound" in {x["id"] for x in result["missing_gates"]}


@pytest.mark.parametrize("defect", ["identity", "acceptance", "protocol", "payload", "operator",
    "status", "schema", "future", "early", "naive", "overflow", "boolean_result",
    "wrong_result", "replay_false", "attestation", "signature_method", "signed_payload"])
def test_completed_review_rejects_semantic_defects(monkeypatch, tmp_path, defect):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    review_path = root / "out/completed_settlement_review.json"
    review = json.loads(review_path.read_text())
    if defect in {"identity", "acceptance", "protocol", "payload"}:
        field = {"identity": "evaluator_identity_sha256", "acceptance": "evaluator_acceptance_sha256",
                 "protocol": "protocol_sha256", "payload": "settlement_payload_sha256"}[defect]
        review[field] = "0" * 64
    elif defect == "operator":
        review["operator_filled_evaluator_fields"] = True
    elif defect == "status":
        review["status"] = "ACCEPTED_BEFORE_FREEZE"
    elif defect == "schema":
        review["schema"] = "trading_independent_evaluator_acceptance_v1"
    elif defect in {"future", "early", "naive", "overflow"}:
        review["completed_utc"] = {"future": "2026-07-05T00:00:00Z",
            "early": "2026-07-03T00:00:00Z", "naive": "2026-07-04T00:00:00",
            "overflow": "0001-01-01T00:00:00+23:00"}[defect]
    elif defect == "boolean_result":
        review["observed_results"]["net_excess_return"] = False
    elif defect == "wrong_result":
        review["observed_results"]["completed_round_trips"] = 101
    elif defect == "replay_false":
        review["observed_results"]["independent_replay_complete"] = False
    elif defect == "attestation":
        review["attestations"]["statistics_recomputed_as_frozen"] = "true"
    elif defect == "signature_method":
        review["signature"]["method"] = "operator_assertion"
    store_completed_review_fixture(module, settlement, review)
    if defect == "signed_payload":
        review["signature"]["signed_payload_sha256"] = "0" * 64
        write_json(review_path, review)
        settlement["independent_review"]["sha256"] = module.sha256_file(review_path)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["protocol_frozen"] is True
    assert result["completed_settlement_review"]["gate_pass"] is False
    assert result["evaluation_complete"] is False
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False


@pytest.mark.parametrize("raw", [b'{bad}', b'[]', b'{"status":"FAIL","status":"COMPLETED"}',
    b'{"x":NaN}', b'{"x":1e9999}', b'{"x":"\xff"}', b' ' * (1024 * 1024 + 1)],
    ids=["malformed", "array", "duplicates", "nan", "overflow", "encoding", "oversized"])
def test_completed_review_strict_reader_rejects_bad_bytes(monkeypatch, tmp_path, raw):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    path = root / "out/completed_settlement_review.json"
    path.write_bytes(raw)
    settlement["independent_review"]["sha256"] = module.sha256_file(path)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["evaluation_complete"] is False
    assert result["completed_settlement_review"]["gate_pass"] is False


@pytest.mark.parametrize("defect", ["missing", "empty", "tampered", "duplicate", "escape",
                                   "oversized", "signature_reuse", "late_change"])
def test_completed_review_evidence_capture_fails_closed(monkeypatch, tmp_path, defect):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    validator = module.SETTLEMENT_REVIEW
    review_path = root / "out/completed_settlement_review.json"
    review = json.loads(review_path.read_text())
    role = validator.ARTIFACT_ROLES[0]
    record = review["artifacts"][role]
    path = root / record["path"]
    if defect == "missing":
        path.unlink()
    elif defect in {"empty", "tampered"}:
        path.write_text("" if defect == "empty" else "changed")
        if defect == "empty":
            record["sha256"] = module.sha256_file(path)
    elif defect == "duplicate":
        review["artifacts"][role] = review["artifacts"][validator.ARTIFACT_ROLES[1]]
    elif defect == "escape":
        record["path"] = "../outside.txt"
    elif defect == "oversized":
        monkeypatch.setattr(validator, "MAX_ARTIFACT_BYTES", 3)
    elif defect == "signature_reuse":
        review["signature"]["artifact_path"] = "out/evaluator_signature.txt"
    elif defect == "late_change":
        original = validator._artifact
        calls = 0
        def change_after_first_capture(*args, **kwargs):
            nonlocal calls
            captured = original(*args, **kwargs)
            calls += 1
            if calls == 1:
                captured[0].write_text("changed after capture")
            return captured
        monkeypatch.setattr(validator, "_artifact", change_after_first_capture)
    store_completed_review_fixture(module, settlement, review)
    if defect == "signature_reuse":
        # Restore the original acceptance artifact; the test helper writes only fixture data.
        path = root / "out/evaluator_signature.txt"
        path.write_text("evaluator-controlled signed acceptance", encoding="utf-8")
        review["signature"]["artifact_sha256"] = module.sha256_file(path)
        write_json(review_path, review)
        settlement["independent_review"]["sha256"] = module.sha256_file(review_path)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["completed_settlement_review"]["gate_pass"] is False
    assert result["evaluation_complete"] is False


def test_settlement_change_after_review_does_not_complete(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    original = module.SETTLEMENT_REVIEW.validate_review
    def change_after_review(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["gate_pass"] is True
        (root / "out/ops/negative_settlement.json").write_text('{}')
        return result
    monkeypatch.setattr(module.SETTLEMENT_REVIEW, "validate_review", change_after_review)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["evaluation_complete"] is False
    assert "settlement_input_unchanged" in {row["id"] for row in result["missing_gates"]}


def test_invalid_settlement_replaces_previous_success_receipt(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    write_json(module.OUTPUT_FILE, {"status": "PROSPECTIVE_AFTER_COST_GATE_PASS", "gate_pass": True})
    (root / "out/ops/negative_settlement.json").write_bytes(b'{"gate_pass":false,"gate_pass":true}')
    assert module.main() == 0
    result = json.loads(module.OUTPUT_FILE.read_text())
    assert result["evaluation_complete"] is False
    assert result["gate_pass"] is False
    assert "settlement_input_valid" in {row["id"] for row in result["missing_gates"]}


@pytest.mark.parametrize("fault", [
    "ledger_depth", "ledger_utc_overflow", "ledger_unreadable",
    "protocol_invalid", "runtime_non_object", "policy_unreadable",
    "paper_state_non_object", "final_ledger_hash_unreadable",
])
def test_input_failure_replaces_success_and_recovers(monkeypatch, tmp_path, fault):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    attach_completed_review_fixture(module, protocol, settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    reference = datetime(2026, 7, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    assert module.main() == 0
    assert json.loads(module.OUTPUT_FILE.read_text())["gate_pass"] is True
    original_sources = {p: p.read_bytes() for p in root.rglob("*")
                        if p.is_file() and p != module.OUTPUT_FILE}
    replacement = None
    with monkeypatch.context() as defect:
        if fault in {"ledger_unreadable", "policy_unreadable"}:
            denied = module.CANONICAL_LEDGER_FILE if fault == "ledger_unreadable" else module.POLICY_FILE
            original_open = Path.open

            def fail_open(path, *args, **kwargs):
                if path == denied:
                    raise PermissionError("private-source-detail")
                return original_open(path, *args, **kwargs)

            defect.setattr(Path, "open", fail_open)
        elif fault == "final_ledger_hash_unreadable":
            original_hash = module.sha256_file

            def fail_hash(path):
                if path == module.CANONICAL_LEDGER_FILE:
                    raise PermissionError("private-source-detail")
                return original_hash(path)

            defect.setattr(module, "sha256_file", fail_hash)
        else:
            path, raw = {
                "ledger_depth": (module.CANONICAL_LEDGER_FILE,
                                 b'{"private-source-detail":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}\n'),
                "ledger_utc_overflow": (module.CANONICAL_LEDGER_FILE,
                    b'{"event_type":"fill","timestamp":"0001-01-01T00:00:00+01:00"}\n'),
                "protocol_invalid": (module.PROTOCOL_FILE, b'{private-source-detail}'),
                "runtime_non_object": (module.RUNTIME_FILE, b'[]'),
                "paper_state_non_object": (module.PAPER_STATE_FILE, b'[]'),
            }[fault]
            path.write_bytes(raw)
            replacement = (path, raw)

        assert module.main() == 0
        result = json.loads(module.OUTPUT_FILE.read_text())
        assert result["status"] == "BLOCKED_INPUT_VALIDATION_FAILED"
        assert result["input_processing_valid"] is False
        for key in ("gate_pass", "evaluation_complete", "after_cost", "prospective",
                    "protocol_frozen", "execution_authorized", "capital_movement_allowed",
                    "public_performance_claim_allowed"):
            assert result[key] is False
        assert result["source_hashes"] == result["observed_artifact_hashes"] == {}
        assert result["missing_gate_count"] == 1
        assert "private-source-detail" not in json.dumps(result)
    for path, before in original_sources.items():
        assert path.read_bytes() == (replacement[1] if replacement and path == replacement[0] else before)
    if replacement:
        replacement[0].write_bytes(original_sources[replacement[0]])
    assert module.main() == 0
    recovered = json.loads(module.OUTPUT_FILE.read_text())
    assert recovered["input_processing_valid"] is True
    assert recovered["gate_pass"] is True
    assert recovered["execution_authorized"] is False


def test_unwritable_result_is_not_reported_as_success(monkeypatch, tmp_path, capsys):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)

    def deny_write(*args):
        raise PermissionError("output unavailable")

    monkeypatch.setattr(module, "atomic_write_json", deny_write)
    with pytest.raises(PermissionError, match="output unavailable"):
        module.main()
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("input_name", ["POLICY_FILE", "PROTOCOL_FILE", "ALPHA_LOCK_FILE",
                                       "RUNTIME_FILE", "PAPER_STATE_FILE"])
@pytest.mark.parametrize("fault", ["duplicate", "nonfinite", "oversized", "deep", "encoding", "nonobject"])
def test_primary_json_inputs_use_bounded_strict_reader(monkeypatch, tmp_path, input_name, fault):
    root = tmp_path / "stack"
    seed_blocked_workspace(root)
    module = load_module(monkeypatch, root)
    path = getattr(module, input_name)
    original = path.read_bytes()
    raw = {
        "duplicate": original.rstrip()[:-1] + b',"private-source-detail":0,"private-source-detail":1}',
        "nonfinite": original.rstrip()[:-1] + b',"private-source-detail":NaN}',
        "oversized": original + b' ' * (module.SETTLEMENT_REVIEW.INPUT.MAX_OBJECT_BYTES + 1),
        "deep": b'{"private-source-detail":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}',
        "encoding": b'{"private-source-detail":"\xff"}',
        "nonobject": b'[]',
    }[fault]
    path.write_bytes(raw)
    write_json(module.OUTPUT_FILE, {"status": "PROSPECTIVE_AFTER_COST_GATE_PASS", "gate_pass": True})

    assert module.main() == 0
    result = json.loads(module.OUTPUT_FILE.read_text())

    assert result["status"] == "BLOCKED_INPUT_VALIDATION_FAILED"
    assert result["input_processing_valid"] is False
    assert result["gate_pass"] is False
    assert result["evaluation_complete"] is False
    assert result["execution_authorized"] is False
    assert result["source_hashes"] == result["observed_artifact_hashes"] == {}
    assert "private-source-detail" not in json.dumps(result)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("missing_path", ["config/cost_contract.json", "config/candidate_parameters.json",
                                         "config/intended_universe.json", "out/provider_universe.json"])
def test_settlement_requires_every_frozen_replay_input(monkeypatch, tmp_path, missing_path):
    root = tmp_path / "stack"
    module, protocol, settlement = seed_settled_workspace(monkeypatch, root)
    del settlement["source_hashes"][missing_path]
    attach_completed_review_fixture(module, protocol, settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["completed_settlement_review"]["gate_pass"] is True
    assert result["evaluation_complete"] is False
    assert f"settlement_required_source:{missing_path}" in {row["id"] for row in result["missing_gates"]}


@pytest.mark.parametrize("defect", ["bare_pass", "wrong_hash", "wrong_path", "wrong_count", "boolean_count", "unpublished", "source_conflict"])
def test_reconciliation_must_describe_the_exact_canonical_ledger(monkeypatch, tmp_path, defect):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    path = root / "out/execution/paper_ledger_reconciliation.json"
    reconciliation = json.loads(path.read_text(encoding="utf-8"))
    record = reconciliation["ledgers"]["real_api_ledger"]
    if defect == "bare_pass":
        reconciliation = {"status": "PASS", "raw_evidence_preserved": True}
    else:
        field, value = {
            "wrong_hash": ("canonical_sha256", "0" * 64),
            "wrong_path": ("canonical_path", "out/unrelated.jsonl"),
            "wrong_count": ("canonical_total_rows", 900),
            "boolean_count": ("canonical_unique_fill_ids", True),
            "unpublished": ("canonical_published", False),
            "source_conflict": ("source_conflicting_fill_rows", 1),
        }[defect]
        record[field] = value
    write_json(path, reconciliation)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["prospective"] is False
    assert receipt["evaluation_complete"] is False
    assert receipt["gate_pass"] is False
    assert "canonical_ledger_reconciliation_bound" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize("raw", [b'{bad}', b'[]', b'{"status":"FAIL","status":"PASS"}', b'{"x":NaN}', b'{"x":"\xff"}'])
def test_malformed_reconciliation_blocks_without_reusing_success(monkeypatch, tmp_path, raw):
    root = tmp_path / "stack"
    module, _, settlement = seed_settled_workspace(monkeypatch, root)
    make_positive_settlement(settlement)
    write_json(root / "out/ops/negative_settlement.json", settlement)
    module.RECONCILIATION_FILE.write_bytes(raw)

    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert result["gate_pass"] is False
    assert result["evaluation_complete"] is False
    assert result["canonical_ledger_verification"]["gate_pass"] is False


def test_reconciliation_changed_after_validation_cannot_qualify(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    original = module.verify_canonical_reconciliation

    def replace_after_review():
        result = original()
        assert result["gate_pass"] is True
        module.RECONCILIATION_FILE.write_bytes(b'{}')
        return result

    monkeypatch.setattr(module, "verify_canonical_reconciliation", replace_after_review)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["prospective"] is False
    assert result["gate_pass"] is False
    assert "canonical_ledger_reconciliation_bound" in {row["id"] for row in result["missing_gates"]}


def test_timing_scan_must_use_the_same_bytes_as_canonical_review(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    original = module.ledger_summary

    def mismatched_scan(*args, **kwargs):
        result = original(*args, **kwargs)
        result["consumed_sha256"] = "0" * 64
        return result

    monkeypatch.setattr(module, "ledger_summary", mismatched_scan)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["prospective"] is False
    assert result["gate_pass"] is False


def test_canonical_review_bytes_bound_the_timing_scan(monkeypatch, tmp_path):
    root = tmp_path / "stack"
    module, _, _ = seed_settled_workspace(monkeypatch, root)
    monkeypatch.setattr(module, "MAX_LEDGER_BYTES", 1)
    result = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))
    assert result["ledger_observation"]["byte_limit_exceeded"] is True
    assert result["prospective"] is False
    assert result["gate_pass"] is False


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
    if isinstance(value, float) and not math.isfinite(value):
        assert receipt["status"] == "BLOCKED_INPUT_VALIDATION_FAILED"
        assert receipt["input_processing_valid"] is False
    else:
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
    if isinstance(value, float) and not math.isfinite(value):
        assert receipt["status"] == "BLOCKED_INPUT_VALIDATION_FAILED"
        assert receipt["input_processing_valid"] is False
    else:
        assert "cost_locked:slippage_bps_per_side" in {row["id"] for row in receipt["missing_gates"]}


@pytest.mark.parametrize("value", [True, 1.0, 2.0, float("inf"), float("nan")])
def test_invalid_confidence_level_fails_closed(monkeypatch, tmp_path, value):
    root = tmp_path / "stack"
    module, protocol, _ = seed_settled_workspace(monkeypatch, root)
    protocol["statistics"]["confidence_level"] = value
    write_json(root / "config/trading_prospective_after_cost_protocol_v1.json", protocol)

    receipt = module.build_receipt(datetime(2026, 7, 4, tzinfo=timezone.utc))

    assert receipt["protocol_frozen"] is False
    if isinstance(value, float) and not math.isfinite(value):
        assert receipt["status"] == "BLOCKED_INPUT_VALIDATION_FAILED"
        assert receipt["input_processing_valid"] is False
    else:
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
