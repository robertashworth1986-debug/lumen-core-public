from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
POLICY_FILE = ROOT / "config" / "trading_operational_review_policy_v1.json"
EPOCH_FILE = ROOT / "config" / "trading_production_slo_epoch_v1.json"
SLO_FILE = ROOT / "out" / "ops" / "trading_production_slo_latest.json"
RECOVERY_FILE = ROOT / "out" / "ops" / "trading_recovery_window_latest.json"
PROSPECTIVE_ALPHA_FILE = ROOT / "out" / "ops" / "trading_prospective_after_cost_alpha_latest.json"
KIT_RECEIPT_FILE = ROOT / "out" / "ops" / "trading_operational_review_kit_latest.json"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_production_independent_review_latest.json"
SOURCE_FILES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_OPERATIONAL_REVIEW_KIT.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_OPERATIONAL_REVIEW_RETURN.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py",
    POLICY_FILE,
    EPOCH_FILE,
)
ZERO_HASH = "0" * 64

# Load trusted local code, never the executable supplied in a returned package.
_spec = importlib.util.spec_from_file_location(
    "trading_review_input_contract", Path(__file__).with_name("VERIFY_TRADING_REVIEW_INPUTS.py"),
)
if _spec is None or _spec.loader is None:
    raise ImportError("trading review input contract unavailable")
INPUT_CONTRACT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(INPUT_CONTRACT)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def load_object(path: Path) -> dict[str, Any]:
    return INPUT_CONTRACT.load_object(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_value(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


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


def verify_manifest(kit_dir: Path, manifest: dict[str, Any]) -> tuple[bool, str, list[str]]:
    return INPUT_CONTRACT.verify_manifest(kit_dir, manifest)


def verify_history(
    path: Path,
    genesis_previous_sha256: str = ZERO_HASH,
) -> tuple[bool, str, int, list[str]]:
    previous = str(genesis_previous_sha256 or "").strip().lower()
    row_count = 0
    errors: list[str] = []
    if len(previous) != 64 or any(character not in "0123456789abcdef" for character in previous):
        return False, ZERO_HASH, 0, ["genesis_previous_terminal_invalid"]
    if not path.is_file():
        return False, previous, 0, ["history_missing"]
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            core = {key: value for key, value in row.items() if key not in {"sample_sha256", "terminal_sha256"}}
            if str(row.get("previous_terminal_sha256") or "") != previous:
                raise ValueError("previous terminal mismatch")
            sample_hash = sha256_value(core)
            if sample_hash != row.get("sample_sha256"):
                raise ValueError("sample hash mismatch")
            terminal = hashlib.sha256(f"{previous}|{sample_hash}".encode("ascii")).hexdigest()
            if terminal != row.get("terminal_sha256"):
                raise ValueError("terminal hash mismatch")
            previous = terminal
            row_count += 1
        except Exception as exc:
            errors.append(f"line_{line_number}:{exc}")
    return not errors and row_count > 0, previous, row_count, errors


def verify_current_required_sources(
    kit_dir: Path,
    policy: dict[str, Any],
) -> tuple[bool, int, list[str]]:
    errors: list[str] = []
    checked = 0
    for value in policy.get("required_sources") or []:
        relative = Path(str(value).replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts or not str(relative):
            errors.append(f"unsafe_source_path:{relative.as_posix()}")
            continue
        current = ROOT / relative
        snapshot = kit_dir / "snapshot" / relative
        if not current.is_file():
            errors.append(f"current_source_missing:{relative.as_posix()}")
            continue
        if not snapshot.is_file():
            errors.append(f"snapshot_source_missing:{relative.as_posix()}")
            continue
        checked += 1
        if current.stat().st_size != snapshot.stat().st_size or sha256_file(current) != sha256_file(snapshot):
            errors.append(f"current_source_drift:{relative.as_posix()}")
    return not errors, checked, errors


def _verify_return(kit_dir: Path, *, output_file: Path) -> dict[str, Any]:
    kit_dir = kit_dir.resolve()
    policy = load_object(POLICY_FILE)
    manifest = load_object(INPUT_CONTRACT.safe_path(kit_dir, "input_manifest.json"))
    manifest_ok, observed_manifest_terminal, manifest_errors = verify_manifest(kit_dir, manifest)
    if not manifest_ok:
        return failed_input_receipt(output_file, manifest_errors)
    required_paths = [
        "snapshot/" + INPUT_CONTRACT.safe_path(ROOT, str(value).replace("\\", "/")).relative_to(ROOT).as_posix()
        for key in ("required_sources", "required_receipts")
        for value in policy.get(key) or []
    ]
    coverage_errors = [f"required_path_not_bound:{value}" for value in required_paths
                       if value not in {entry["path"] for entry in manifest["entries"]}]
    if coverage_errors:
        return failed_input_receipt(output_file, coverage_errors)
    context = load_object(INPUT_CONTRACT.safe_path(kit_dir, "review_context.json"))
    attestation_path = INPUT_CONTRACT.safe_path(kit_dir, "reviewer_attestation.json")
    attestation = load_object(attestation_path)
    slo = load_object(SLO_FILE)
    current_prospective = load_object(PROSPECTIVE_ALPHA_FILE)
    kit_receipt = load_object(KIT_RECEIPT_FILE)
    required_sources_current, required_source_count, required_source_errors = (
        verify_current_required_sources(kit_dir, policy)
    )
    def bound_snapshot(value: Any) -> Path:
        relative = INPUT_CONTRACT.safe_path(kit_dir / "snapshot", value).relative_to(kit_dir)
        if relative.as_posix() not in {entry["path"] for entry in manifest["entries"]}:
            raise ValueError("review snapshot not manifest-bound")
        return kit_dir / relative

    history_path = bound_snapshot(
        manifest.get("active_history_path") or "out/ops/trading_production_slo_history.jsonl"
    )
    active_relative = history_path.relative_to(kit_dir / "snapshot")
    active_path_safe = True
    genesis_previous = str(manifest.get("genesis_previous_terminal_sha256") or ZERO_HASH).lower()
    history_ok, history_terminal, row_count, history_errors = verify_history(
        history_path,
        genesis_previous,
    )
    epoch = context.get("epoch") or {}
    prior = epoch.get("prior_history") or {}
    prior_required = bool(prior)
    prior_path_safe = True
    prior_history_ok = True
    prior_terminal = ZERO_HASH
    prior_row_count = 0
    prior_history_errors: list[str] = []
    prior_file_hash_matches = True
    if prior_required and prior_path_safe:
        prior_path = bound_snapshot(prior.get("path"))
        prior_history_ok, prior_terminal, prior_row_count, prior_history_errors = verify_history(prior_path)
        prior_file_hash_matches = (
            prior_path.is_file()
            and sha256_file(prior_path) == str(prior.get("file_sha256") or "")
        )
    elif prior_required:
        prior_history_ok = False
        prior_file_hash_matches = False
        prior_history_errors = ["prior_history_path_unsafe"]
    expected_terminal = str(manifest.get("reviewed_history_terminal_sha256") or "")
    current_terminal = str((slo.get("history") or {}).get("terminal_sha256") or "")
    try:
        recovery_relative = RECOVERY_FILE.resolve().relative_to(ROOT.resolve())
    except ValueError:
        recovery_relative = Path("__unsafe_recovery_receipt__")
    recovery_snapshot_path = kit_dir / "snapshot" / recovery_relative
    recovery_snapshot_present = recovery_snapshot_path.is_file()
    recovery_snapshot = load_object(recovery_snapshot_path) if recovery_snapshot_present else {}
    recovery_snapshot_window = recovery_snapshot.get("recovery_window") or {}
    recovery_snapshot_metrics = recovery_snapshot_window.get("metrics") or {}
    context_recovery = context.get("recovery_window") or {}
    try:
        prospective_relative = PROSPECTIVE_ALPHA_FILE.resolve().relative_to(ROOT.resolve())
    except ValueError:
        prospective_relative = Path("__unsafe_prospective_receipt__")
    prospective_snapshot_path = kit_dir / "snapshot" / prospective_relative
    prospective_snapshot_present = prospective_snapshot_path.is_file()
    prospective_snapshot = load_object(prospective_snapshot_path) if prospective_snapshot_present else {}
    prospective_snapshot_sha256 = (
        sha256_file(prospective_snapshot_path) if prospective_snapshot_present else ""
    )
    current_prospective_sha256 = (
        sha256_file(PROSPECTIVE_ALPHA_FILE) if PROSPECTIVE_ALPHA_FILE.is_file() else ""
    )
    expected_prospective_sha256 = str(
        manifest.get("reviewed_prospective_receipt_sha256") or ""
    )
    context_prospective = context.get("prospective_economic_gate") or {}
    snapshot_evaluator = prospective_snapshot.get("independent_evaluator_validation") or {}
    context_evaluator = context_prospective.get("independent_evaluator_validation") or {}
    required_true = [str(value) for value in policy.get("required_true_attestations") or []]

    checks = {
        "kit_receipt_is_production_reviewable": (
            kit_receipt.get("status") == "READY_FOR_INDEPENDENT_REVIEW"
            and kit_receipt.get("reviewable_for_production") is True
        ),
        "kit_id_matches_authoritative_receipt": manifest.get("kit_id") == kit_receipt.get("kit_id"),
        "manifest_terminal_matches_authoritative_receipt": (
            observed_manifest_terminal == kit_receipt.get("manifest_terminal_sha256")
        ),
        "history_terminal_matches_authoritative_receipt": (
            expected_terminal == kit_receipt.get("reviewed_history_terminal_sha256")
        ),
        "kit_is_production_reviewable": manifest.get("reviewable_for_production") is True,
        "manifest_valid": manifest_ok,
        "required_source_snapshots_current": required_sources_current,
        "active_history_path_safe": active_path_safe,
        "active_history_path_matches_context": (
            active_relative.as_posix() == str(context.get("active_history_path") or active_relative.as_posix())
        ),
        "history_chain_valid": history_ok,
        "history_terminal_matches_manifest": history_terminal == expected_terminal,
        "epoch_registry_valid": not epoch or epoch.get("valid") is True,
        "prior_history_path_safe": prior_path_safe,
        "prior_history_chain_valid": prior_history_ok,
        "prior_history_file_hash_matches": prior_file_hash_matches,
        "prior_history_anchor_matches": (
            not prior_required
            or (
                prior_terminal == str(prior.get("terminal_sha256") or "")
                and prior_row_count == int(prior.get("sample_count") or -1)
                and genesis_previous == prior_terminal
            )
        ),
        "current_history_is_sealed": slo.get("history_sealed") is True,
        "current_production_history_gate_pass": slo.get("production_history_gate_pass") is True,
        "current_terminal_matches_reviewed_terminal": current_terminal == expected_terminal,
        "recovery_snapshot_present": recovery_snapshot_present,
        "recovery_snapshot_schema_valid": (
            recovery_snapshot.get("schema") == "trading_recovery_window_readout_v1"
        ),
        "recovery_snapshot_matches_reviewed_history_terminal": (
            recovery_snapshot.get("history_terminal_sha256") == expected_terminal
        ),
        "recovery_context_matches_snapshot": (
            context_recovery.get("status")
            == (recovery_snapshot_window.get("status") or recovery_snapshot.get("status"))
            and context_recovery.get("sample_count")
            == int(recovery_snapshot_metrics.get("sample_count") or 0)
            and context_recovery.get("history_terminal_sha256")
            == recovery_snapshot.get("history_terminal_sha256")
            and context_recovery.get("history_terminal_matches_authoritative_slo") is True
        ),
        "recovery_snapshot_preserves_visibility_only_authority": (
            recovery_snapshot.get("authoritative_history_gate_override") is False
            and recovery_snapshot.get("execution_authorized") is False
            and recovery_snapshot_window.get("authoritative_history_gate_override") is False
            and recovery_snapshot_window.get("visibility_only") is True
            and context_recovery.get("authoritative_history_gate_override") is False
            and context_recovery.get("execution_authorized") is False
        ),
        "prospective_snapshot_present": prospective_snapshot_present,
        "prospective_snapshot_schema_valid": (
            prospective_snapshot.get("schema")
            == "trading_prospective_after_cost_alpha_receipt_v1"
        ),
        "prospective_snapshot_hash_matches_manifest": (
            prospective_snapshot_sha256 == expected_prospective_sha256
        ),
        "prospective_hash_matches_authoritative_kit_receipt": (
            expected_prospective_sha256
            == str(kit_receipt.get("reviewed_prospective_receipt_sha256") or "")
        ),
        "current_prospective_receipt_matches_reviewed_snapshot": (
            current_prospective_sha256 == expected_prospective_sha256
        ),
        "prospective_context_matches_snapshot": (
            context_prospective.get("protocol_id") == prospective_snapshot.get("protocol_id")
            and context_prospective.get("status") == prospective_snapshot.get("status")
            and context_prospective.get("gate_pass")
            is (prospective_snapshot.get("gate_pass") is True)
            and context_evaluator.get("status") == snapshot_evaluator.get("status")
            and context_evaluator.get("gate_pass")
            is (snapshot_evaluator.get("gate_pass") is True)
        ),
        "prospective_snapshot_preserves_no_execution_authority": (
            prospective_snapshot.get("execution_authorized") is False
            and prospective_snapshot.get("capital_movement_allowed") is False
        ),
        "attested_manifest_terminal_matches": (
            str(attestation.get("reviewed_kit_manifest_terminal_sha256") or "")
            == observed_manifest_terminal
        ),
        "attested_history_terminal_matches": (
            str(attestation.get("reviewed_history_terminal_sha256") or "") == expected_terminal
        ),
        "attested_prospective_receipt_hash_matches": (
            str(attestation.get("reviewed_prospective_receipt_sha256") or "")
            == expected_prospective_sha256
        ),
        "reviewer_identity_complete": all(
            str(attestation.get(key) or "").strip()
            for key in ("reviewer_name", "reviewer_organization", "relationship_to_lumencore")
        ),
        "review_period_complete": (
            parse_utc(attestation.get("review_started_utc")) is not None
            and parse_utc(attestation.get("review_completed_utc")) is not None
        ),
        "required_attestations_true": all(attestation.get(key) is True for key in required_true),
        "no_material_exceptions_listed": not list(attestation.get("material_exceptions") or []),
        "signature_complete": all(
            str(attestation.get(key) or "").strip() for key in ("signature", "signature_date")
        ),
    }
    started = parse_utc(attestation.get("review_started_utc"))
    completed = parse_utc(attestation.get("review_completed_utc"))
    checks["review_period_ordered"] = started is not None and completed is not None and completed >= started
    failed = [name for name, passed in checks.items() if not passed]
    passed = not failed
    reviewer_identity_hash = sha256_value(
        {
            "reviewer_name": attestation.get("reviewer_name"),
            "reviewer_organization": attestation.get("reviewer_organization"),
            "reviewer_contact": attestation.get("reviewer_contact"),
        }
    )
    result = {
        "schema": "trading_production_independent_review_receipt_v1",
        "generated_utc": iso_utc(now_utc()),
        "status": "PASS" if passed else "FAIL",
        "independent_review_pass": passed,
        "kit_id": manifest.get("kit_id"),
        "kit_manifest_terminal_sha256": observed_manifest_terminal,
        "reviewed_history_terminal_sha256": expected_terminal,
        "reviewed_history_row_count": row_count,
        "reviewed_prospective_receipt_sha256": expected_prospective_sha256,
        "reviewed_prospective_status": prospective_snapshot.get("status"),
        "reviewed_prospective_gate_pass": prospective_snapshot.get("gate_pass") is True,
        "current_prospective_receipt_sha256": current_prospective_sha256,
        "reviewer_attestation_sha256": sha256_file(attestation_path),
        "reviewer_identity_sha256": reviewer_identity_hash,
        "checks": checks,
        "failed_checks": failed,
        "manifest_errors": manifest_errors,
        "history_errors": history_errors,
        "prior_history_errors": prior_history_errors,
        "required_source_snapshot_count": required_source_count,
        "required_source_errors": required_source_errors,
        "source_hashes": {
            str(path.relative_to(ROOT)).replace("\\", "/"): sha256_file(path)
            for path in SOURCE_FILES
            if path.is_file()
        },
        "execution_authorized": False,
        "claim_boundary": policy.get("claim_boundary"),
    }
    atomic_json(output_file, result)
    return result


def failed_input_receipt(output_file: Path, errors: list[str]) -> dict[str, Any]:
    result = {
        "schema": "trading_production_independent_review_receipt_v1",
        "generated_utc": iso_utc(now_utc()), "status": "FAIL",
        "independent_review_pass": False, "execution_authorized": False,
        "checks": {"manifest_valid": False}, "failed_checks": ["manifest_valid"],
        "manifest_errors": errors,
        "claim_boundary": "Input validation failed before reviewer evidence could be accepted. No execution authority.",
    }
    atomic_json(output_file, result)
    return result


def verify_return(kit_dir: Path, *, output_file: Path = OUTPUT_FILE) -> dict[str, Any]:
    try:
        return _verify_return(kit_dir, output_file=output_file)
    except (ValueError, OSError, TypeError, AttributeError, KeyError):
        # Replace any previous PASS without echoing private or malformed input bodies.
        return failed_input_receipt(output_file, ["review_input_unreadable_or_invalid"])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify a returned independent trading operational review.")
    parser.add_argument("--kit-dir", required=True)
    return parser.parse_args()


def main() -> int:
    result = verify_return(Path(parse_args().kit_dir))
    print(json.dumps({"status": result["status"], "independent_review_pass": result["independent_review_pass"], "failed_checks": result["failed_checks"], "execution_authorized": False}, indent=2))
    return 0 if result["independent_review_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
