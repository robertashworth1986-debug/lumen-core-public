#!/usr/bin/env python3
"""Build a review-only SOW prefill from qualified facts. Never signs or sends."""
from __future__ import annotations
import hashlib
import json
from datetime import date
from typing import Any


RIGHTS_CLEARED={
    "buyer_authorized",
    "public_domain_with_attribution",
    "provider_terms_allow",
    "permission_documented",
}

def build_sow_prefill(opportunity:dict[str,Any],decision:dict[str,Any],evidence:dict[str,Any])->dict[str,Any]:
    digest=hashlib.sha256(json.dumps(opportunity,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    if decision.get("schema")!="lumencore_revenue_decision_v1" or decision.get("input_sha256")!=digest:
        raise ValueError("decision must bind the exact opportunity facts")
    oid=opportunity.get("opportunity_id")
    if not isinstance(oid,str) or not oid.strip() or decision.get("opportunity_id")!=oid.strip() or evidence.get("opportunity_id")!=oid.strip():
        raise ValueError("opportunity, decision and evidence identities must match")
    if evidence.get("schema")!="lumencore_revenue_evidence_map_v1":
        raise ValueError("evidence map schema required")
    if decision.get("outcome")!="scope_candidate": raise ValueError("scope_candidate required")
    if evidence.get("promotion_prohibited") is not True: raise ValueError("evidence map must prohibit promotion")
    rights_status=decision.get("source_rights_status")
    legacy_rights=decision.get("legacy_rights_assertion") is True
    if rights_status not in RIGHTS_CLEARED: raise ValueError("cleared source-rights status required")
    if decision.get("source_rights_review_required_by_founder") is not True or decision.get("data_transfer_permitted_by_engine") is not False:
        raise ValueError("founder rights review and no-transfer boundary required")
    if legacy_rights:
        if rights_status!="buyer_authorized" or opportunity.get("source_rights")!="buyer_authorized":
            raise ValueError("legacy rights assertion must match the exact v1 input")
    else:
        basis=decision.get("source_rights_basis_ref")
        checked=decision.get("source_rights_checked_date")
        if not isinstance(basis,str) or not basis.strip(): raise ValueError("source-rights basis reference required")
        try: date.fromisoformat(str(checked))
        except ValueError: raise ValueError("source-rights checked date must be ISO format")
    fields=("organization","decision","candidate","baseline","primary_metric","source_rights","decision_owner","useful_by","commercial_route")
    if any(not str(opportunity.get(k,"")).strip() for k in fields): raise ValueError("required SOW fact missing")
    return {
      "schema":"lumencore_revenue_sow_prefill_v1",
      "status":"DRAFT_FOUNDER_REVIEW_ONLY",
      "buyer":opportunity["organization"],
      "decision":opportunity["decision"],
      "candidate":opportunity["candidate"],
      "accepted_baseline":opportunity["baseline"],
      "primary_metric":opportunity["primary_metric"],
      "source_rights":opportunity["source_rights"],
      "source_rights_status":decision.get("source_rights_status","unknown"),
      "source_rights_basis_ref":decision.get("source_rights_basis_ref"),
      "source_rights_checked_date":decision.get("source_rights_checked_date"),
      "source_rights_review_required_by_founder":True,
      "data_transfer_permitted_by_engine":False,
      "decision_owner":opportunity["decision_owner"],
      "useful_by":opportunity["useful_by"],
      "commercial_route":opportunity["commercial_route"],
      "requested_tier":decision.get("requested_tier","launch_replay"),
      "evidence_node_ids":[n.get("id") for n in evidence.get("evidence_nodes",[])],
      "must_use_canonical_template":"docs/LUMENCORE_BOUNDED_VALIDATION_SPRINT_SOW_TEMPLATE.md",
      "pricing_source":"config/bounded_validation_sprint_v1.json",
      "signature_authority":"Robert Ashworth",
      "ready_to_sign":False,
      "ready_to_send":False,
      "claim_boundary":"No favorable outcome, savings, ROI, validation, customer status, endorsement, award, or production authorization is promised or established."
    }
