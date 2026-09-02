import copy
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py"
PROTOCOL = ROOT / "config" / "trading_prospective_after_cost_protocol_v1.json"
TEMPLATE = ROOT / "config" / "trading_independent_evaluator_acceptance_template_v1.json"


def load_module():
    spec = importlib.util.spec_from_file_location(
        "verify_trading_independent_evaluator_acceptance", SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_canonical_unsigned_template_is_hash_bound_and_fail_closed():
    module = load_module()
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))

    result = module.validate_receipt(
        template,
        protocol,
        root=ROOT,
        expect_template=True,
    )

    assert result["gate_pass"] is True
    assert result["status"] == "UNSIGNED_TRADING_EVALUATOR_TEMPLATE_VALID"
    assert template["status"] is None
    assert template["operator_may_fill_evaluator_fields"] is False
    assert template["automatic_promotion_allowed"] is False


def test_template_rejects_protocol_commitment_drift():
    module = load_module()
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    template = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    protocol["statistics"]["rejection_threshold"] = 0.10

    result = module.validate_receipt(
        template,
        protocol,
        root=ROOT,
        expect_template=True,
    )

    assert result["gate_pass"] is False
    assert "protocol_commitment_hash_matched" in result["failed_checks"]


def test_completed_private_receipt_requires_evaluator_artifacts(tmp_path):
    module = load_module()
    protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
    receipt = copy.deepcopy(json.loads(TEMPLATE.read_text(encoding="utf-8")))
    authority_artifact = tmp_path / "authority.txt"
    signature_artifact = tmp_path / "acceptance.txt"
    authority_artifact.write_text("evaluator-controlled authority evidence", encoding="utf-8")
    signature_artifact.write_text("evaluator-controlled signed acceptance", encoding="utf-8")

    receipt.update(
        {
            "status": "ACCEPTED_BEFORE_FREEZE",
            "accepted_utc": "2030-01-01T00:00:00Z",
            "outcome_access_before_acceptance": False,
            "evaluation_independence_attested": True,
        }
    )
    receipt["evaluator"].update(
        {
            "name": "Independent Evaluator",
            "organization": "Independent Review Organization",
            "technical_role": "Quantitative protocol evaluator",
            "contact_channel": "private evaluator-controlled record",
            "conflict_of_interest_disclosure": "No undisclosed conflict.",
            "compensation_disclosure": "Compensation terms disclosed privately.",
            "authority_evidence_sha256": module.file_sha256(authority_artifact),
        }
    )
    receipt["acceptance"]["evaluation_scope"] = (
        "Protocol custody, boundary verification, settlement review, and independent replay."
    )
    receipt["acceptance"]["operator_filled_evaluator_fields"] = False
    for field in module.ACCEPTANCE_ATTESTATIONS:
        receipt["acceptance"][field] = True
    receipt["signature"]["method"] = "signed_pdf"
    receipt["signature"]["signed_payload_sha256"] = module.signing_payload_sha256(
        receipt
    )
    receipt["signature"]["detached_signature_artifact_sha256"] = module.file_sha256(
        signature_artifact
    )

    result = module.validate_receipt(
        receipt,
        protocol,
        root=ROOT,
        expect_template=False,
        authority_artifact=authority_artifact,
        signature_artifact=signature_artifact,
    )

    assert result["gate_pass"] is True
    assert result["status"] == "TRADING_EVALUATOR_ACCEPTANCE_VALID"

    receipt["outcome_access_before_acceptance"] = True
    rejected = module.validate_receipt(
        receipt,
        protocol,
        root=ROOT,
        expect_template=False,
        authority_artifact=authority_artifact,
        signature_artifact=signature_artifact,
    )
    assert rejected["gate_pass"] is False
    assert "outcome_access_absent" in rejected["failed_checks"]
