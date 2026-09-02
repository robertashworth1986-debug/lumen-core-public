from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_ALPHA_EDGE_LOCK_ENGINE.py"


def load_module():
    spec = importlib.util.spec_from_file_location("alpha_edge_lock_engine", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_current_evidence_fails_closed_with_zero_proven_locks():
    module = load_module()
    payload = module.build_payload()

    assert payload["schema"] == "alpha_edge_lock_engine.v2"
    assert payload["status"] == "NO_PROVEN_ALPHA_EDGE"
    assert payload["summary"]["current_alpha_proven"] is False
    assert payload["summary"]["grade_a_locks"] == 0
    assert payload["summary"]["proven_lock_count"] == 0
    assert payload["summary"]["top_harmonic_alpha_edge_score"] == 0.0

    strict = payload["strict_alpha_gate_assessment"]
    assert strict["all_required_gates_passed"] is False
    assert strict["passed_gate_count"] == 0
    assert strict["required_gate_count"] == 9
    assert all(gate["passed"] is False for gate in strict["gates"].values())

    promotion = payload["promotion_gates"]
    assert promotion["live_trading_allowed"] is False
    assert promotion["capital_deployment_allowed"] is False
    assert promotion["public_performance_claim_allowed"] is False
    assert promotion["profit_claim_allowed"] is False
    assert promotion["autonomous_execution_allowed"] is False
    assert promotion["physical_control_deployment_allowed"] is False

    expected_sources = {
        "benchmark_beater",
        "top_system_strategy_baseline",
        "kraken_institutional_gauntlet",
        "symbol_timing_production_gate",
        "kuramoto_cross_sector_benchmark",
        "branching_live_breadth_replay",
        "brachistochrone_control_audit",
    }
    assert set(payload["evidence_sources"]) == expected_sources
    assert all(row["alpha_lock_score"] == 0.0 for row in payload["problem_stack"])
    assert all(row["edge_lock_score"] == 0.0 for row in payload["problem_stack"])
    assert all(row["business_context_only"] is True for row in payload["problem_stack"])


def test_exposure_and_partial_receipt_cannot_create_alpha():
    module = load_module()
    partial_gates = {key: True for key in module.STRICT_ALPHA_GATE_KEYS}
    partial_gates["independent_or_prospective_replication"] = False

    payload = module.build_payload(
        sector_matrix={
            "sector_value_matrix": [
                {
                    "sector": "market_data",
                    "year": 1_000_000_000_000,
                    "modeled_annual_upside_usd": 999_999_999_999,
                    "basis": "MEASURED",
                }
            ]
        },
        benchmark_beater={
            "headline": {
                "overall_verdict": "ROBUST_EDGE",
                "median_alpha_edge_pct": 99.0,
                "positive_sharpe_rate_pct": 100.0,
            },
            "validation": {
                "chronological_no_lookahead": True,
                "roundtrip_cost_bps": 10.0,
                "slippage_bps_per_side": 2.0,
            },
            "strict_alpha_gate_receipt": {
                "candidate_id": "almost_complete_is_not_complete",
                "status": "PASSED",
                "gates": partial_gates,
            },
        },
        top_system_strategy={
            "baseline": {
                "top_flow": "geom_gaussian",
                "top_strategy": "regime_switch",
                "top_algo": "confidence_weighted",
                "top_test_sharpe": 9.0,
                "top_test_vs_baseline": 0.99,
                "total_candidates": 1,
            }
        },
        kraken_gauntlet={},
        symbol_timing={},
        kuramoto={},
        branching_replay={},
        geometry_confirmatory={},
        sim_runs=1_000_000,
        alpha_threshold=1.0,
        edge_threshold=1.0,
    )

    assert payload["status"] == "NO_PROVEN_ALPHA_EDGE"
    assert payload["summary"]["current_alpha_proven"] is False
    assert payload["summary"]["grade_a_locks"] == 0
    assert payload["strict_alpha_gate_assessment"]["passed_gate_count"] == 0
    assert payload["problem_stack"][0]["annual_exposure_usd"] == 1_000_000_000_000
    assert payload["problem_stack"][0]["alpha_lock_score"] == 0.0
    assert payload["problem_stack"][0]["edge_lock_score"] == 0.0
    assert payload["problem_stack"][0]["modeled_annual_upside_usd"] == 0.0
    assert payload["config"]["legacy_cli_parameters_only"] is True


def test_candidate_queue_is_bounded_and_control_candidate_is_not_financial_alpha():
    module = load_module()
    payload = module.build_payload()
    queue = payload["preregistered_candidate_queue"]

    assert 1 <= len(queue) <= 3
    assert all(candidate["current_alpha_proven"] is False for candidate in queue)
    assert all(candidate["live_trading_allowed"] is False for candidate in queue)
    assert all(candidate["capital_deployment_allowed"] is False for candidate in queue)
    assert all(
        candidate["candidate_id"] != "geom_regime_switch_forward_net_alpha_v1"
        for candidate in queue
    )

    rejected = next(
        candidate
        for candidate in payload["not_queued_for_promotion"]
        if candidate["candidate"] == "geom_regime_switch_forward_net_alpha_v1"
    )
    assert rejected["disposition"] == "REJECTED_KNOWN_INVALID"
    assert rejected["forward_budget_allowed"] is False
    assert "same_bar_feature_and_return_leakage" in rejected["reason"]
    assert payload["candidate_disposition_control"]["rejected_candidate_count"] == 1
    assert payload["candidate_disposition_control"]["audit_source_hash_valid"] is True

    fblh = next(
        candidate
        for candidate in queue
        if candidate["candidate_id"] == "fblh_lagged_daily_forward_net_alpha_v1"
    )
    assert fblh["classification"] == "candidate_qualification_only"
    assert (
        fblh["current_status"]
        == "QUALIFICATION_REQUIRED_HUMAN_FREEZE_AND_EVALUATOR"
    )
    assert fblh["qualification"]["gate_pass"] is False
    assert fblh["source_observations"]["chronological_no_lookahead"] is True
    assert fblh["source_observations"]["historical_verdict"] == "NO_ROBUST_EDGE"
    assert fblh["source_observations"]["retrospective_result_is_promotion_evidence"] is False
    assert fblh["qualification"]["checks"]["parameter_manifest_hash_bound"] is True
    assert "parameter_manifest_hash_bound" not in fblh["qualification"]["missing_checks"]
    for check_id in (
        "provider_aligned_market_data_adapter",
        "provider_backed_universe_snapshot",
        "complete_venue_cost_and_capacity_contract",
        "passive_baseline_hash_bound",
    ):
        assert fblh["qualification"]["checks"][check_id] is True
        assert check_id not in fblh["qualification"]["missing_checks"]
    assert fblh["qualification"]["checks"]["forward_dates_and_statistics_locked"] is False
    assert (
        fblh["qualification"]["checks"]["independent_evaluator_committed_before_outcomes"]
        is False
    )
    assert fblh["qualification"]["missing_checks"] == [
        "forward_dates_and_statistics_locked",
        "independent_evaluator_committed_before_outcomes",
    ]
    assert "machine-resolvable" in fblh["preregistration"]["next_test"]

    control = next(
        candidate
        for candidate in queue
        if candidate["candidate_id"]
        == "brachistochrone_minimum_jerk_phase_locked_foc_hil_v1"
    )
    observations = control["source_observations"]
    assert control["classification"] == "non_trading_control_candidate"
    assert control["domain"] == "control_trajectory_engineering"
    assert control["financial_alpha_candidate"] is False
    assert control["trading_relevance"] == "none"
    assert observations["development_preselected"] is True
    assert observations["synthetic_confirmatory_pass"] is False
    assert observations["paired_aggregate_delta"] == 0.179587
    assert observations["paired_ci95"] == [0.177893, 0.181281]
    assert observations["paired_synthetic_scenario_count"] == 1000
    assert observations["all_condition_guardrails_passed"] is True
    assert observations["smoothness_candidate"] == 0.0884
    assert observations["smoothness_baseline"] == 0.0452
    assert observations["smoothness_candidate_minus_baseline"] == 0.0432
    assert "HIL" in control["preregistration"]["promotion_rule"]
    assert "physical-rig validation" in control["preregistration"]["promotion_rule"]


def test_markdown_keeps_claim_and_deployment_boundaries_visible():
    module = load_module()
    payload = module.build_payload()
    rendered = module.render_markdown(payload)

    assert "NO_PROVEN_ALPHA_EDGE" in rendered
    assert "Current alpha proven: `false`" in rendered
    assert "Proven locks: `0`" in rendered
    assert "top_problem:" in rendered
    assert "(context only; not alpha)" in rendered
    assert "live_trading_allowed: `false`" in rendered
    assert "capital_deployment_allowed: `false`" in rendered
    assert "public_performance_claim_allowed: `false`" in rendered
    assert "physical_control_deployment_allowed: `false`" in rendered


def test_ready_protocol_can_qualify_before_founder_freeze(monkeypatch, tmp_path):
    module = load_module()
    root = tmp_path / "stack"
    candidate_path = root / "config" / "trading_fblh_candidate_v1.json"
    protocol_path = root / "config" / "trading_prospective_after_cost_protocol_v1.json"
    evaluator_path = root / "receipts" / "evaluator_acceptance.json"
    candidate_path.parent.mkdir(parents=True, exist_ok=True)
    evaluator_path.parent.mkdir(parents=True, exist_ok=True)
    candidate_path.write_text('{"candidate_id":"fblh_lagged_daily_forward_net_alpha_v1"}\n', encoding="utf-8")
    candidate_sha256 = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
    evaluator = {
        "schema": "trading_independent_evaluator_acceptance_v1",
        "status": "ACCEPTED_BEFORE_FREEZE",
        "protocol_id": "fblh_test_protocol_v1",
        "candidate_id": "fblh_lagged_daily_forward_net_alpha_v1",
        "venue": "ALPACA_PAPER",
        "accepted_utc": "2030-01-01T00:00:00Z",
        "outcome_access_before_acceptance": False,
        "evaluation_independence_attested": True,
    }
    evaluator_path.write_text(json.dumps(evaluator), encoding="utf-8")
    evaluator_sha256 = hashlib.sha256(evaluator_path.read_bytes()).hexdigest()
    protocol = {
        "schema": "trading_prospective_after_cost_protocol_v1",
        "protocol_id": "fblh_test_protocol_v1",
        "status": "READY_FOR_FOUNDER_FREEZE",
        "freeze_approved": False,
        "frozen_utc": None,
        "candidate": {
            "candidate_id": "fblh_lagged_daily_forward_net_alpha_v1",
            "venue": "ALPACA_PAPER",
            "parameter_manifest_path": "config/trading_fblh_candidate_v1.json",
            "parameter_manifest_sha256": candidate_sha256,
        },
        "forward_window": {
            "start_utc": "2030-01-04T00:00:00Z",
            "end_utc": "2030-07-05T00:00:00Z",
            "never_before_scored": True,
            "minimum_completed_round_trips": 100,
        },
        "statistics": {
            "primary_metric": "net_excess_return",
            "risk_adjusted_metric": "bootstrap_lower_bound",
            "multiplicity_method": "white_reality_check",
            "confidence_level": 0.95,
            "rejection_threshold": 0.05,
        },
        "independent_evaluator": {
            "status": "ACCEPTED_BEFORE_FREEZE",
            "accepted_utc": "2030-01-01T00:00:00Z",
            "acceptance_receipt_path": "receipts/evaluator_acceptance.json",
            "acceptance_receipt_sha256": evaluator_sha256,
        },
        "authority": {
            "paper_only": True,
            "live_orders_allowed": False,
            "capital_movement_allowed": False,
        },
    }
    protocol_path.write_text(json.dumps(protocol), encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "FBLH_CANDIDATE_MANIFEST_PATH", candidate_path)
    monkeypatch.setattr(module, "FBLH_PROSPECTIVE_PROTOCOL_PATH", protocol_path)

    assert module.validate_fblh_forward_protocol(
        "fblh_lagged_daily_forward_net_alpha_v1", candidate_sha256
    ) is True
    assert module.validate_fblh_evaluator_commitment(
        "fblh_lagged_daily_forward_net_alpha_v1"
    ) is True
