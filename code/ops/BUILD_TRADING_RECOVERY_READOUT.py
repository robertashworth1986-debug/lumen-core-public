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
        "recovery_window": full_summary["recovery_window"],
        "source_hashes": {
            collector.relative(COLLECTOR_PATH): collector.sha256_file(COLLECTOR_PATH),
            collector.relative(collector.POLICY_FILE): collector.sha256_file(collector.POLICY_FILE),
            collector.relative(collector.EPOCH_FILE): collector.sha256_file(collector.EPOCH_FILE),
        },
        "authoritative_history_gate_override": False,
        "execution_authorized": False,
        "claim_status": "RECOVERY_VISIBILITY_ONLY",
        "claim_boundary": full_summary["recovery_window"]["claim_boundary"],
    }


def build_readout(collector: Any | None = None) -> dict[str, Any]:
    collector = collector or load_collector()
    policy = collector.load_object(collector.POLICY_FILE)
    epoch, history_path = collector.resolve_epoch()
    if epoch.get("valid") is not True:
        return {
            "schema": "trading_recovery_window_readout_v1",
            "generated_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": "BLOCKED_EPOCH_CONFIG_INVALID",
            "epoch": epoch,
            "authoritative_history_gate_override": False,
            "execution_authorized": False,
        }

    genesis = str(epoch.get("genesis_previous_terminal_sha256") or collector.ZERO_HASH)
    rows, verification = collector.read_history(history_path, genesis)
    return assemble_readout(collector, policy, epoch, history_path, rows, verification)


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
