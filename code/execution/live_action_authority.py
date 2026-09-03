from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


DEFAULT_AUTHORITY_TTL_SEC = 300
RECEIPT_SCHEMA = "live_action_time_approval_receipt_v2"
AUTHORIZATION_SCOPE = "single_live_stack_start"
CANONICAL_RUNTIME_PATH = "config/runtime_control.json"
_INVENTORY_HALTS: set[str] = set()
_INVENTORY_HALT_LOCK = threading.Lock()


def process_binding(pid: Optional[int] = None) -> dict[str, Any]:
    """Read OS process identity, never permission. PID alone is reusable."""
    pid = os.getpid() if pid is None else pid
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("invalid_process_id")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION only.
        if not handle:
            raise OSError("process_identity_unavailable")
        try:
            creation, exited, system, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(v) for v in (creation, exited, system, user))):
                raise OSError("process_identity_unavailable")
            ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            if ticks <= 0:
                raise ValueError("invalid_process_creation_time")
            identity = f"windows-filetime:{ticks}"
        finally:
            kernel.CloseHandle(handle)
    elif sys.platform.startswith("linux"):
        # comm may contain whitespace and parentheses; field 22 is starttime.
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        fields = stat[stat.rindex(")") + 2:].split()
        ticks = int(fields[19])
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        if ticks <= 0 or not boot:
            raise ValueError("invalid_process_creation_time")
        identity = f"linux:{boot}:{ticks}"
    else:
        raise OSError("process_identity_platform_unsupported")
    return {"pid": pid, "creation_identity": identity}


def _inventory_halt_key(runtime_path: Path) -> str:
    return os.path.normcase(os.path.abspath(runtime_path))


def inventory_interlock_status(runtime_path: Path) -> dict[str, bool]:
    """Any marker, including corrupt/unreadable state, blocks live authority."""
    key = _inventory_halt_key(runtime_path)
    with _INVENTORY_HALT_LOCK:
        if key in _INVENTORY_HALTS:
            return {"blocked": True, "process_latched": True}
    marker = Path(runtime_path).with_name(Path(runtime_path).name + ".inventory-halt")
    try:
        marker.lstat()
    except FileNotFoundError:
        return {"blocked": False, "process_latched": False}
    except OSError:
        return {"blocked": True, "process_latched": False}
    return {"blocked": True, "process_latched": False}


def trip_inventory_interlock(runtime_path: Path, *, reason: str, symbol: str,
                             now: datetime, details: Optional[dict] = None) -> dict:
    """Latch before IO; never clear automatically or cancel orders here."""
    runtime_path = Path(runtime_path)
    with _INVENTORY_HALT_LOCK:
        _INVENTORY_HALTS.add(_inventory_halt_key(runtime_path))
    marker = runtime_path.with_name(runtime_path.name + ".inventory-halt")
    result = {"attempted": True, "process_latched": True, "persisted": False,
              "applied": False, "kill_switch": True, "reason": "inventory_reconciliation_required"}
    try:
        # Exclusive creation preserves the first incident. Even a partial marker blocks.
        with marker.open("x", encoding="utf-8") as handle:
            json.dump({"schema": "inventory_halt_v1", "generated_utc": now.isoformat(),
                       "reason": "inventory_reconciliation_required"}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        result["persisted"] = True
    except FileExistsError:
        result["persisted"] = True
    except Exception:
        result["persistence_error"] = "inventory_halt_write_failed"
    temp_path = None
    try:
        raw = runtime_path.read_bytes()
        runtime = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        if not isinstance(runtime, dict):
            raise ValueError("runtime_not_object")
        runtime.update({"kill_switch": True, "allow_live_orders": False,
                        "safety_auto_kill_source": "live_executor_inventory_discrepancy",
                        "safety_auto_kill_reason": str(reason), "safety_auto_kill_symbol": str(symbol),
                        "safety_auto_kill_trip_utc": now.isoformat()})
        if isinstance(details, dict):
            runtime["safety_auto_kill_context"] = {
                str(k): v for k, v in details.items() if type(v) in (str, int, float, bool) or v is None}
        encoded = json.dumps(runtime, indent=2, allow_nan=False)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=runtime_path.parent,
                                         prefix=".inventory-stop-", suffix=".tmp", delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        if runtime_path.read_bytes() != raw:
            raise ValueError("runtime_changed")
        os.replace(temp_path, runtime_path)
        result["applied"] = True
    except Exception:
        result["runtime_error"] = "inventory_runtime_disarm_failed"
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return result
PROMOTION_REQUIREMENTS = {
    "CONTROL_REVIEW": {"paper_safety_pass", "canonical_reconciliation_current", "code_risk_guarded_review", "canonical_runtime_paper_only", "rolling_performance_claim_paper_only", "claim_surface_watchdog_current"},
    "PAPER_OPERATIONS": {"control_review_pass", "paper_observation_heartbeat_fresh", "provider_backed_symbol_universe_current", "operator_queue_lifecycle_reconciled", "operator_queue_empty"},
    "INDEPENDENT_REPRODUCTION": {"control_review_pass", "bounded_reproducibility_pass", "artifact_hash_lock_complete", "current_runner_matches_locked_kit", "independent_attestation_complete", "external_validation_complete"},
    "ECONOMIC_PROMOTION": {"paper_operations_pass", "independent_reproduction_pass", "robust_edge_gate_pass", "prospective_after_cost_gate_pass"},
    "LIMITED_LIVE_ELIGIBILITY": {"economic_promotion_pass", "public_release_current", "security_review_pass", "incident_drill_pass", "source_bound_daily_accounting_current"},
}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def validate_promotion_audit(path: Path, *, expected_sha256: Optional[str] = None,
                             now: Optional[datetime] = None) -> dict[str, Any]:
    """Check the local readiness receipt, not human consent or external certification."""
    reasons = []
    digest = ""
    try:
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        audit = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        if not isinstance(audit, dict):
            raise ValueError("audit is not an object")
    except (OSError, ValueError, UnicodeError):
        return {"eligible": False, "reasons": ["promotion_audit_unreadable"],
                "audit_sha256": digest, "execution_authorized": False}
    if expected_sha256 is not None and expected_sha256 != digest:
        reasons.append("promotion_audit_hash_mismatch")
    if audit.get("schema") != "trading_stack_safety_audit_v4":
        reasons.append("promotion_audit_schema_mismatch")
    if audit.get("posture") != "PAPER_OK" or audit.get("blockers") != []:
        reasons.append("promotion_audit_paper_safety_failed")
    if audit.get("execution_authorized") is not False:
        reasons.append("promotion_audit_authority_claim_invalid")
    try:
        generated = datetime.fromisoformat(str(audit.get("generated_utc", "")).replace("Z", "+00:00"))
        reference = now or datetime.now(timezone.utc)
        if generated.tzinfo is None or reference.tzinfo is None:
            raise ValueError("explicit timezone required")
        age = (reference - generated).total_seconds()
        if not 0 <= age <= DEFAULT_AUTHORITY_TTL_SEC:
            reasons.append("promotion_audit_stale_or_future")
    except (ValueError, TypeError, OverflowError):
        reasons.append("promotion_audit_timestamp_invalid")
    readiness = audit.get("institutional_readiness")
    stages = readiness.get("stages") if isinstance(readiness, dict) else None
    if not isinstance(stages, list) or any(not isinstance(row, dict) for row in stages):
        reasons.append("promotion_stages_invalid")
        stages = []
    for stage_id, required_ids in PROMOTION_REQUIREMENTS.items():
        matches = [row for row in stages if row.get("stage") == stage_id]
        if len(matches) != 1:
            reasons.append(f"promotion_stage_missing_or_duplicate:{stage_id}")
            continue
        stage = matches[0]
        requirements = stage.get("requirements")
        valid = stage.get("passed") is True and stage.get("blockers") == []
        if not isinstance(requirements, list) or not requirements:
            valid = False
        else:
            ids = []
            for row in requirements:
                if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                    valid = False
                    continue
                ids.append(row["id"])
                if row.get("passed") is not True:
                    valid = False
            valid = valid and len(ids) == len(set(ids)) and required_ids.issubset(ids)
        if not valid:
            reasons.append(f"promotion_stage_failed:{stage_id}")
    return {"eligible": not reasons, "reasons": reasons, "audit_sha256": digest,
            "execution_authorized": False}


def parse_utc(value: Any) -> Optional[datetime]:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_live_action_authority(
    runtime_path: Path,
    receipt_path: Path,
    controller: Optional[str] = None,
    ttl_seconds: int = DEFAULT_AUTHORITY_TTL_SEC,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Validate short-lived, hash-bound live authority without exposing receipt contents."""
    runtime_path = Path(runtime_path)
    receipt_path = Path(receipt_path)
    reasons: list[str] = []
    if inventory_interlock_status(runtime_path)["blocked"]:
        reasons.append("inventory_reconciliation_interlock")
    runtime: dict[str, Any] = {}
    receipt: dict[str, Any] = {}
    runtime_sha256 = ""
    receipt_age_sec: Optional[float] = None

    if not runtime_path.exists():
        reasons.append("runtime_missing")
    else:
        try:
            runtime_raw = runtime_path.read_bytes()
            loaded_runtime = json.loads(runtime_raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
            if isinstance(loaded_runtime, dict):
                runtime = loaded_runtime
                runtime_sha256 = hashlib.sha256(runtime_raw).hexdigest()
            else:
                reasons.append("runtime_not_object")
        except Exception:
            reasons.append("runtime_unreadable")

    mode = str(runtime.get("mode") or runtime.get("runtime_mode") or "").strip().lower()
    allow_live_orders = runtime.get("allow_live_orders") is True
    paper_enabled = runtime.get("paper_enabled") is True
    kill_switch = runtime.get("kill_switch") is True
    for flag in ("allow_live_orders", "paper_enabled", "kill_switch"):
        if type(runtime.get(flag)) is not bool:
            reasons.append(f"runtime_flag_invalid:{flag}")
    if mode != "live":
        reasons.append("runtime_mode_not_live")
    if not allow_live_orders:
        reasons.append("live_orders_not_armed")
    if paper_enabled:
        reasons.append("paper_mode_conflict")
    if kill_switch:
        reasons.append("kill_switch_enabled")

    if not receipt_path.exists():
        reasons.append("action_receipt_missing")
    else:
        try:
            loaded_receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
            if isinstance(loaded_receipt, dict):
                receipt = loaded_receipt
            else:
                reasons.append("action_receipt_not_object")
        except Exception:
            reasons.append("action_receipt_unreadable")

    if receipt:
        receipt_controller = str(receipt.get("controller") or "").strip()
        if receipt.get("schema") != RECEIPT_SCHEMA:
            reasons.append("action_receipt_schema_mismatch")
        if not receipt_controller:
            reasons.append("action_receipt_controller_missing")
        elif controller is not None and receipt_controller != str(controller).strip():
            reasons.append("action_receipt_controller_mismatch")
        if receipt.get("human_unlock_verified") is not True:
            reasons.append("human_unlock_not_verified")
        if receipt.get("exact_action_time_phrase_verified") is not True:
            reasons.append("action_time_phrase_not_verified")
        if receipt.get("authorization_scope") != AUTHORIZATION_SCOPE:
            reasons.append("action_receipt_scope_mismatch")
        if receipt.get("reusable_for_restart") is not False:
            reasons.append("action_receipt_reusable_or_unspecified")
        binding = receipt.get("process_binding")
        if (not isinstance(binding, dict) or set(binding) != {"pid", "creation_identity"}
                or type(binding.get("pid")) is not int
                or not isinstance(binding.get("creation_identity"), str)):
            reasons.append("action_receipt_process_binding_invalid")
        else:
            try:
                if binding != process_binding():
                    reasons.append("action_receipt_process_mismatch")
            except Exception:
                reasons.append("action_receipt_process_identity_unavailable")
        if receipt.get("runtime_control_path") != CANONICAL_RUNTIME_PATH:
            reasons.append("action_receipt_runtime_path_mismatch")
        if not runtime_sha256 or receipt.get("armed_runtime_sha256") != runtime_sha256:
            reasons.append("action_receipt_runtime_hash_mismatch")

        generated_at = parse_utc(receipt.get("generated_utc"))
        if generated_at is None:
            reasons.append("action_receipt_timestamp_invalid")
        else:
            reference = now or datetime.now(timezone.utc)
            if reference.tzinfo is None:
                reference = reference.replace(tzinfo=timezone.utc)
            receipt_age_sec = (reference.astimezone(timezone.utc) - generated_at).total_seconds()
            if receipt_age_sec < -5.0:
                reasons.append("action_receipt_timestamp_in_future")
            if receipt_age_sec > max(1, int(ttl_seconds)):
                reasons.append("action_receipt_expired")

        expected_audit_hash = receipt.get("safety_audit_sha256")
        if (not isinstance(expected_audit_hash, str) or len(expected_audit_hash) != 64
                or any(c not in "0123456789abcdef" for c in expected_audit_hash)):
            reasons.append("action_receipt_safety_audit_hash_invalid")
        else:
            audit_path = runtime_path.parent.parent / "out" / "ops" / "trading_stack_safety_audit_latest.json"
            promotion = validate_promotion_audit(audit_path, expected_sha256=expected_audit_hash, now=now)
            reasons.extend(promotion["reasons"])

    return {
        "authorized": not reasons,
        "reasons": reasons,
        "runtime": {
            "mode": mode,
            "allow_live_orders": allow_live_orders,
            "paper_enabled": paper_enabled,
            "kill_switch": kill_switch,
        },
        "runtime_sha256": runtime_sha256,
        "receipt_present": receipt_path.exists(),
        "receipt_age_sec": round(receipt_age_sec, 3) if receipt_age_sec is not None else None,
        "receipt_ttl_sec": max(1, int(ttl_seconds)),
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Read-only live-promotion eligibility check")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check-promotion-audit", type=Path)
    modes.add_argument("--process-identity", type=int, help="Read-only OS identity for an existing process")
    args = parser.parse_args()
    if args.process_identity is not None:
        try:
            print(json.dumps({"process_binding": process_binding(args.process_identity),
                              "execution_authorized": False}, sort_keys=True))
        except Exception:
            print(json.dumps({"error": "process_identity_unavailable", "execution_authorized": False}))
            raise SystemExit(1)
        raise SystemExit(0)
    result = validate_promotion_audit(args.check_promotion_audit)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["eligible"] else 1)
