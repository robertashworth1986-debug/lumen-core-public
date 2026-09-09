from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
POLICY_FILE = ROOT / "config" / "trading_prospective_after_cost_policy_v1.json"
PROTOCOL_FILE = ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json"
ALPHA_LOCK_FILE = ROOT / "out" / "ops" / "alpha_edge_lock" / "alpha_edge_lock_engine_latest.json"
RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
PAPER_STATE_FILE = ROOT / "out" / "paper_trade_state.json"
CANONICAL_LEDGER_FILE = ROOT / "out" / "execution" / "paper_trade_real_api_ledger_canonical.jsonl"
RECONCILIATION_FILE = ROOT / "out" / "execution" / "paper_ledger_reconciliation.json"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_prospective_after_cost_alpha_latest.json"
EVALUATOR_VALIDATOR_FILE = Path(__file__).resolve().with_name(
    "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py"
)
RECONCILIATION_BUILDER_FILE = Path(__file__).resolve().with_name(
    "BUILD_PAPER_LEDGER_RECONCILIATION.py"
)
SETTLEMENT_REVIEW_FILE = Path(__file__).resolve().with_name("VERIFY_TRADING_SETTLEMENT_REVIEW.py")
_review_spec = importlib.util.spec_from_file_location("trading_settlement_review", SETTLEMENT_REVIEW_FILE)
if _review_spec is None or _review_spec.loader is None:
    raise RuntimeError("settlement review validator unavailable")
SETTLEMENT_REVIEW = importlib.util.module_from_spec(_review_spec)
_review_spec.loader.exec_module(SETTLEMENT_REVIEW)
EVALUATOR_TEMPLATE_FILE = (
    ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json"
)

SCHEMA = "trading_prospective_after_cost_alpha_receipt_v1"
MAX_LEDGER_BYTES = 128 * 1024 * 1024
MAX_LEDGER_ROW_BYTES = 4 * 1024 * 1024
MAX_RECONCILIATION_BYTES = 4 * 1024 * 1024
SOURCE_FILES = (
    ROOT / "code" / "ops" / "BUILD_TRADING_PROSPECTIVE_AFTER_COST_ALPHA.py",
    EVALUATOR_VALIDATOR_FILE,
    RECONCILIATION_BUILDER_FILE,
    SETTLEMENT_REVIEW_FILE,
    SETTLEMENT_REVIEW.INPUT_FILE,
    EVALUATOR_TEMPLATE_FILE,
    POLICY_FILE,
    PROTOCOL_FILE,
)
OBSERVED_FILES = (
    ALPHA_LOCK_FILE,
    RUNTIME_FILE,
    PAPER_STATE_FILE,
    CANONICAL_LEDGER_FILE,
    RECONCILIATION_FILE,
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
        return None
    return parsed.astimezone(timezone.utc)


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return SETTLEMENT_REVIEW.INPUT.load_object(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def safe_root_path(value: Any) -> Path | None:
    raw_text = str(value or "").strip()
    if not raw_text:
        return None
    raw = Path(raw_text)
    if raw.is_absolute() or ".." in raw.parts:
        return None
    resolved = (ROOT / raw).resolve()
    if resolved != ROOT and ROOT not in resolved.parents:
        return None
    return resolved


def is_sha256(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return len(text) == 64 and all(character in "0123456789abcdef" for character in text)


def is_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def is_positive_integer(value: Any) -> bool:
    return type(value) is int and value > 0


def check(check_id: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"id": check_id, "passed": bool(passed), "detail": detail}


def file_hashes(paths: tuple[Path, ...]) -> dict[str, str | None]:
    return {relative(path): sha256_file(path) if path.exists() and path.is_file() else None for path in paths}


def ledger_summary(
    path: Path,
    forward_start: datetime | None,
    forward_end: datetime | None = None,
    reference: datetime | None = None,
) -> dict[str, Any]:
    reference = reference or now_utc()
    summary: dict[str, Any] = {
        "exists": path.exists(),
        "venue": None,
        "row_count": 0,
        "fill_count": 0,
        "legacy_fill_count": 0,
        "forward_fill_count": 0,
        "post_window_fill_count": 0,
        "future_fill_count": 0,
        "undated_fill_count": 0,
        "consumed_sha256": None,
        "consumed_bytes": 0,
        "byte_limit_exceeded": False,
        "first_timestamp_utc": None,
        "last_timestamp_utc": None,
    }
    if not path.exists():
        return summary
    if path.stat().st_size > MAX_LEDGER_BYTES:
        summary["byte_limit_exceeded"] = True
        return summary
    timestamps: list[datetime] = []
    venues: set[str] = set()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while line := handle.readline(MAX_LEDGER_ROW_BYTES + 1):
            digest.update(line)
            summary["consumed_bytes"] += len(line)
            if len(line) > MAX_LEDGER_ROW_BYTES or summary["consumed_bytes"] > MAX_LEDGER_BYTES:
                summary["byte_limit_exceeded"] = True
                break
            raw = line.strip()
            if not raw:
                continue
            summary["row_count"] += 1
            try:
                row = json.loads(raw)
            except (json.JSONDecodeError, UnicodeError):
                continue
            if not isinstance(row, dict):
                continue
            venue = str(row.get("mode") or "").strip()
            if venue:
                venues.add(venue)
            timestamp = parse_utc(row.get("timestamp") or row.get("timestamp_utc"))
            if timestamp is not None:
                timestamps.append(timestamp)
            if str(row.get("event_type") or "") not in {"alpaca_fill", "kraken_fill", "fill"}:
                continue
            summary["fill_count"] += 1
            # Only explicitly dated fills inside the elapsed locked window are forward evidence.
            if timestamp is None:
                summary["undated_fill_count"] += 1
            elif timestamp > reference:
                summary["future_fill_count"] += 1
            elif forward_start is None or timestamp < forward_start:
                summary["legacy_fill_count"] += 1
            elif forward_end is not None and timestamp > forward_end:
                summary["post_window_fill_count"] += 1
            else:
                summary["forward_fill_count"] += 1
    summary["venue"] = next(iter(venues)) if len(venues) == 1 else sorted(venues)
    summary["consumed_sha256"] = digest.hexdigest()
    if timestamps:
        summary["first_timestamp_utc"] = iso_utc(min(timestamps))
        summary["last_timestamp_utc"] = iso_utc(max(timestamps))
    return summary


def candidate_from_lock(alpha_lock: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    queue = alpha_lock.get("preregistered_candidate_queue")
    if not isinstance(queue, list):
        return {}
    for candidate in queue:
        if isinstance(candidate, dict) and str(candidate.get("candidate_id") or "") == candidate_id:
            return candidate
    return {}


def validate_hash_bound_path(path_value: Any, hash_value: Any) -> tuple[bool, str]:
    path = safe_root_path(path_value)
    if path is None:
        return False, "root-relative path missing or invalid"
    if not path.exists() or not path.is_file():
        return False, f"file missing: {relative(path)}"
    if not is_sha256(hash_value):
        return False, "expected SHA-256 missing or invalid"
    actual = sha256_file(path)
    if actual != str(hash_value).lower():
        return False, f"SHA-256 mismatch: {relative(path)}"
    return True, f"hash-bound: {relative(path)}"


def verify_canonical_reconciliation() -> dict[str, Any]:
    try:
        spec = importlib.util.spec_from_file_location("prospective_ledger_verifier", RECONCILIATION_BUILDER_FILE)
        if spec is None or spec.loader is None:
            raise RuntimeError("verifier_unavailable")
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        with RECONCILIATION_FILE.open("rb") as stream:
            raw = stream.read(MAX_RECONCILIATION_BYTES + 1)
        if len(raw) > MAX_RECONCILIATION_BYTES:
            raise ValueError("reconciliation_byte_limit")
        reconciliation = json.loads(raw.decode("utf-8"), object_pairs_hook=verifier._unique_object,
                                    parse_constant=verifier._reject_constant, parse_float=verifier._exact_float)
        if not isinstance(reconciliation, dict):
            raise ValueError("reconciliation_not_object")
        records = reconciliation.get("ledgers")
        record = records.get("real_api_ledger") if isinstance(records, dict) else None
        result = verifier.verify_canonical_ledger(CANONICAL_LEDGER_FILE, record, root=ROOT)
        result["reconciliation_header_valid"] = (
            reconciliation.get("schema") == "paper_ledger_reconciliation_v1"
            and reconciliation.get("policy_version") == verifier.POLICY_VERSION
            and reconciliation.get("status") == "PASS"
            and reconciliation.get("raw_evidence_preserved") is True
        )
        result["reconciliation_sha256"] = hashlib.sha256(raw).hexdigest()
        if not result["reconciliation_header_valid"]:
            result["errors"].append("reconciliation_header_invalid")
        result["gate_pass"] = result["gate_pass"] and result["reconciliation_header_valid"]
        return result
    except Exception:
        return {"schema": "paper_canonical_ledger_verification_v1", "gate_pass": False,
                "errors": ["canonical_verifier_failed"], "execution_authorized": False}


def validate_independent_evaluator_receipt(
    receipt: dict[str, Any],
    protocol: dict[str, Any],
    *,
    authority_artifact: Path | None,
    signature_artifact: Path | None,
) -> dict[str, Any]:
    if not EVALUATOR_VALIDATOR_FILE.is_file():
        return {
            "schema": "trading_independent_evaluator_acceptance_validation_v1",
            "status": "TRADING_EVALUATOR_ACCEPTANCE_FAIL_CLOSED",
            "gate_pass": False,
            "failed_checks": ["validator_present"],
            "error": f"validator missing: {EVALUATOR_VALIDATOR_FILE}",
        }
    try:
        spec = importlib.util.spec_from_file_location(
            "trading_independent_evaluator_acceptance_validator",
            EVALUATOR_VALIDATOR_FILE,
        )
        if spec is None or spec.loader is None:
            raise RuntimeError("unable to load evaluator validator")
        validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        result = validator.validate_receipt(
            receipt,
            protocol,
            root=ROOT,
            expect_template=False,
            authority_artifact=authority_artifact,
            signature_artifact=signature_artifact,
        )
        if not isinstance(result, dict):
            raise TypeError("evaluator validator returned a non-object result")
        return result
    except Exception as exc:  # Fail closed on malformed private artifacts or validator errors.
        return {
            "schema": "trading_independent_evaluator_acceptance_validation_v1",
            "status": "TRADING_EVALUATOR_ACCEPTANCE_FAIL_CLOSED",
            "gate_pass": False,
            "failed_checks": ["completed_receipt_validation"],
            "error": f"{type(exc).__name__}: {exc}",
        }


def _build_receipt(reference: datetime) -> dict[str, Any]:
    policy = load_object(POLICY_FILE)
    protocol = load_object(PROTOCOL_FILE)
    alpha_lock = load_object(ALPHA_LOCK_FILE)
    runtime = load_object(RUNTIME_FILE)
    paper_state = load_object(PAPER_STATE_FILE)

    candidate_spec = protocol.get("candidate") if isinstance(protocol.get("candidate"), dict) else {}
    candidate_id = str(candidate_spec.get("candidate_id") or "")
    candidate = candidate_from_lock(alpha_lock, candidate_id)
    frozen_utc = parse_utc(protocol.get("frozen_utc"))
    window = protocol.get("forward_window") if isinstance(protocol.get("forward_window"), dict) else {}
    forward_start = parse_utc(window.get("start_utc"))
    forward_end = parse_utc(window.get("end_utc"))
    ledger = ledger_summary(CANONICAL_LEDGER_FILE, forward_start, forward_end, reference)
    canonical_verification = verify_canonical_reconciliation()
    canonical_bound = (
        canonical_verification.get("gate_pass") is True
        and not ledger.get("byte_limit_exceeded")
        and canonical_verification.get("consumed_sha256") == ledger.get("consumed_sha256")
        and canonical_verification.get("consumed_bytes") == ledger.get("consumed_bytes")
        and canonical_verification.get("row_count") == ledger.get("row_count")
        and canonical_verification.get("fill_count") == ledger.get("fill_count")
    )

    protocol_checks: list[dict[str, Any]] = [
        check("policy_schema", policy.get("schema") == "trading_prospective_after_cost_policy_v1", str(policy.get("schema"))),
        check("protocol_schema", protocol.get("schema") == policy.get("protocol_schema"), str(protocol.get("schema"))),
        check("protocol_id_locked", bool(str(protocol.get("protocol_id") or "").strip()), str(protocol.get("protocol_id"))),
        check("protocol_status_frozen", protocol.get("status") == policy.get("required_protocol_status"), str(protocol.get("status"))),
        check("freeze_explicitly_approved", protocol.get("freeze_approved") is True, str(protocol.get("freeze_approved"))),
        check("freeze_timestamp_valid", frozen_utc is not None, str(protocol.get("frozen_utc"))),
        check("freeze_not_future_dated", frozen_utc is not None and frozen_utc <= reference, str(protocol.get("frozen_utc"))),
        check("candidate_registered", bool(candidate), candidate_id or "candidate id missing"),
        check("candidate_financial_domain", candidate.get("domain") == policy.get("required_candidate_domain"), str(candidate.get("domain"))),
        check(
            "candidate_qualified_for_freeze",
            candidate.get("current_status") == policy.get("required_candidate_status"),
            str(candidate.get("current_status")),
        ),
        check("candidate_not_previously_proven", candidate.get("current_alpha_proven") is False, str(candidate.get("current_alpha_proven"))),
    ]

    parameter_ok, parameter_detail = validate_hash_bound_path(
        candidate_spec.get("parameter_manifest_path"), candidate_spec.get("parameter_manifest_sha256")
    )
    protocol_checks.append(check("parameter_manifest_hash_bound", parameter_ok, parameter_detail))
    source_hashes = candidate_spec.get("source_hashes")
    source_hash_checks: list[dict[str, Any]] = []
    if isinstance(source_hashes, dict) and source_hashes:
        for path_value, expected_hash in sorted(source_hashes.items()):
            source_ok, source_detail = validate_hash_bound_path(path_value, expected_hash)
            source_hash_checks.append(check(f"candidate_source:{path_value}", source_ok, source_detail))
    else:
        source_hash_checks.append(check("candidate_sources_hash_bound", False, "no candidate source hashes locked"))
    protocol_checks.extend(source_hash_checks)
    entrypoint = str(candidate_spec.get("implementation_entrypoint") or "").strip()
    protocol_checks.append(
        check(
            "candidate_entrypoint_hash_bound",
            bool(entrypoint) and isinstance(source_hashes, dict) and entrypoint in source_hashes,
            entrypoint or "implementation entrypoint missing",
        )
    )

    universe = protocol.get("universe") if isinstance(protocol.get("universe"), dict) else {}
    symbols = universe.get("symbols") if isinstance(universe.get("symbols"), list) else []
    universe_ok, universe_detail = validate_hash_bound_path(
        universe.get("provider_backed_snapshot_path"), universe.get("provider_backed_snapshot_sha256")
    )
    intended_universe_ok, intended_universe_detail = validate_hash_bound_path(
        universe.get("intended_manifest_path"), universe.get("intended_manifest_sha256")
    )
    provider_snapshot_path = safe_root_path(universe.get("provider_backed_snapshot_path"))
    provider_snapshot = (
        load_object(provider_snapshot_path)
        if universe_ok and provider_snapshot_path is not None
        else {}
    )
    accepted_assets = provider_snapshot.get("accepted_assets")
    accepted_symbols = [
        str(row.get("symbol") or "").upper().strip()
        for row in accepted_assets
        if isinstance(row, dict)
    ] if isinstance(accepted_assets, list) else []
    normalized_protocol_symbols = [str(symbol).upper().strip() for symbol in symbols]
    protocol_checks.extend(
        [
            check("universe_nonempty", bool(symbols) and all(str(symbol).strip() for symbol in symbols), f"symbol_count={len(symbols)}"),
            check("universe_intended_manifest_hash_bound", intended_universe_ok, intended_universe_detail),
            check("universe_provider_snapshot_hash_bound", universe_ok, universe_detail),
            check(
                "universe_matches_provider_snapshot",
                bool(normalized_protocol_symbols)
                and provider_snapshot.get("gate_pass") is True
                and provider_snapshot.get("candidate_id") == candidate_id
                and provider_snapshot.get("venue") == candidate_spec.get("venue")
                and provider_snapshot.get("expected_symbols") == normalized_protocol_symbols
                and accepted_symbols == normalized_protocol_symbols
                and not provider_snapshot.get("rejected_assets"),
                f"protocol={normalized_protocol_symbols}; accepted={accepted_symbols}",
            ),
        ]
    )
    protocol_authority = (
        protocol.get("authority") if isinstance(protocol.get("authority"), dict) else {}
    )
    protocol_checks.extend(
        [
            check(
                "protocol_authority_paper_only",
                protocol_authority.get("paper_only") is True,
                str(protocol_authority.get("paper_only")),
            ),
            check(
                "protocol_authority_live_orders_disabled",
                protocol_authority.get("live_orders_allowed") is False,
                str(protocol_authority.get("live_orders_allowed")),
            ),
            check(
                "protocol_authority_capital_movement_disabled",
                protocol_authority.get("capital_movement_allowed") is False,
                str(protocol_authority.get("capital_movement_allowed")),
            ),
            check(
                "protocol_authority_public_claims_disabled",
                protocol_authority.get("public_performance_claim_allowed_before_gate")
                is False,
                str(
                    protocol_authority.get(
                        "public_performance_claim_allowed_before_gate"
                    )
                ),
            ),
        ]
    )

    baseline = protocol.get("baseline") if isinstance(protocol.get("baseline"), dict) else {}
    baseline_ok, baseline_detail = validate_hash_bound_path(baseline.get("source_path"), baseline.get("source_sha256"))
    protocol_checks.extend(
        [
            check("baseline_id_locked", bool(str(baseline.get("baseline_id") or "").strip()), str(baseline.get("baseline_id"))),
            check("baseline_method_locked", bool(str(baseline.get("method") or "").strip()), str(baseline.get("method"))),
            check("baseline_source_hash_bound", baseline_ok, baseline_detail),
        ]
    )

    costs = protocol.get("cost_model") if isinstance(protocol.get("cost_model"), dict) else {}
    cost_source_ok, cost_source_detail = validate_hash_bound_path(
        costs.get("source_path"), costs.get("source_sha256")
    )
    protocol_checks.append(
        check("cost_capacity_source_hash_bound", cost_source_ok, cost_source_detail)
    )
    for component in policy.get("required_cost_components") or []:
        value = costs.get(component)
        valid = is_number(value) and value >= 0.0
        protocol_checks.append(check(f"cost_locked:{component}", valid, str(value)))
    cost_floor = costs.get("roundtrip_floor_bps")
    component_values = [costs.get(name) for name in (
        "fee_bps_per_side", "spread_bps_per_side", "slippage_bps_per_side", "impact_bps_per_side"
    )]
    component_roundtrip = (
        2.0 * sum(float(value) for value in component_values)
        if all(is_number(value) and value >= 0 for value in component_values)
        else None
    )
    floor_valid = is_number(cost_floor) and is_number(component_roundtrip)
    protocol_checks.append(
        check(
            "roundtrip_cost_floor_conservative",
            floor_valid and float(cost_floor) >= component_roundtrip,
            f"floor_bps={cost_floor}; component_roundtrip_bps={component_roundtrip}",
        )
    )

    # A protocol can require more evidence than the policy floor, never less.
    minima = {}
    for field in ("minimum_forward_weeks", "minimum_completed_round_trips"):
        policy_value, protocol_value = policy.get(field), window.get(field)
        policy_valid = is_positive_integer(policy_value)
        protocol_valid = is_positive_integer(protocol_value)
        protocol_checks.append(check(f"policy_locked:{field}", policy_valid, str(policy_value)))
        protocol_checks.append(check(f"window_locked:{field}", protocol_valid, str(protocol_value)))
        minima[field] = max(policy_value if policy_valid else 0, protocol_value if protocol_valid else 0)
    minimum_weeks = minima["minimum_forward_weeks"]
    minimum_round_trips = minima["minimum_completed_round_trips"]
    window_duration_weeks = None
    if forward_start is not None and forward_end is not None:
        window_duration_weeks = (forward_end - forward_start).total_seconds() / (7 * 24 * 3600)
    protocol_checks.extend(
        [
            check("forward_start_after_freeze", frozen_utc is not None and forward_start is not None and forward_start > frozen_utc, f"freeze={protocol.get('frozen_utc')}; start={window.get('start_utc')}"),
            check("forward_window_ordered", forward_start is not None and forward_end is not None and forward_end > forward_start, f"start={window.get('start_utc')}; end={window.get('end_utc')}"),
            check("forward_window_minimum_duration", window_duration_weeks is not None and window_duration_weeks >= minimum_weeks, f"weeks={window_duration_weeks}; required={minimum_weeks}"),
            check("never_before_scored_attested", window.get("never_before_scored") is True, str(window.get("never_before_scored"))),
            check("minimum_round_trips_locked", is_positive_integer(window.get("minimum_completed_round_trips")) and window["minimum_completed_round_trips"] >= minimum_round_trips, str(window.get("minimum_completed_round_trips"))),
        ]
    )

    statistics = protocol.get("statistics") if isinstance(protocol.get("statistics"), dict) else {}
    for field in policy.get("required_statistical_controls") or []:
        value = statistics.get(field)
        if field == "confidence_level":
            floor = policy.get("minimum_confidence_level")
            valid = is_number(value) and is_number(floor) and 0.0 < floor <= value < 1.0
        elif field == "rejection_threshold":
            valid = is_number(value) and 0.0 < value < 1.0
        else:
            valid = bool(str(value or "").strip())
        protocol_checks.append(check(f"statistic_locked:{field}", valid, str(value)))

    evaluator = (
        protocol.get("independent_evaluator")
        if isinstance(protocol.get("independent_evaluator"), dict)
        else {}
    )
    evaluator_receipt_ok, evaluator_receipt_detail = validate_hash_bound_path(
        evaluator.get("acceptance_receipt_path"),
        evaluator.get("acceptance_receipt_sha256"),
    )
    evaluator_receipt_path = safe_root_path(evaluator.get("acceptance_receipt_path"))
    evaluator_receipt = (
        load_object(evaluator_receipt_path)
        if evaluator_receipt_ok and evaluator_receipt_path is not None
        else {}
    )
    evaluator_authority_path = safe_root_path(evaluator.get("authority_artifact_path"))
    evaluator_signature_path = safe_root_path(evaluator.get("signature_artifact_path"))
    evaluator_authority_ok, evaluator_authority_detail = validate_hash_bound_path(
        evaluator.get("authority_artifact_path"),
        evaluator.get("authority_artifact_sha256"),
    )
    evaluator_signature_ok, evaluator_signature_detail = validate_hash_bound_path(
        evaluator.get("signature_artifact_path"),
        evaluator.get("signature_artifact_sha256"),
    )
    evaluator_validation = validate_independent_evaluator_receipt(
        evaluator_receipt,
        protocol,
        authority_artifact=evaluator_authority_path,
        signature_artifact=evaluator_signature_path,
    ) if evaluator_receipt_ok else {
        "schema": "trading_independent_evaluator_acceptance_validation_v1",
        "status": "TRADING_EVALUATOR_ACCEPTANCE_FAIL_CLOSED",
        "gate_pass": False,
        "failed_checks": ["acceptance_receipt_hash_bound"],
    }
    evaluator_receipt_authority_hash = (
        evaluator_receipt.get("evaluator", {}).get("authority_evidence_sha256")
        if isinstance(evaluator_receipt.get("evaluator"), dict)
        else None
    )
    evaluator_receipt_signature_hash = (
        evaluator_receipt.get("signature", {}).get(
            "detached_signature_artifact_sha256"
        )
        if isinstance(evaluator_receipt.get("signature"), dict)
        else None
    )
    evaluator_accepted_utc = parse_utc(evaluator.get("accepted_utc"))
    receipt_accepted_utc = parse_utc(evaluator_receipt.get("accepted_utc"))
    protocol_checks.extend(
        [
            check(
                "independent_evaluator_status_accepted",
                evaluator.get("status") == policy.get("required_evaluator_status"),
                str(evaluator.get("status")),
            ),
            check(
                "independent_evaluator_acceptance_hash_bound",
                evaluator_receipt_ok,
                evaluator_receipt_detail,
            ),
            check(
                "independent_evaluator_contract_declared",
                evaluator.get("completed_validation_required") is True
                and evaluator.get("acceptance_template_path")
                == "config/trading_independent_evaluator_acceptance_template_v1.json"
                and evaluator.get("acceptance_validator_path")
                == "code/ops/VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py",
                f"template={evaluator.get('acceptance_template_path')}; validator={evaluator.get('acceptance_validator_path')}",
            ),
            check(
                "independent_evaluator_authority_artifact_hash_bound",
                evaluator_authority_ok
                and evaluator.get("authority_artifact_sha256")
                == evaluator_receipt_authority_hash,
                evaluator_authority_detail,
            ),
            check(
                "independent_evaluator_signature_artifact_hash_bound",
                evaluator_signature_ok
                and evaluator.get("signature_artifact_sha256")
                == evaluator_receipt_signature_hash,
                evaluator_signature_detail,
            ),
            check(
                "independent_evaluator_receipt_valid",
                evaluator_validation.get("gate_pass") is True
                and evaluator_validation.get("status")
                == "TRADING_EVALUATOR_ACCEPTANCE_VALID"
                and evaluator_accepted_utc is not None
                and receipt_accepted_utc == evaluator_accepted_utc,
                str(evaluator_validation.get("status")),
            ),
            check(
                "independent_evaluator_accepted_before_freeze",
                evaluator_accepted_utc is not None
                and frozen_utc is not None
                and evaluator_accepted_utc <= frozen_utc,
                f"accepted={evaluator.get('accepted_utc')}; freeze={protocol.get('frozen_utc')}",
            ),
        ]
    )

    configured_venue = str(candidate_spec.get("venue") or "")
    observed_hashes = file_hashes(OBSERVED_FILES)
    canonical_bound = (
        canonical_bound
        and observed_hashes.get(relative(CANONICAL_LEDGER_FILE)) == ledger.get("consumed_sha256")
        and observed_hashes.get(relative(RECONCILIATION_FILE)) == canonical_verification.get("reconciliation_sha256")
    )
    observed_venue = ledger.get("venue")
    runtime_paper_safe = (
        str(runtime.get("mode") or runtime.get("runtime_mode") or "").lower() == "paper"
        and runtime.get("allow_live_orders") is False
        and runtime.get("kill_switch") is True
    )
    custody_checks = [
        check("paper_runtime_fail_closed", runtime_paper_safe, "paper mode; live orders false; kill switch true"),
        check("canonical_ledger_present", CANONICAL_LEDGER_FILE.exists(), relative(CANONICAL_LEDGER_FILE)),
        check("ledger_reconciliation_pass", canonical_verification.get("reconciliation_header_valid") is True, "strict reconciliation header required"),
        check("canonical_ledger_reconciliation_bound", canonical_bound, "; ".join(canonical_verification.get("errors") or []) or "exact canonical bytes, rows and fill identities required"),
        check("provider_symbol_gate_pass", paper_state.get("symbol_universe_gate_pass") is True, str(paper_state.get("symbol_universe_gate_pass"))),
        check("paper_execution_intent_manifest_valid", paper_state.get("execution_intent_manifest_valid") is True, str(paper_state.get("execution_intent_manifest_valid"))),
        check("paper_execution_intent_verified", paper_state.get("execution_intent_gate") == "VERIFIED_PAPER_EXECUTION_INTENT", str(paper_state.get("execution_intent_gate"))),
        check("protocol_venue_matches_observed_ledger", isinstance(observed_venue, str) and configured_venue == observed_venue, f"protocol={configured_venue}; observed={observed_venue}"),
        check("ledger_fill_timestamps_valid", ledger["undated_fill_count"] == 0, str(ledger["undated_fill_count"])),
        check("ledger_fills_not_future_dated", ledger["future_fill_count"] == 0, str(ledger["future_fill_count"])),
    ]

    protocol_frozen = all(row["passed"] for row in protocol_checks)
    custody_current = all(row["passed"] for row in custody_checks)
    window_started = protocol_frozen and forward_start is not None and reference >= forward_start
    prospective = bool(window_started and custody_current and int(ledger.get("forward_fill_count") or 0) > 0)

    settlement_config = protocol.get("settlement") if isinstance(protocol.get("settlement"), dict) else {}
    settlement_path = safe_root_path(settlement_config.get("receipt_path"))
    settlement = {}
    settlement_input_hash = None
    settlement_input_valid = True
    if settlement_path and settlement_path.exists():
        try:
            settlement, settlement_input_hash = SETTLEMENT_REVIEW.INPUT.load_object_with_sha256(settlement_path)
        except (ValueError, TypeError, OSError, OverflowError, RecursionError):
            settlement_input_valid = False
    completed_review = SETTLEMENT_REVIEW.validate_review(
        settlement, protocol, evaluator_receipt, root=ROOT, reference=reference,
    )
    protocol_sha256 = sha256_file(PROTOCOL_FILE) if PROTOCOL_FILE.exists() else None
    settlement_generated = parse_utc(settlement.get("generated_utc"))
    settlement_checks = [
        check("settlement_input_valid", settlement_input_valid, "bounded strict JSON capture required"),
        check("settlement_completed_evaluator_review_bound", completed_review["gate_pass"], completed_review["status"]),
        check("settlement_receipt_present", bool(settlement), relative(settlement_path) if settlement_path else "settlement path missing"),
        check("settlement_schema", settlement.get("schema") == policy.get("settlement_schema"), str(settlement.get("schema"))),
        check("settlement_protocol_hash", settlement.get("protocol_sha256") == protocol_sha256, str(settlement.get("protocol_sha256"))),
        check("settlement_candidate_match", settlement.get("candidate_id") == candidate_id, str(settlement.get("candidate_id"))),
        check("settlement_venue_match", settlement.get("venue") == configured_venue, str(settlement.get("venue"))),
        check("settlement_after_cost", settlement.get("after_cost") is True, str(settlement.get("after_cost"))),
        check("settlement_prospective", settlement.get("prospective") is True, str(settlement.get("prospective"))),
        check("settlement_start_match", settlement.get("forward_start_utc") == window.get("start_utc"), str(settlement.get("forward_start_utc"))),
        check("settlement_end_match", settlement.get("forward_end_utc") == window.get("end_utc"), str(settlement.get("forward_end_utc"))),
        check("settlement_after_window_end", forward_end is not None and settlement_generated is not None and settlement_generated >= forward_end, str(settlement.get("generated_utc"))),
        check("settlement_window_elapsed", forward_end is not None and forward_end <= reference, str(window.get("end_utc"))),
        check("settlement_not_future_dated", settlement_generated is not None and settlement_generated <= reference, str(settlement.get("generated_utc"))),
        check("settlement_minimum_duration", is_number(settlement.get("forward_weeks")) and float(settlement.get("forward_weeks")) >= minimum_weeks, str(settlement.get("forward_weeks"))),
        check("settlement_duration_within_window", is_number(settlement.get("forward_weeks")) and window_duration_weeks is not None and 0 <= settlement["forward_weeks"] <= window_duration_weeks + 1 / (7 * 24 * 3600), str(settlement.get("forward_weeks"))),
        check("settlement_minimum_round_trips", is_positive_integer(settlement.get("completed_round_trips")) and settlement["completed_round_trips"] >= minimum_round_trips, str(settlement.get("completed_round_trips"))),
        check("settlement_net_excess_recorded", is_number(settlement.get("net_excess_return")), str(settlement.get("net_excess_return"))),
        check("settlement_lower_bound_recorded", is_number(settlement.get("risk_adjusted_lower_confidence_bound")), str(settlement.get("risk_adjusted_lower_confidence_bound"))),
        check("settlement_multiplicity_result_recorded", isinstance(settlement.get("multiplicity_correction_passed"), bool), str(settlement.get("multiplicity_correction_passed"))),
        check("settlement_capacity_result_recorded", isinstance(settlement.get("capacity_and_liquidity_passed"), bool), str(settlement.get("capacity_and_liquidity_passed"))),
        check("settlement_independent_replay_recorded", isinstance(settlement.get("independent_replay_complete"), bool), str(settlement.get("independent_replay_complete"))),
        check("settlement_nulls_retained", settlement.get("null_and_failed_results_retained") is True, str(settlement.get("null_and_failed_results_retained"))),
        check("settlement_execution_not_authorized", settlement.get("execution_authorized") is False, str(settlement.get("execution_authorized"))),
    ]
    settlement_source_hashes = settlement.get("source_hashes")
    if not isinstance(settlement_source_hashes, dict) or not settlement_source_hashes:
        settlement_checks.append(check("settlement_sources_hash_bound", False, "source hash binding missing"))
    else:
        for path_value, expected_hash in sorted(settlement_source_hashes.items()):
            source_ok, source_detail = validate_hash_bound_path(path_value, expected_hash)
            settlement_checks.append(check(f"settlement_source:{path_value}", source_ok, source_detail))

    ledger_key = relative(CANONICAL_LEDGER_FILE)
    baseline_key = str(baseline.get("source_path") or "")
    required_settlement_hashes = {ledger_key, baseline_key}
    required_settlement_hashes.update(str(value or "") for value in (
        candidate_spec.get("parameter_manifest_path"),
        universe.get("intended_manifest_path"), universe.get("provider_backed_snapshot_path"),
        costs.get("source_path"),
    ))
    if isinstance(source_hashes, dict):
        required_settlement_hashes.update(str(path) for path in source_hashes)
    for required_path in sorted(path for path in required_settlement_hashes if path):
        expected_hash = settlement_source_hashes.get(required_path) if isinstance(settlement_source_hashes, dict) else None
        required_ok, required_detail = validate_hash_bound_path(required_path, expected_hash)
        settlement_checks.append(check(f"settlement_required_source:{required_path}", required_ok, required_detail))

    promotion_checks = [
        check("promotion_gate_declared", settlement.get("gate_pass") is True, str(settlement.get("gate_pass"))),
        check("promotion_positive_net_excess", is_number(settlement.get("net_excess_return")) and float(settlement.get("net_excess_return")) > 0.0, str(settlement.get("net_excess_return"))),
        check("promotion_positive_lower_bound", is_number(settlement.get("risk_adjusted_lower_confidence_bound")) and float(settlement.get("risk_adjusted_lower_confidence_bound")) > 0.0, str(settlement.get("risk_adjusted_lower_confidence_bound"))),
        check("promotion_multiplicity_pass", settlement.get("multiplicity_correction_passed") is True, str(settlement.get("multiplicity_correction_passed"))),
        check("promotion_capacity_pass", settlement.get("capacity_and_liquidity_passed") is True, str(settlement.get("capacity_and_liquidity_passed"))),
        check("promotion_independent_replay", settlement.get("independent_replay_complete") is True, str(settlement.get("independent_replay_complete"))),
    ]

    settlement_unchanged = False
    if settlement_input_hash and settlement_path:
        try:
            settlement_unchanged = (
                SETTLEMENT_REVIEW.INPUT.load_object_with_sha256(settlement_path)[1]
                == settlement_input_hash
            )
        except (ValueError, TypeError, OSError, OverflowError, RecursionError):
            pass
    settlement_checks.append(check("settlement_input_unchanged", settlement_unchanged,
                                    "settlement bytes must match the reviewed capture"))
    evaluation_complete = bool(protocol_frozen and custody_current and prospective and all(row["passed"] for row in settlement_checks))
    after_cost = bool(evaluation_complete and settlement.get("after_cost") is True)
    gate_pass = bool(evaluation_complete and after_cost and all(row["passed"] for row in promotion_checks))
    all_checks = protocol_checks + custody_checks + settlement_checks + promotion_checks
    missing_gates = [row for row in all_checks if not row["passed"]]
    human_activation_check_ids = {
        "protocol_status_frozen",
        "freeze_explicitly_approved",
        "freeze_timestamp_valid",
        "freeze_not_future_dated",
        "candidate_qualified_for_freeze",
        "forward_start_after_freeze",
        "forward_window_ordered",
        "forward_window_minimum_duration",
        "never_before_scored_attested",
        "independent_evaluator_status_accepted",
        "independent_evaluator_acceptance_hash_bound",
        "independent_evaluator_contract_declared",
        "independent_evaluator_authority_artifact_hash_bound",
        "independent_evaluator_signature_artifact_hash_bound",
        "independent_evaluator_receipt_valid",
        "independent_evaluator_accepted_before_freeze",
    }
    draft_machine_checks = [
        row for row in protocol_checks if row["id"] not in human_activation_check_ids
    ]
    human_activation_checks = [
        row for row in protocol_checks if row["id"] in human_activation_check_ids
    ]
    draft_machine_gate_pass = bool(draft_machine_checks) and all(
        row["passed"] for row in draft_machine_checks
    )

    no_qualified_candidate = protocol.get("status") == "BLOCKED_NO_QUALIFIED_CANDIDATE"
    if no_qualified_candidate:
        status = "BLOCKED_NO_QUALIFIED_CANDIDATE"
    elif not protocol_frozen:
        status = "BLOCKED_PROTOCOL_NOT_FROZEN"
    elif not custody_current:
        status = "BLOCKED_CUSTODY_OR_VENUE_MISMATCH"
    elif not prospective:
        status = "COLLECTING_FORWARD_PAPER_EVIDENCE"
    elif not evaluation_complete:
        status = "AWAITING_HASH_BOUND_SETTLEMENT"
    elif gate_pass:
        status = "PROSPECTIVE_AFTER_COST_GATE_PASS"
    else:
        status = "PROSPECTIVE_AFTER_COST_GATE_FAIL"

    safest_next_action = (
        "Qualify one strictly causal financial candidate before freezing any protocol: remove leakage, "
        "lock one executable implementation and provider-backed universe, define realistic costs and "
        "capacity, and bind code, parameters, data, baseline, dates, and statistical controls. Do not "
        "reuse the rejected candidate, legacy fills, or start live trading."
        if no_qualified_candidate
        else (
            "Obtain one outcome-independent evaluator acceptance receipt, choose a future window, "
            "refresh provider and cost evidence, then obtain explicit founder approval before "
            "setting the protocol to FROZEN. Do not reuse legacy fills or start live trading."
        )
    )

    return {
        "schema": SCHEMA,
        "generated_utc": iso_utc(reference),
        "status": status,
        "input_processing_valid": True,
        "gate_pass": gate_pass,
        "after_cost": after_cost,
        "prospective": prospective,
        "evaluation_complete": evaluation_complete,
        "protocol_frozen": protocol_frozen,
        "protocol_id": protocol.get("protocol_id"),
        "protocol_sha256": protocol_sha256,
        "candidate_id": candidate_id,
        "configured_venue": configured_venue,
        "observed_venue": observed_venue,
        "legacy_evidence_boundary": {
            "legacy_fill_count": ledger.get("legacy_fill_count"),
            "forward_fill_count": ledger.get("forward_fill_count"),
            "post_window_fill_count": ledger.get("post_window_fill_count"),
            "future_fill_count": ledger.get("future_fill_count"),
            "undated_fill_count": ledger.get("undated_fill_count"),
            "legacy_fills_counted_as_prospective": False,
            "statement": "Pre-start, post-end, future-dated and undated fills are retained and counted separately, never as eligible prospective evidence. The locked start and end are inclusive.",
        },
        "draft_readiness": {
            "status": (
                "MACHINE_BOUND_AWAITING_HUMAN_GATES"
                if draft_machine_gate_pass
                else "DRAFT_MACHINE_BINDING_DEFECTS"
            ),
            "machine_bound_gate_pass": draft_machine_gate_pass,
            "machine_bound_check_count": len(draft_machine_checks),
            "machine_bound_missing": [
                row for row in draft_machine_checks if not row["passed"]
            ],
            "human_activation_checks": human_activation_checks,
            "settlement_expected_before_window": False,
            "claim": (
                "Draft readiness covers protocol preparation only. It is not a freeze, "
                "prospective evidence, alpha, or execution authority."
            ),
        },
        "independent_evaluator_validation": evaluator_validation,
        "completed_settlement_review": completed_review,
        "settlement_input_sha256": settlement_input_hash,
        "ledger_observation": ledger,
        "canonical_ledger_verification": canonical_verification,
        "protocol_checks": protocol_checks,
        "custody_checks": custody_checks,
        "settlement_checks": settlement_checks,
        "promotion_checks": promotion_checks,
        "missing_gate_count": len(missing_gates),
        "missing_gates": missing_gates,
        "source_hashes": file_hashes(SOURCE_FILES),
        "observed_artifact_hashes": observed_hashes,
        "execution_authorized": False,
        "capital_movement_allowed": False,
        "public_performance_claim_allowed": False,
        "claim_boundary": policy.get("claim_boundary"),
        "safest_next_action": safest_next_action,
    }


def build_receipt(reference: datetime | None = None) -> dict[str, Any]:
    reference = reference or now_utc()
    try:
        return _build_receipt(reference)
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        # Do not reuse partial captures, prior success, or private exception text.
        failure = check("input_processing_valid", False,
                        "Required input could not be safely read or processed.")
        return {
            "schema": SCHEMA,
            "generated_utc": iso_utc(reference),
            "status": "BLOCKED_INPUT_VALIDATION_FAILED",
            "input_processing_valid": False,
            "gate_pass": False,
            "after_cost": False,
            "prospective": False,
            "evaluation_complete": False,
            "protocol_frozen": False,
            "protocol_id": None,
            "protocol_sha256": None,
            "candidate_id": None,
            "configured_venue": None,
            "observed_venue": None,
            "legacy_evidence_boundary": {
                "legacy_fill_count": None,
                "forward_fill_count": None,
                "legacy_fills_counted_as_prospective": False,
                "statement": "Counts are unavailable because input processing failed; no source was changed.",
            },
            "draft_readiness": {
                "status": "BLOCKED_INPUT_VALIDATION_FAILED",
                "machine_bound_gate_pass": False,
            },
            "independent_evaluator_validation": {"gate_pass": False},
            "completed_settlement_review": {"gate_pass": False},
            "settlement_input_sha256": None,
            "ledger_observation": {},
            "canonical_ledger_verification": {"gate_pass": False},
            "protocol_checks": [],
            "custody_checks": [failure],
            "settlement_checks": [],
            "promotion_checks": [],
            "missing_gate_count": 1,
            "missing_gates": [failure],
            "source_hashes": {},
            "observed_artifact_hashes": {},
            "execution_authorized": False,
            "capital_movement_allowed": False,
            "public_performance_claim_allowed": False,
            "claim_boundary": "Input failure is not evaluation completion, independent validation, "
                              "profitability, or execution authority.",
            "safest_next_action": "Repair and revalidate the input, then rerun this read-only report. "
                                  "Preserve original evidence and do not start live trading.",
        }


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main() -> int:
    receipt = build_receipt()
    atomic_write_json(OUTPUT_FILE, receipt)
    print(json.dumps({key: receipt[key] for key in ("status", "gate_pass", "after_cost", "prospective", "missing_gate_count")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
