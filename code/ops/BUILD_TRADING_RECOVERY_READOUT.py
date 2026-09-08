from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
COLLECTOR_PATH = ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py"
DEFAULT_OUTPUT = ROOT / "out" / "ops" / "trading_recovery_window_latest.json"


def load_collector():
    spec = importlib.util.spec_from_file_location("trading_slo_collector_for_recovery", COLLECTOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load trading SLO collector: {COLLECTOR_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def epoch_gate_outlook(summary: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    # These extrema/counts cannot decrease when valid rows are only appended.
    monotonic_limits = (
        ("maximum_gap", "maximum_gap_seconds", "maximum_gap_seconds"),
        ("zero_unsafe_claims", "unsafe_claim_observation_count", "maximum_unsafe_claim_observations"),
        ("zero_execution_authority", "execution_authorized_observation_count", "maximum_execution_authorized_observations"),
    )
    gates = {}
    for policy_key, prefix in (
        ("paper_operations_history_gate", "paper"),
        ("production_slo_history_gate", "production"),
    ):
        thresholds = policy.get(policy_key) or {}
        failed = [row["id"] for row in summary[f"{prefix}_history_checks"] if row["passed"] is not True]
        breaches = [{
            "check_id": check_id,
            "metric": metric,
            "observed": summary["metrics"][metric],
            "policy_field": threshold,
            "maximum_allowed": thresholds.get(threshold) or 0,
        } for check_id, metric, threshold in monotonic_limits if check_id in failed]
        gates[policy_key] = {
            "history_gate_pass": summary[f"{prefix}_history_gate_pass"],
            "failed_check_ids": failed,
            "append_only_limit_breaches": breaches,
        }
    blocked = any(gate["append_only_limit_breaches"] for gate in gates.values())
    return {
        "status": (
            "IRREVERSIBLE_FAILURE_IN_CURRENT_EPOCH"
            if blocked else "NO_APPEND_ONLY_LIMIT_BREACH_IDENTIFIED"
        ),
        "gates": gates,
        "additional_healthy_samples_cannot_clear_all_history_gates": blocked,
        "epoch_transition_authorized": False,
        "production_readiness_assessed": False,
        "safest_next_action": (
            "Preserve this failed epoch and continue observation-only diagnostics. Document and remedy "
            "the causes, then obtain explicit governed approval for any prospective epoch transition; "
            "do not reset history, relax limits, or treat a healthy trailing streak as a pass."
            if blocked else
            "Continue observation-only collection and inspect every remaining gate. Absence of these "
            "monotonic limit breaches is not a forecast of passing or production approval."
        ),
        "claim_boundary": (
            "Limited to maximum gaps and cumulative unsafe-claim/execution-authority observations "
            "under unchanged policy and append-only history. Other failures may remain; neither this "
            "diagnostic nor a new epoch overrides failed evidence or authorizes live trading."
        ),
    }


def assemble_readout(
    collector: Any,
    policy: dict[str, Any],
    epoch: dict[str, Any],
    history_path: Path,
    rows: list[dict[str, Any]],
    verification: dict[str, Any],
    *,
    reference: datetime | None = None,
) -> dict[str, Any]:
    observed_at = reference or datetime.now(timezone.utc)
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("Recovery reference must be timezone-aware")
    if verification.get("chain_valid") is not True:
        return {
            "schema": "trading_recovery_window_readout_v1",
            "generated_utc": collector.iso_utc(observed_at),
            "status": "BLOCKED_HISTORY_CHAIN_INVALID",
            "epoch_id": epoch.get("epoch_id"),
            "history": verification,
            "authoritative_paper_history_gate_pass": False,
            "authoritative_production_history_gate_pass": False,
            "authoritative_history_gate_override": False,
            "execution_authorized": False,
        }

    full_summary = collector.summarize(rows, verification, policy, reference=observed_at)
    return {
        "schema": "trading_recovery_window_readout_v1",
        "generated_utc": collector.iso_utc(observed_at),
        "status": full_summary["recovery_window"]["status"],
        "epoch_id": epoch.get("epoch_id"),
        "history_path": collector.relative(history_path),
        "history_terminal_sha256": verification.get("terminal_sha256"),
        "authoritative_epoch_metrics": full_summary["metrics"],
        "authoritative_paper_history_gate_pass": full_summary["paper_history_gate_pass"],
        "authoritative_production_history_gate_pass": full_summary["production_history_gate_pass"],
        "authoritative_epoch_outlook": epoch_gate_outlook(full_summary, policy),
        "recovery_window": full_summary["recovery_window"],
        "source_hashes": {
            collector.relative(path): collector.sha256_file(path)
            for path in (Path(__file__), COLLECTOR_PATH) if path.is_file()
        },
        "authoritative_history_gate_override": False,
        "execution_authorized": False,
        "claim_status": "RECOVERY_VISIBILITY_ONLY",
        "claim_boundary": full_summary["recovery_window"]["claim_boundary"],
    }


def build_readout(collector: Any | None = None) -> dict[str, Any]:
    collector = collector or load_collector()
    policy, policy_capture = collector.capture_slo_policy()

    def blocked_policy(recheck=None):
        return {
            **collector.blocked_policy_receipt(datetime.now(timezone.utc), policy_capture, recheck=recheck),
            "schema": "trading_recovery_window_readout_v1",
            "authoritative_paper_history_gate_pass": False,
            "authoritative_production_history_gate_pass": False,
            "authoritative_history_gate_override": False,
            "history_mutated": False,
        }

    if not policy_capture["valid"]:
        return blocked_policy()
    epoch, history_path = collector.resolve_epoch(policy)

    def blocked_epoch(recheck=None):
        return {
            **collector.blocked_epoch_receipt(datetime.now(timezone.utc), epoch, recheck=recheck),
            "schema": "trading_recovery_window_readout_v1",
            "authoritative_paper_history_gate_pass": False,
            "authoritative_production_history_gate_pass": False,
            "authoritative_history_gate_override": False,
            "history_mutated": False,
        }

    if epoch.get("valid") is not True:
        return blocked_epoch()
    if datetime.now(timezone.utc) < collector.parse_utc(epoch["started_utc"]):
        result = blocked_epoch()
        result["status"] = "BLOCKED_BEFORE_EPOCH_START"
        return result

    rows, verification = collector.read_epoch_history(epoch, history_path)
    if verification.get("chain_valid") is not True:
        result = blocked_epoch()
        result.update(status="BLOCKED_HISTORY_CHAIN_INVALID", history=verification)
        return result
    result = assemble_readout(collector, policy, epoch, history_path, rows, verification)
    policy_recheck = collector.recheck_slo_policy(policy_capture)
    if policy_recheck is not None:
        return blocked_policy(policy_recheck)
    epoch_recheck = collector.recheck_epoch(epoch, policy)
    if epoch_recheck is not None:
        return blocked_epoch(epoch_recheck)
    _, history_recheck = collector.read_epoch_history(epoch, history_path)
    if not history_recheck["chain_valid"] or history_recheck["file_sha256"] != verification["file_sha256"]:
        result = blocked_epoch()
        result.update(status="BLOCKED_HISTORY_CHANGED_DURING_CAPTURE", history=history_recheck)
        return result
    result["policy_capture"] = policy_capture
    result["epoch"] = epoch
    result["history_mutated"] = False
    result.setdefault("source_hashes", {})[collector.relative(collector.POLICY_FILE)] = policy_capture["sha256"]
    result["source_hashes"][collector.relative(collector.EPOCH_FILE)] = epoch["config_sha256"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a read-only, chain-bound trailing recovery view for the paper trading SLO."
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    collector = load_collector()
    result = build_readout(collector)
    collector.atomic_write_json(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if not str(result["status"]).startswith("BLOCKED_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
