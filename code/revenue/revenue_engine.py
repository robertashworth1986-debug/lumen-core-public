#!/usr/bin/env python3
"""LumenCore Revenue Engine v1: deterministic, claim-bounded opportunity qualification.

This module never sends outreach, signs scopes, transfers data, or claims revenue.
It converts non-confidential opportunity facts into a reviewable commercial decision.
"""
from __future__ import annotations
import argparse, hashlib, json
from datetime import date
from pathlib import Path
import re
from typing import Any

SCHEMA="lumencore_revenue_opportunity_v1"
OUTCOMES={"scope_candidate","needs_facts","needs_separate_controls","no_fit"}
REQUIRED=("opportunity_id","organization","decision","candidate","baseline","primary_metric","source_rights","decision_owner","useful_by","commercial_route")
UNKNOWN={"","unknown","tbd","none","n/a"}
SENSITIVE={"classified","cui","phi","payment card","export-controlled","credential","private key","production access"}
RIGHTS_STATUSES={
    "buyer_authorized",
    "public_domain_with_attribution",
    "provider_terms_allow",
    "permission_documented",
    "unknown",
    "pending",
    "restricted",
}
RIGHTS_CLEARED={
    "buyer_authorized",
    "public_domain_with_attribution",
    "provider_terms_allow",
    "permission_documented",
}
UNRESOLVED_RIGHTS=re.compile(
    r"\b(?:unknown|tbd|pending|unverified|unconfirmed|not yet verified|"
    r"not yet confirmed|permission needed|rights review required)\b",
    re.IGNORECASE,
)
SENSITIVE_REFERENCE=re.compile(
    r"(?:[?&](?:api[_-]?key|access[_-]?token|token|password|secret)=|"
    r"(?:api[_-]?key|access[_-]?token|token|password|secret)\s*[:=]\s*[^\s,;]+|"
    r"authorization\s*[:=]\s*bearer\s+[A-Za-z0-9._~-]+)",
    re.IGNORECASE,
)

def _text(v:Any)->str:
    return str(v).strip() if v is not None else ""

def _known(v:Any)->bool:
    return isinstance(v,str) and v.strip().casefold() not in UNKNOWN

def _rights_facts(p:dict[str,Any])->tuple[str,str,str,bool,list[str],list[str]]:
    """Read an explicit rights state; retain the exact v1 buyer-authorized form."""
    detail=_text(p.get("source_rights"))
    raw_status=_text(p.get("source_rights_status")).casefold()
    legacy=(not raw_status and detail.casefold()=="buyer_authorized")
    status="buyer_authorized" if legacy else raw_status
    basis=_text(p.get("source_rights_basis_ref"))
    checked=_text(p.get("source_rights_checked_date"))
    missing:list[str]=[]
    control_triggers:list[str]=[]

    if SENSITIVE_REFERENCE.search(detail) or SENSITIVE_REFERENCE.search(basis):
        control_triggers.append("credential_bearing_source_rights_reference")
        basis=""

    if status not in RIGHTS_STATUSES or status in {"unknown","pending"}:
        missing.append("source_rights_status")
    elif status=="restricted":
        control_triggers.append("source_rights_restricted")

    if not _known(detail) or UNRESOLVED_RIGHTS.search(detail):
        missing.append("source_rights")

    # Explicit status declarations must point to a dated, reviewable basis.
    # The exact v1 buyer_authorized spelling stays compatible but is marked as
    # a legacy assertion and never authorizes data transfer or signature.
    if not legacy and status in RIGHTS_CLEARED:
        if not _known(basis) or UNRESOLVED_RIGHTS.search(basis):
            missing.append("source_rights_basis_ref")
        try:
            date.fromisoformat(checked)
        except ValueError:
            missing.append("source_rights_checked_date")

    return status or "unknown", basis, checked, legacy, list(dict.fromkeys(missing)), control_triggers

def evaluate(p:dict[str,Any])->dict[str,Any]:
    if not isinstance(p,dict): raise ValueError("opportunity must be an object")
    if p.get("schema")!=SCHEMA: raise ValueError(f"schema must be {SCHEMA}")
    missing=[k for k in REQUIRED if not _known(p.get(k))]
    rights_status,rights_basis_ref,rights_checked_date,legacy_rights,rights_missing,rights_controls=_rights_facts(p)
    missing.extend(rights_missing)
    missing=list(dict.fromkeys(missing))
    if type(p.get("fair_comparison_possible")) is not bool:
        missing.append("fair_comparison_possible")
    restrictions_input=p.get("handling_restrictions")
    if not isinstance(restrictions_input,list) or not all(isinstance(x,str) for x in restrictions_input):
        missing.append("handling_restrictions")
        restrictions_input=[restrictions_input] if isinstance(restrictions_input,str) else []
    blob=json.dumps(p,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    rights=_text(p.get("source_rights")).casefold()
    restrictions=" ".join(restrictions_input).casefold()
    sensitive=sorted(x for x in SENSITIVE if x in rights+" "+restrictions)
    fair=p.get("fair_comparison_possible")
    control_triggers=sorted(set(sensitive+rights_controls))
    if control_triggers:
        outcome="needs_separate_controls"
    elif fair is False:
        outcome="no_fit"
    elif missing:
        outcome="needs_facts"
    else:
        outcome="scope_candidate"
    offer=p.get("requested_tier","launch_replay")
    return {
      "schema":"lumencore_revenue_decision_v1",
      "opportunity_id":_text(p.get("opportunity_id")),
      "outcome":outcome,
      "missing_facts":missing,
      "separate_control_triggers":control_triggers,
      "source_rights_status":rights_status,
      "source_rights_basis_ref":rights_basis_ref or None,
      "source_rights_checked_date":rights_checked_date or None,
      "legacy_rights_assertion":legacy_rights,
      "source_rights_review_required_by_founder":True,
      "data_transfer_permitted_by_engine":False,
      "requested_tier":offer,
      "input_sha256":hashlib.sha256(blob).hexdigest(),
      "allowed_next_action":{
        "scope_candidate":"draft_buyer_specific_sow_for_founder_review",
        "needs_facts":"request_or_research_named_non_confidential_facts",
        "needs_separate_controls":"stop_until_legal_security_data_controls_exist",
        "no_fit":"stop"
      }[outcome] if not (outcome=="needs_facts" and any(k.startswith("source_rights") for k in missing)) else "resolve_source_rights_or_select_an_authorized_source",
      "claim_boundary":"This decision is an internal qualification record, not a customer, contract, revenue, validation, savings, endorsement, award, or production-authorization claim.",
      "external_action_requires_founder_approval":True
    }

def main()->int:
    ap=argparse.ArgumentParser()
    ap.add_argument("input",type=Path); ap.add_argument("--output",type=Path)
    a=ap.parse_args()
    p=json.loads(a.input.read_text(encoding="utf-8"))
    r=evaluate(p); s=json.dumps(r,indent=2,sort_keys=True)+"\n"
    if a.output: a.output.write_text(s,encoding="utf-8")
    else: print(s,end="")
    return 0
if __name__=="__main__": raise SystemExit(main())
