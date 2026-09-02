#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROTOCOL = ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json"
DEFAULT_RECEIPT = ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json"

EXPECTED_SCHEMA = "trading_independent_evaluator_acceptance_v1"
EXPECTED_STATUS = "ACCEPTED_BEFORE_FREEZE"
ALLOWED_SIGNATURE_METHODS = {
    "third_party_esign",
    "signed_pdf",
    "signed_email",
    "other_evaluator_controlled",
}
EVALUATOR_FIELDS = (
    "name",
    "organization",
    "technical_role",
    "contact_channel",
    "conflict_of_interest_disclosure",
    "compensation_disclosure",
    "authority_evidence_sha256",
)
ACCEPTANCE_ATTESTATIONS = (
    "will_hold_or_independently_retrieve_frozen_artifacts",
    "will_verify_forward_start_and_exclude_legacy_rows",
    "will_verify_costs_capacity_and_settlement_arithmetic",
    "will_retain_null_negative_and_failed_results",
    "will_complete_or_document_independent_replay",
    "acknowledges_no_live_or_claim_authority",
)
SIGNATURE_FIELDS = (
    "method",
    "signed_payload_sha256",
    "detached_signature_artifact_sha256",
)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object at {path}")
    return value


def is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def is_nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_aware_timestamp(value: Any) -> datetime | None:
    if not is_nonempty_text(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def source_artifact_manifest(protocol: dict[str, Any]) -> dict[str, str]:
    candidate = protocol.get("candidate") if isinstance(protocol.get("candidate"), dict) else {}
    universe = protocol.get("universe") if isinstance(protocol.get("universe"), dict) else {}
    baseline = protocol.get("baseline") if isinstance(protocol.get("baseline"), dict) else {}
    cost_model = protocol.get("cost_model") if isinstance(protocol.get("cost_model"), dict) else {}
    artifacts: dict[str, str] = {}

    def add(path_value: Any, hash_value: Any) -> None:
        path = str(path_value or "").strip().replace("\\", "/")
        digest = str(hash_value or "").strip().lower()
        if path:
            artifacts[path] = digest

    add(candidate.get("parameter_manifest_path"), candidate.get("parameter_manifest_sha256"))
    for path, digest in sorted((candidate.get("source_hashes") or {}).items()):
        add(path, digest)
    add(universe.get("intended_manifest_path"), universe.get("intended_manifest_sha256"))
    add(
        universe.get("provider_backed_snapshot_path"),
        universe.get("provider_backed_snapshot_sha256"),
    )
    add(baseline.get("source_path"), baseline.get("source_sha256"))
    add(cost_model.get("source_path"), cost_model.get("source_sha256"))
    return artifacts


def protocol_commitment_payload(protocol: dict[str, Any]) -> dict[str, Any]:
    evaluator = (
        protocol.get("independent_evaluator")
        if isinstance(protocol.get("independent_evaluator"), dict)
        else {}
    )
    window = protocol.get("forward_window") if isinstance(protocol.get("forward_window"), dict) else {}
    return {
        "schema": protocol.get("schema"),
        "protocol_id": protocol.get("protocol_id"),
        "candidate": protocol.get("candidate"),
        "universe": protocol.get("universe"),
        "baseline": protocol.get("baseline"),
        "cost_model": protocol.get("cost_model"),
        "forward_window_contract": {
            "minimum_forward_weeks": window.get("minimum_forward_weeks"),
            "minimum_completed_round_trips": window.get("minimum_completed_round_trips"),
            "proposal_rule": window.get("proposal_rule"),
        },
        "statistics": protocol.get("statistics"),
        "evaluator_acceptance_contract": {
            "required_before_freeze": evaluator.get("required_before_freeze"),
            "acceptance_receipt_schema": evaluator.get("acceptance_receipt_schema"),
            "acceptance_template_path": evaluator.get("acceptance_template_path"),
            "acceptance_validator_path": evaluator.get("acceptance_validator_path"),
            "completed_validation_required": evaluator.get(
                "completed_validation_required"
            ),
            "acceptance_requirements": evaluator.get("acceptance_requirements"),
        },
        "settlement": protocol.get("settlement"),
        "authority": protocol.get("authority"),
    }


def protocol_commitment_sha256(protocol: dict[str, Any]) -> str:
    return canonical_sha256(protocol_commitment_payload(protocol))


def artifact_manifest_checks(
    receipt: dict[str, Any], protocol: dict[str, Any], root: Path
) -> dict[str, bool]:
    commitment = (
        receipt.get("protocol_commitment")
        if isinstance(receipt.get("protocol_commitment"), dict)
        else {}
    )
    expected = source_artifact_manifest(protocol)
    received = commitment.get("source_artifacts")
    received = received if isinstance(received, dict) else {}
    current_hashes_match = bool(expected)
    for relative_path, expected_hash in expected.items():
        candidate = (root / relative_path).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            current_hashes_match = False
            continue
        current_hashes_match = bool(
            current_hashes_match
            and candidate.is_file()
            and is_sha256(expected_hash)
            and file_sha256(candidate) == expected_hash
        )
    return {
        "protocol_commitment_hash_matched": commitment.get("sha256")
        == protocol_commitment_sha256(protocol),
        "source_artifact_manifest_exact": received == expected,
        "source_artifact_hashes_current": current_hashes_match,
    }


def signing_payload(receipt: dict[str, Any]) -> dict[str, Any]:
    payload = copy.deepcopy(receipt)
    signature = payload.get("signature")
    if not isinstance(signature, dict):
        signature = {}
        payload["signature"] = signature
    signature["signed_payload_sha256"] = None
    signature["detached_signature_artifact_sha256"] = None
    return payload


def signing_payload_sha256(receipt: dict[str, Any]) -> str:
    return canonical_sha256(signing_payload(receipt))


def common_checks(
    receipt: dict[str, Any], protocol: dict[str, Any], root: Path
) -> dict[str, bool]:
    candidate = protocol.get("candidate") if isinstance(protocol.get("candidate"), dict) else {}
    authority = protocol.get("authority") if isinstance(protocol.get("authority"), dict) else {}
    checks = {
        "schema_matched": receipt.get("schema") == EXPECTED_SCHEMA,
        "protocol_id_matched": receipt.get("protocol_id") == protocol.get("protocol_id"),
        "candidate_id_matched": receipt.get("candidate_id") == candidate.get("candidate_id"),
        "venue_matched": receipt.get("venue") == candidate.get("venue"),
        "paper_only_authority_preserved": authority.get("paper_only") is True
        and authority.get("live_orders_allowed") is False
        and authority.get("capital_movement_allowed") is False,
        "operator_substitution_prohibited": receipt.get("operator_may_fill_evaluator_fields")
        is False,
        "automatic_promotion_prohibited": receipt.get("automatic_promotion_allowed") is False,
        "live_orders_prohibited": receipt.get("live_orders_allowed") is False,
        "capital_movement_prohibited": receipt.get("capital_movement_allowed") is False,
        "public_performance_claim_prohibited": receipt.get(
            "public_performance_claim_allowed"
        )
        is False,
        "claim_boundary_present": is_nonempty_text(receipt.get("claim_boundary"))
        and "does not prove alpha" in receipt["claim_boundary"]
        and "does not authorize live trading" in receipt["claim_boundary"],
    }
    checks.update(artifact_manifest_checks(receipt, protocol, root))
    return checks


def template_checks(
    receipt: dict[str, Any], protocol: dict[str, Any], root: Path
) -> dict[str, bool]:
    evaluator = receipt.get("evaluator") if isinstance(receipt.get("evaluator"), dict) else {}
    acceptance = receipt.get("acceptance") if isinstance(receipt.get("acceptance"), dict) else {}
    signature = receipt.get("signature") if isinstance(receipt.get("signature"), dict) else {}
    checks = common_checks(receipt, protocol, root)
    checks.update(
        {
            "status_blank": receipt.get("status") is None,
            "accepted_utc_blank": receipt.get("accepted_utc") is None,
            "outcome_access_blank": receipt.get("outcome_access_before_acceptance") is None,
            "independence_attestation_blank": receipt.get(
                "evaluation_independence_attested"
            )
            is None,
            "evaluator_fields_blank": all(
                evaluator.get(field) is None for field in EVALUATOR_FIELDS
            ),
            "acceptance_scope_blank": acceptance.get("evaluation_scope") is None,
            "operator_field_attestation_blank": acceptance.get(
                "operator_filled_evaluator_fields"
            )
            is None,
            "acceptance_attestations_blank": all(
                acceptance.get(field) is None for field in ACCEPTANCE_ATTESTATIONS
            ),
            "signature_fields_blank": all(
                signature.get(field) is None for field in SIGNATURE_FIELDS
            ),
        }
    )
    return checks


def completed_checks(
    receipt: dict[str, Any],
    protocol: dict[str, Any],
    root: Path,
    *,
    authority_artifact: Path | None,
    signature_artifact: Path | None,
) -> dict[str, bool]:
    evaluator = receipt.get("evaluator") if isinstance(receipt.get("evaluator"), dict) else {}
    acceptance = receipt.get("acceptance") if isinstance(receipt.get("acceptance"), dict) else {}
    signature = receipt.get("signature") if isinstance(receipt.get("signature"), dict) else {}
    accepted_utc = parse_aware_timestamp(receipt.get("accepted_utc"))
    frozen_utc = parse_aware_timestamp(protocol.get("frozen_utc"))
    authority_exists = bool(authority_artifact and authority_artifact.is_file())
    signature_exists = bool(signature_artifact and signature_artifact.is_file())
    checks = common_checks(receipt, protocol, root)
    checks.update(
        {
            "status_accepted_before_freeze": receipt.get("status") == EXPECTED_STATUS,
            "accepted_utc_valid": accepted_utc is not None,
            "accepted_before_protocol_freeze": accepted_utc is not None
            and (frozen_utc is None or accepted_utc <= frozen_utc),
            "outcome_access_absent": receipt.get("outcome_access_before_acceptance")
            is False,
            "independence_attested": receipt.get("evaluation_independence_attested")
            is True,
            "evaluator_fields_complete": all(
                is_nonempty_text(evaluator.get(field))
                for field in EVALUATOR_FIELDS
                if field != "authority_evidence_sha256"
            ),
            "authority_hash_valid": is_sha256(
                evaluator.get("authority_evidence_sha256")
            ),
            "authority_artifact_present": authority_exists,
            "authority_artifact_hash_matched": bool(
                authority_exists
                and file_sha256(authority_artifact)  # type: ignore[arg-type]
                == evaluator.get("authority_evidence_sha256")
            ),
            "evaluation_scope_present": is_nonempty_text(
                acceptance.get("evaluation_scope")
            ),
            "operator_did_not_fill_evaluator_fields": acceptance.get(
                "operator_filled_evaluator_fields"
            )
            is False,
            "required_attestations_accepted": all(
                acceptance.get(field) is True for field in ACCEPTANCE_ATTESTATIONS
            ),
            "signature_method_allowed": signature.get("method")
            in ALLOWED_SIGNATURE_METHODS,
            "signed_payload_hash_valid": is_sha256(
                signature.get("signed_payload_sha256")
            ),
            "signed_payload_hash_matched": signature.get("signed_payload_sha256")
            == signing_payload_sha256(receipt),
            "signature_artifact_hash_valid": is_sha256(
                signature.get("detached_signature_artifact_sha256")
            ),
            "signature_artifact_present": signature_exists,
            "signature_artifact_hash_matched": bool(
                signature_exists
                and file_sha256(signature_artifact)  # type: ignore[arg-type]
                == signature.get("detached_signature_artifact_sha256")
            ),
        }
    )
    return checks


def validate_receipt(
    receipt: dict[str, Any],
    protocol: dict[str, Any],
    *,
    root: Path = ROOT,
    expect_template: bool,
    authority_artifact: Path | None = None,
    signature_artifact: Path | None = None,
) -> dict[str, Any]:
    checks = (
        template_checks(receipt, protocol, root)
        if expect_template
        else completed_checks(
            receipt,
            protocol,
            root,
            authority_artifact=authority_artifact,
            signature_artifact=signature_artifact,
        )
    )
    passed = bool(checks) and all(checks.values())
    return {
        "schema": "trading_independent_evaluator_acceptance_validation_v1",
        "status": (
            "UNSIGNED_TRADING_EVALUATOR_TEMPLATE_VALID"
            if expect_template and passed
            else "TRADING_EVALUATOR_ACCEPTANCE_VALID"
            if passed
            else "TRADING_EVALUATOR_ACCEPTANCE_FAIL_CLOSED"
        ),
        "gate_pass": passed,
        "mode": "template" if expect_template else "completed_receipt",
        "protocol_commitment_sha256": protocol_commitment_sha256(protocol),
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "claim_boundary": (
            "A passing template check proves only that the blank evaluator handoff is structurally "
            "bound to current protocol inputs. A passing completed-receipt check proves structural "
            "completeness and artifact-byte agreement, not evaluator identity, legal authority, "
            "alpha, profitability, production readiness, or permission to trade."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed FBLH independent-evaluator acceptance validator."
    )
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--receipt", type=Path, default=DEFAULT_RECEIPT)
    parser.add_argument("--expect-template", action="store_true")
    parser.add_argument("--authority-artifact", type=Path)
    parser.add_argument("--signature-artifact", type=Path)
    parser.add_argument("--print-protocol-commitment", action="store_true")
    args = parser.parse_args()

    protocol = read_json(args.protocol)
    if args.print_protocol_commitment:
        print(protocol_commitment_sha256(protocol))
        return 0
    receipt = read_json(args.receipt)
    result = validate_receipt(
        receipt,
        protocol,
        root=ROOT,
        expect_template=args.expect_template,
        authority_artifact=args.authority_artifact,
        signature_artifact=args.signature_artifact,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
