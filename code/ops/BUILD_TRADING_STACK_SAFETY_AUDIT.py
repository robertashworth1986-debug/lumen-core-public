from __future__ import annotations

import ast
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
EXECUTION_CODE = ROOT / "code" / "execution"
if str(EXECUTION_CODE) not in sys.path:
    sys.path.insert(0, str(EXECUTION_CODE))

from operator_queue_lifecycle import SCHEMA as OPERATOR_QUEUE_SCHEMA, verify_archive
from daily_loss_window import read_daily_loss_window
from audit_chain import verify_chain as verify_execution_audit_chain

CONFIG = ROOT / "config"
OUT_EXEC = ROOT / "out" / "execution"
OUT_OPS = ROOT / "out" / "ops"
DOCS = ROOT / "docs"

RUNTIME_FILE = CONFIG / "runtime_control.json"
LEGACY_RUNTIME_FILE = ROOT / "code" / "execution" / "runtime_control.json"
ACCOUNT_RUNTIME_FILES = [
    CONFIG / "accounts" / "ALPACA_PRIMARY" / "runtime_control.json",
    CONFIG / "accounts" / "KRAKEN_PRIMARY" / "runtime_control.json",
]
CONTROL_FLAG_FILES = [
    ROOT / "control_flags.json",
    ROOT / "out" / "control_flags.json",
]
MULTI_ACCOUNT_POLICY_FILE = CONFIG / "multi_account_policy.json"
LIVE_MARKER_FILES = [
    ROOT / "control" / "LIVE.flag",
    CONFIG / "live_arm.confirm",
    CONFIG / "multi_live_arm.confirm",
    CONFIG / "lightning_live_arm.confirm",
]
PAPER_LEDGER_FILE = ROOT / "out" / "paper_trade_ledger.jsonl"
REAL_PAPER_LEDGER_FILE = ROOT / "out" / "paper_trade_real_api_ledger.jsonl"
PAPER_CANONICAL_LEDGER_FILE = OUT_EXEC / "paper_trade_ledger_canonical.jsonl"
REAL_PAPER_CANONICAL_LEDGER_FILE = OUT_EXEC / "paper_trade_real_api_ledger_canonical.jsonl"
PAPER_RECONCILIATION_FILE = OUT_EXEC / "paper_ledger_reconciliation.json"
PAPER_STATE_FILE = ROOT / "out" / "paper_trade_state.json"
STATE_WRITER_SCAN_ROOTS = [
    ROOT / "code",
    ROOT / "code" / "execution",
    ROOT / "code" / "ops",
]
EXEC_HEARTBEAT = OUT_EXEC / "live_executor_heartbeat.json"
AUTOFIRE_HEARTBEAT = OUT_EXEC / "approval_autofire_heartbeat.json"
GROWTH_STATUS = OUT_EXEC / "vps_growth_controller_status.json"
QUEUE_FILE = OUT_EXEC / "live_operator_approval_queue.json"
QUEUE_ARCHIVE_FILE = OUT_EXEC / "live_operator_approval_queue_archive.jsonl"
PAPER_OBSERVATION_HEARTBEAT = OUT_EXEC / "paper_observation_runtime_heartbeat.json"
CLAIM_WATCHDOG_FILE = ROOT / "out" / "runtime" / "public_portal_claim_safety_watchdog.json"
CODE_RISK_AUDIT_FILE = OUT_OPS / "trading_code_risk_audit_latest.json"
FREQUENCY_REVIEW_FILE = OUT_OPS / "frequency_cluster_reviewer_decision_latest.json"
REPRODUCIBILITY_RECEIPT_FILE = ROOT / "out" / "reproducibility" / "reviewer_capsule_latest" / "reviewer_reproducibility_receipt.json"
REPRODUCTION_KIT_RECEIPT_FILE = ROOT / "out" / "frequency_cluster_truth_gauntlet" / "reproduction_kit_receipt.json"
INDEPENDENT_KIT_DIR = ROOT / "out" / "frequency_cluster_truth_gauntlet" / "independent_reproduction_v1_3_20260819"
INDEPENDENT_ATTESTATION_FILE = INDEPENDENT_KIT_DIR / "signed_reviewer_attestation.json"
REVIEW_RETURN_RECEIPT_FILE = INDEPENDENT_KIT_DIR / "reviewer_return_verification.json"
EXTERNAL_VALIDATION_FILE = OUT_OPS / "external_validation_500_sprint_latest.json"
REVIEWER_FRONT_DOOR_FILE = OUT_OPS / "current_reviewer_front_door_latest.json"
ROLLING_PERFORMANCE_FILE = ROOT / "out" / "rolling_performance.json"
PROSPECTIVE_ALPHA_RECEIPT_FILE = OUT_OPS / "trading_prospective_after_cost_alpha_latest.json"
PROSPECTIVE_ALPHA_POLICY_FILE = CONFIG / "trading_prospective_after_cost_policy_v1.json"
PROSPECTIVE_ALPHA_PROTOCOL_FILE = CONFIG / "trading_prospective_after_cost_protocol_v1.json"
SECURITY_REVIEW_FILE = OUT_OPS / "trading_security_review_latest.json"
INCIDENT_DRILL_FILE = OUT_OPS / "trading_incident_drill_latest.json"
PRODUCTION_SLO_FILE = OUT_OPS / "trading_production_slo_latest.json"
PRODUCTION_SLO_EPOCH_FILE = ROOT / "config" / "trading_production_slo_epoch_v1.json"
CONTROL_PLANE_MONITOR_FILE = OUT_OPS / "trading_control_plane_monitor_verification_latest.json"
OPERATIONAL_REVIEW_KIT_FILE = OUT_OPS / "trading_operational_review_kit_latest.json"
EXECUTION_AUDIT_CHAIN_PATHS = (
    "out/execution/execution_audit_chain.jsonl",
    "out/execution/live_execution_audit_chain.jsonl",
    "out/execution/alpaca_orchestrator_audit_chain.jsonl",
)

SECURITY_REVIEW_REQUIRED_SOURCES = (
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
INCIDENT_DRILL_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "RUN_TRADING_PAPER_INCIDENT_DRILL.py",
    ROOT / "code" / "execution" / "paper_observation_runtime.py",
    ROOT / "code" / "execution" / "operator_queue_lifecycle.py",
    RUNTIME_FILE,
)
PRODUCTION_SLO_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py",
    ROOT / "config" / "trading_production_slo_policy_v1.json",
    PRODUCTION_SLO_EPOCH_FILE,
)
CONTROL_PLANE_MONITOR_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "VERIFY_TRADING_CONTROL_PLANE_MONITORS.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py",
    ROOT / "code" / "ops" / "INSTALL_TRADING_CONTROL_PLANE_MONITORS.ps1",
    ROOT / "config" / "trading_control_plane_monitor_policy_v1.json",
)
OPERATIONAL_REVIEW_KIT_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_OPERATIONAL_REVIEW_KIT.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_OPERATIONAL_REVIEW_RETURN.py",
    ROOT / "config" / "trading_operational_review_policy_v1.json",
    PRODUCTION_SLO_EPOCH_FILE,
)
PROSPECTIVE_ALPHA_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py",
    ROOT / "code" / "ops" / "BUILD_PAPER_LEDGER_RECONCILIATION.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_SETTLEMENT_REVIEW.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py",
    PROSPECTIVE_ALPHA_POLICY_FILE,
    PROSPECTIVE_ALPHA_PROTOCOL_FILE,
    CONFIG / "trading_independent_evaluator_acceptance_template_v1.json",
)

JSON_OUT = OUT_OPS / "trading_stack_safety_audit_latest.json"
MD_OUT = DOCS / "TRADING_STACK_SAFETY_AUDIT_2026-06-19.md"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"_load_error": str(exc), "_path": str(path)}
    return default


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def receipt_binding_status(
    receipt: dict[str, Any],
    required_sources: tuple[Path, ...],
    *,
    max_age_hours: float = 24.0,
) -> tuple[bool, str]:
    generated = parse_dt(receipt.get("generated_utc"))
    if generated is None:
        return False, "receipt timestamp missing or invalid"
    age_hours = (now_utc() - generated).total_seconds() / 3600.0
    if age_hours < -0.1 or age_hours > max_age_hours:
        return False, f"receipt age {age_hours:.2f}h outside allowed window"
    source_hashes = receipt.get("source_hashes")
    if not isinstance(source_hashes, dict):
        return False, "source hash binding missing"
    for path in required_sources:
        key = rel(path)
        if not path.exists():
            return False, f"required source missing: {key}"
        if str(source_hashes.get(key) or "") != sha256_file(path):
            return False, f"source hash mismatch: {key}"
    return True, f"fresh and hash-bound across {len(required_sources)} required sources"


def prospective_alpha_gate_status(receipt: dict[str, Any]) -> tuple[bool, bool, str]:
    current, detail = receipt_binding_status(
        receipt,
        PROSPECTIVE_ALPHA_REQUIRED_SOURCES,
        max_age_hours=24.0,
    )
    passed = bool(
        current
        and receipt.get("schema") == "trading_prospective_after_cost_alpha_receipt_v1"
        and receipt.get("protocol_frozen") is True
        and receipt.get("evaluation_complete") is True
        and receipt.get("gate_pass") is True
        and receipt.get("after_cost") is True
        and receipt.get("prospective") is True
        and receipt.get("input_processing_valid") is True
        and isinstance(receipt.get("independent_evaluator_validation"), dict)
        and receipt["independent_evaluator_validation"].get("gate_pass") is True
        and isinstance(receipt.get("canonical_ledger_verification"), dict)
        and receipt["canonical_ledger_verification"].get("schema") == "paper_canonical_ledger_verification_v1"
        and receipt["canonical_ledger_verification"].get("gate_pass") is True
        and isinstance(receipt.get("completed_settlement_review"), dict)
        and receipt["completed_settlement_review"].get("schema") == "trading_settlement_review_verification_v1"
        and receipt["completed_settlement_review"].get("status") == "COMPLETED_SETTLEMENT_REVIEW_ARTIFACTS_BOUND"
        and receipt["completed_settlement_review"].get("gate_pass") is True
        and receipt.get("execution_authorized") is False
        and receipt.get("capital_movement_allowed") is False
        and receipt.get("public_performance_claim_allowed") is False
    )
    return passed, current, detail


def parse_dt(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def age_minutes(value: Any) -> float | None:
    dt = parse_dt(value)
    if dt is None:
        return None
    return round(max((now_utc() - dt).total_seconds() / 60.0, 0.0), 3)


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "live", "enabled"}
    return False


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def runtime_summary(path: Path) -> dict[str, Any]:
    payload = load_json(path, {})
    return {
        "path": rel(path),
        "present": path.exists(),
        "mode": str(payload.get("mode") or payload.get("runtime_mode") or "").strip().lower(),
        "allow_live_orders": truthy(payload.get("allow_live_orders")),
        "paper_enabled": truthy(payload.get("paper_enabled")),
        "kill_switch": truthy(payload.get("kill_switch")),
        "force_live_mode": truthy(payload.get("force_live_mode")),
        "strict_live_only": truthy(payload.get("strict_live_only")),
        "x1000_auto_enabled": truthy(payload.get("x1000_auto_enabled")),
        "x1000_auto_apply": truthy(payload.get("x1000_auto_apply")),
        "load_error": str(payload.get("_load_error") or ""),
    }


def control_flag_summary(path: Path) -> dict[str, Any]:
    payload = load_json(path, {})
    return {
        "path": rel(path),
        "present": path.exists(),
        "live_enabled": truthy(payload.get("live_enabled")),
        "runtime_mode": str(payload.get("runtime_mode") or payload.get("mode") or "").strip().lower(),
        "kill_switch": truthy(payload.get("kill_switch")),
        "load_error": str(payload.get("_load_error") or ""),
    }


def marker_summary(path: Path) -> dict[str, Any]:
    present = path.exists() and path.is_file()
    size = path.stat().st_size if present else 0
    return {
        "path": rel(path),
        "present": present,
        "nonempty": bool(size),
        "bytes": size,
        "content_disclosed": False,
    }


def _expr_contains_filename(node: ast.AST | None, filename: str) -> bool:
    if node is None:
        return False
    return any(isinstance(child, ast.Constant) and child.value == filename for child in ast.walk(node))


def _assigned_names(node: ast.Assign | ast.AnnAssign) -> set[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return {target.id for target in targets if isinstance(target, ast.Name)}


def discover_python_path_writers(filename: str) -> list[str]:
    """Find source files that write a named path without importing discovered code."""
    writer_functions = {"write_json", "save_json", "atomic_write_json", "write_text", "write_bytes"}
    writers: set[str] = set()
    for scan_root in STATE_WRITER_SCAN_ROOTS:
        if not scan_root.exists():
            continue
        for path in scan_root.glob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, SyntaxError):
                continue
            aliases: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and _expr_contains_filename(
                    node.value, filename
                ):
                    aliases.update(_assigned_names(node))
            if not aliases:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Attribute):
                    if (
                        isinstance(node.func.value, ast.Name)
                        and node.func.value.id in aliases
                        and node.func.attr in {"write_text", "write_bytes"}
                    ):
                        writers.add(rel(path))
                        break
                    function_name = node.func.attr
                elif isinstance(node.func, ast.Name):
                    function_name = node.func.id
                else:
                    function_name = ""
                if function_name not in writer_functions:
                    continue
                if node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in aliases:
                    writers.add(rel(path))
                    break
    return sorted(writers)


def jsonl_integrity(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "path": rel(path),
        "present": path.exists(),
        "is_symlink": path.is_symlink(),
        "external_target": False,
        "target_basename": "",
        "bytes": 0,
        "modified_utc": "",
        "modified_age_min": None,
        "changed_during_scan": False,
        "total_rows": 0,
        "valid_json_rows": 0,
        "invalid_json_rows": 0,
        "fill_rows": 0,
        "unique_fill_ids": 0,
        "duplicate_fill_rows": 0,
        "duplicate_fill_ratio": 0.0,
        "missing_fill_id_rows": 0,
        "snapshot_rows": 0,
        "max_snapshot_trade_count": 0,
        "latest_timestamp": "",
        "modes": [],
        "sources": [],
    }
    if not path.exists():
        return result

    before = path.stat()
    result["bytes"] = before.st_size
    modified = datetime.fromtimestamp(before.st_mtime, timezone.utc)
    result["modified_utc"] = modified.isoformat()
    result["modified_age_min"] = round(max((now_utc() - modified).total_seconds() / 60.0, 0.0), 3)
    if path.is_symlink():
        try:
            result["target_basename"] = path.readlink().name
            resolved = path.resolve(strict=False)
            try:
                resolved.relative_to(ROOT.resolve())
            except ValueError:
                result["external_target"] = True
        except OSError:
            pass

    fill_ids: set[str] = set()
    modes: set[str] = set()
    sources: set[str] = set()
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            result["total_rows"] += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                result["invalid_json_rows"] += 1
                continue
            if not isinstance(row, dict):
                result["invalid_json_rows"] += 1
                continue
            result["valid_json_rows"] += 1
            event_type = str(row.get("event_type") or "").strip().lower()
            mode = str(row.get("mode") or "").strip()
            source = str(row.get("source") or "").strip()
            timestamp = str(row.get("timestamp") or row.get("timestamp_utc") or "").strip()
            if mode:
                modes.add(mode)
            if source:
                sources.add(source)
            if timestamp and timestamp > result["latest_timestamp"]:
                result["latest_timestamp"] = timestamp
            if event_type == "account_snapshot":
                result["snapshot_rows"] += 1
                result["max_snapshot_trade_count"] = max(
                    result["max_snapshot_trade_count"], int(safe_float(row.get("trade_count"), 0.0))
                )
            if row.get("fill_id") is not None or event_type.endswith("fill"):
                result["fill_rows"] += 1
                fill_id = str(row.get("fill_id") or "").strip()
                if fill_id:
                    fill_ids.add(fill_id)
                else:
                    result["missing_fill_id_rows"] += 1

    after = path.stat()
    result["changed_during_scan"] = before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns
    result["unique_fill_ids"] = len(fill_ids)
    result["duplicate_fill_rows"] = max(result["fill_rows"] - len(fill_ids) - result["missing_fill_id_rows"], 0)
    result["duplicate_fill_ratio"] = round(
        result["duplicate_fill_rows"] / result["fill_rows"], 6
    ) if result["fill_rows"] else 0.0
    result["modes"] = sorted(modes)[:12]
    result["sources"] = sorted(sources)[:12]
    return result


def reconciliation_summary(
    raw_ledgers: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    receipt = load_json(PAPER_RECONCILIATION_FILE, {})
    receipt_ledgers = receipt.get("ledgers") if isinstance(receipt.get("ledgers"), dict) else {}
    definitions = {
        "paper_ledger": (PAPER_LEDGER_FILE, PAPER_CANONICAL_LEDGER_FILE),
        "real_api_ledger": (REAL_PAPER_LEDGER_FILE, REAL_PAPER_CANONICAL_LEDGER_FILE),
    }
    result: dict[str, Any] = {
        "path": rel(PAPER_RECONCILIATION_FILE),
        "present": PAPER_RECONCILIATION_FILE.exists(),
        "schema": receipt.get("schema"),
        "policy_version": receipt.get("policy_version"),
        "status": receipt.get("status"),
        "raw_evidence_preserved": receipt.get("raw_evidence_preserved") is True,
        "ledgers": {},
        "current": False,
    }
    all_current = bool(
        result["present"]
        and result["schema"] == "paper_ledger_reconciliation_v1"
        and result["policy_version"] == "strict_fill_identity_v2"
        and result["status"] == "PASS"
        and result["raw_evidence_preserved"]
    )
    for key, (source, canonical) in definitions.items():
        receipt_row = receipt_ledgers.get(key) if isinstance(receipt_ledgers.get(key), dict) else {}
        canonical_integrity = jsonl_integrity(canonical)
        source_integrity = raw_ledgers[key]
        reasons: list[str] = []
        if receipt.get("policy_version") != "strict_fill_identity_v2":
            reasons.append("reconciliation_policy_not_current")
        if receipt_row.get("policy_version") != "strict_fill_identity_v2":
            reasons.append("receipt_row_policy_not_current")
        if receipt_row.get("canonical_published") is not True:
            reasons.append("canonical_not_published")
        for count_key in ("source_conflicting_fill_rows", "source_invalid_rows", "source_missing_fill_id_rows"):
            count = receipt_row.get(count_key)
            if type(count) is not int or count != 0:
                reasons.append(count_key + "_not_zero")
        if (not receipt_row.get("consumed_source_sha256")
                or receipt_row.get("consumed_source_sha256") != receipt_row.get("source_sha256")):
            reasons.append("consumed_source_hash_mismatch")
        source_sha256 = ""
        canonical_sha256 = ""
        if not source.exists():
            reasons.append("source_missing")
        else:
            source_sha256 = sha256_file(source)
            if source_sha256 != str(receipt_row.get("source_sha256") or ""):
                reasons.append("source_hash_mismatch")
        if not canonical.exists():
            reasons.append("canonical_missing")
        else:
            canonical_sha256 = sha256_file(canonical)
            if canonical_sha256 != str(receipt_row.get("canonical_sha256") or ""):
                reasons.append("canonical_hash_mismatch")
        if receipt_row.get("status") != "PASS":
            reasons.append("receipt_row_not_pass")
        if canonical_integrity["invalid_json_rows"]:
            reasons.append("canonical_invalid_json")
        if canonical_integrity["missing_fill_id_rows"]:
            reasons.append("canonical_missing_fill_id")
        if canonical_integrity["duplicate_fill_rows"]:
            reasons.append("canonical_duplicate_fill_id")
        if canonical_integrity["unique_fill_ids"] != source_integrity["unique_fill_ids"]:
            reasons.append("canonical_unique_fill_count_mismatch")
        current = not reasons
        all_current = all_current and current
        result["ledgers"][key] = {
            "current": current,
            "reasons": reasons,
            "source_sha256": source_sha256,
            "canonical_path": rel(canonical),
            "canonical_sha256": canonical_sha256,
            "canonical_rows": canonical_integrity["total_rows"],
            "canonical_fill_rows": canonical_integrity["fill_rows"],
            "canonical_unique_fill_ids": canonical_integrity["unique_fill_ids"],
            "canonical_duplicate_fill_rows": canonical_integrity["duplicate_fill_rows"],
        }
    result["current"] = all_current
    return result


def add_blocker(blockers: list[str], condition: bool, message: str) -> None:
    if condition and message not in blockers:
        blockers.append(message)


def is_sha256(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)


def readiness_stage(stage_id: str, requirements: list[tuple[str, bool, str]]) -> dict[str, Any]:
    rows = [
        {"id": requirement_id, "passed": bool(passed), "evidence": evidence}
        for requirement_id, passed, evidence in requirements
    ]
    blockers = [row["id"] for row in rows if not row["passed"]]
    return {
        "stage": stage_id,
        "passed": not blockers,
        "requirements": rows,
        "blockers": blockers,
    }


def build_audit() -> dict[str, Any]:
    execution_chain_checks = {
        path: verify_execution_audit_chain(ROOT / path) for path in EXECUTION_AUDIT_CHAIN_PATHS
    }
    runtime = load_json(RUNTIME_FILE, {})
    daily_window_path = RUNTIME_FILE.parent.parent / "out" / "execution" / "live_daily_loss_window.json"
    daily_accounting = read_daily_loss_window(
        daily_window_path, account_scope=runtime.get("accounting_account_scope"),
    )
    executor = load_json(EXEC_HEARTBEAT, {})
    autofire = load_json(AUTOFIRE_HEARTBEAT, {})
    growth = load_json(GROWTH_STATUS, {})
    queue = load_json(QUEUE_FILE, {})
    queue_archive = verify_archive(QUEUE_ARCHIVE_FILE)
    paper_observation = load_json(PAPER_OBSERVATION_HEARTBEAT, {})
    paper_state = load_json(PAPER_STATE_FILE, {})
    claim_watchdog = load_json(CLAIM_WATCHDOG_FILE, {})
    code_risk = load_json(CODE_RISK_AUDIT_FILE, {})
    frequency_review = load_json(FREQUENCY_REVIEW_FILE, {})
    reproducibility = load_json(REPRODUCIBILITY_RECEIPT_FILE, {})
    reproduction_kit = load_json(REPRODUCTION_KIT_RECEIPT_FILE, {})
    independent_attestation = load_json(INDEPENDENT_ATTESTATION_FILE, {})
    review_return = load_json(REVIEW_RETURN_RECEIPT_FILE, {})
    external_validation = load_json(EXTERNAL_VALIDATION_FILE, {})
    reviewer_front_door = load_json(REVIEWER_FRONT_DOOR_FILE, {})
    rolling_performance = load_json(ROLLING_PERFORMANCE_FILE, {})
    prospective_alpha = load_json(PROSPECTIVE_ALPHA_RECEIPT_FILE, {})
    security_review = load_json(SECURITY_REVIEW_FILE, {})
    incident_drill = load_json(INCIDENT_DRILL_FILE, {})
    production_slo = load_json(PRODUCTION_SLO_FILE, {})
    control_plane_monitor = load_json(CONTROL_PLANE_MONITOR_FILE, {})
    operational_review_kit = load_json(OPERATIONAL_REVIEW_KIT_FILE, {})
    security_review_current, security_review_detail = receipt_binding_status(
        security_review,
        SECURITY_REVIEW_REQUIRED_SOURCES,
    )
    incident_drill_current, incident_drill_detail = receipt_binding_status(
        incident_drill,
        INCIDENT_DRILL_REQUIRED_SOURCES,
    )
    production_slo_current, production_slo_detail = receipt_binding_status(
        production_slo,
        PRODUCTION_SLO_REQUIRED_SOURCES,
        max_age_hours=0.25,
    )
    control_plane_monitor_current, control_plane_monitor_detail = receipt_binding_status(
        control_plane_monitor,
        CONTROL_PLANE_MONITOR_REQUIRED_SOURCES,
        max_age_hours=24.0,
    )
    operational_review_kit_current, operational_review_kit_detail = receipt_binding_status(
        operational_review_kit,
        OPERATIONAL_REVIEW_KIT_REQUIRED_SOURCES,
        max_age_hours=24.0,
    )
    prospective_alpha_passed, prospective_alpha_current, prospective_alpha_detail = (
        prospective_alpha_gate_status(prospective_alpha)
    )

    canonical_runtime = runtime_summary(RUNTIME_FILE)
    legacy_runtime = runtime_summary(LEGACY_RUNTIME_FILE)
    account_runtimes = [runtime_summary(path) for path in ACCOUNT_RUNTIME_FILES]
    control_flags = [control_flag_summary(path) for path in CONTROL_FLAG_FILES]
    multi_account_policy = load_json(MULTI_ACCOUNT_POLICY_FILE, {})
    live_markers = [marker_summary(path) for path in LIVE_MARKER_FILES]
    paper_ledger = jsonl_integrity(PAPER_LEDGER_FILE)
    real_paper_ledger = jsonl_integrity(REAL_PAPER_LEDGER_FILE)
    reconciliation = reconciliation_summary(
        {"paper_ledger": paper_ledger, "real_api_ledger": real_paper_ledger}
    )
    paper_state_writers = discover_python_path_writers("paper_trade_state.json")

    runtime_mode = str(runtime.get("mode") or runtime.get("runtime_mode") or "").strip().lower()
    allow_live_orders = truthy(runtime.get("allow_live_orders"))
    paper_enabled = truthy(runtime.get("paper_enabled"))
    kill_switch = truthy(runtime.get("kill_switch"))
    executor_age_min = age_minutes(executor.get("timestamp_utc") or executor.get("timestamp") or executor.get("generated_utc"))
    autofire_age_min = age_minutes(autofire.get("generated_utc") or autofire.get("timestamp_utc"))
    paper_observation_age_min = age_minutes(
        paper_observation.get("generated_utc") or paper_observation.get("timestamp_utc")
    )
    paper_state_age_min = age_minutes(paper_state.get("generated_utc"))
    claim_watchdog_age_min = age_minutes(claim_watchdog.get("checked_utc"))
    growth_guard = growth.get("guard") if isinstance(growth.get("guard"), dict) else {}
    growth_summary = growth.get("summary") if isinstance(growth.get("summary"), dict) else {}

    queue_tickets = queue.get("tickets") if isinstance(queue.get("tickets"), list) else []
    pending_operator_tickets = [
        row for row in queue_tickets
        if str(row.get("decision_state") or row.get("approval_state") or "").upper().startswith("PENDING")
    ]
    queue_reconciliation = (
        queue.get("last_reconciliation")
        if isinstance(queue.get("last_reconciliation"), dict)
        else {}
    )
    queue_count_matches = int(safe_float(queue.get("queue_count"), -1.0)) == len(queue_tickets)
    queue_disabled_reconciled = bool(
        queue.get("schema") == OPERATOR_QUEUE_SCHEMA
        and queue.get("queue_enabled") is False
        and str(queue.get("queue_status") or "").upper() == "DISABLED"
        and queue_count_matches
        and not queue_tickets
        and queue_reconciliation.get("execution_authorized") is False
        and queue_archive.get("chain_valid") is True
    )

    safety_blockers: list[str] = []
    operational_readiness_blockers: list[str] = []
    legacy_live_runtime_blockers: list[str] = []
    warnings: list[str] = []

    add_blocker(safety_blockers, runtime_mode != "paper", f"runtime mode is not paper: {runtime_mode or 'missing'}")
    add_blocker(safety_blockers, allow_live_orders, "allow_live_orders is true")
    add_blocker(safety_blockers, not paper_enabled, "paper_enabled is false")
    add_blocker(safety_blockers, bool(canonical_runtime["load_error"]), "canonical runtime control is unreadable")
    for row in account_runtimes:
        add_blocker(safety_blockers, not row["present"], f"account runtime is missing: {row['path']}")
        add_blocker(
            safety_blockers,
            row["present"] and (row["mode"] != "paper" or row["allow_live_orders"] or not row["paper_enabled"]),
            f"account runtime is not paper-only: {row['path']}",
        )
    add_blocker(
        safety_blockers,
        legacy_runtime["present"]
        and (legacy_runtime["mode"] == "live" or legacy_runtime["allow_live_orders"] or legacy_runtime["force_live_mode"]),
        f"legacy runtime contradicts canonical paper authority: {legacy_runtime['path']}",
    )
    for row in control_flags:
        add_blocker(
            safety_blockers,
            row["present"] and (row["live_enabled"] or row["runtime_mode"] == "live"),
            f"control flag contradicts canonical paper authority: {row['path']}",
        )
    add_blocker(
        safety_blockers,
        MULTI_ACCOUNT_POLICY_FILE.exists()
        and (
            truthy(multi_account_policy.get("allow_live"))
            or str(multi_account_policy.get("default_mode") or "").strip().lower() == "live"
        ),
        f"multi-account policy permits live execution: {rel(MULTI_ACCOUNT_POLICY_FILE)}",
    )
    for row in live_markers:
        add_blocker(
            safety_blockers,
            row["nonempty"] and row["path"].endswith(".confirm"),
            f"stale live-arm marker requires removal or reconciliation: {row['path']}",
        )
    add_blocker(
        legacy_live_runtime_blockers,
        executor_age_min is None or executor_age_min > 20.0,
        f"executor heartbeat stale or missing: {executor_age_min}",
    )
    add_blocker(
        legacy_live_runtime_blockers,
        autofire_age_min is None or autofire_age_min > 20.0,
        f"autofire heartbeat stale or missing: {autofire_age_min}",
    )
    add_blocker(
        legacy_live_runtime_blockers,
        not bool(growth_guard.get("heartbeat_ok", False)),
        "growth controller heartbeat check is not ok",
    )
    add_blocker(safety_blockers, str(growth.get("mode") or "").upper() != "SAFE_DRY_RUN", "growth controller is not in SAFE_DRY_RUN")
    add_blocker(safety_blockers, int(growth_summary.get("auto_fired_count") or 0) != 0, "auto-fired orders were detected")
    add_blocker(safety_blockers, len(paper_state_writers) != 1, f"paper state has {len(paper_state_writers)} write-capable implementations")
    paper_observation_ready = bool(
        paper_observation.get("status") == "PASS"
        and paper_observation.get("observation_only") is True
        and paper_observation.get("child_args") == ["--no-orders"]
        and paper_observation.get("order_submission_authorized") is False
        and paper_observation.get("execution_authorized") is False
        and paper_observation_age_min is not None
        and paper_observation_age_min <= 20.0
    )
    symbol_universe_ready = bool(
        paper_state_age_min is not None
        and paper_state_age_min <= 20.0
        and paper_state.get("symbol_universe_gate_pass") is True
        and int(safe_float(paper_state.get("provider_symbol_count"), 0.0)) > 0
        and int(safe_float(paper_state.get("symbol_count"), 0.0)) > 0
        and "alpaca_active_assets" in str(paper_state.get("symbols_source") or "")
        and is_sha256(paper_state.get("provider_symbols_sha256"))
        and is_sha256(paper_state.get("symbol_universe_rejected_sha256"))
    )
    add_blocker(
        operational_readiness_blockers,
        not paper_observation_ready,
        f"paper observation heartbeat stale, blocked, or missing: {paper_observation_age_min}",
    )
    add_blocker(
        operational_readiness_blockers,
        not symbol_universe_ready,
        f"provider-backed symbol universe stale, blocked, or missing: {paper_state_age_min}",
    )
    for ledger_key, ledger in (
        ("paper_ledger", paper_ledger),
        ("real_api_ledger", real_paper_ledger),
    ):
        add_blocker(safety_blockers, not ledger["present"], f"paper evidence ledger is missing: {ledger['path']}")
        add_blocker(
            safety_blockers,
            ledger["invalid_json_rows"] > 0,
            f"paper evidence ledger has invalid JSON rows: {ledger['path']}",
        )
        add_blocker(
            safety_blockers,
            ledger["duplicate_fill_rows"] > 0
            and not bool(reconciliation["ledgers"].get(ledger_key, {}).get("current", False)),
            f"paper evidence ledger has unreconciled duplicate fill identities: {ledger['path']}",
        )
        add_blocker(
            safety_blockers,
            ledger["missing_fill_id_rows"] > 0,
            f"paper evidence ledger has fill rows without fill_id: {ledger['path']}",
        )
    add_blocker(
        safety_blockers,
        real_paper_ledger["unique_fill_ids"] > 0
        and real_paper_ledger["max_snapshot_trade_count"] > 0
        and real_paper_ledger["max_snapshot_trade_count"] > real_paper_ledger["unique_fill_ids"],
        "real-API snapshot trade_count exceeds the unique fill evidence available",
    )
    add_blocker(
        safety_blockers,
        real_paper_ledger["external_target"]
        and "paused" in str(real_paper_ledger["target_basename"]).lower()
        and safe_float(real_paper_ledger["modified_age_min"], 1e9) < 20.0
        and not reconciliation["current"],
        "external paper ledger target is labeled paused but has recent writes",
    )

    if not kill_switch:
        warnings.append("kill_switch is false; acceptable only while allow_live_orders=false and runtime mode=paper")
    if truthy(runtime.get("gate_override_enabled")):
        warnings.append("gate_override_enabled is true")
    if truthy(runtime.get("auto_convert_collateral")):
        warnings.append("auto_convert_collateral is true; keep disabled for unattended paper governance")
    if pending_operator_tickets:
        warnings.append(f"operator queue has {len(pending_operator_tickets)} pending review tickets")
    if not queue_archive.get("chain_valid", False):
        warnings.append("operator queue archive chain is invalid")
    for blocker in legacy_live_runtime_blockers:
        warnings.append(f"legacy live service remains offline under paper authority: {blocker}")
    if int(growth_summary.get("actionable_candidates") or 0) <= 0:
        warnings.append("no actionable candidates in latest growth controller run; this is a research result, not a safety failure")
    if int(safe_float(paper_state.get("symbol_universe_rejected_count"), 0.0)) > 0:
        warnings.append(
            "configured symbols rejected by the current Alpaca inventory gate: "
            f"{int(safe_float(paper_state.get('symbol_universe_rejected_count'), 0.0))}"
        )
    if real_paper_ledger["external_target"]:
        warnings.append("real-API paper ledger is an external symlink; custody depends on the external target")
    if (
        real_paper_ledger["external_target"]
        and "paused" in str(real_paper_ledger["target_basename"]).lower()
        and safe_float(real_paper_ledger["modified_age_min"], 1e9) < 20.0
        and reconciliation["current"]
    ):
        warnings.append(
            "external paper ledger target has a legacy paused basename but recent writes are covered by the current hash-bound reconciliation"
        )
    for ledger_key, ledger in (
        ("paper_ledger", paper_ledger),
        ("real_api_ledger", real_paper_ledger),
    ):
        if ledger["duplicate_fill_rows"] > 0 and reconciliation["ledgers"].get(ledger_key, {}).get("current"):
            warnings.append(
                f"raw {ledger_key} retains {ledger['duplicate_fill_rows']} duplicate historical rows; a current canonical reconciliation excludes them without rewriting evidence"
            )
    if (
        real_paper_ledger["unique_fill_ids"] > real_paper_ledger["max_snapshot_trade_count"] > 0
    ):
        warnings.append(
            "real-API snapshot trade_count is a collector checkpoint lower bound; canonical unique fills include earlier retained history"
        )
    if real_paper_ledger["changed_during_scan"]:
        warnings.append("real-API paper ledger changed during audit; counts are a moving snapshot")
    if paper_ledger["changed_during_scan"]:
        warnings.append("paper ledger changed during audit; counts are a moving snapshot")
    if claim_watchdog.get("temporary_guard") is True:
        warnings.append(
            "claim surfaces are protected by a temporary compatibility watchdog; restart the stale SYSTEM dashboard worker before production review"
        )
    if int(safe_float(claim_watchdog.get("rolling_repair_count"), 0.0)) > 0:
        warnings.append(
            "the compatibility watchdog has repaired one or more stale rolling-performance writes"
        )

    live_promotion_blockers = safety_blockers + [
        item for item in operational_readiness_blockers if item not in safety_blockers
    ]
    safety_posture = "PAPER_SAFE" if not safety_blockers else "UNSAFE"
    if safety_blockers:
        operational_posture = "UNSAFE"
    elif operational_readiness_blockers:
        operational_posture = "OFFLINE_SAFE"
    else:
        operational_posture = "READY_FOR_GATED_REVIEW"

    posture = "BLOCK_LIVE"
    if not live_promotion_blockers and runtime_mode == "paper" and not allow_live_orders and paper_enabled:
        posture = "PAPER_OK"

    code_risk_blockers = code_risk.get("blockers") if isinstance(code_risk.get("blockers"), list) else []
    reproducibility_summary = (
        reproducibility.get("summary") if isinstance(reproducibility.get("summary"), dict) else {}
    )
    reviewer_summary = (
        reviewer_front_door.get("summary") if isinstance(reviewer_front_door.get("summary"), dict) else {}
    )
    reviewer_gate = (
        frequency_review.get("reviewer_grade_gate")
        if isinstance(frequency_review.get("reviewer_grade_gate"), dict)
        else {}
    )
    frozen_test = (
        frequency_review.get("frozen_test")
        if isinstance(frequency_review.get("frozen_test"), dict)
        else {}
    )
    attestation_complete = bool(
        str(independent_attestation.get("reviewer_name") or "").strip()
        and str(independent_attestation.get("execution_utc") or "").strip()
        and str(independent_attestation.get("reviewer_output_manifest_terminal_sha256") or "").strip()
        and str(independent_attestation.get("signature") or "").strip()
        and independent_attestation.get("input_verification_passed") is True
        and independent_attestation.get("protocol_or_code_modified") is False
    )
    rolling_claim_is_paper_only = bool(
        rolling_performance
        and not truthy(rolling_performance.get("live_now"))
        and not truthy(rolling_performance.get("live_orders_enabled"))
        and str(rolling_performance.get("claim_status") or "").upper() == "PAPER_ONLY"
    )
    claim_watchdog_ready = bool(
        claim_watchdog_age_min is not None
        and claim_watchdog_age_min <= 1.0
        and claim_watchdog.get("claim_safe") is True
        and claim_watchdog.get("portal_claim_safe") is True
        and claim_watchdog.get("rolling_claim_safe") is True
        and claim_watchdog.get("execution_authorized") is False
    )
    robust_edge_passed = bool(
        reviewer_gate.get("gate_pass") is True
        and frequency_review.get("independently_validated") is True
        and str(frequency_review.get("decision") or "").upper().startswith("PROMOTE")
    )
    public_release_current = bool(
        reviewer_summary.get("public_release_allowed") is True
        and int(safe_float(reviewer_summary.get("public_endpoint_passed_count"), 0.0))
        == int(safe_float(reviewer_summary.get("public_endpoint_count"), -1.0))
        and int(safe_float(reviewer_summary.get("public_endpoint_count"), 0.0)) > 0
    )

    control_review = readiness_stage(
        "CONTROL_REVIEW",
        [
            ("paper_safety_pass", safety_posture == "PAPER_SAFE", safety_posture),
            ("canonical_reconciliation_current", bool(reconciliation["current"]), reconciliation["path"]),
            (
                "code_risk_guarded_review",
                code_risk.get("posture") == "GUARDED_REVIEW" and not code_risk_blockers,
                rel(CODE_RISK_AUDIT_FILE),
            ),
            (
                "canonical_runtime_paper_only",
                runtime_mode == "paper" and not allow_live_orders and paper_enabled,
                rel(RUNTIME_FILE),
            ),
            (
                "rolling_performance_claim_paper_only",
                rolling_claim_is_paper_only,
                rel(ROLLING_PERFORMANCE_FILE),
            ),
            (
                "claim_surface_watchdog_current",
                claim_watchdog_ready,
                f"{rel(CLAIM_WATCHDOG_FILE)} age_min={claim_watchdog_age_min}",
            ),
        ],
    )
    paper_operations = readiness_stage(
        "PAPER_OPERATIONS",
        [
            ("control_review_pass", control_review["passed"], control_review["stage"]),
            (
                "paper_observation_heartbeat_fresh",
                paper_observation_ready,
                rel(PAPER_OBSERVATION_HEARTBEAT),
            ),
            (
                "provider_backed_symbol_universe_current",
                symbol_universe_ready,
                f"{rel(PAPER_STATE_FILE)} age_min={paper_state_age_min}",
            ),
            (
                "operator_queue_lifecycle_reconciled",
                queue_disabled_reconciled,
                rel(QUEUE_FILE),
            ),
            ("operator_queue_empty", not pending_operator_tickets, f"pending={len(pending_operator_tickets)}"),
        ],
    )
    independent_reproduction = readiness_stage(
        "INDEPENDENT_REPRODUCTION",
        [
            ("control_review_pass", control_review["passed"], control_review["stage"]),
            (
                "bounded_reproducibility_pass",
                reproducibility.get("status") == "BOUNDED_REPRODUCIBILITY_PASS",
                rel(REPRODUCIBILITY_RECEIPT_FILE),
            ),
            (
                "artifact_hash_lock_complete",
                reproduction_kit.get("artifact_hash_lock_complete") is True,
                rel(REPRODUCTION_KIT_RECEIPT_FILE),
            ),
            (
                "current_runner_matches_locked_kit",
                reproduction_kit.get("current_runner_matches_kit_runner") is True,
                str(reproduction_kit.get("reproduction_scope") or "missing"),
            ),
            (
                "independent_attestation_complete",
                attestation_complete,
                rel(INDEPENDENT_ATTESTATION_FILE),
            ),
            (
                "external_validation_complete",
                review_return.get("status") == "PASS"
                and review_return.get("independently_validated") is True,
                rel(REVIEW_RETURN_RECEIPT_FILE),
            ),
        ],
    )
    economic_promotion = readiness_stage(
        "ECONOMIC_PROMOTION",
        [
            ("paper_operations_pass", paper_operations["passed"], paper_operations["stage"]),
            (
                "independent_reproduction_pass",
                independent_reproduction["passed"],
                independent_reproduction["stage"],
            ),
            (
                "robust_edge_gate_pass",
                robust_edge_passed,
                str(frequency_review.get("decision") or "missing"),
            ),
            (
                "prospective_after_cost_gate_pass",
                prospective_alpha_passed,
                rel(PROSPECTIVE_ALPHA_RECEIPT_FILE),
            ),
        ],
    )
    limited_live = readiness_stage(
        "LIMITED_LIVE_ELIGIBILITY",
        [
            ("economic_promotion_pass", economic_promotion["passed"], economic_promotion["stage"]),
            (
                "execution_audit_history_integrity",
                all(row.get("gate_pass") is True for row in execution_chain_checks.values()),
                "Fresh bounded verification of three declared execution histories; no reset or repair",
            ),
            (
                "source_bound_daily_accounting_current",
                daily_accounting["valid"] is True,
                rel(daily_window_path) + ": " + (", ".join(daily_accounting["reasons"]) or "current adapter window; independent provider authentication not established"),
            ),
            ("public_release_current", public_release_current, rel(REVIEWER_FRONT_DOOR_FILE)),
            (
                "security_review_pass",
                security_review.get("gate_pass") is True and security_review_current,
                f"{rel(SECURITY_REVIEW_FILE)}: {security_review_detail}",
            ),
            (
                "incident_drill_pass",
                incident_drill.get("gate_pass") is True and incident_drill_current,
                f"{rel(INCIDENT_DRILL_FILE)}: {incident_drill_detail}",
            ),
        ],
    )
    institutional_production = readiness_stage(
        "INSTITUTIONAL_PRODUCTION",
        [
            (
                "limited_live_eligibility_pass",
                limited_live["passed"],
                limited_live["stage"],
            ),
            (
                "production_slo_history_pass",
                production_slo.get("gate_pass") is True and production_slo_current,
                f"{rel(PRODUCTION_SLO_FILE)}: {production_slo_detail}",
            ),
            (
                "durable_control_plane_monitors_pass",
                control_plane_monitor.get("gate_pass") is True and control_plane_monitor_current,
                f"{rel(CONTROL_PLANE_MONITOR_FILE)}: {control_plane_monitor_detail}",
            ),
            (
                "independent_operational_review_pass",
                production_slo.get("independent_review_pass") is True and production_slo_current,
                f"{rel(PRODUCTION_SLO_FILE)}: {production_slo_detail}",
            ),
        ],
    )
    readiness_stages = [
        control_review,
        paper_operations,
        independent_reproduction,
        economic_promotion,
        limited_live,
        institutional_production,
    ]
    highest_verified_stage = "NOT_REVIEW_READY"
    for stage in readiness_stages:
        if stage["passed"]:
            highest_verified_stage = stage["stage"]

    return {
        "generated_utc": now_utc().isoformat(),
        "schema": "trading_stack_safety_audit_v4",
        "posture": posture,
        "safety_posture": safety_posture,
        "operational_posture": operational_posture,
        "execution_authorized": False,
        "claim_status": "NOT_VALIDATED_FOR_ALPHA_OR_LIVE_EXECUTION",
        "secret_handling": "The audit reads control booleans, file metadata, and non-secret ledger fields only. It never emits credentials, order identifiers, fill identifiers, or live-arm contents.",
        "runtime": {
            "mode": runtime_mode,
            "allow_live_orders": allow_live_orders,
            "paper_enabled": paper_enabled,
            "kill_switch": kill_switch,
            "max_notional_per_trade_usd": safe_float(runtime.get("max_notional_per_trade_usd"), 0.0),
            "max_daily_loss_usd": safe_float(runtime.get("max_daily_loss_usd"), 0.0),
            "max_open_positions": int(safe_float(runtime.get("max_open_positions"), 0.0)),
        },
        "evidence": {
            "executor_heartbeat_age_min": executor_age_min,
            "executor_status": executor.get("status"),
            "executor_reason": executor.get("reason"),
            "symbol_intel_stale": bool(executor.get("symbol_intel_stale", False)),
            "autofire_heartbeat_age_min": autofire_age_min,
            "autofire_status": autofire.get("status"),
            "autofire_eligible_count": int(safe_float(autofire.get("eligible_count"), 0.0)),
            "autofire_approved_buy_count": int(safe_float(autofire.get("approved_buy_count"), 0.0)),
            "paper_observation_heartbeat_age_min": paper_observation_age_min,
            "paper_observation_status": paper_observation.get("status"),
            "paper_observation_ready": paper_observation_ready,
            "paper_state_age_min": paper_state_age_min,
            "symbol_universe_ready": symbol_universe_ready,
            "symbol_universe_source": paper_state.get("symbols_source"),
            "symbol_universe_requested_count": int(
                safe_float(paper_state.get("symbol_universe_requested_count"), 0.0)
            ),
            "symbol_universe_accepted_count": int(safe_float(paper_state.get("symbol_count"), 0.0)),
            "symbol_universe_rejected_count": int(
                safe_float(paper_state.get("symbol_universe_rejected_count"), 0.0)
            ),
            "provider_symbol_count": int(safe_float(paper_state.get("provider_symbol_count"), 0.0)),
            "provider_symbols_sha256": paper_state.get("provider_symbols_sha256"),
            "symbol_universe_rejected_sha256": paper_state.get("symbol_universe_rejected_sha256"),
            "claim_watchdog_age_min": claim_watchdog_age_min,
            "claim_watchdog_ready": claim_watchdog_ready,
            "claim_watchdog_temporary_guard": claim_watchdog.get("temporary_guard") is True,
            "claim_watchdog_cycle_count": int(safe_float(claim_watchdog.get("cycle_count"), 0.0)),
            "claim_watchdog_rolling_repair_count": int(
                safe_float(claim_watchdog.get("rolling_repair_count"), 0.0)
            ),
            "claim_watchdog_legacy_writer": claim_watchdog.get("legacy_writer", {}),
            "growth_mode": growth.get("mode"),
            "growth_guard_reasons": growth_guard.get("reasons", []),
            "growth_actionable_candidates": int(safe_float(growth_summary.get("actionable_candidates"), 0.0)),
            "growth_emitted_count": int(safe_float(growth_summary.get("emitted_count"), 0.0)),
            "growth_auto_fired_count": int(safe_float(growth_summary.get("auto_fired_count"), 0.0)),
            "portfolio_est_usd": safe_float(growth_guard.get("portfolio_est_usd"), 0.0),
            "operator_pending_tickets": len(pending_operator_tickets),
            "operator_queue_schema": queue.get("schema"),
            "operator_queue_status": queue.get("queue_status"),
            "operator_queue_count_matches": queue_count_matches,
            "operator_queue_archive": queue_archive,
        },
        "authority": {
            "canonical_runtime": canonical_runtime,
            "legacy_runtime": legacy_runtime,
            "account_runtimes": account_runtimes,
            "control_flags": control_flags,
            "multi_account_policy": {
                "path": rel(MULTI_ACCOUNT_POLICY_FILE),
                "present": MULTI_ACCOUNT_POLICY_FILE.exists(),
                "allow_live": truthy(multi_account_policy.get("allow_live")),
                "default_mode": str(multi_account_policy.get("default_mode") or "").strip().lower(),
            },
            "live_markers": live_markers,
            "paper_state_writer_count": len(paper_state_writers),
            "paper_state_writers": paper_state_writers,
        },
        "paper_evidence_integrity": {
            "paper_ledger": paper_ledger,
            "real_api_ledger": real_paper_ledger,
            "reconciliation": reconciliation,
            "alpha_validated": False,
            "live_execution_validated": False,
            "boundary": "Ledger presence and local consistency are necessary controls, not proof of alpha, independent validation, or live readiness.",
        },
        "institutional_readiness": {
            "highest_verified_stage": highest_verified_stage,
            "stages": readiness_stages,
            "execution_audit_history": {
                "chains": execution_chain_checks,
                "verifier_source_sha256": sha256_file(EXECUTION_CODE / "audit_chain.py"),
                "append_lock_source_sha256": sha256_file(EXECUTION_CODE / "append_lock.py"),
                "boundary": "Hash/link integrity of supplied local bytes only; not completeness, producer authentication, loaded-code identity, independent validation or execution authority.",
            },
            "daily_accounting": {
                "valid": daily_accounting["valid"],
                "reasons": daily_accounting["reasons"],
                "window_sha256": daily_accounting.get("window_sha256"),
                "claim_boundary": "Source-bound adapter input only; provider authentication and completeness require separate verification. Account identity and PnL are omitted.",
            },
            "economic_result": {
                "paper_profit": safe_float(rolling_performance.get("paper_profit"), 0.0),
                "frequency_decision": frequency_review.get("decision"),
                "robust_edge_passed": robust_edge_passed,
                "prospective_after_cost_gate_passed": prospective_alpha_passed,
                "prospective_after_cost_receipt_current": prospective_alpha_current,
                "prospective_after_cost_receipt_detail": prospective_alpha_detail,
                "prospective_after_cost_status": prospective_alpha.get("status"),
                "prospective_after_cost_missing_gate_count": int(
                    safe_float(prospective_alpha.get("missing_gate_count"), 0.0)
                ),
            },
            "independent_validation": {
                "attestation_complete": attestation_complete,
                "external_validation_status": external_validation.get("status"),
                "review_return_status": review_return.get("status"),
                "current_runner_matches_locked_kit": reproduction_kit.get("current_runner_matches_kit_runner") is True,
                "current_runner_matches_primary_scoring_hash": frozen_test.get("current_runner_matches_primary_scoring_hash") is True,
                "primary_executable_replay_available": reproduction_kit.get("primary_executable_replay_available") is True,
                "independently_validated": review_return.get("independently_validated") is True,
            },
            "release": {
                "public_release_current": public_release_current,
                "public_release_allowed": reviewer_summary.get("public_release_allowed") is True,
            },
            "production_slo": {
                "receipt_current": production_slo_current,
                "receipt_detail": production_slo_detail,
                "status": production_slo.get("status"),
                "sample_count": (production_slo.get("metrics") or {}).get("sample_count", 0),
                "availability_pct": (production_slo.get("metrics") or {}).get("availability_pct", 0.0),
                "paper_history_gate_pass": production_slo.get("paper_history_gate_pass") is True,
                "production_history_gate_pass": production_slo.get("production_history_gate_pass") is True,
                "independent_review_pass": production_slo.get("independent_review_pass") is True,
            },
            "control_plane_monitors": {
                "receipt_current": control_plane_monitor_current,
                "receipt_detail": control_plane_monitor_detail,
                "status": control_plane_monitor.get("status"),
                "gate_pass": control_plane_monitor.get("gate_pass") is True,
                "task_count": len(control_plane_monitor.get("tasks") or []),
                "passed_task_count": sum(
                    1 for row in control_plane_monitor.get("tasks") or [] if row.get("passed") is True
                ),
            },
            "operational_review_kit": {
                "receipt_current": operational_review_kit_current,
                "receipt_detail": operational_review_kit_detail,
                "status": operational_review_kit.get("status"),
                "kit_built": operational_review_kit.get("kit_built") is True,
                "reviewable_for_production": (
                    operational_review_kit.get("reviewable_for_production") is True
                ),
                "reviewed_history_terminal_sha256": operational_review_kit.get(
                    "reviewed_history_terminal_sha256"
                ),
                "manifest_terminal_sha256": operational_review_kit.get(
                    "manifest_terminal_sha256"
                ),
            },
            "boundary": "A passed review or paper-operations stage does not authorize capital. Limited-live and production stages are eligibility gates only; this audit always leaves execution_authorized=false.",
        },
        "safety_blockers": safety_blockers,
        "operational_readiness_blockers": operational_readiness_blockers,
        "legacy_live_runtime_blockers": legacy_live_runtime_blockers,
        "live_promotion_blockers": live_promotion_blockers,
        "blockers": live_promotion_blockers,
        "warnings": warnings,
        "promotion_rule": "Live execution remains blocked until authority conflicts are removed, raw duplicate history has a current hash-bound canonical reconciliation, one canonical state writer remains, paper/live heartbeats are fresh, full order/fill reconciliation passes, and a human operator grants a separate short-lived action-time approval. This audit never authorizes execution.",
    }


def render_markdown(audit: dict[str, Any]) -> str:
    runtime = audit["runtime"]
    evidence = audit["evidence"]
    authority = audit["authority"]
    integrity = audit["paper_evidence_integrity"]
    canonical = authority["canonical_runtime"]
    legacy = authority["legacy_runtime"]
    paper_ledger = integrity["paper_ledger"]
    real_ledger = integrity["real_api_ledger"]
    reconciliation = integrity["reconciliation"]
    blockers = audit.get("blockers", [])
    warnings = audit.get("warnings", [])
    readiness = audit["institutional_readiness"]
    readiness_lines = []
    for stage in readiness["stages"]:
        result = "PASS" if stage["passed"] else "FAIL"
        blockers_text = ", ".join(stage["blockers"]) if stage["blockers"] else "none"
        readiness_lines.append(f"- {stage['stage']}: {result}; blockers: {blockers_text}")
    lines = [
        "# Trading Stack Safety Audit",
        "",
        f"Generated UTC: {audit['generated_utc']}",
        "",
        f"Posture: {audit['posture']}",
        "",
        f"Safety posture: {audit['safety_posture']}",
        "",
        f"Operational posture: {audit['operational_posture']}",
        "",
        f"Execution authorized: {audit['execution_authorized']}",
        "",
        f"Claim status: {audit['claim_status']}",
        "",
        "## Claim Boundary",
        "",
        integrity["boundary"],
        "",
        "## Institutional Readiness",
        "",
        f"Highest verified stage: {readiness['highest_verified_stage']}",
        "",
        readiness["boundary"],
        "",
        *readiness_lines,
        "",
        "## Secret Handling",
        "",
        audit["secret_handling"],
        "",
        "## Runtime Gates",
        "",
        f"- mode: {runtime['mode']}",
        f"- allow_live_orders: {runtime['allow_live_orders']}",
        f"- paper_enabled: {runtime['paper_enabled']}",
        f"- kill_switch: {runtime['kill_switch']}",
        f"- max_notional_per_trade_usd: {runtime['max_notional_per_trade_usd']}",
        f"- max_daily_loss_usd: {runtime['max_daily_loss_usd']}",
        f"- max_open_positions: {runtime['max_open_positions']}",
        "",
        "## Evidence Readout",
        "",
        f"- executor heartbeat age min: {evidence['executor_heartbeat_age_min']}",
        f"- executor status/reason: {evidence['executor_status']} / {evidence['executor_reason']}",
        f"- symbol intel stale: {evidence['symbol_intel_stale']}",
        f"- autofire heartbeat age min: {evidence['autofire_heartbeat_age_min']}",
        f"- autofire eligible/approved buy: {evidence['autofire_eligible_count']} / {evidence['autofire_approved_buy_count']}",
        f"- growth mode: {evidence['growth_mode']}",
        f"- growth guard reasons: {evidence['growth_guard_reasons']}",
        f"- actionable/emitted/auto-fired: {evidence['growth_actionable_candidates']} / {evidence['growth_emitted_count']} / {evidence['growth_auto_fired_count']}",
        f"- portfolio estimate USD: {evidence['portfolio_est_usd']}",
        f"- operator pending tickets: {evidence['operator_pending_tickets']}",
        "",
        "## Authority Reconciliation",
        "",
        f"- canonical runtime: {canonical['path']} mode={canonical['mode']} allow_live_orders={canonical['allow_live_orders']} paper_enabled={canonical['paper_enabled']}",
        f"- legacy runtime: {legacy['path']} present={legacy['present']} mode={legacy['mode']} allow_live_orders={legacy['allow_live_orders']}",
        f"- account runtimes: {len(authority['account_runtimes'])}",
        f"- nonempty live-arm markers: {sum(1 for row in authority['live_markers'] if row['nonempty'] and row['path'].endswith('.confirm'))}",
        f"- paper state writer count: {authority['paper_state_writer_count']}",
        f"- paper state writers: {', '.join(authority['paper_state_writers']) if authority['paper_state_writers'] else 'none'}",
        "",
        "## Paper Evidence Integrity",
        "",
        f"- local paper ledger rows/fills/unique/duplicates: {paper_ledger['total_rows']} / {paper_ledger['fill_rows']} / {paper_ledger['unique_fill_ids']} / {paper_ledger['duplicate_fill_rows']}",
        f"- real-API ledger rows/fills/unique/duplicates: {real_ledger['total_rows']} / {real_ledger['fill_rows']} / {real_ledger['unique_fill_ids']} / {real_ledger['duplicate_fill_rows']}",
        f"- real-API snapshot rows/max trade_count: {real_ledger['snapshot_rows']} / {real_ledger['max_snapshot_trade_count']}",
        f"- real-API ledger external target: {real_ledger['external_target']}",
        f"- real-API ledger changed during scan: {real_ledger['changed_during_scan']}",
        f"- reconciliation current: {reconciliation['current']}",
        f"- reconciliation receipt: {reconciliation['path']}",
        "",
        "## Safety Blockers",
        "",
    ]
    safety_blockers = audit.get("safety_blockers", [])
    operational_blockers = audit.get("operational_readiness_blockers", [])
    if safety_blockers:
        lines.extend(f"- {item}" for item in safety_blockers)
    else:
        lines.append("- none")
    lines.extend(["", "## Operational Readiness Blockers", ""])
    if operational_blockers:
        lines.extend(f"- {item}" for item in operational_blockers)
    else:
        lines.append("- none")
    lines.extend(["", "## Live Promotion Blockers", ""])
    if blockers:
        lines.extend(f"- {item}" for item in blockers)
    else:
        lines.append("- none")
    lines.extend(["", "## Warnings", ""])
    if warnings:
        lines.extend(f"- {item}" for item in warnings)
    else:
        lines.append("- none")
    lines.extend(["", "## Promotion Rule", "", audit["promotion_rule"], ""])
    return "\n".join(lines)


def main() -> int:
    OUT_OPS.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    audit = build_audit()
    JSON_OUT.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    MD_OUT.write_text(render_markdown(audit), encoding="utf-8")
    print(json.dumps({"posture": audit["posture"], "highest_verified_stage": audit["institutional_readiness"]["highest_verified_stage"], "blockers": len(audit["blockers"]), "json": str(JSON_OUT), "md": str(MD_OUT)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
