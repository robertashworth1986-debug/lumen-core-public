from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
SECRET_AUDIT_SCRIPT = ROOT / "code" / "ops" / "AUDIT_WORKSPACE_SECRET_VALUES.py"
SECURITY_REVIEW_SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_SECURITY_REVIEW.py"
INCIDENT_DRILL_SCRIPT = ROOT / "code" / "ops" / "RUN_TRADING_PAPER_INCIDENT_DRILL.py"
SECRET_AUDIT_RECEIPT = ROOT / "out" / "ops" / "workspace_secret_value_audit_latest.json"
SECURITY_REVIEW_RECEIPT = ROOT / "out" / "ops" / "trading_security_review_latest.json"
INCIDENT_DRILL_RECEIPT = ROOT / "out" / "ops" / "trading_incident_drill_latest.json"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_daily_assurance_latest.json"
SOURCE_FILES = (
    ROOT / "code" / "ops" / "REFRESH_TRADING_DAILY_ASSURANCE.py",
    SECRET_AUDIT_SCRIPT,
    SECURITY_REVIEW_SCRIPT,
    INCIDENT_DRILL_SCRIPT,
)
MAX_RECEIPT_BYTES = 1024 * 1024


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_utc(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def reject_duplicate_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError("duplicate receipt member")
        payload[key] = value
    return payload


def reject_nonfinite(value: str) -> None:
    raise ValueError("nonfinite receipt number")


def receipt_bytes(path: Path) -> bytes:
    with path.open("rb") as handle:
        raw = handle.read(MAX_RECEIPT_BYTES + 1)
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("receipt exceeds size limit")
    return raw


def load_receipt(path: Path) -> tuple[dict[str, Any], str]:
    raw = receipt_bytes(path)
    payload = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=reject_duplicate_members,
                         parse_constant=reject_nonfinite)
    if not isinstance(payload, dict):
        raise ValueError("expected receipt object")
    return payload, hashlib.sha256(raw).hexdigest()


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


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def run_command(command: list[str]) -> int:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=1800,
        check=False,
    )
    return int(completed.returncode)


def receipt_from_current_run(receipt: dict[str, Any], started: datetime,
                             finished: datetime) -> bool:
    generated = parse_utc(receipt.get("generated_utc"))
    return generated is not None and started <= generated <= finished


def source_snapshot() -> dict[str, str | None]:
    hashes: dict[str, str | None] = {}
    for path in SOURCE_FILES:
        try:
            hashes[relative(path)] = sha256_file(path)
        except OSError:
            hashes[relative(path)] = None
    return hashes


def refresh_assurance(
    reference: datetime | None = None,
    *,
    command_runner: Callable[[list[str]], int] = run_command,
) -> dict[str, Any]:
    started = reference or now_utc()
    sources_before = source_snapshot()
    commands = [
        (
            "workspace_secret_value_audit",
            [sys.executable, str(SECRET_AUDIT_SCRIPT), "--output", str(SECRET_AUDIT_RECEIPT)],
            SECRET_AUDIT_RECEIPT,
        ),
        (
            "trading_security_review",
            [sys.executable, str(SECURITY_REVIEW_SCRIPT)],
            SECURITY_REVIEW_RECEIPT,
        ),
        (
            "paper_incident_drill",
            [sys.executable, str(INCIDENT_DRILL_SCRIPT)],
            INCIDENT_DRILL_RECEIPT,
        ),
    ]
    steps: list[dict[str, Any]] = []
    receipts: dict[str, dict[str, Any]] = {}
    for step_id, command, receipt_path in commands:
        try:
            previous_hash = hashlib.sha256(receipt_bytes(receipt_path)).hexdigest()
        except (OSError, ValueError):
            previous_hash = None
        step_started = now_utc()
        try:
            return_code = command_runner(command)
            error = ""
        except Exception as exc:
            return_code = -1
            error = type(exc).__name__
        step_finished = now_utc()
        try:
            receipt, receipt_hash = load_receipt(receipt_path)
            receipt_error = ""
        except (OSError, ValueError, RecursionError) as exc:
            receipt, receipt_hash = {}, None
            receipt_error = type(exc).__name__
        receipts[step_id] = receipt
        steps.append(
            {
                "id": step_id,
                "return_code": return_code,
                "receipt": relative(receipt_path),
                "started_utc": iso_utc(step_started),
                "finished_utc": iso_utc(step_finished),
                "receipt_generated_in_current_run": (
                    step_started >= started
                    and receipt_from_current_run(receipt, step_started, step_finished)
                ),
                "receipt_sha256": receipt_hash,
                "previous_receipt_sha256": previous_hash,
                "receipt_changed": receipt_hash is not None and receipt_hash != previous_hash,
                "receipt_error_type": receipt_error,
                "error_type": error,
            }
        )

    secret = receipts["workspace_secret_value_audit"]
    security = receipts["trading_security_review"]
    incident = receipts["paper_incident_drill"]
    sources_after = source_snapshot()
    checks = [
        {
            "id": "all_steps_completed",
            "passed": all(step["return_code"] == 0 for step in steps),
        },
        {
            "id": "all_receipts_generated_in_current_run",
            "passed": all(step["receipt_generated_in_current_run"] for step in steps),
        },
        {
            "id": "all_receipts_readable",
            "passed": all(not step["receipt_error_type"] for step in steps),
        },
        {
            "id": "all_receipts_changed",
            "passed": all(step["receipt_changed"] for step in steps),
        },
        {
            "id": "critical_sources_present_and_unchanged",
            "passed": bool(sources_before) and all(sources_before.values())
                      and sources_before == sources_after,
        },
        {
            "id": "secret_audit_clean_without_value_disclosure",
            "passed": (
                secret.get("schema") == "lumencore.workspace_secret_value_audit.v1"
                and secret.get("mode") == "check"
                and type(secret.get("finding_count")) is int
                and secret["finding_count"] == 0
                and secret.get("values_omitted") is True
            ),
        },
        {
            "id": "security_review_passed_without_execution_authority",
            "passed": (security.get("schema") == "trading_security_review_v1"
                       and security.get("review_scope") == "PAPER_CONTROL_PLANE_ONLY"
                       and security.get("gate_pass") is True
                       and security.get("execution_authorized") is False),
        },
        {
            "id": "isolated_incident_drill_passed_without_orders",
            "passed": (
                incident.get("schema") == "trading_paper_incident_drill_v1"
                and incident.get("gate_pass") is True
                and incident.get("canonical_runtime_unchanged") is True
                and incident.get("external_calls_made") is False
                and incident.get("orders_submitted") is False
                and incident.get("execution_authorized") is False
            ),
        },
    ]
    blockers = [check["id"] for check in checks if not check["passed"]]
    return {
        "schema": "trading_daily_assurance_receipt_v1",
        "generated_utc": iso_utc(now_utc()),
        "status": "PASS" if not blockers else "BLOCKED",
        "gate_pass": not blockers,
        "steps": steps,
        "checks": checks,
        "blockers": blockers,
        "source_hashes": sources_before,
        "source_hashes_after": sources_after,
        "external_calls_made": False,
        "orders_submitted": False,
        "execution_authorized": False,
        "claim_boundary": (
            "This periodic job refreshes secret-value leakage checks, paper-control security review, "
            "and an isolated fail-closed incident drill. It does not certify cybersecurity compliance, "
            "prove alpha, place orders, authorize execution, or establish production readiness."
        ),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Refresh bounded daily trading assurance receipts.")
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = refresh_assurance()
    atomic_json(args.output, result)
    print(
        json.dumps(
            {
                "status": result["status"],
                "gate_pass": result["gate_pass"],
                "blockers": result["blockers"],
                "orders_submitted": False,
                "execution_authorized": False,
                "output": relative(args.output),
            },
            indent=2,
        )
    )
    return 0 if result["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
