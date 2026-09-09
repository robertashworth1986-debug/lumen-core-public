"""Bind completed evaluator reports to settlements; never execute returned code."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


INPUT_FILE = Path(__file__).with_name("VERIFY_TRADING_REVIEW_INPUTS.py")
_spec = importlib.util.spec_from_file_location("settlement_review_inputs", INPUT_FILE)
if _spec is None or _spec.loader is None:
    raise RuntimeError("trusted input reader unavailable")
INPUT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(INPUT)

SCHEMA = "trading_completed_settlement_review_v1"
MAX_ARTIFACT_BYTES = 32 * 1024 * 1024
ARTIFACT_ROLES = ("round_trip_accounting", "daily_candidate_and_baseline_returns",
                  "statistical_analysis", "independent_replay_log")
ATTESTATIONS = ("ledger_round_trips_reconciled", "candidate_and_baseline_replayed",
                "costs_applied_as_frozen", "statistics_recomputed_as_frozen",
                "capacity_checked", "null_negative_failed_results_retained",
                "no_execution_authority")
RESULT_FIELDS = ("completed_round_trips", "net_excess_return",
                 "risk_adjusted_lower_confidence_bound", "multiplicity_correction_passed",
                 "capacity_and_liquidity_passed", "independent_replay_complete")
SIGNATURE_METHODS = {"third_party_esign", "signed_pdf", "signed_email",
                     "other_evaluator_controlled"}


def canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def settlement_payload_sha256(settlement: dict[str, Any]) -> str:
    # The detached review declaration is excluded to avoid a circular hash.
    return canonical_sha256({key: value for key, value in settlement.items()
                             if key != "independent_review"})


def signing_payload_sha256(review: dict[str, Any]) -> str:
    payload = copy.deepcopy(review)
    signature = payload.setdefault("signature", {})
    signature["signed_payload_sha256"] = None
    signature["artifact_sha256"] = None
    return canonical_sha256(payload)


def is_sha256(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def aware_time(value: Any) -> datetime:
    return INPUT.history_time(value)


def _artifact(root: Path, record: Any) -> tuple[Path, str]:
    if not isinstance(record, dict) or not is_sha256(record.get("sha256")):
        raise ValueError("invalid artifact declaration")
    path = INPUT.safe_path(root, record.get("path"))
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while chunk := stream.read(min(1024 * 1024, MAX_ARTIFACT_BYTES + 1 - total)):
            total += len(chunk)
            if total > MAX_ARTIFACT_BYTES:
                raise ValueError("artifact exceeds capture limit")
            digest.update(chunk)
    actual = digest.hexdigest()
    if total == 0 or actual != record["sha256"]:
        raise ValueError("empty or mismatched artifact")
    return path, actual


def _result_value_valid(field: str, value: Any) -> bool:
    if field == "completed_round_trips":
        return type(value) is int and value >= 0
    if field in {"net_excess_return", "risk_adjusted_lower_confidence_bound"}:
        return type(value) in {float, int} and math.isfinite(value)
    return type(value) is bool


def validate_review(
    settlement: dict[str, Any], protocol: dict[str, Any],
    evaluator_acceptance: dict[str, Any], *, root: Path, reference: datetime,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schema": "trading_settlement_review_verification_v1",
        "status": "COMPLETED_SETTLEMENT_REVIEW_MISSING_OR_INVALID",
        "gate_pass": False, "failed_checks": [], "checked_artifact_count": 0,
        "review_sha256": None, "execution_authorized": False,
        "independent_identity_authenticated": False,
        "statistics_recomputed_by_this_verifier": False,
        "claim_boundary": "Checks report custody, result binding and evaluator-reported completion. "
                          "It does not authenticate a signature or independently recompute statistics. "
                          "Evaluator identity and substantive work require independent review.",
    }
    checks: dict[str, bool] = {}
    try:
        declaration = settlement.get("independent_review")
        if not isinstance(declaration, dict) or not is_sha256(declaration.get("sha256")):
            raise ValueError("review declaration missing")
        path = INPUT.safe_path(root, declaration.get("path"))
        review, review_hash = INPUT.load_object_with_sha256(path)
        result["review_sha256"] = review_hash
        checks["review_exact_bytes"] = review_hash == declaration["sha256"]
        checks["review_schema"] = review.get("schema") == SCHEMA
        checks["review_completed"] = review.get("status") == "COMPLETED"
        checks["review_not_operator_filled"] = review.get("operator_filled_evaluator_fields") is False
        checks["review_protocol_bound"] = (is_sha256(settlement.get("protocol_sha256"))
            and review.get("protocol_sha256") == settlement["protocol_sha256"])
        checks["review_settlement_bound"] = (review.get("settlement_payload_sha256")
            == settlement_payload_sha256(settlement))
        evaluator = protocol.get("independent_evaluator", {})
        acceptance_hash = evaluator.get("acceptance_receipt_sha256")
        checks["review_accepted_evaluator_bound"] = (is_sha256(acceptance_hash)
            and review.get("evaluator_acceptance_sha256") == acceptance_hash)
        identity = evaluator_acceptance.get("evaluator")
        checks["review_evaluator_identity_bound"] = (isinstance(identity, dict) and bool(identity)
            and review.get("evaluator_identity_sha256") == canonical_sha256(identity))
        finished = aware_time(review.get("completed_utc"))
        checks["review_time_valid"] = (aware_time(evaluator_acceptance.get("accepted_utc"))
            <= aware_time(settlement.get("generated_utc")) <= finished <= reference
            and aware_time(settlement.get("forward_end_utc")) <= finished)
        attested = review.get("attestations", {})
        for name in ATTESTATIONS:
            checks[f"review_attestation:{name}"] = attested.get(name) is True
        observed = review.get("observed_results", {})
        for name in RESULT_FIELDS:
            checks[f"review_result:{name}"] = (_result_value_valid(name, observed.get(name))
                and _result_value_valid(name, settlement.get(name))
                and observed.get(name) == settlement.get(name))
        checks["review_replay_completed"] = observed.get("independent_replay_complete") is True
        artifacts = review.get("artifacts")
        if not isinstance(artifacts, dict) or set(artifacts) != set(ARTIFACT_ROLES):
            raise ValueError("review evidence roles missing")
        captures = [_artifact(root, artifacts[role]) for role in ARTIFACT_ROLES]
        signature = review.get("signature", {})
        checks["review_signature_method"] = signature.get("method") in SIGNATURE_METHODS
        checks["review_signed_payload_bound"] = (signature.get("signed_payload_sha256")
            == signing_payload_sha256(review))
        signature_record = {"path": signature.get("artifact_path"),
                            "sha256": signature.get("artifact_sha256")}
        signature_capture = _artifact(root, signature_record)
        captures.append(signature_capture)
        checks["review_signature_not_acceptance_reused"] = (signature_capture[1]
            != evaluator.get("signature_artifact_sha256"))
        checks["review_evidence_distinct"] = (
            len({p.resolve() for p, _ in captures} | {path.resolve()}) == len(captures) + 1
            and len({h for _, h in captures} | {review_hash}) == len(captures) + 1)
        result["checked_artifact_count"] = len(captures)
        # Recheck every captured path; these sequential checks are not an atomic snapshot.
        checks["review_evidence_unchanged"] = all(
            _artifact(root, {"path": p.relative_to(root).as_posix(), "sha256": h})[1] == h
            for p, h in captures)
        checks["review_unchanged"] = INPUT.load_object_with_sha256(path)[1] == review_hash
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError, AttributeError):
        checks["review_input_readable_and_valid"] = False
    result["failed_checks"] = [name for name, passed in checks.items() if not passed]
    result["gate_pass"] = bool(checks) and not result["failed_checks"]
    if result["gate_pass"]:
        result["status"] = "COMPLETED_SETTLEMENT_REVIEW_ARTIFACTS_BOUND"
    return result
