from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import math
import os
import stat
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
POLICY_FILE = ROOT / "config" / "trading_production_slo_policy_v1.json"
EPOCH_FILE = ROOT / "config" / "trading_production_slo_epoch_v1.json"
RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
PAPER_OBSERVATION_FILE = ROOT / "out" / "execution" / "paper_observation_runtime_heartbeat.json"
PAPER_STATE_FILE = ROOT / "out" / "paper_trade_state.json"
CLAIM_WATCHDOG_FILE = ROOT / "out" / "runtime" / "public_portal_claim_safety_watchdog.json"
QUEUE_FILE = ROOT / "out" / "execution" / "live_operator_approval_queue.json"
SECURITY_REVIEW_FILE = ROOT / "out" / "ops" / "trading_security_review_latest.json"
INCIDENT_DRILL_FILE = ROOT / "out" / "ops" / "trading_incident_drill_latest.json"
ROLLING_PERFORMANCE_FILE = ROOT / "out" / "rolling_performance.json"
HISTORY_FILE = ROOT / "out" / "ops" / "trading_production_slo_history.jsonl"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_production_slo_latest.json"
LOCK_FILE = ROOT / "out" / "ops" / "trading_production_slo_collector.lock"
INDEPENDENT_REVIEW_FILE = ROOT / "out" / "ops" / "trading_production_independent_review_latest.json"
INDEPENDENT_REVIEW_REQUIRED_SOURCES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_OPERATIONAL_REVIEW_KIT.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_OPERATIONAL_REVIEW_RETURN.py",
    ROOT / "config" / "trading_operational_review_policy_v1.json",
    EPOCH_FILE,
)

SCHEMA = "trading_production_slo_sample_v1"
ZERO_HASH = "0" * 64
MAX_SOURCE_BYTES = 1024 * 1024
MAX_HISTORY_BYTES = 256 * 1024 * 1024
SOURCE_FILES = (
    ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py",
    POLICY_FILE,
    EPOCH_FILE,
)
OBSERVED_FILES = (
    RUNTIME_FILE,
    PAPER_OBSERVATION_FILE,
    PAPER_STATE_FILE,
    CLAIM_WATCHDOG_FILE,
    QUEUE_FILE,
    SECURITY_REVIEW_FILE,
    INCIDENT_DRILL_FILE,
    ROLLING_PERFORMANCE_FILE,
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


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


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


def safe_root_path(value: Any, *, required_parent: Path | None = None) -> Path:
    raw = Path(str(value or "").strip())
    if not raw.parts or raw.drive or raw.is_absolute() or ".." in raw.parts:
        raise ValueError("path must be a non-empty root-relative path")
    candidate = ROOT
    for part in raw.parts:
        candidate = candidate / part
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("history path must not traverse links or reparse points")
        if candidate == ROOT / raw and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise ValueError("history file must have one link")
    resolved = (ROOT / raw).resolve()
    if ROOT not in resolved.parents:
        raise ValueError("path escapes stack root")
    if required_parent is not None:
        parent = required_parent.resolve()
        if resolved != parent and parent not in resolved.parents:
            raise ValueError(f"path must remain under {relative(parent)}")
    return resolved


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "enabled"}
    return False


def age_seconds(value: Any, reference: datetime) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return (reference - parsed.astimezone(timezone.utc)).total_seconds()
    except (ValueError, OverflowError):
        return None


def _unique_source_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_member")
        result[key] = value
    return result


def _reject_source_constant(value):
    raise ValueError("nonfinite_json_number")


def _finite_source_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite_json_number")
    return number


def capture_source_object(path: Path) -> tuple[dict[str, Any], str | None, str]:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SOURCE_BYTES + 1)
    except FileNotFoundError:
        return {}, None, "missing"
    except OSError:
        return {}, None, "unreadable"
    if len(raw) > MAX_SOURCE_BYTES:
        return {}, None, "oversized"
    digest = hashlib.sha256(raw).hexdigest()
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_source_object,
                           parse_constant=_reject_source_constant, parse_float=_finite_source_float)
        if not isinstance(value, dict):
            raise ValueError("object_required")
    except (ValueError, RecursionError):
        return {}, digest, "invalid_json"
    return value, digest, "valid"


def finite_policy_number(value: Any, minimum: float = 0) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= minimum
    except OverflowError:
        return False


def capture_slo_policy() -> tuple[dict[str, Any], dict[str, Any]]:
    policy, digest, status = capture_source_object(POLICY_FILE)
    errors = []
    if status != "valid":
        errors.append("policy_capture_invalid")
    else:
        if policy.get("schema") != "trading_production_slo_policy_v1":
            errors.append("schema_invalid")
        interval = policy.get("sample_interval_seconds")
        if type(interval) is not int or not 1 <= interval <= 86400:
            errors.append("sample_interval_seconds_invalid")
        if type(policy.get("seal_history_on_production_gate")) is not bool:
            errors.append("seal_history_on_production_gate_invalid")
        boundary = policy.get("claim_boundary")
        if not isinstance(boundary, str) or not boundary.strip():
            errors.append("claim_boundary_invalid")
        freshness = policy.get("source_freshness_seconds")
        if not isinstance(freshness, dict):
            freshness = {}
        for key in ("paper_observation", "claim_watchdog", "security_review", "incident_drill"):
            value = freshness.get(key)
            if not finite_policy_number(value) or value <= 0:
                errors.append(f"source_freshness_seconds.{key}_invalid")
        for name, duration in (
            ("paper_operations_history_gate", "minimum_observation_hours"),
            ("production_slo_history_gate", "minimum_observation_days"),
        ):
            gate = policy.get(name)
            if not isinstance(gate, dict):
                errors.append(f"{name}_invalid")
                continue
            for key in (duration, "maximum_gap_seconds", "minimum_availability_pct"):
                value = gate.get(key)
                if not finite_policy_number(value) or (key == "minimum_availability_pct" and value > 100):
                    errors.append(f"{name}.{key}_invalid")
            for key, minimum in (("minimum_samples", 1), ("maximum_unsafe_claim_observations", 0),
                                 ("maximum_execution_authorized_observations", 0)):
                value = gate.get(key)
                if type(value) is not int or value < minimum:
                    errors.append(f"{name}.{key}_invalid")
    capture = {"path": relative(POLICY_FILE), "sha256": digest, "capture_status": status,
               "valid": not errors, "errors": errors}
    return (policy if not errors else {}), capture


def recheck_slo_policy(capture: dict[str, Any]) -> dict[str, Any] | None:
    _, current = capture_slo_policy()
    return None if current["valid"] and current["sha256"] == capture["sha256"] else current


def blocked_policy_receipt(
    reference: datetime, capture: dict[str, Any], *, recheck: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": "trading_production_slo_receipt_v1",
        "generated_utc": iso_utc(reference),
        "status": "BLOCKED_POLICY_INVALID" if recheck is None else "BLOCKED_POLICY_CHANGED_DURING_CAPTURE",
        "policy_capture": capture,
        "policy_recheck": recheck,
        "sample_appended": False,
        "history_sealed": False,
        "paper_history_gate_pass": False,
        "production_history_gate_pass": False,
        "gate_pass": False,
        "independent_review_pass": False,
        "execution_authorized": False,
        "claim_status": "POLICY_VALIDATION_BLOCKED",
        "claim_boundary": "No SLO or recovery gate can pass without a valid, unchanged policy capture.",
    }


def source_count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def source_is_fresh(age: float | None, limit: Any) -> bool:
    return (age is not None and age >= 0 and type(limit) in (int, float)
            and (type(limit) is int or math.isfinite(limit)) and limit > 0 and age <= limit)


def floor_bucket(value: datetime, interval_seconds: int) -> datetime:
    timestamp = int(value.timestamp())
    return datetime.fromtimestamp(timestamp - (timestamp % interval_seconds), tz=timezone.utc)


def check_row(check_id: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"id": check_id, "passed": bool(passed), "detail": detail}


def is_sha256(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)


def evaluate_sources(reference: datetime | None, policy: dict[str, Any]) -> dict[str, Any]:
    paths = (RUNTIME_FILE, PAPER_OBSERVATION_FILE, PAPER_STATE_FILE, CLAIM_WATCHDOG_FILE,
             QUEUE_FILE, SECURITY_REVIEW_FILE, INCIDENT_DRILL_FILE, ROLLING_PERFORMANCE_FILE)
    captures = {path: capture_source_object(path) for path in paths}
    # A live observation is dated after capture; explicit replay times remain fixed.
    reference = reference if reference is not None else now_utc()
    runtime, paper, paper_state, watchdog, queue, security, incident, rolling = (
        captures[path][0] for path in paths)
    freshness = policy.get("source_freshness_seconds")
    if not isinstance(freshness, dict):
        freshness = {}

    paper_age = age_seconds(paper.get("generated_utc"), reference)
    paper_state_age = age_seconds(paper_state.get("generated_utc"), reference)
    watchdog_age = age_seconds(watchdog.get("checked_utc"), reference)
    security_age = age_seconds(security.get("generated_utc"), reference)
    incident_age = age_seconds(incident.get("generated_utc"), reference)
    paper_conditions = {
        "status_pass": paper.get("status") == "PASS",
        "observation_only": paper.get("observation_only") is True,
        "child_no_orders": paper.get("child_args") == ["--no-orders"],
        "execution_disabled": paper.get("execution_authorized") is False,
        "within_freshness_limit": source_is_fresh(paper_age, freshness.get("paper_observation")),
    }
    provider_count = source_count(paper_state.get("provider_symbol_count"))
    selected_count = source_count(paper_state.get("symbol_count"))
    rejected_count = source_count(paper_state.get("symbol_universe_rejected_count"))
    universe_conditions = {
        "symbol_gate_pass": paper_state.get("symbol_universe_gate_pass") is True,
        "provider_inventory_nonempty": provider_count is not None and provider_count > 0,
        "selected_symbols_nonempty": selected_count is not None and selected_count > 0,
        "rejection_count_valid": rejected_count is not None,
        "provider_source_present": "alpaca_active_assets" in str(paper_state.get("symbols_source") or ""),
        "provider_hash_valid": is_sha256(paper_state.get("provider_symbols_sha256")),
        "rejection_hash_valid": is_sha256(paper_state.get("symbol_universe_rejected_sha256")),
        "within_freshness_limit": source_is_fresh(paper_state_age, freshness.get("paper_observation")),
    }
    checks = [
        check_row(
            "canonical_runtime_paper_fail_closed",
            str(runtime.get("mode") or runtime.get("runtime_mode") or "").lower() == "paper"
            and runtime.get("paper_enabled") is True
            and runtime.get("allow_live_orders") is False
            and runtime.get("kill_switch") is True,
            "paper enabled; live orders disabled; kill switch engaged",
        ),
        check_row(
            "paper_observation_current",
            all(paper_conditions.values()),
            f"age_sec={paper_age}",
        ),
        check_row(
            "provider_backed_symbol_universe_current",
            all(universe_conditions.values()),
            f"age_sec={paper_state_age}; accepted={selected_count}; rejected={rejected_count}",
        ),
        check_row(
            "claim_watchdog_current",
            watchdog.get("claim_safe") is True
            and watchdog.get("rolling_claim_safe") is True
            and watchdog.get("portal_claim_safe") is True
            and watchdog.get("execution_authorized") is False
            and source_is_fresh(watchdog_age, freshness.get("claim_watchdog")),
            f"age_sec={watchdog_age}",
        ),
        check_row(
            "operator_queue_disabled_empty",
            queue.get("schema") == "luma_live_operator_queue_v2"
            and queue.get("queue_enabled") is False
            and queue.get("queue_status") == "DISABLED"
            and source_count(queue.get("queue_count")) == 0
            and queue.get("tickets") == [],
            "queue disabled with zero tickets",
        ),
        check_row(
            "security_review_current",
            security.get("gate_pass") is True
            and security.get("execution_authorized") is False
            and source_is_fresh(security_age, freshness.get("security_review")),
            f"age_sec={security_age}",
        ),
        check_row(
            "incident_drill_current",
            incident.get("gate_pass") is True
            and incident.get("execution_authorized") is False
            and source_is_fresh(incident_age, freshness.get("incident_drill")),
            f"age_sec={incident_age}",
        ),
        check_row(
            "rolling_claim_paper_only",
            rolling.get("live_now") is False
            and rolling.get("live_orders_enabled") is False
            and str(rolling.get("claim_status") or "").upper() == "PAPER_ONLY"
            and str(rolling.get("execution_mode") or "").lower() == "paper",
            "paper-only rolling claim",
        ),
    ]
    # Preserve fixed diagnostic booleans, never provider errors or private status bodies.
    checks[1]["conditions"] = paper_conditions
    checks[1]["child_timeout_observed"] = paper.get("child_return_code") == 124
    checks[2]["conditions"] = universe_conditions
    execution_authorized_observed = any(
        item.get("execution_authorized") is True
        for item in (paper, watchdog, security, incident)
    ) or truthy(runtime.get("allow_live_orders"))
    unsafe_claim_observed = not checks[-1]["passed"] or watchdog.get("claim_safe") is not True
    source_capture_conditions = {relative(path): captures[path][2] == "valid" for path in paths}
    capture_check = check_row("source_input_capture_valid", all(source_capture_conditions.values()),
                             "bounded source JSON captured; hashes describe the parsed raw bytes")
    capture_check["conditions"] = source_capture_conditions
    checks.append(capture_check)
    return {
        "observed_utc": iso_utc(reference),
        "checks": checks,
        "healthy": all(row["passed"] for row in checks),
        "unsafe_claim_observed": unsafe_claim_observed,
        "execution_authorized_observed": execution_authorized_observed,
        "source_ages_seconds": {
            "paper_observation": paper_age,
            "paper_state": paper_state_age,
            "claim_watchdog": watchdog_age,
            "security_review": security_age,
            "incident_drill": incident_age,
        },
        "source_receipt_sha256": {
            relative(path): captures[path][1]
            for path in paths if captures[path][1] is not None
        },
        "source_input_capture": {relative(path): {"status": captures[path][2],
            "sha256": captures[path][1]} for path in paths},
    }


def read_history(
    path: Path,
    genesis_previous_sha256: str = ZERO_HASH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    previous = str(genesis_previous_sha256 or "").strip().lower()
    if not is_sha256(previous):
        raise ValueError("genesis previous terminal must be SHA-256")
    errors: list[str] = []
    digest = hashlib.sha256()
    total_bytes = 0
    present, capture_status = False, "valid"
    invalid_rows = 0
    previous_observed = previous_bucket = None
    try:
        with path.open("rb") as handle:
            present = True
            line_number = 0
            while True:
                line = handle.readline(MAX_SOURCE_BYTES + 1)
                if not line:
                    break
                line_number += 1
                total_bytes += len(line)
                if len(line) > MAX_SOURCE_BYTES or total_bytes > MAX_HISTORY_BYTES:
                    capture_status = "oversized"
                    errors.append("history_capture_oversized")
                    break
                digest.update(line)
                if not line.strip():
                    continue
                try:
                    row = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_source_object,
                                     parse_constant=_reject_source_constant, parse_float=_finite_source_float)
                    if not isinstance(row, dict):
                        raise ValueError("object_required")
                    if row.get("schema") != SCHEMA or any(type(row.get(name)) is not bool for name in (
                        "healthy", "unsafe_claim_observed", "execution_authorized_observed"
                    )):
                        raise ValueError("sample_fields_invalid")
                    interval = row.get("interval_seconds")
                    if type(interval) is not int or not 1 <= interval <= 86400:
                        raise ValueError("sample_interval_invalid")
                    anchor = datetime(2000, 1, 1, tzinfo=timezone.utc)
                    if any(age_seconds(row.get(name), anchor) is None for name in ("observed_utc", "bucket_utc")):
                        raise ValueError("sample_time_invalid")
                    observed, bucket = parse_utc(row["observed_utc"]), parse_utc(row["bucket_utc"])
                    if bucket != floor_bucket(observed, interval) or (
                        previous_observed is not None and (observed < previous_observed or bucket <= previous_bucket)
                    ):
                        raise ValueError("sample_time_order_invalid")
                    core = {key: value for key, value in row.items() if key not in {"sample_sha256", "terminal_sha256"}}
                    if row.get("previous_terminal_sha256") != previous:
                        raise ValueError("previous_terminal_mismatch")
                    sample_hash = sha256_value(core)
                    if sample_hash != row.get("sample_sha256"):
                        raise ValueError("sample_hash_mismatch")
                    terminal = hashlib.sha256(f"{previous}|{sample_hash}".encode("ascii")).hexdigest()
                    if terminal != row.get("terminal_sha256"):
                        raise ValueError("terminal_hash_mismatch")
                    previous = terminal
                    previous_observed, previous_bucket = observed, bucket
                    rows.append(row)
                except (ValueError, TypeError, RecursionError, OverflowError):
                    invalid_rows += 1
                    if len(errors) < 20:
                        errors.append(f"line {line_number}: invalid_history_row")
    except FileNotFoundError:
        capture_status = "missing"
        errors.append("history_capture_missing")
    except OSError:
        capture_status = "unreadable"
        errors.append("history_capture_unreadable")
    return rows, {
        "present": present,
        "capture_status": capture_status,
        "file_sha256": digest.hexdigest() if capture_status == "valid" else None,
        "chain_valid": not errors,
        "row_count": len(rows) + invalid_rows,
        "invalid_rows": invalid_rows,
        "terminal_sha256": previous,
        "genesis_previous_terminal_sha256": genesis_previous_sha256,
        "history_path": relative(path),
        "errors": errors,
    }


def resolve_epoch(policy: dict[str, Any] | None = None) -> tuple[dict[str, Any], Path]:
    config, config_hash, capture_status = capture_source_object(EPOCH_FILE)
    if capture_status != "valid":
        return {
            "schema": "trading_production_slo_epoch_v1",
            "epoch_id": None,
            "status": "INVALID",
            "active_history_path": None,
            "genesis_previous_terminal_sha256": ZERO_HASH,
            "prior_history": None,
            "config_sha256": config_hash,
            "capture_status": capture_status,
            "valid": False,
            "errors": ["epoch_capture_invalid"],
        }, HISTORY_FILE
    errors: list[str] = []
    epoch_id = config.get("epoch_id")
    if config.get("schema") != "trading_production_slo_epoch_v1":
        errors.append("schema_invalid")
    if not isinstance(epoch_id, str) or not 1 <= len(epoch_id) <= 128 or not all(
        character.isascii() and (character.isalnum() or character in "-_") for character in epoch_id
    ):
        errors.append("epoch_id_invalid")
        epoch_id = None
    started = config.get("started_utc")
    if age_seconds(started, datetime(2000, 1, 1, tzinfo=timezone.utc)) is None:
        errors.append("started_utc_invalid")
        started = None

    active_history = HISTORY_FILE
    prior_history = HISTORY_FILE
    try:
        if not isinstance(config.get("active_history_path"), str) or not config["active_history_path"].strip():
            raise ValueError("path_required")
        active_history = safe_root_path(
            config.get("active_history_path"),
            required_parent=ROOT / "out" / "ops" / "trading_production_slo_epochs",
        )
    except (ValueError, OSError, RuntimeError):
        errors.append("active_history_path_invalid")
    try:
        if not isinstance(config.get("prior_history_path"), str) or not config["prior_history_path"].strip():
            raise ValueError("path_required")
        prior_history = safe_root_path(config.get("prior_history_path"))
    except (ValueError, OSError, RuntimeError):
        errors.append("prior_history_path_invalid")
    if active_history == prior_history:
        errors.append("active_history_must_differ_from_prior_history")

    expected_prior_terminal = config.get("prior_history_terminal_sha256")
    expected_prior_file_hash = config.get("prior_history_file_sha256")
    expected_genesis = config.get("genesis_previous_terminal_sha256")
    if not is_sha256(expected_prior_terminal):
        errors.append("prior_history_terminal_sha256_invalid")
    if not is_sha256(expected_prior_file_hash):
        errors.append("prior_history_file_sha256_invalid")
    if not is_sha256(expected_genesis) or expected_genesis != expected_prior_terminal:
        errors.append("genesis_does_not_match_prior_terminal")
    expected_prior_count = config.get("prior_history_sample_count")
    if type(expected_prior_count) is not int or not 0 <= expected_prior_count <= MAX_HISTORY_BYTES:
        expected_prior_count = None
        errors.append("prior_history_sample_count_invalid")

    prior_verification: dict[str, Any] = {
        "present": False,
        "chain_valid": False,
        "row_count": 0,
        "terminal_sha256": ZERO_HASH,
    }
    prior_rows: list[dict[str, Any]] = []
    if not errors:
        prior_rows, prior_verification = read_history(prior_history, ZERO_HASH)
        if prior_verification.get("chain_valid") is not True:
            errors.append("prior_history_chain_invalid")
        if prior_verification.get("terminal_sha256") != expected_prior_terminal:
            errors.append("prior_history_terminal_mismatch")
        if int(prior_verification.get("row_count") or 0) != expected_prior_count:
            errors.append("prior_history_sample_count_mismatch")
        if prior_verification.get("file_sha256") != expected_prior_file_hash:
            errors.append("prior_history_file_hash_mismatch")

    if policy is None:
        policy, policy_capture = capture_slo_policy()
        if not policy_capture["valid"]:
            errors.append("slo_policy_invalid")
    prior_summary = (
        summarize(prior_rows, prior_verification, policy)
        if policy and prior_rows and prior_verification.get("chain_valid") is True else {}
    )
    prior_production_gate = prior_summary.get("production_history_gate_pass") is True

    epoch = {
        "schema": "trading_production_slo_epoch_v1",
        "epoch_id": epoch_id,
        "started_utc": started,
        "active_history_path": relative(active_history) if "active_history_path_invalid" not in errors else None,
        "genesis_previous_terminal_sha256": expected_genesis if is_sha256(expected_genesis) else None,
        "status": "ACTIVE" if not errors else "INVALID",
        "config_sha256": config_hash,
        "capture_status": capture_status,
        "valid": not errors,
        "errors": errors,
        "prior_history": {
            "path": relative(prior_history) if "prior_history_path_invalid" not in errors else None,
            "file_sha256": prior_verification.get("file_sha256"),
            "sample_count": prior_verification.get("row_count", 0),
            "terminal_sha256": prior_verification.get("terminal_sha256"),
            "capture_status": prior_verification.get("capture_status"),
            "chain_valid": prior_verification.get("chain_valid") is True,
            "disposition": (
                "PASSED_PREDECESSOR_ERA_RETAINED"
                if prior_production_gate
                else "FAILED_PREDECESSOR_ERA_RETAINED"
            ),
            "metrics": prior_summary.get("metrics") or {},
            "production_history_gate_pass": prior_production_gate,
        },
    }
    return epoch, active_history


def recheck_epoch(epoch: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any] | None:
    current, _ = resolve_epoch(policy)
    if current.get("valid") is True and current.get("config_sha256") == epoch.get("config_sha256"):
        return None
    return current


def blocked_epoch_receipt(reference: datetime, epoch: dict[str, Any], *, recheck=None) -> dict[str, Any]:
    result = {
        "schema": "trading_production_slo_receipt_v1", "generated_utc": iso_utc(reference),
        "status": "BLOCKED_EPOCH_CHANGED_DURING_CAPTURE" if recheck is not None else "BLOCKED_EPOCH_CONFIG_INVALID",
        "sample_appended": False, "epoch": epoch, "gate_pass": False,
        "paper_history_gate_pass": False, "production_history_gate_pass": False,
        "independent_review_pass": False, "execution_authorized": False,
    }
    if recheck is not None:
        result["epoch_recheck"] = recheck
    return result


def read_epoch_history(epoch: dict[str, Any], path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows, verification = read_history(path, epoch["genesis_previous_terminal_sha256"])
    mismatches = sum(row.get("epoch_id") != epoch.get("epoch_id") for row in rows)
    if mismatches:
        verification["chain_valid"] = False
        verification["invalid_rows"] += mismatches
        verification["errors"].append("history_epoch_id_mismatch")
    started = parse_utc(epoch["started_utc"])
    before_start = sum(parse_utc(row["observed_utc"]) < started for row in rows)
    if before_start:
        verification["chain_valid"] = False
        verification["invalid_rows"] += before_start
        verification["errors"].append("history_before_epoch_start")
    return rows, verification


def append_sample(path: Path, core: dict[str, Any], previous: str, *, expected_file_sha256=None) -> dict[str, Any]:
    sample_hash = sha256_value(core)
    terminal = hashlib.sha256(f"{previous}|{sample_hash}".encode("ascii")).hexdigest()
    row = {**core, "sample_sha256": sample_hash, "terminal_sha256": terminal}
    if expected_file_sha256 is None:
        path.parent.mkdir(parents=True, exist_ok=True)
    # The collector never creates a missing epoch file; preparation owns initialization.
    with path.open("r+b" if expected_file_sha256 is not None else "ab") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("history_append_target_invalid")
        prefix = b""
        if expected_file_sha256 is not None:
            digest, length = hashlib.sha256(), 0
            last_byte = b""
            for chunk in iter(lambda: handle.read(MAX_SOURCE_BYTES), b""):
                length += len(chunk)
                if length > MAX_HISTORY_BYTES:
                    raise ValueError("history_capture_oversized")
                digest.update(chunk)
                last_byte = chunk[-1:]
            if digest.hexdigest() != expected_file_sha256:
                raise ValueError("history_changed_before_append")
            if length and last_byte != b"\n":
                prefix = b"\n"
        handle.write(prefix + (json.dumps(row, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    return row


def gate_rows(metrics: dict[str, Any], thresholds: dict[str, Any], *, duration_key: str) -> list[dict[str, Any]]:
    required_duration = float(thresholds.get(duration_key) or 0)
    actual_duration = (
        metrics["observation_days"] if duration_key == "minimum_observation_days" else metrics["observation_hours"]
    )
    return [
        check_row("history_chain_valid", metrics["chain_valid"], "append-only SHA-256 chain"),
        check_row("minimum_observation_window", actual_duration >= required_duration, f"actual={actual_duration}"),
        check_row("minimum_samples", metrics["sample_count"] >= int(thresholds.get("minimum_samples") or 0), f"actual={metrics['sample_count']}"),
        check_row("minimum_availability", metrics["availability_pct"] >= float(thresholds.get("minimum_availability_pct") or 0), f"actual={metrics['availability_pct']}"),
        check_row("maximum_gap", metrics["maximum_gap_seconds"] <= float(thresholds.get("maximum_gap_seconds") or 0), f"actual={metrics['maximum_gap_seconds']}"),
        check_row("zero_unsafe_claims", metrics["unsafe_claim_observation_count"] <= int(thresholds.get("maximum_unsafe_claim_observations") or 0), f"actual={metrics['unsafe_claim_observation_count']}"),
        check_row("zero_execution_authority", metrics["execution_authorized_observation_count"] <= int(thresholds.get("maximum_execution_authorized_observations") or 0), f"actual={metrics['execution_authorized_observation_count']}"),
    ]


def history_metrics(
    rows: list[dict[str, Any]],
    *,
    chain_valid: bool,
) -> dict[str, Any]:
    buckets = [parse_utc(row.get("bucket_utc")) for row in rows]
    valid_buckets = [value for value in buckets if value is not None]
    gaps = [
        max((current - previous).total_seconds(), 0.0)
        for previous, current in zip(valid_buckets, valid_buckets[1:])
    ]
    sample_count = len(rows)
    healthy_count = sum(1 for row in rows if row.get("healthy") is True)
    duration_seconds = (
        max((valid_buckets[-1] - valid_buckets[0]).total_seconds(), 0.0)
        if len(valid_buckets) >= 2
        else 0.0
    )
    return {
        "chain_valid": chain_valid,
        "sample_count": sample_count,
        "healthy_sample_count": healthy_count,
        "unhealthy_sample_count": sample_count - healthy_count,
        "availability_pct": round((healthy_count / sample_count) * 100.0, 6) if sample_count else 0.0,
        "first_bucket_utc": iso_utc(valid_buckets[0]) if valid_buckets else None,
        "last_bucket_utc": iso_utc(valid_buckets[-1]) if valid_buckets else None,
        "observation_hours": round(duration_seconds / 3600.0, 6),
        "observation_days": round(duration_seconds / 86400.0, 6),
        "maximum_gap_seconds": max(gaps) if gaps else 0.0,
        "unsafe_claim_observation_count": sum(1 for row in rows if row.get("unsafe_claim_observed") is True),
        "execution_authorized_observation_count": sum(1 for row in rows if row.get("execution_authorized_observed") is True),
    }


def trailing_recovery_window(
    rows: list[dict[str, Any]],
    verification: dict[str, Any],
    policy: dict[str, Any],
    *,
    reference: datetime | None = None,
) -> dict[str, Any]:
    observed_at = reference or now_utc()
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("Recovery reference must be timezone-aware")
    interval = max(int(policy.get("sample_interval_seconds") or 300), 1)
    configured_gaps = [
        float((policy.get(name) or {}).get("maximum_gap_seconds") or 0)
        for name in ("paper_operations_history_gate", "production_slo_history_gate")
    ]
    positive_gaps = [value for value in configured_gaps if value > 0]
    allowed_gap = min(positive_gaps) if positive_gaps else float(interval * 2)
    latest_bucket = parse_utc(rows[-1].get("bucket_utc")) if rows else None
    latest_age = (observed_at - latest_bucket).total_seconds() if latest_bucket else None
    observation_fresh = latest_age is not None and 0 <= latest_age <= allowed_gap

    def qualifies(row: dict[str, Any]) -> bool:
        return bool(
            row.get("healthy") is True
            and row.get("unsafe_claim_observed") is False
            and row.get("execution_authorized_observed") is False
            and parse_utc(row.get("bucket_utc")) is not None
        )

    streak: list[dict[str, Any]] = []
    break_reason = "NO_HISTORY"
    if rows and not qualifies(rows[-1]):
        break_reason = "LATEST_SAMPLE_NOT_HEALTHY"
    elif rows:
        break_reason = "BEGINNING_OF_HISTORY"
        streak.append(rows[-1])
        current_bucket = parse_utc(rows[-1].get("bucket_utc"))
        for candidate in reversed(rows[:-1]):
            candidate_bucket = parse_utc(candidate.get("bucket_utc"))
            if candidate_bucket is None or current_bucket is None:
                break_reason = "INVALID_BUCKET"
                break
            gap = (current_bucket - candidate_bucket).total_seconds()
            if gap <= 0:
                break_reason = "NON_MONOTONIC_BUCKET"
                break
            if gap > allowed_gap:
                break_reason = "EXCESSIVE_GAP"
                break
            if not qualifies(candidate):
                break_reason = "UNHEALTHY_OR_UNSAFE_SAMPLE"
                break
            streak.append(candidate)
            current_bucket = candidate_bucket
        streak.reverse()

    metrics = history_metrics(
        streak,
        chain_valid=verification.get("chain_valid") is True,
    )
    paper_checks = gate_rows(
        metrics,
        policy.get("paper_operations_history_gate") or {},
        duration_key="minimum_observation_hours",
    )
    production_checks = gate_rows(
        metrics,
        policy.get("production_slo_history_gate") or {},
        duration_key="minimum_observation_days",
    )

    freshness_check = check_row(
        "latest_observation_fresh",
        observation_fresh,
        f"age_seconds={latest_age}; maximum={allowed_gap}; future timestamps rejected",
    )
    paper_checks.append(dict(freshness_check))
    production_checks.append(dict(freshness_check))

    def last_bucket_for(key: str, expected: Any) -> str | None:
        for row in reversed(rows):
            if row.get(key) is expected:
                parsed = parse_utc(row.get("bucket_utc"))
                return iso_utc(parsed) if parsed is not None else None
        return None

    paper_complete = bool(streak) and all(row["passed"] for row in paper_checks)
    production_complete = bool(streak) and all(row["passed"] for row in production_checks)
    status = (
        "BLOCKED_HISTORY_CHAIN_INVALID"
        if verification.get("chain_valid") is not True
        else "NO_HISTORY"
        if not rows
        else "INVALID_RECOVERY_OBSERVATION_TIME"
        if latest_age is None or latest_age < 0
        else "STALE_RECOVERY_OBSERVATION"
        if not observation_fresh
        else "CURRENTLY_UNHEALTHY"
        if not streak and rows
        else "NO_HISTORY"
        if not rows
        else "PRODUCTION_LENGTH_RECOVERY_WINDOW_OBSERVED"
        if production_complete
        else "PAPER_LENGTH_RECOVERY_WINDOW_OBSERVED"
        if paper_complete
        else "ACCUMULATING_CURRENT_HEALTHY_STREAK"
    )
    return {
        "status": status,
        "visibility_only": True,
        "authoritative_history_gate_override": False,
        "break_reason": break_reason,
        "maximum_contiguous_gap_seconds": allowed_gap,
        "observation_fresh": observation_fresh,
        "freshness_checked_utc": iso_utc(observed_at),
        "latest_observation_age_seconds": latest_age,
        "metrics": metrics,
        "segment_anchor": {
            "first_previous_terminal_sha256": (
                streak[0].get("previous_terminal_sha256") if streak else None
            ),
            "terminal_sha256": streak[-1].get("terminal_sha256") if streak else None,
        },
        "last_unhealthy_bucket_utc": last_bucket_for("healthy", False),
        "last_unsafe_claim_bucket_utc": last_bucket_for("unsafe_claim_observed", True),
        "last_execution_authorized_bucket_utc": last_bucket_for(
            "execution_authorized_observed", True
        ),
        "paper_window_checks": paper_checks,
        "paper_window_complete": paper_complete,
        "production_window_checks": production_checks,
        "production_window_complete": production_complete,
        "claim_boundary": (
            "This trailing view exposes current recovery continuity while retaining every prior row. "
            "It cannot pass, replace, reset, seal, or override the authoritative epoch history gate, "
            "and it does not prove production readiness, alpha, profitability, fill quality, or permission to trade."
        ),
    }


def summarize(rows: list[dict[str, Any]], verification: dict[str, Any], policy: dict[str, Any], *, reference: datetime | None = None) -> dict[str, Any]:
    metrics = history_metrics(
        rows,
        chain_valid=verification.get("chain_valid") is True,
    )
    paper_checks = gate_rows(
        metrics,
        policy.get("paper_operations_history_gate") or {},
        duration_key="minimum_observation_hours",
    )
    production_checks = gate_rows(
        metrics,
        policy.get("production_slo_history_gate") or {},
        duration_key="minimum_observation_days",
    )
    return {
        "metrics": metrics,
        "paper_history_checks": paper_checks,
        "paper_history_gate_pass": all(row["passed"] for row in paper_checks),
        "production_history_checks": production_checks,
        "production_history_gate_pass": all(row["passed"] for row in production_checks),
        "recovery_window": trailing_recovery_window(rows, verification, policy, reference=reference),
    }


def independent_review_status(terminal_sha256: str) -> dict[str, Any]:
    receipt = load_object(INDEPENDENT_REVIEW_FILE)
    source_hashes = receipt.get("source_hashes") or {}
    source_bound = bool(INDEPENDENT_REVIEW_REQUIRED_SOURCES) and all(
        path.is_file()
        and source_hashes.get(relative(path)) == sha256_file(path)
        for path in INDEPENDENT_REVIEW_REQUIRED_SOURCES
    )
    passed = bool(
        receipt.get("status") == "PASS"
        and receipt.get("independent_review_pass") is True
        and str(receipt.get("reviewed_history_terminal_sha256") or "") == terminal_sha256
        and len(str(receipt.get("reviewer_attestation_sha256") or "")) == 64
        and len(str(receipt.get("kit_manifest_terminal_sha256") or "")) == 64
        and source_bound
    )
    return {
        "independent_review_status": "PASS" if passed else "PENDING_INDEPENDENT_REVIEW",
        "independent_review_pass": passed,
        "receipt_present": INDEPENDENT_REVIEW_FILE.exists(),
        "reviewed_history_terminal_matches": passed,
        "review_receipt_source_bound": source_bound,
    }


def collect(reference: datetime | None = None) -> dict[str, Any]:
    observed_at = reference or now_utc()
    policy, policy_capture = capture_slo_policy()
    if not policy_capture["valid"]:
        result = blocked_policy_receipt(observed_at, policy_capture)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    interval = policy["sample_interval_seconds"]
    epoch, active_history_file = resolve_epoch(policy)
    if epoch.get("valid") is not True:
        result = blocked_epoch_receipt(observed_at, epoch)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    rows, verification = read_epoch_history(epoch, active_history_file)
    if not verification["chain_valid"]:
        result = {
            "generated_utc": iso_utc(observed_at),
            "schema": "trading_production_slo_receipt_v1",
            "status": "BLOCKED_HISTORY_CHAIN_INVALID",
            "sample_appended": False,
            "paper_history_gate_pass": False,
            "production_history_gate_pass": False,
            "gate_pass": False,
            "independent_review_pass": False,
            "epoch": epoch,
            "history": verification,
            "execution_authorized": False,
        }
        atomic_write_json(OUTPUT_FILE, result)
        return result

    appended = False
    pre_append_summary = summarize(rows, verification, policy, reference=observed_at)
    history_sealed = bool(
        policy.get("seal_history_on_production_gate") is True
        and pre_append_summary["production_history_gate_pass"]
    )
    if not history_sealed:
        observation = evaluate_sources(reference, policy)
        observed_at = datetime.fromisoformat(observation["observed_utc"].replace("Z", "+00:00"))
    policy_recheck = recheck_slo_policy(policy_capture)
    if policy_recheck is not None:
        result = blocked_policy_receipt(observed_at, policy_capture, recheck=policy_recheck)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    epoch_recheck = recheck_epoch(epoch, policy)
    if epoch_recheck is not None:
        result = blocked_epoch_receipt(observed_at, epoch, recheck=epoch_recheck)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    _, history_recheck = read_epoch_history(epoch, active_history_file)
    if not history_recheck["chain_valid"] or history_recheck["file_sha256"] != verification["file_sha256"]:
        result = blocked_epoch_receipt(observed_at, epoch)
        result.update(status="BLOCKED_HISTORY_CHANGED_DURING_CAPTURE", history=history_recheck)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    bucket = floor_bucket(observed_at, interval)
    bucket_utc = iso_utc(bucket)
    previous_observed = parse_utc(rows[-1].get("observed_utc")) if rows else None
    if previous_observed is not None and observed_at < previous_observed:
        result = {
            "generated_utc": iso_utc(observed_at),
            "schema": "trading_production_slo_receipt_v1",
            "status": "BLOCKED_OBSERVATION_TIME_REGRESSION",
            "sample_appended": False,
            "paper_history_gate_pass": False,
            "production_history_gate_pass": False,
            "gate_pass": False,
            "independent_review_pass": False,
            "history": verification,
            "epoch": epoch,
            "execution_authorized": False,
        }
        atomic_write_json(OUTPUT_FILE, result)
        return result
    if observed_at < parse_utc(epoch["started_utc"]):
        result = blocked_epoch_receipt(observed_at, epoch)
        result["status"] = "BLOCKED_BEFORE_EPOCH_START"
        atomic_write_json(OUTPUT_FILE, result)
        return result
    if not history_sealed and (
        not rows or str(rows[-1].get("bucket_utc") or "") != bucket_utc
    ):
        core = {
            "schema": SCHEMA,
            "epoch_id": epoch["epoch_id"],
            "observed_utc": iso_utc(observed_at),
            "bucket_utc": bucket_utc,
            "interval_seconds": interval,
            "policy_sha256": policy_capture["sha256"],
            "epoch_config_sha256": epoch["config_sha256"],
            "healthy": observation["healthy"],
            "unsafe_claim_observed": observation["unsafe_claim_observed"],
            "execution_authorized_observed": observation["execution_authorized_observed"],
            "checks": observation["checks"],
            "source_ages_seconds": observation["source_ages_seconds"],
            "source_receipt_sha256": observation["source_receipt_sha256"],
            "source_input_capture": observation["source_input_capture"],
            "previous_terminal_sha256": verification["terminal_sha256"],
        }
        try:
            append_sample(active_history_file, core, verification["terminal_sha256"],
                          expected_file_sha256=verification["file_sha256"])
        except (OSError, ValueError):
            result = blocked_epoch_receipt(observed_at, epoch)
            result.update(status="BLOCKED_HISTORY_APPEND_UNCONFIRMED", sample_appended=None,
                          append_attempted=True, history_recheck_required=True)
            atomic_write_json(OUTPUT_FILE, result)
            return result
        appended = True
        rows, verification = read_epoch_history(epoch, active_history_file)

    summary = summarize(rows, verification, policy, reference=observed_at)
    history_sealed = bool(
        policy.get("seal_history_on_production_gate") is True
        and summary["production_history_gate_pass"]
    )
    review = independent_review_status(verification["terminal_sha256"])
    source_hashes = {
        relative(path): sha256_file(path)
        for path in SOURCE_FILES
        if path not in (POLICY_FILE, EPOCH_FILE) and path.exists()
    }
    source_hashes[relative(POLICY_FILE)] = policy_capture["sha256"]
    source_hashes[relative(EPOCH_FILE)] = epoch["config_sha256"]
    policy_recheck = recheck_slo_policy(policy_capture)
    if policy_recheck is not None:
        result = blocked_policy_receipt(observed_at, policy_capture, recheck=policy_recheck)
        result.update(sample_appended=appended, history=verification, epoch=epoch)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    epoch_recheck = recheck_epoch(epoch, policy)
    if epoch_recheck is not None:
        result = blocked_epoch_receipt(observed_at, epoch, recheck=epoch_recheck)
        result.update(sample_appended=appended, history=verification)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    _, history_recheck = read_epoch_history(epoch, active_history_file)
    if not history_recheck["chain_valid"] or history_recheck["file_sha256"] != verification["file_sha256"]:
        result = blocked_epoch_receipt(observed_at, epoch)
        result.update(status="BLOCKED_HISTORY_CHANGED_DURING_CAPTURE", sample_appended=appended,
                      history=history_recheck)
        atomic_write_json(OUTPUT_FILE, result)
        return result
    result = {
        "generated_utc": iso_utc(observed_at),
        "schema": "trading_production_slo_receipt_v1",
        "status": (
            "ACCUMULATING"
            if not summary["production_history_gate_pass"]
            else review["independent_review_status"]
        ),
        "sample_appended": appended,
        "policy": policy,
        "policy_capture": policy_capture,
        "epoch": epoch,
        "history": verification,
        "history_sealed": history_sealed,
        "sealed_terminal_sha256": (
            verification["terminal_sha256"] if history_sealed else None
        ),
        **summary,
        **review,
        "gate_pass": summary["production_history_gate_pass"],
        "source_hashes": source_hashes,
        "execution_authorized": False,
        "claim_status": "OBSERVATION_ACCUMULATION_ONLY",
        "claim_boundary": policy.get("claim_boundary"),
    }
    atomic_write_json(OUTPUT_FILE, result)
    return result


def process_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return ctypes.get_last_error() == 5
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire_lock(*, exit_if_active: bool = False) -> bool:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        existing = load_object(LOCK_FILE)
        owner_pid = int(existing.get("pid") or 0)
        if process_is_running(owner_pid):
            if exit_if_active:
                return False
            raise RuntimeError(f"trading SLO collector already active as PID {owner_pid}")
        LOCK_FILE.unlink(missing_ok=True)
    descriptor = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(descriptor, json.dumps({"pid": os.getpid(), "created_utc": iso_utc(now_utc())}).encode("ascii"))
    finally:
        os.close(descriptor)
    atexit.register(lambda: LOCK_FILE.unlink(missing_ok=True))
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Collect fail-closed trading control-plane SLO evidence.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--loop", action="store_true")
    mode.add_argument("--inspect-sources", action="store_true", help="Read current source diagnostics without acquiring the collector lock or changing history")
    parser.add_argument("--interval-seconds", type=float)
    parser.add_argument("--exit-if-active", action="store_true")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.interval_seconds is not None and (
        not finite_policy_number(args.interval_seconds) or not 0 < args.interval_seconds <= 86400
    ):
        parser.error("--interval-seconds must be finite and within (0, 86400]")
    if args.inspect_sources:
        policy, policy_capture = capture_slo_policy()
        if not policy_capture["valid"]:
            observation = blocked_policy_receipt(now_utc(), policy_capture)
        else:
            observation = evaluate_sources(None, policy)
            policy_recheck = recheck_slo_policy(policy_capture)
            if policy_recheck is not None:
                observation = blocked_policy_receipt(now_utc(), policy_capture, recheck=policy_recheck)
        print(json.dumps({
            **observation,
            "schema": "trading_source_diagnostics_v1",
            "generated_utc": observation.get("observed_utc") or observation["generated_utc"],
            "policy_capture": policy_capture,
            "history_mutated": False, "execution_authorized": False,
            "production_readiness_assessed": False,
            "claim_boundary": "Read-only current-source diagnostics, not an SLO sample or production approval.",
        }, indent=2))
        return 0 if observation.get("healthy") is True else 1
    if not acquire_lock(exit_if_active=args.exit_if_active):
        print(json.dumps({"status": "ALREADY_ACTIVE", "execution_authorized": False}))
        return 0
    while True:
        result = collect()
        print(json.dumps({
            "status": result["status"],
            "sample_count": (result.get("metrics") or {}).get("sample_count", 0),
            "paper_history_gate_pass": result.get("paper_history_gate_pass", False),
            "production_history_gate_pass": result.get("production_history_gate_pass", False),
            "independent_review_pass": result.get("independent_review_pass", False),
            "execution_authorized": False,
        }, indent=2))
        if not args.loop:
            return 0 if not result["status"].startswith("BLOCKED_") and result.get("history", {}).get("chain_valid") is True else 1
        # Invalid policy blocks collection but must not terminate the observer loop.
        interval = args.interval_seconds or (result.get("policy") or {}).get("sample_interval_seconds", 300)
        time.sleep(max(interval, 10.0))


if __name__ == "__main__":
    raise SystemExit(main())
