"""Synthetic readiness evidence for isolated authorization tests, never real approval."""
import hashlib
import json
import importlib.util
from pathlib import Path


def current_process_binding():
    path = Path(__file__).resolve().parents[1] / "code/execution/live_action_authority.py"
    spec = importlib.util.spec_from_file_location("binding_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.process_binding()


REQUIREMENTS = {
    "CONTROL_REVIEW": ["paper_safety_pass", "canonical_reconciliation_current", "code_risk_guarded_review", "canonical_runtime_paper_only", "rolling_performance_claim_paper_only", "claim_surface_watchdog_current"],
    "PAPER_OPERATIONS": ["control_review_pass", "paper_observation_heartbeat_fresh", "provider_backed_symbol_universe_current", "operator_queue_lifecycle_reconciled", "operator_queue_empty"],
    "INDEPENDENT_REPRODUCTION": ["control_review_pass", "bounded_reproducibility_pass", "artifact_hash_lock_complete", "current_runner_matches_locked_kit", "independent_attestation_complete", "external_validation_complete"],
    "ECONOMIC_PROMOTION": ["paper_operations_pass", "independent_reproduction_pass", "robust_edge_gate_pass", "prospective_after_cost_gate_pass"],
    "LIMITED_LIVE_ELIGIBILITY": ["economic_promotion_pass", "public_release_current", "security_review_pass", "incident_drill_pass", "source_bound_daily_accounting_current"],
}


def eligible_audit(generated_utc):
    return {
        "schema": "trading_stack_safety_audit_v4", "generated_utc": generated_utc,
        "posture": "PAPER_OK", "blockers": [], "execution_authorized": False,
        "institutional_readiness": {"stages": [
            {"stage": stage, "passed": True, "blockers": [], "requirements": [
                {"id": key, "passed": True, "evidence": "SYNTHETIC_TEST_ONLY"} for key in keys
            ]} for stage, keys in REQUIREMENTS.items()
        ]},
    }


def write_promotion_audit(runtime_path, generated_utc):
    path = runtime_path.parent.parent / "out/ops/trading_stack_safety_audit_latest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(eligible_audit(generated_utc)), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()
