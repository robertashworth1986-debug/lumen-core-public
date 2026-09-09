from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
from typing import Any
import zipfile


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
POLICY_FILE = ROOT / "config" / "trading_operational_review_policy_v1.json"
EPOCH_FILE = ROOT / "config" / "trading_production_slo_epoch_v1.json"
RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
SLO_FILE = ROOT / "out" / "ops" / "trading_production_slo_latest.json"
RECOVERY_FILE = ROOT / "out" / "ops" / "trading_recovery_window_latest.json"
PROSPECTIVE_ALPHA_FILE = ROOT / "out" / "ops" / "trading_prospective_after_cost_alpha_latest.json"
OUTPUT_ROOT = ROOT / "out" / "trading_operational_review"
RECEIPT_FILE = ROOT / "out" / "ops" / "trading_operational_review_kit_latest.json"
SOURCE_FILES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_OPERATIONAL_REVIEW_KIT.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_OPERATIONAL_REVIEW_RETURN.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py",
    ROOT / "code" / "ops" / "BUILD_TRADING_RECOVERY_READOUT.py",
    ROOT / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py",
    ROOT / "code" / "ops" / "VERIFY_TRADING_SETTLEMENT_REVIEW.py",
    POLICY_FILE,
    EPOCH_FILE,
    ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json",
    ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json",
)
ZERO_HASH = "0" * 64
RECONCILIATION_SOURCES = (
    "code/execution/__init__.py",
    "code/execution/daily_loss_window.py",
    "code/execution/risk_kernel.py",
    "tests/test_daily_loss_window.py",
    "tests/test_execution_daily_accounting.py",
    "tests/test_risk_kernel.py",
    "code/governance/__init__.py",
    "code/governance/external_action_gate.py",
    "code/governance/kraken_capture_approval.py",
    "tests/test_external_action_gate.py",
    "tests/test_kraken_capture_approval.py",
    "code/execution/order_submission_journal.py",
    "code/execution/kraken_order_evidence_capture.py",
    "code/execution/kraken_ledger_reconciliation.py",
    "code/execution/kraken_spot_cost_basis.py",
    "tests/test_order_submission_journal.py",
    "tests/test_order_record_reconciliation.py",
    "tests/test_kraken_order_evidence_capture.py",
    "tests/test_kraken_ledger_reconciliation.py",
    "tests/test_kraken_spot_cost_basis.py",
    "docs/TRADING_PROVIDER_RECONCILIATION_CONTRACT.md",
)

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


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.rstrip() + "\n", encoding="utf-8")


def safe_relative(value: str) -> Path:
    relative = Path(value.replace("\\", "/"))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"unsafe policy path: {value}")
    return relative


def sanitized_receipt(relative: Path, source: Path) -> bytes:
    if relative.as_posix().endswith("trading_control_plane_monitor_verification_latest.json"):
        payload = load_object(source)
        for row in payload.get("tasks") or []:
            row.pop("process_ids", None)
        return (json.dumps(payload, indent=2, ensure_ascii=True) + "\n").encode("utf-8")
    return source.read_bytes()


def verify_protocol_sources(root: Path, policy: dict[str, Any]) -> dict[str, str]:
    protocol_path = policy.get("prospective_protocol_path")
    if protocol_path is None:
        return {}
    allowed = {safe_relative(str(value)).as_posix() for value in policy.get("required_sources") or []}

    def approved_path(value: str) -> Path:
        relative = safe_relative(value)
        path = root / relative
        if relative.as_posix() not in allowed:
            raise ValueError(f"protocol artifact not approved for review: {relative}")
        if path.resolve() != root.resolve() / relative:
            raise ValueError(f"redirected protocol artifact: {relative}")
        if not path.is_file():
            raise FileNotFoundError(f"protocol artifact missing: {relative}")
        return path

    protocol = load_object(approved_path(str(protocol_path)))
    # Reuse the evaluator's artifact contract; never import copied candidate code.
    validator_path = Path(__file__).with_name("VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py")
    spec = importlib.util.spec_from_file_location("review_artifact_contract", validator_path)
    if spec is None or spec.loader is None:
        raise ValueError("evaluator artifact contract unavailable")
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)
    bindings = validator.source_artifact_manifest(protocol)
    if not bindings:
        raise ValueError("protocol artifact manifest is empty")

    def verify(path_value: str, digest: str) -> None:
        path = approved_path(path_value)
        if not validator.is_sha256(digest) or sha256_file(path) != digest:
            raise ValueError(f"protocol artifact hash mismatch: {path_value}")

    for path_value, digest in bindings.items():
        verify(path_value, digest)
    candidate = load_object(approved_path(protocol["candidate"]["parameter_manifest_path"]))
    adapter = (candidate.get("candidate_scope") or {}).get("provider_aligned_market_data_adapter") or {}
    qualification = adapter.get("qualification_receipt_path")
    qualification_hash = adapter.get("qualification_receipt_sha256")
    if not qualification or not qualification_hash:
        raise ValueError("candidate adapter qualification binding missing")
    verify(qualification, qualification_hash)
    if qualification in bindings and bindings[qualification] != qualification_hash:
        raise ValueError("conflicting adapter qualification binding")
    return {**bindings, qualification: qualification_hash}


def manifest_for(kit_dir: Path) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    terminal = ZERO_HASH
    excluded = {"input_manifest.json", "reviewer_attestation.json", "review_return_verification.json"}
    files = sorted(
        (path for path in kit_dir.rglob("*") if path.is_file() and path.relative_to(kit_dir).as_posix() not in excluded),
        key=lambda path: path.relative_to(kit_dir).as_posix().lower(),
    )
    for path in files:
        relative = path.relative_to(kit_dir).as_posix()
        INPUT_CONTRACT.safe_path(kit_dir, relative)
        digest = sha256_file(path)
        size = path.stat().st_size
        terminal = hashlib.sha256(
            f"{terminal}\n{relative}\n{digest}\n{size}".encode("utf-8")
        ).hexdigest()
        entries.append({"path": relative, "sha256": digest, "bytes": size})
    return {
        "schema": "trading_operational_review_manifest_v1",
        "entry_count": len(entries),
        "entries": entries,
        "terminal_chain_sha256": terminal,
    }


def readme(
    reviewable: bool,
    terminal: str,
    boundary: str,
    prospective: dict[str, Any],
    recovery: dict[str, Any],
    reconciliation: dict[str, Any],
) -> str:
    status = "PRODUCTION_REVIEWABLE" if reviewable else "PRELIMINARY_NOT_PRODUCTION_REVIEWABLE"
    evaluator = prospective.get("independent_evaluator_validation") or {}
    return f"""# LumenCore Trading Operational Review Kit

Status: `{status}`

Reviewed SLO terminal SHA-256: `{terminal}`

Prospective economic protocol: `{prospective.get('protocol_id') or 'UNSPECIFIED'}`

Prospective economic status: `{prospective.get('status') or 'UNAVAILABLE'}`

Independent evaluator gate: `{evaluator.get('status') or 'UNAVAILABLE'}`

Recovery-window status: `{recovery.get('status') or 'UNAVAILABLE'}`

Recovery-window duration: `{recovery.get('observation_hours') or 0} hours`

Recovery-window authority override: `{recovery.get('authoritative_history_gate_override') is True}`

1. Run `python VERIFY_INPUTS.py` before reviewing any content.
   Compare its terminal hash with the original, separately supplied kit receipt.
   A self-consistent manifest alone does not authenticate the sender or prove completeness.
2. Review the source snapshot, paper-only authority context, monitor recovery design, security receipt,
   incident drill, safety audit, SLO history, prospective after-cost protocol, and evaluator gate.
3. Do not add credentials, account identifiers, order identifiers, or private meeting information.
4. Complete `reviewer_attestation.json` without modifying any manifest-bound file.
5. Return the completed attestation with this kit to the requester.

This operational kit may be reviewable while the prospective economic gate remains blocked. A review of
controls does not establish alpha, after-cost profitability, capacity, or permission to trade live capital.
The recovery window is visibility-only and cannot erase failed history or override the authoritative gate.

## Provider Reconciliation Source Review

Snapshot status: `{reconciliation['status']}`

This section inventories source and tests only. The kit builder does not run the tests,
contact a provider, or establish successful reconciliation of a real account.
When included, start with `snapshot/docs/TRADING_PROVIDER_RECONCILIATION_CONTRACT.md`.
Inspect acknowledged-order intent and fills, native-asset ledger replay, whole-window linkage,
partial/unfilled terminal orders, duplicate prevention, source-mutation rejection, and
the receipt-store binding that consumes one exact approval before each capture request.
The USD spot FIFO diagnostic additionally reviews supplied opening lots, partial-lot costs,
actual USD ledger fees and cost conservation. Its opening costs remain unverified inputs,
not provider accounting. Its output is ineligible for the live daily-loss window and tax reporting.
The included tests use synthetic records or mocked HTTP; do not run capture against a real
account as part of this review. No credentials or raw account exports belong in this kit.

Still required before production consideration: approved account-bound capture, independent
replay, opening cost basis, native fee valuation, corrections, and an operator-reviewed durable
recovery transition. A consistent supplied export cannot establish account authenticity or
complete accounting. Including these sources grants no journal-clearing or execution authority.

{boundary}
"""


def input_verifier_script() -> str:
    return Path(__file__).with_name("VERIFY_TRADING_REVIEW_INPUTS.py").read_text(encoding="utf-8")


def block_input_build(status: str, reason: str) -> None:
    atomic_json(RECEIPT_FILE, {
        "schema": "trading_operational_review_kit_receipt_v1",
        "generated_utc": iso_utc(now_utc()), "status": status,
        "kit_built": False, "reviewable_for_production": False,
        "independently_reviewed": False, "execution_authorized": False,
        "failed_checks": [reason],
        "claim_boundary": "Input capture or snapshot consistency failed. Prior successful receipt is superseded; no reviewer-ready ZIP or execution authority is established.",
    })


def verify_snapshot_consistency(
    snapshot: Path, captures: dict[str, tuple[dict[str, Any], str]],
    active_history_relative: Path, genesis: str, terminal: str,
) -> dict[str, Any]:
    failure = None
    try:
        for path in (POLICY_FILE, SLO_FILE, RECOVERY_FILE):
            relative = path.relative_to(ROOT).as_posix()
            copied = INPUT_CONTRACT.safe_path(snapshot, relative)
            if sha256_file(copied) != captures[relative][1]:
                failure = "decision_snapshot_changed"
                break
        if failure is None:
            for path in (POLICY_FILE, RUNTIME_FILE):
                relative = path.relative_to(ROOT).as_posix()
                INPUT_CONTRACT.safe_path(ROOT, relative)
                if sha256_file(path) != captures[relative][1]:
                    failure = "configuration_changed_during_capture"
                    break
        captured_slo = captures[SLO_FILE.relative_to(ROOT).as_posix()][0]
        captured_policy = captures[POLICY_FILE.relative_to(ROOT).as_posix()][0]
        epoch_required = "config/trading_production_slo_epoch_v1.json" in captured_policy.get("required_sources", [])
        if failure is None and epoch_required and not INPUT_CONTRACT.verify_epoch_binding(snapshot, captured_slo.get("epoch")):
            failure = "epoch_snapshot_unbound"
        history_ok, observed_terminal, rows, _ = INPUT_CONTRACT.verify_history(
            INPUT_CONTRACT.safe_path(snapshot, active_history_relative.as_posix()), genesis,
            epoch=captured_slo.get("epoch"), require_epoch=epoch_required,
        )
        expected_rows = (captures[SLO_FILE.relative_to(ROOT).as_posix()][0].get("metrics") or {}).get("sample_count")
        if failure is None and (not history_ok or observed_terminal != terminal or type(expected_rows) is not int or rows != expected_rows):
            failure = "history_snapshot_unbound"
    except (ValueError, OSError, TypeError, KeyError, RecursionError, OverflowError):
        failure = "snapshot_input_unreadable_or_invalid"
    if failure:
        block_input_build("BLOCKED_INPUT_SNAPSHOT_INCONSISTENT", failure)
        raise ValueError("snapshot consistency failed: " + failure)
    return {
        "passed": True, "history_chain_verified": True, "history_rows": rows,
        "history_sample_admission_verified": True,
        "epoch_configuration_binding_required": epoch_required,
        "history_terminal_sha256": observed_terminal,
        "captured_input_sha256": {path: captured[1] for path, captured in captures.items()},
        "runtime_capture_is_public_projection_only": True,
        "claim_boundary": "Consistency of this supplied snapshot, not current provider authenticity, uninterrupted operation or an adversarial atomic snapshot guarantee.",
    }


def build_kit(*, kit_id: str, allow_preliminary: bool = False) -> dict[str, Any]:
    captures = {}
    try:
        for path in (POLICY_FILE, SLO_FILE, RECOVERY_FILE, RUNTIME_FILE):
            relative = path.relative_to(ROOT).as_posix()
            captures[relative] = INPUT_CONTRACT.load_object_with_sha256(INPUT_CONTRACT.safe_path(ROOT, relative))
    except (ValueError, OSError, TypeError, RecursionError):
        block_input_build("BLOCKED_INPUT_CAPTURE_INVALID", "decision_input_unreadable_or_invalid")
        raise ValueError("input capture failed") from None
    policy = captures[POLICY_FILE.relative_to(ROOT).as_posix()][0]
    slo = captures[SLO_FILE.relative_to(ROOT).as_posix()][0]
    recovery = captures[RECOVERY_FILE.relative_to(ROOT).as_posix()][0]
    runtime, runtime_sha256 = captures[RUNTIME_FILE.relative_to(ROOT).as_posix()]
    history_sealed = slo.get("history_sealed") is True
    production_gate = slo.get("production_history_gate_pass") is True
    terminal = str((slo.get("history") or {}).get("terminal_sha256") or "")
    recovery_window = recovery.get("recovery_window") or {}
    recovery_bound = bool(
        recovery.get("schema") == "trading_recovery_window_readout_v1"
        and recovery.get("history_terminal_sha256") == terminal
        and recovery.get("authoritative_history_gate_override") is False
        and recovery.get("execution_authorized") is False
        and recovery_window.get("authoritative_history_gate_override") is False
        and recovery_window.get("visibility_only") is True
    )
    epoch = slo.get("epoch") or {}
    active_history_relative = safe_relative(
        str(epoch.get("active_history_path") or "out/ops/trading_production_slo_history.jsonl")
    )
    genesis_previous_terminal = str(
        epoch.get("genesis_previous_terminal_sha256") or "0" * 64
    )
    reviewable = history_sealed and production_gate and len(terminal) == 64 and recovery_bound
    if not reviewable and not allow_preliminary:
        blocked_status = (
            "BLOCKED_RECOVERY_RECEIPT_UNBOUND"
            if history_sealed and production_gate and len(terminal) == 64 and not recovery_bound
            else "BLOCKED_HISTORY_NOT_SEALED"
        )
        result = {
            "schema": "trading_operational_review_kit_receipt_v1",
            "generated_utc": iso_utc(now_utc()),
            "status": blocked_status,
            "kit_built": False,
            "reviewable_for_production": False,
            "sample_count": int((slo.get("metrics") or {}).get("sample_count") or 0),
            "reviewed_history_terminal_sha256": terminal or None,
            "execution_authorized": False,
            "claim_boundary": policy.get("claim_boundary"),
        }
        atomic_json(RECEIPT_FILE, result)
        return result

    if not kit_id or Path(kit_id).name != kit_id:
        raise ValueError("kit-id must be one directory name")
    kit_dir = OUTPUT_ROOT / kit_id
    if kit_dir.exists():
        raise FileExistsError(f"refusing to overwrite review kit: {kit_dir}")
    snapshot = kit_dir / "snapshot"

    required: list[tuple[Path, bool]] = []
    for value in policy.get("required_sources") or []:
        required.append((safe_relative(str(value)), False))
    for value in policy.get("required_receipts") or []:
        required.append((safe_relative(str(value)), True))
    for path, is_receipt in ((POLICY_FILE, False), (SLO_FILE, True), (RECOVERY_FILE, True), (PROSPECTIVE_ALPHA_FILE, True)):
        relative = path.relative_to(ROOT)
        if relative not in {item for item, _ in required}:
            required.append((relative, is_receipt))
    if active_history_relative not in {path for path, _ in required}:
        required.append((active_history_relative, True))
    for relative, _ in required:
        INPUT_CONTRACT.safe_path(ROOT, relative.as_posix())
    missing = [path.as_posix() for path, _ in required if not (ROOT / path).is_file()]
    if missing:
        raise FileNotFoundError("required review artifacts missing: " + ", ".join(missing))

    protocol_sources = verify_protocol_sources(ROOT, policy)
    snapshot.mkdir(parents=True)

    for relative, is_receipt in required:
        source = ROOT / relative
        target = snapshot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if is_receipt:
            target.write_bytes(sanitized_receipt(relative, source))
        else:
            shutil.copy2(source, target)

    if verify_protocol_sources(snapshot, policy) != protocol_sources:
        raise ValueError("protocol source bindings changed during snapshot")
    consistency = verify_snapshot_consistency(
        snapshot, captures, active_history_relative, genesis_previous_terminal, terminal,
    )
    approved_sources = {path.as_posix() for path, is_receipt in required if not is_receipt}
    reconciliation_hashes = {
        path: sha256_file(snapshot / path)
        for path in RECONCILIATION_SOURCES if path in approved_sources
    }
    reconciliation_context = {
        "status": "SOURCE_SNAPSHOT_INCLUDED" if len(reconciliation_hashes) == len(RECONCILIATION_SOURCES)
        else "SOURCE_SNAPSHOT_INCOMPLETE",
        "source_hashes": reconciliation_hashes,
        "missing_sources": [path for path in RECONCILIATION_SOURCES if path not in reconciliation_hashes],
        "evidence_class": "SOURCE_AND_SYNTHETIC_TESTS_ONLY",
        "tests_executed_by_kit_builder": False,
        "authenticated_account_reconciliation_verified": False,
        "accounting_complete": False,
        "independently_reviewed": False,
        "journal_clear_authorized": False,
        "execution_authorized": False,
    }
    prospective_snapshot = snapshot / PROSPECTIVE_ALPHA_FILE.relative_to(ROOT)
    prospective = load_object(prospective_snapshot)
    prospective_receipt_sha256 = sha256_file(prospective_snapshot)
    evaluator = prospective.get("independent_evaluator_validation") or {}
    prospective_context = {
        "schema": prospective.get("schema"),
        "generated_utc": prospective.get("generated_utc"),
        "status": prospective.get("status"),
        "protocol_id": prospective.get("protocol_id"),
        "protocol_sha256": prospective.get("protocol_sha256"),
        "candidate_id": prospective.get("candidate_id"),
        "configured_venue": prospective.get("configured_venue"),
        "protocol_frozen": prospective.get("protocol_frozen") is True,
        "evaluation_complete": prospective.get("evaluation_complete") is True,
        "gate_pass": prospective.get("gate_pass") is True,
        "after_cost": prospective.get("after_cost") is True,
        "prospective": prospective.get("prospective") is True,
        "independent_evaluator_validation": {
            "status": evaluator.get("status"),
            "gate_pass": evaluator.get("gate_pass") is True,
            "failed_checks": list(evaluator.get("failed_checks") or []),
        },
        "execution_authorized": False,
        "claim_boundary": (
            "Included for blocker visibility and independent review. A blocked or incomplete receipt is not "
            "alpha evidence, and a passing operational review cannot convert it into alpha evidence."
        ),
    }
    recovery_metrics = recovery_window.get("metrics") or {}
    recovery_context = {
        "schema": recovery.get("schema"),
        "generated_utc": recovery.get("generated_utc"),
        "status": recovery_window.get("status") or recovery.get("status"),
        "epoch_id": recovery.get("epoch_id"),
        "history_terminal_sha256": recovery.get("history_terminal_sha256"),
        "history_terminal_matches_authoritative_slo": recovery_bound,
        "sample_count": int(recovery_metrics.get("sample_count") or 0),
        "healthy_sample_count": int(recovery_metrics.get("healthy_sample_count") or 0),
        "availability_pct": recovery_metrics.get("availability_pct"),
        "observation_hours": recovery_metrics.get("observation_hours"),
        "max_gap_seconds": recovery_metrics.get("maximum_gap_seconds"),
        "unsafe_claim_count": int(recovery_metrics.get("unsafe_claim_observation_count") or 0),
        "execution_authorized_count": int(
            recovery_metrics.get("execution_authorized_observation_count") or 0
        ),
        "paper_window_complete": recovery_window.get("paper_window_complete") is True,
        "production_window_complete": recovery_window.get("production_window_complete") is True,
        "authoritative_history_gate_override": False,
        "execution_authorized": False,
        "claim_boundary": (
            "Visibility-only trailing health evidence. It does not erase prior failed observations, "
            "override the authoritative epoch gate, establish alpha, or authorize live execution."
        ),
    }

    context = {
        "schema": "trading_operational_review_context_v1",
        "generated_utc": iso_utc(now_utc()),
        "status": "PRODUCTION_REVIEWABLE" if reviewable else "PRELIMINARY_NOT_PRODUCTION_REVIEWABLE",
        "reviewable_for_production": reviewable,
        "history_sealed": history_sealed,
        "production_history_gate_pass": production_gate,
        "reviewed_history_terminal_sha256": terminal,
        "epoch": epoch,
        "active_history_path": active_history_relative.as_posix(),
        "genesis_previous_terminal_sha256": genesis_previous_terminal,
        "metrics": slo.get("metrics") or {},
        "recovery_window": recovery_context,
        "prospective_economic_gate": prospective_context,
        "provider_reconciliation_review": reconciliation_context,
        "verified_protocol_source_hashes": protocol_sources,
        "input_snapshot_consistency": consistency,
        "runtime_authority": {
            "mode": runtime.get("mode"),
            "paper_enabled": runtime.get("paper_enabled"),
            "allow_live_orders": runtime.get("allow_live_orders"),
            "kill_switch": runtime.get("kill_switch"),
            "runtime_file_sha256": runtime_sha256,
        },
        "execution_authorized": False,
        "claim_boundary": policy.get("claim_boundary"),
    }
    atomic_json(kit_dir / "review_context.json", context)
    write_text(
        kit_dir / "README.md",
        readme(
            reviewable,
            terminal,
            str(policy.get("claim_boundary") or ""),
            prospective_context,
            recovery_context,
            reconciliation_context,
        ),
    )
    write_text(kit_dir / "VERIFY_INPUTS.py", input_verifier_script())
    atomic_json(
        kit_dir / "reviewer_attestation.json",
        {
            "schema": "trading_operational_reviewer_attestation_v1",
            "kit_id": kit_id,
            "reviewer_name": "",
            "reviewer_organization": "",
            "reviewer_contact": "",
            "relationship_to_lumencore": "",
            "conflicts_disclosed": [],
            "independence_declared": None,
            "review_started_utc": "",
            "review_completed_utc": "",
            "input_manifest_verified": None,
            "history_chain_verified": None,
            "paper_authority_verified": None,
            "monitor_recovery_reviewed": None,
            "security_review_examined": None,
            "incident_drill_examined": None,
            "prospective_protocol_examined": None,
            "prospective_evaluator_gate_examined": None,
            "no_alpha_claim_inferred_from_operational_review": None,
            "no_material_exceptions": None,
            "material_exceptions": [],
            "reviewed_history_terminal_sha256": terminal,
            "reviewed_prospective_receipt_sha256": prospective_receipt_sha256,
            "reviewed_kit_manifest_terminal_sha256": "",
            "attestation": "I independently reviewed the supplied immutable snapshot and report all material exceptions without alteration or omission.",
            "signature": "",
            "signature_date": "",
        },
    )
    manifest = manifest_for(kit_dir)
    manifest.update(
        {
            "kit_id": kit_id,
            "reviewable_for_production": reviewable,
            "reviewed_history_terminal_sha256": terminal,
            "active_history_path": active_history_relative.as_posix(),
            "genesis_previous_terminal_sha256": genesis_previous_terminal,
            "reviewed_prospective_receipt_sha256": prospective_receipt_sha256,
            "mutable_reviewer_files": ["reviewer_attestation.json"],
        }
    )
    atomic_json(kit_dir / "input_manifest.json", manifest)

    valid, _, errors = INPUT_CONTRACT.verify_manifest(
        kit_dir, manifest, required_paths=["snapshot/" + path.as_posix() for path, _ in required],
    )
    if not valid:
        raise ValueError("review package validation failed: " + ", ".join(errors))

    zip_path = OUTPUT_ROOT / f"{kit_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in kit_dir.rglob("*") if item.is_file()):
            archive.write(path, path.relative_to(kit_dir).as_posix())

    result = {
        "schema": "trading_operational_review_kit_receipt_v1",
        "generated_utc": iso_utc(now_utc()),
        "status": "READY_FOR_INDEPENDENT_REVIEW" if reviewable else "PRELIMINARY_NOT_PRODUCTION_REVIEWABLE",
        "kit_built": True,
        "kit_id": kit_id,
        "kit_dir": str(kit_dir),
        "kit_zip": str(zip_path),
        "kit_zip_sha256": sha256_file(zip_path),
        "kit_zip_bytes": zip_path.stat().st_size,
        "manifest_terminal_sha256": manifest["terminal_chain_sha256"],
        "reviewed_history_terminal_sha256": terminal,
        "reviewed_prospective_receipt_sha256": prospective_receipt_sha256,
        "epoch_id": epoch.get("epoch_id"),
        "active_history_path": active_history_relative.as_posix(),
        "genesis_previous_terminal_sha256": genesis_previous_terminal,
        "reviewable_for_production": reviewable,
        "independently_reviewed": False,
        "prospective_economic_gate": prospective_context,
        "recovery_window": recovery_context,
        "provider_reconciliation_review": reconciliation_context,
        "input_snapshot_consistency": consistency,
        "source_hashes": {
            path.relative_to(ROOT).as_posix(): sha256_file(snapshot / path.relative_to(ROOT))
            for path in SOURCE_FILES
            if (snapshot / path.relative_to(ROOT)).is_file()
        },
        "source_hash_scope": "copied_snapshot_only",
        "execution_authorized": False,
        "claim_boundary": policy.get("claim_boundary"),
    }
    atomic_json(RECEIPT_FILE, result)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a hash-locked trading operational review kit.")
    parser.add_argument("--kit-id", default=f"trading_operational_review_{now_utc().strftime('%Y%m%d')}")
    parser.add_argument("--allow-preliminary", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = build_kit(kit_id=args.kit_id, allow_preliminary=args.allow_preliminary)
    print(json.dumps({key: result.get(key) for key in ("status", "kit_built", "kit_id", "reviewable_for_production", "execution_authorized")}, indent=2))
    return 0 if result.get("kit_built") else 2


if __name__ == "__main__":
    raise SystemExit(main())
