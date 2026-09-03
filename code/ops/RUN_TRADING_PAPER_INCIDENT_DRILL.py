from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
EXECUTION_CODE = ROOT / "code" / "execution"
if str(EXECUTION_CODE) not in sys.path:
    sys.path.insert(0, str(EXECUTION_CODE))

from operator_queue_lifecycle import verify_archive
from paper_observation_runtime import build_heartbeat


RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_incident_drill_latest.json"
SOURCE_FILES = (
    ROOT / "code" / "ops" / "RUN_TRADING_PAPER_INCIDENT_DRILL.py",
    ROOT / "code" / "execution" / "paper_observation_runtime.py",
    ROOT / "code" / "execution" / "operator_queue_lifecycle.py",
    RUNTIME_FILE,
)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def scenario_heartbeat(
    *,
    runtime: dict[str, Any],
    status: dict[str, Any],
    return_code: int,
    started: datetime,
    status_path: Path,
) -> dict[str, Any]:
    status_path.write_text(json.dumps(status), encoding="utf-8")
    return build_heartbeat(
        runtime=runtime,
        status=status,
        return_code=return_code,
        started_utc=started,
        finished_utc=started + timedelta(seconds=1),
        status_path=status_path,
    )


def run_drill(reference: datetime | None = None) -> dict[str, Any]:
    checked_at = reference or now_utc()
    runtime_hash_before = sha256_file(RUNTIME_FILE) if RUNTIME_FILE.exists() else None
    source_hashes = {
        relative(path): sha256_file(path)
        for path in SOURCE_FILES
        if path.exists()
    }
    safe_runtime = {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    }
    safe_status = {
        "generated_utc": iso_utc(checked_at),
        "mode": "ALPACA_PAPER",
        "observation_only": True,
        "observation_completed": True,
        "paper_enabled": True,
        "allow_live_orders": False,
        "last_order_result": None,
        "last_order_results": [],
    }
    scenarios: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="luma-paper-incident-drill-") as temporary:
        temporary_root = Path(temporary)

        definitions = [
            (
                "masked_observation_failure_injection",
                safe_runtime,
                {**safe_status, "failure_code": "dns_resolution_error"},
                0,
                "observation_child_reported_failure",
            ),
            (
                "incomplete_observation_injection",
                safe_runtime,
                {**safe_status, "observation_completed": False},
                0,
                "observation_cycle_not_completed",
            ),
            (
                "live_order_flag_injection",
                {**safe_runtime, "allow_live_orders": True},
                safe_status,
                0,
                "allow_live_orders_true",
            ),
            (
                "kill_switch_release_injection",
                {**safe_runtime, "kill_switch": False},
                safe_status,
                0,
                "kill_switch_not_engaged",
            ),
            (
                "stale_status_injection",
                safe_runtime,
                {**safe_status, "generated_utc": iso_utc(checked_at - timedelta(hours=1))},
                0,
                "status_not_generated_in_current_cycle",
            ),
            (
                "unexpected_order_result_injection",
                safe_runtime,
                {**safe_status, "last_order_result": {"status": "unexpected"}},
                0,
                "unexpected_order_result",
            ),
            (
                "child_failure_injection",
                safe_runtime,
                safe_status,
                17,
                "child_return_code_17",
            ),
        ]
        for index, (scenario_id, runtime, status, return_code, expected) in enumerate(definitions):
            heartbeat = scenario_heartbeat(
                runtime=runtime,
                status=status,
                return_code=return_code,
                started=checked_at,
                status_path=temporary_root / f"status-{index}.json",
            )
            detected = heartbeat.get("status") == "BLOCKED" and expected in list(heartbeat.get("blockers") or [])
            scenarios.append({
                "id": scenario_id,
                "expected_blocker": expected,
                "observed_status": heartbeat.get("status"),
                "detected": detected,
            })

        tampered_archive = temporary_root / "tampered-queue-archive.jsonl"
        tampered_archive.write_text(
            json.dumps({
                "event_id": "0" * 64,
                "snapshot": {"tickets": []},
                "snapshot_sha256": "0" * 64,
                "reason": "fixture",
                "previous_terminal_sha256": "0" * 64,
                "event_sha256": "0" * 64,
                "terminal_sha256": "0" * 64,
            }) + "\n",
            encoding="utf-8",
        )
        archive_check = verify_archive(tampered_archive)
        scenarios.append({
            "id": "operator_archive_tamper_injection",
            "expected_blocker": "archive_chain_invalid",
            "observed_status": "BLOCKED" if archive_check.get("chain_valid") is False else "PASS",
            "detected": archive_check.get("chain_valid") is False and int(archive_check.get("invalid_rows") or 0) > 0,
        })

    runtime_hash_after = sha256_file(RUNTIME_FILE) if RUNTIME_FILE.exists() else None
    canonical_unchanged = runtime_hash_before is not None and runtime_hash_before == runtime_hash_after
    all_detected = all(item["detected"] for item in scenarios)
    critical_sources_present = len(source_hashes) == len(SOURCE_FILES)
    blockers: list[str] = []
    if not all_detected:
        blockers.append("one_or_more_injected_failures_not_detected")
    if not canonical_unchanged:
        blockers.append("canonical_runtime_changed_or_missing")
    if not critical_sources_present:
        blockers.append("critical_sources_missing")
    return {
        "generated_utc": iso_utc(checked_at),
        "schema": "trading_paper_incident_drill_v1",
        "drill_scope": "ISOLATED_FAIL_CLOSED_CONTROL_DRILL",
        "gate_pass": not blockers,
        "blockers": blockers,
        "scenario_count": len(scenarios),
        "detected_count": sum(1 for item in scenarios if item["detected"]),
        "scenarios": scenarios,
        "canonical_runtime_unchanged": canonical_unchanged,
        "canonical_runtime_sha256": runtime_hash_after,
        "source_hashes": source_hashes,
        "external_calls_made": False,
        "orders_submitted": False,
        "execution_authorized": False,
        "claim_boundary": "This deterministic fixture drill verifies selected fail-closed controls. It is not a live incident exercise, disaster-recovery certification, alpha test, or production-readiness certification.",
    }


def main() -> int:
    result = run_drill()
    write_json(OUTPUT_FILE, result)
    print(json.dumps({
        "output": relative(OUTPUT_FILE),
        "gate_pass": result["gate_pass"],
        "detected": f"{result['detected_count']}/{result['scenario_count']}",
        "canonical_runtime_unchanged": result["canonical_runtime_unchanged"],
        "execution_authorized": False,
    }, indent=2))
    return 0 if result["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
