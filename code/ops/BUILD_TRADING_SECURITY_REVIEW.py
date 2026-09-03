from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
EXECUTION_CODE = ROOT / "code" / "execution"
if str(EXECUTION_CODE) not in sys.path:
    sys.path.insert(0, str(EXECUTION_CODE))

from operator_queue_lifecycle import SCHEMA as QUEUE_SCHEMA, archive_snapshot, verify_archive


RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
SECRET_AUDIT_FILE = ROOT / "out" / "ops" / "workspace_secret_value_audit_latest.json"
CODE_RISK_FILE = ROOT / "out" / "ops" / "trading_code_risk_audit_latest.json"
PAPER_HEARTBEAT_FILE = ROOT / "out" / "execution" / "paper_observation_runtime_heartbeat.json"
QUEUE_FILE = ROOT / "out" / "execution" / "live_operator_approval_queue.json"
QUEUE_ARCHIVE_FILE = ROOT / "out" / "execution" / "live_operator_approval_queue_archive.jsonl"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_security_review_latest.json"

SOURCE_FILES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_SECURITY_REVIEW.py",
    ROOT / "code" / "ops" / "BUILD_TRADING_STACK_SAFETY_AUDIT.py",
    ROOT / "code" / "execution" / "live_executor.py",
    ROOT / "code" / "execution" / "execution_orchestrator.py",
    ROOT / "code" / "execution" / "risk_kernel.py",
    ROOT / "code" / "execution" / "order_submission_journal.py",
    ROOT / "code" / "execution" / "live_action_authority.py",
    ROOT / "code" / "execution" / "live_runtime_guard.py",
    ROOT / "code" / "execution" / "daily_loss_window.py",
    ROOT / "code" / "execution" / "RUN_LIVE_COMPOUNDING_STACK.ps1",
    ROOT / "code" / "execution" / "alpaca_paper_executor.py",
    ROOT / "code" / "execution" / "paper_observation_runtime.py",
    ROOT / "code" / "execution" / "operator_queue_lifecycle.py",
    RUNTIME_FILE,
)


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
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "enabled"}
    return False


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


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


def fresh(receipt: dict[str, Any], *, reference: datetime, max_age: timedelta) -> bool:
    generated = parse_utc(receipt.get("generated_utc"))
    if generated is None:
        return False
    age = reference - generated
    return timedelta(0) <= age <= max_age


def build_review(reference: datetime | None = None) -> dict[str, Any]:
    checked_at = reference or now_utc()
    runtime = load_object(RUNTIME_FILE)
    secret_audit = load_object(SECRET_AUDIT_FILE)
    code_risk = load_object(CODE_RISK_FILE)
    heartbeat = load_object(PAPER_HEARTBEAT_FILE)
    queue = load_object(QUEUE_FILE)
    archive = verify_archive(QUEUE_ARCHIVE_FILE)

    source_hashes = {
        relative(path): sha256_file(path)
        for path in SOURCE_FILES
        if path.exists()
    }
    checks = [
        {
            "id": "critical_sources_present",
            "passed": len(source_hashes) == len(SOURCE_FILES),
            "detail": f"{len(source_hashes)}/{len(SOURCE_FILES)} hash-bound",
        },
        {
            "id": "canonical_runtime_paper_fail_closed",
            "passed": (
                str(runtime.get("mode") or runtime.get("runtime_mode") or "").lower() == "paper"
                and truthy(runtime.get("paper_enabled"))
                and not truthy(runtime.get("allow_live_orders"))
                and truthy(runtime.get("kill_switch"))
            ),
            "detail": "paper enabled; live orders disabled; kill switch engaged",
        },
        {
            "id": "secret_value_audit_clean_and_current",
            "passed": (
                secret_audit.get("schema") == "lumencore.workspace_secret_value_audit.v1"
                and secret_audit.get("mode") == "check"
                and secret_audit.get("finding_count") == 0
                and secret_audit.get("values_omitted") is True
                and fresh(secret_audit, reference=checked_at, max_age=timedelta(hours=24))
            ),
            "detail": "bounded source/config/test scan; secret values omitted",
        },
        {
            "id": "legacy_risk_inventory_guarded",
            "passed": (
                code_risk.get("posture") == "GUARDED_REVIEW"
                and not list(code_risk.get("blockers") or [])
            ),
            "detail": f"{int(code_risk.get('file_count_with_risk_signals') or 0)} legacy files remain inventoried",
        },
        {
            "id": "paper_observation_no_order_current",
            "passed": (
                heartbeat.get("status") == "PASS"
                and heartbeat.get("observation_only") is True
                and heartbeat.get("child_args") == ["--no-orders"]
                and heartbeat.get("order_submission_authorized") is False
                and heartbeat.get("execution_authorized") is False
                and fresh(heartbeat, reference=checked_at, max_age=timedelta(minutes=15))
            ),
            "detail": "fresh observation-only heartbeat invoked with --no-orders",
        },
        {
            "id": "operator_queue_disabled_and_empty",
            "passed": (
                queue.get("schema") == QUEUE_SCHEMA
                and queue.get("queue_enabled") is False
                and queue.get("queue_status") == "DISABLED"
                and int(queue.get("queue_count") or 0) == 0
                and list(queue.get("tickets") or []) == []
                and (queue.get("last_reconciliation") or {}).get("execution_authorized") is False
            ),
            "detail": "operator queue disabled with zero pending tickets",
        },
        {
            "id": "operator_archive_chain_valid",
            "passed": (
                archive.get("present") is True
                and archive.get("chain_valid") is True
                and int(archive.get("invalid_rows") or 0) == 0
                and int(archive.get("row_count") or 0) > 0
            ),
            "detail": f"{int(archive.get('row_count') or 0)} archived rows verified",
        },
    ]
    blockers = [check["id"] for check in checks if not check["passed"]]
    return {
        "generated_utc": iso_utc(checked_at),
        "schema": "trading_security_review_v1",
        "review_scope": "PAPER_CONTROL_PLANE_ONLY",
        "gate_pass": not blockers,
        "blockers": blockers,
        "checks": checks,
        "source_hashes": source_hashes,
        "operator_archive_terminal_sha256": archive.get("terminal_sha256"),
        "legacy_risk_file_count": int(code_risk.get("file_count_with_risk_signals") or 0),
        "execution_authorized": False,
        "claim_boundary": "This receipt reviews the fail-closed paper control plane only. It does not certify legacy live-capable scripts, cybersecurity compliance, alpha, profitability, limited-live eligibility, or production readiness.",
        "secret_handling": "Only aggregate counts and boolean controls are emitted. Credential values, account identifiers, and order identifiers are excluded.",
    }


def main() -> int:
    review = build_review()
    write_json(OUTPUT_FILE, review)
    print(json.dumps({
        "output": relative(OUTPUT_FILE),
        "gate_pass": review["gate_pass"],
        "blockers": review["blockers"],
        "execution_authorized": False,
    }, indent=2))
    return 0 if review["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
