"""Build a source-bound DOE Genesis Mission Phase I pitch packet.

This builder prepares a bounded draft and readiness audit only. It has no
email, authentication, upload, certification, signature, or submission path.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[2]
SPRINT_DIR = ROOT / "grant_submissions" / "funding_sprint_20260709"
SOURCE_DIR = SPRINT_DIR / "source_attachments" / "DOE_FY26_GENESIS"
GUIDE_PATH = SOURCE_DIR / "Pitch-Stage-Key-Questions.docx"
WATCH_PATH = ROOT / "out" / "grants" / "doe_fy26_watch.json"
OUTPUT_JSON = SPRINT_DIR / "DOE_FY26_GENESIS_PHASE1_PITCH_PACKET_2026-07-29.json"
OUTPUT_MD = SPRINT_DIR / "DOE_FY26_GENESIS_PHASE1_PITCH_PACKET_2026-07-29.md"
OUTPUT_REFERENCES_PDF = ROOT / "output/pdf/doe_genesis/LumenCoreGenesisReferences.pdf"
SMOKE_RECEIPT_PATH = ROOT / "out/doe_genesis_simulation/document_lineage_smoke_20260908/receipt.json"
TOPIC_QA_PATH = SOURCE_DIR / "Phase-I-Genesis-Webinars-Topics-QA-Resource_v3.xlsx"
TOPIC_QA_SHA256 = "1A3771B114A52632DA6C974553B4AEB5235A87142E72156A35D8BB8C34D444E3"
TOPIC_QA_REVIEWED_UTC = "2026-09-08T02:54:00Z"
TOPIC_QA_URL = (
    "https://sbir-sttr.connectwerx.org/wp-content/uploads/2026/09/"
    "Phase-I-Genesis-Webinars-Topics-QA-Resource_v3.xlsx"
)
GENERAL_QA_PATH = SOURCE_DIR / "Phase-I-Genesis-Webinars-General-QA-Resource_v2.xlsx"
GENERAL_QA_SHA256 = "0AFEAF0A1C3BC54439C8A97A50D6B76684DE253210B8D65DCD9735A4627B0E26"
GENERAL_QA_REVIEWED_UTC = "2026-09-09T20:29:16Z"
GENERAL_QA_URL = (
    "https://sbir-sttr.connectwerx.org/wp-content/uploads/2026/08/"
    "Phase-I-Genesis-Webinars-General-QA-Resource_v2.xlsx"
)

SCHEMA = "lumencore.doe_genesis_phase1_pitch_packet.v1"
EXPECTED_GUIDE_SHA256 = (
    "06CABDB6F8CAA8BDD80AB5BDE1FFD916DD76DA18CB6DCDF7BDE48AB112196AE4"
)
TOPIC = "Achieving AI-Driven Autonomous Laboratories"
CONCEPT_NAME = "LumenCore Autonomous Experiment Assurance Plane"
WORD_LIMITS = {
    "summary_topic_mission_alignment": 100,
    "technical_promise": 200,
    "commercialization_potential": 200,
    "team_qualifications": 200,
}
OFFICIAL_SOURCES = {
    "opportunity": (
        "https://sbir-sttr.connectwerx.org/portfolio-items/fy26genesismission/"
    ),
    "eligibility": "https://sbir-sttr.connectwerx.org/eligibility-criteria/",
    "registrations": (
        "https://www.energy.gov/technologycommercialization/"
        "required-sbirsttr-registrations"
    ),
    "doe_program": (
        "https://www.energy.gov/technologycommercialization/"
        "doe-small-business-innovation-research-sbir-and-small-business"
    ),
    "faq_and_resources": "https://sbir-sttr.connectwerx.org/resources/",
}
REFERENCE_CANDIDATES = [
    {
        "name": "Ophyd simulation implementation",
        "url": "https://github.com/bluesky/ophyd/blob/master/ophyd/sim.py",
        "use": "proposed SynAxis, SynGauss and SynSignal software-device primitives; pin a reviewed release before experiments",
        "relationship_claimed": False,
    },
    {
        "name": "Bluesky simulated hardware tutorial",
        "url": "https://blueskyproject.io/tutorials/Hello%20Bluesky.html",
        "use": "candidate simulation and orchestration baseline",
        "relationship_claimed": False,
    },
    {
        "name": "Bluesky plan simulation documentation",
        "url": "https://blueskyproject.io/bluesky/main/simulation.html",
        "use": "candidate pre-execution inspection baseline",
        "relationship_claimed": False,
    },
    {
        "name": "HELAO autonomous laboratory framework",
        "url": "https://pubs.rsc.org/en/content/articlehtml/2023/dd/d3dd00166k",
        "use": "candidate distributed-instrument orchestration baseline",
        "relationship_claimed": False,
        "bibliography": {
            "citation": "D. Guevarra et al. Orchestrating nimble experiments across interconnected labs. Digital Discovery 2 (2023), 1806-1812. DOI: 10.1039/D3DD00166K.",
            "checked_utc": "2026-09-09T05:29:06Z",
            "scope": "HELAO-async is the proposed distributed-workflow comparison, not an implemented LumenCore integration.",
            "retrieval_note": "Publisher search extraction and citation metadata read; direct HTML fetch returned 403.",
        },
    },
    {
        "name": "NIST modular and autonomous laboratory ecosystem",
        "url": (
            "https://www.nist.gov/programs-projects/"
            "development-standards-support-modular-and-autonomous-"
            "laboratory-ecosystem"
        ),
        "use": "standards landscape and prior-system boundary",
        "relationship_claimed": False,
        "bibliography": {
            "citation": "National Institute of Standards and Technology. Development of Standards to Support a Modular and Autonomous Laboratory Ecosystem. Project page, updated September 11, 2025.",
            "checked_utc": "2026-09-09T05:29:06Z",
            "scope": "Context for laboratory interfaces, data management and model integration; not a certification or endorsement.",
            "retrieval_note": "Official NIST project page read.",
        },
    },
    {
        "name": "NREL autonomous experimentation",
        "url": "https://www.nrel.gov/materials-science/autonomous-experimentation",
        "use": "application context and customer-discovery reference",
        "relationship_claimed": False,
    },
    {
        "name": "Bluesky document model",
        "url": "https://blueskyproject.io/bluesky/main/documents.html",
        "use": "existing run, descriptor, event and stop lineage for the orchestration baseline",
        "relationship_claimed": False,
        "bibliography": {
            "citation": "Bluesky project. Documents. Official Bluesky documentation, development branch.",
            "checked_utc": "2026-09-09T05:29:06Z",
            "scope": "Documents baseline-native metadata and linked run records; logging and provenance are not treated as new inventions.",
            "retrieval_note": "Official documentation read; this live documentation is not the pinned simulation package version.",
        },
    },
    {
        "name": "MLflow experiment tracking",
        "url": "https://mlflow.org/docs/latest/ml/tracking/",
        "use": "proposed component comparison for experiment parameters, metrics and artifacts",
        "relationship_claimed": False,
        "bibliography": {
            "citation": "MLflow project. MLflow Tracking. Official MLflow documentation.",
            "checked_utc": "2026-09-09T05:29:06Z",
            "scope": "Reference for experiment tracking; comparative integration and scoring remain proposed.",
            "retrieval_note": "Official documentation read.",
        },
    },
    {
        "name": "Open Policy Agent",
        "url": "https://www.openpolicyagent.org/docs",
        "use": "proposed policy-decision component baseline, separate from caller-side enforcement",
        "relationship_claimed": False,
        "bibliography": {
            "citation": "Open Policy Agent project. Open Policy Agent (OPA). Official documentation.",
            "checked_utc": "2026-09-09T05:29:06Z",
            "scope": "OPA separates policy decisions from enforcement; the proposed mediator must demonstrate added value beyond a configured policy engine.",
            "retrieval_note": "Official documentation read.",
        },
    },
]
EVIDENCE_FILES = [
    {
        "path": "build_week/prooflock_console/verify_receipt.py",
        "supports": (
            "deterministic receipt verification and separation of integrity "
            "from promotion"
        ),
        "evidence_level": "BOUNDED_SOFTWARE_IMPLEMENTATION",
    },
    {
        "path": "tests/test_prooflock_console.py",
        "supports": (
            "adversarial tests for tampering, path traversal, missing evidence, "
            "and premature promotion"
        ),
        "evidence_level": "LOCAL_SOFTWARE_TEST",
    },
    {
        "path": "out/ops/source_native_family_baseline_ledger_latest.json",
        "supports": "source-native baseline accounting and claim suppression",
        "evidence_level": "LOCAL_RESEARCH_LEDGER",
    },
    {
        "path": "out/ops/time_series_source_native_prospective_protocol_status.json",
        "supports": "frozen prospective protocol and wait-for-future-data state",
        "evidence_level": "LOCAL_PROTOCOL_RECEIPT",
    },
    {
        "path": "docs/ALPHA_EDGE_EVIDENCE_AUDIT_2026-07-29.md",
        "supports": "preservation and classification of negative results",
        "evidence_level": "LOCAL_SKEPTICAL_AUDIT",
    },
    {
        "path": "docs/FULL_GEOMETRY_PROTOCOL_FIELD_2026-07-29.md",
        "supports": "implemented-versus-unimplemented family accounting",
        "evidence_level": "LOCAL_COVERAGE_AUDIT",
    },
    {
        "path": "code/hardware/lumenshell_safety_state_machine.py",
        "supports": (
            "software-only fail-closed state and fault-lockout patterns; "
            "no physical safety case"
        ),
        "evidence_level": "EXECUTABLE_SOFTWARE_REQUIREMENTS_MODEL",
    },
    {
        "path": "tests/test_autonomous_agent_manifest_security.py",
        "supports": (
            "local tests for authorization, payload filtering, and "
            "human-controlled action gates"
        ),
        "evidence_level": "LOCAL_SOFTWARE_TEST",
    },
]

PITCH_DRAFTS = {
    "summary_topic_mission_alignment": (
        "LumenCore Autonomous Experiment Assurance Plane is proposed middleware "
        "between AI experiment planners and laboratory instruments. It would "
        "convert experiments into machine-checkable contracts defining "
        "authorized actions, parameter bounds, required data and provenance, "
        "stopping rules, and human approvals; block noncompliant commands "
        "before dispatch; and issue replayable evidence capsules linking plans, "
        "inputs, actions, outputs, deviations, and negative results. Phase I "
        "would test simulated motion, detector acquisition and shutter sequencing; no "
        "laboratory deployment is claimed. The project addresses Achieving "
        "AI-Driven Autonomous Laboratories by targeting repeatability, safer "
        "closed-loop automation, and richer auditable datasets without "
        "replacing laboratory control systems."
    ),
    "technical_promise": (
        "Autonomous laboratories can accelerate discovery, but nondeterministic "
        "AI planners can change hypotheses, parameters, or stopping criteria "
        "mid-run, complicating repeatability and scientific review. Current "
        "workflow engines, experiment trackers, and policy tools address parts "
        "of this problem. The research question is whether an interoperable "
        "assurance layer can bind them into one enforceable experiment contract "
        "without unacceptable latency or false blocks. The proposed innovation "
        "is a policy-compiled contract that binds the hypothesis, design space, "
        "baselines, instrument capabilities, approval points, data schema, and "
        "falsification rules before execution. A runtime mediator would validate "
        "every action against that contract and generate an evidence capsule "
        "linking plans, commands, observations, model versions, deviations, and "
        "preserved null results. This is a proposed integration and control "
        "method, not a deployed laboratory capability. Within 6 to 12 months, "
        "Phase I would implement motion, detector and shutter adapters using Ophyd simulators; "
        "compare direct-agent, Bluesky/databroker, HELAO-async, and component "
        "baselines; and run normal, fault-injection, and adversarial scenarios. "
        "Feasibility would require predeclared gates for command containment, "
        "provenance completeness, deterministic decision replay, over-blocking, "
        "and overhead. Failure of any critical safety or reproducibility gate "
        "would be reported as a no-go."
    ),
    "commercialization_potential": (
        "Target users are autonomous-lab developers, DOE user facilities, and "
        "industrial materials or biotechnology R&D teams that need to govern "
        "AI-directed experiments without replacing installed orchestration. "
        "The proposed entry product is an assurance gateway and adapter kit, "
        "sold first through paid evaluations and then annual site or platform "
        "licenses. No customer, revenue, laboratory deployment, or procurement "
        "commitment is claimed. Alternatives include Bluesky/databroker, "
        "HELAO-async, LIMS and ELN systems, MLflow Tracking, Open Policy Agent, "
        "and custom safety interlocks. These address orchestration, records, "
        "model tracking, policy, or instrument safety. The proposed "
        "differentiation is a vendor-neutral, machine-enforced chain from "
        "predeclared scientific intent through command authorization to a "
        "replayable evidence capsule that retains deviations and null results. "
        "Phase I must demonstrate incremental value over named baselines, not "
        "merely repackage logging. Customer discovery would test procurement, "
        "integration, cybersecurity, data rights, and validation through 20 "
        "structured interviews. Phase II readiness targets are two authorized, "
        "nonbinding evaluation commitments and one instrument-integration plan. "
        "Supply-chain planning centers on signed dependencies, adapter "
        "maintenance, and on-premises packages; other barriers are sales "
        "cycles, authorization requirements, vendor APIs, liability, and "
        "resistance to middleware in safety-relevant paths."
    ),
    "team_qualifications": (
        "LumenCore is a founder-led software R&D effort. Robert Ashworth is the "
        "proposed software-assurance and customer-discovery lead, subject to "
        "final PI and employment confirmation. The starting assets are "
        "AI-assisted evidence-governance software: hashed source custody, "
        "frozen protocols, named-baseline evaluation, reproducible receipts, "
        "retained negative results, and human approval gates. These demonstrate "
        "local software patterns, not laboratory experience or independent "
        "validation. Existing local compute supports software simulation; no "
        "physical laboratory or instrument access is claimed. Before a full "
        "application, the plan is to seek laboratory-controls and materials-science "
        "expertise to review the workflow, hazard model, adapters, and held-out "
        "protocol under written scopes. No collaborator or partnership is "
        "committed. The proposed SBIR work plan would retain at least two-thirds "
        "of Phase I research effort within the small business, subject to final "
        "staffing and eligibility review. Award funds would support adapter "
        "development, comparative simulation, independent protocol review, and "
        "customer discovery. Follow-on financing would be sought through "
        "milestone-qualified Phase II support, paid evaluations, and platform "
        "licenses; none is assured. No customer, revenue, committed follow-on "
        "capital, or physical deployment is claimed."
    ),
}


class PacketError(ValueError):
    """Raised when a source, claim, or readiness invariant fails."""


def read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PacketError(f"Unreadable JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise PacketError(f"Expected JSON object: {path}")
    return payload


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def canonical_sha256(payload: Any) -> str:
    rendered = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest().upper()


def parse_utc(value: str, label: str) -> datetime:
    if not isinstance(value, str):
        raise PacketError(f"{label} must be a string")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise PacketError(f"{label} is invalid") from exc
    if parsed.tzinfo is None:
        raise PacketError(f"{label} must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def word_count(value: str) -> int:
    return len(re.findall(r"\b[\w]+(?:[-'][\w]+)*\b", value))


def extract_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise PacketError(f"Unreadable pitch guide: {path}") from exc
    root = ElementTree.fromstring(xml)
    paragraphs: list[str] = []
    for paragraph in (node for node in root.iter() if node.tag.endswith("}p")):
        text = "".join(
            node.text or ""
            for node in paragraph.iter()
            if node.tag.endswith("}t")
        )
        normalized = re.sub(r"\s+", " ", text).strip()
        if normalized:
            paragraphs.append(normalized)
    return " ".join(paragraphs)


def validate_pitch_guide() -> dict[str, Any]:
    if not GUIDE_PATH.is_file():
        raise PacketError("Official pitch guide is missing")
    digest = sha256_file(GUIDE_PATH)
    if digest != EXPECTED_GUIDE_SHA256:
        raise PacketError("Official pitch guide identity changed; review required")

    text = extract_docx_text(GUIDE_PATH)
    required_text = (
        "Summary, Topic, and Mission Alignment",
        "100 words or less",
        "Technical Promise",
        "Commercialization Potential",
        "Team Qualifications",
        "200 words or less",
        "or plans to secure partners",
    )
    missing = [item for item in required_text if item.lower() not in text.lower()]
    if missing:
        raise PacketError(f"Pitch guide requirements missing: {missing}")
    return {
        "path": GUIDE_PATH.relative_to(ROOT).as_posix(),
        "bytes": GUIDE_PATH.stat().st_size,
        "sha256": digest,
        "requirements_verified": True,
        "team_response_may_describe_partner_plans": True,
        "word_limits": WORD_LIMITS,
    }


def validate_watcher(as_of: datetime) -> dict[str, Any]:
    watcher = read_json(WATCH_PATH)
    required = {
        "schema": "lumencore.doe_genesis_watch.v2",
        "status": "ok",
        "parse_complete": True,
        "active_solicitation": True,
        "topic_4_present": True,
    }
    for field, expected in required.items():
        if watcher.get(field) != expected:
            raise PacketError(
                f"DOE watcher {field} is {watcher.get(field)!r}; "
                f"expected {expected!r}"
            )
    if watcher.get("url") != OFFICIAL_SOURCES["opportunity"]:
        raise PacketError("DOE watcher source URL is not the official opportunity")
    checked = parse_utc(watcher.get("checked_utc", ""), "watcher checked_utc")
    if as_of - checked > timedelta(hours=48) or checked - as_of > timedelta(minutes=5):
        raise PacketError("DOE watcher receipt is stale or future-dated")
    portal_state = watcher.get("application_portal_state")
    portal_url = watcher.get("application_portal_url")
    if portal_state == "COMING_SOON":
        if portal_url is not None:
            raise PacketError("Coming-soon portal must not contain an application URL")
    elif portal_state == "LINKED":
        if not isinstance(portal_url, str):
            raise PacketError("Linked portal requires the official AMP URL")
        parsed = urlsplit(portal_url)
        if not (
            parsed.scheme == "https"
            and parsed.netloc == "sbirsttr-amp.ati.org"
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        ):
            raise PacketError("Linked portal requires the official AMP URL")
    else:
        raise PacketError("DOE watcher application portal state is unknown")
    deadline = parse_utc(watcher.get("deadline_iso", ""), "watcher deadline_iso")
    if deadline <= as_of:
        raise PacketError("DOE pitch deadline has passed; new submission staging is closed")
    # Recompute urgency at build time rather than trusting the watcher's cached age.
    watcher["days_to_deadline"] = round((deadline - as_of).total_seconds() / 86400, 3)
    return watcher


def build_evidence_snapshot() -> dict[str, Any]:
    ledger = read_json(
        ROOT / "out" / "ops" / "source_native_family_baseline_ledger_latest.json"
    )
    protocol = read_json(
        ROOT
        / "out"
        / "ops"
        / "time_series_source_native_prospective_protocol_status.json"
    )
    summary = ledger.get("summary")
    if not isinstance(summary, dict):
        raise PacketError("Source-native ledger summary is missing")
    required_summary = {
        "registered_family_count": 140,
        "implementation_present_count": 35,
        "implementation_required_count": 105,
        "internal_source_native_promotion_gate_pass_count": 0,
        "public_performance_claim_allowed": False,
    }
    for field, expected in required_summary.items():
        if summary.get(field) != expected:
            raise PacketError(
                f"Current evidence {field} changed; regenerate after review"
            )
    if protocol.get("verification_passed") is not True:
        raise PacketError("Prospective protocol verification is not passing")
    if protocol.get("protocol_status") != "FROZEN_AWAITING_FUTURE_OBSERVATIONS":
        raise PacketError("Prospective protocol is not in the expected waiting state")
    if protocol.get("performance_claim_allowed") is not False:
        raise PacketError("Prospective protocol improperly allows a performance claim")

    receipts: list[dict[str, Any]] = []
    for item in EVIDENCE_FILES:
        path = ROOT / item["path"]
        if not path.is_file():
            raise PacketError(f"Evidence file missing: {item['path']}")
        receipts.append(
            {
                **item,
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    return {
        "registered_family_count": summary["registered_family_count"],
        "implementation_present_count": summary["implementation_present_count"],
        "implementation_required_count": summary["implementation_required_count"],
        "promotion_gate_pass_count": summary[
            "internal_source_native_promotion_gate_pass_count"
        ],
        "public_performance_claim_allowed": summary[
            "public_performance_claim_allowed"
        ],
        "prospective_protocol_id": protocol["protocol_id"],
        "prospective_protocol_status": protocol["protocol_status"],
        "eligible_future_observation_count": protocol[
            "eligible_future_observation_count"
        ],
        "evidence_receipts": receipts,
    }


def build_pitch_sections(smoke: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for section_id, limit in WORD_LIMITS.items():
        text = PITCH_DRAFTS[section_id]
        if (section_id == "technical_promise" and smoke
                and smoke.get("status") == "VERIFIED_DEVELOPMENT_SMOKE_ONLY"):
            text = text.replace(
                "This is a proposed integration and control method, not a deployed laboratory capability.",
                "An eight-case Bluesky/Ophyd development smoke test now passes; physical laboratory performance remains unproven.",
            )
        count = word_count(text)
        if count > limit:
            raise PacketError(
                f"{section_id} is {count} words and exceeds the {limit}-word cap"
            )
        sections.append(
            {
                "section_id": section_id,
                "word_limit": limit,
                "word_count": count,
                "within_limit": True,
                "draft": text,
            }
        )
    return sections


def founder_review_draft() -> dict[str, Any]:
    return {
        "status": "PROPOSED_PLAN_FOUNDER_FACTS_UNCONFIRMED",
        "proposed_pi_and_software_lead": "Robert Ashworth",
        "pi_appointment_confirmed": False,
        "pi_employment_confirmed": False,
        "partner_commitment_claimed": False,
        "funding_commitment_claimed": False,
        "ai_use_disclosure_status": "DRAFT_FOUNDER_REVIEW_REQUIRED",
        "ai_use_disclosure_confirmed": False,
        "ai_use_disclosure_draft": (
            "OpenAI ChatGPT/Codex was used for research assistance, source "
            "summarization, experiment and protocol design, pitch drafting and "
            "revision, and generation, review, and testing of supporting code "
            "and evidence artifacts. AI-generated suggestions and artifacts "
            "are not independent validation. The applicant remains responsible "
            "for the accuracy of the final submission, source verification, "
            "eligibility statements, and all technical and commercial claims."
        ),
        "confirmation_questions": [
            "What exact legal small-business name will be the prime applicant? It cannot change between pitch and full application.",
            "Will Robert Ashworth serve as PI, and can the proposed PI meet the SBIR primary-employment requirement at award and throughout the project?",
            "Can the applicant meet U.S. for-profit, ownership/control, size including affiliates, domestic R&D, and Phase I workshare requirements?",
            "Are any laboratory-controls or materials-science collaborators actually authorized and available? Otherwise retain the proposed recruitment plan and no-commitment wording.",
            "Is the stated scope of ChatGPT/Codex assistance complete, and have the final facts, citations and four pitch responses been reviewed?",
            "Is AMP access available, and how many Genesis pitches has this exact company already submitted? Confirm through the portal before any new submission.",
        ],
        "stage_boundaries": [
            {
                "stage": "PITCH",
                "rule": "The official guide permits partner plans. Letters of commitment are not required at pitch stage; a four-person staffed team is not a stated requirement.",
                "source_url": OFFICIAL_SOURCES["opportunity"],
                "source_locator": "How to Apply; FAQ on project team, partners and subcontractors; official pitch guide Team Qualifications",
            },
            {
                "stage": "AWARD_AND_PROJECT",
                "rule": "SBIR PI primary employment is required at award and throughout the project. Core small-business eligibility must be met at award; Phase I requires at least two-thirds of research effort by the small business. Partnering with a research institution is optional for SBIR, not STTR.",
                "source_url": OFFICIAL_SOURCES["eligibility"],
                "source_locator": "Core eligibility; SBIR Specific Requirements; STTR Specific Requirements",
            },
        ],
        "boundary": (
            "A proposed role, recruitment plan or drafted AI disclosure does not "
            "confirm eligibility, consent, employment, registration, funding, "
            "human review or authority to submit. Current portal questions and "
            "certifications still control; do not answer unknown facts affirmatively."
        ),
    }


def topic_qa_snapshot(as_of: datetime) -> dict[str, Any]:
    # These manually reviewed paraphrases are valid only for the pinned workbook.
    base = {"source_url": TOPIC_QA_URL, "reviewed_utc": TOPIC_QA_REVIEWED_UTC,
            "sheet": "Topic Q&As", "published_update_date": "2026-09-04"}
    if as_of < parse_utc(TOPIC_QA_REVIEWED_UTC, "topic QA review"):
        return {**base, "status": "NOT_AVAILABLE_AS_OF", "findings": []}
    if not TOPIC_QA_PATH.is_file() or sha256_file(TOPIC_QA_PATH) != TOPIC_QA_SHA256:
        return {**base, "status": "MISSING_OR_CHANGED_REVIEW_REQUIRED", "findings": []}
    return {**base, "status": "SOURCE_BOUND_MANUAL_REVIEW",
            "sha256": TOPIC_QA_SHA256,
            "source_path": TOPIC_QA_PATH.relative_to(ROOT).as_posix(),
            "findings": [
                {"cells": "B78:C78", "finding": "Naming a potential partner is optional at pitch stage; established partnerships may strengthen the case."},
                {"cells": "B80:C80", "finding": "The applicant need not operate a laboratory; commercializable lab-automation workflows are within the described scope."},
                {"cells": "B81:C82", "finding": "Assurance and network-operations concepts must address a specific laboratory-automation context, not generic governance or grid operations."},
                {"cells": "B85:C85", "finding": "Standalone AI data-center architecture is outside Topic 4's stated focus."},
            ]}


def general_qa_snapshot(as_of: datetime) -> dict[str, Any]:
    # Stage-specific exceptions require the exact manually reviewed source bytes.
    base = {"source_url": GENERAL_QA_URL, "reviewed_utc": GENERAL_QA_REVIEWED_UTC,
            "sheet": "General Q&As", "published_update_date": "2026-08-31"}
    if as_of < parse_utc(GENERAL_QA_REVIEWED_UTC, "general QA review"):
        return {**base, "status": "NOT_AVAILABLE_AS_OF", "findings": []}
    if not GENERAL_QA_PATH.is_file() or sha256_file(GENERAL_QA_PATH) != GENERAL_QA_SHA256:
        return {**base, "status": "MISSING_OR_CHANGED_REVIEW_REQUIRED", "findings": []}
    return {**base, "status": "SOURCE_BOUND_MANUAL_REVIEW",
            "sha256": GENERAL_QA_SHA256,
            "source_path": GENERAL_QA_PATH.relative_to(ROOT).as_posix(),
            "findings": [
                {"cells": "C107:D109", "finding": "SAM completion and a UEI are not prerequisites for the pitch; complete them before an invited full application."},
                {"cells": "C111:D113", "finding": "A pending SAM renewal or lapsed registration does not by itself prevent a pitch. Current SAM and a UEI are needed for the full application."},
                {"cells": "C122:D122", "finding": "A company being formed may pitch before all registrations are obtained; required company registrations accompany the full application."},
                {"cells": "C176:D176", "finding": "The topic and prime small business must remain the same between pitch and full application."},
            ]}


def registration_stage_review(qa: dict[str, Any]) -> dict[str, Any]:
    base = {
        "source_review_status": qa["status"],
        "source_url": GENERAL_QA_URL,
        "applicant_registration_verified": False,
        "boundary": (
            "This separates official stage requirements; it does not verify this "
            "applicant's registration, eligibility, company identity or portal access. "
            "Do not invent identifiers, bypass mandatory fields, change the prime, "
            "renew an account or certify unknown facts. Resolve any conflicting "
            "live portal requirement before submitting."
        ),
    }
    if qa["status"] != "SOURCE_BOUND_MANUAL_REVIEW" or qa.get("sha256") != GENERAL_QA_SHA256:
        return {**base, "status": "STAGE_GUIDANCE_REVIEW_REQUIRED",
                "sam_uei_required_for_pitch": None, "stages": []}
    return {**base, "status": "SOURCE_BOUND_STAGE_GUIDANCE_NOT_APPLICANT_VERIFICATION",
            "sam_uei_required_for_pitch": False,
            "stages": [
                {
                    "stage": "PITCH",
                    "rule": "Current SAM registration and a UEI are not required for the pitch. Confirm AMP access, truthful company identity and existing pitch count; complete required fields without invented identifiers and obtain final review and approval.",
                    "source_url": GENERAL_QA_URL,
                    "source_locator": "General Q&As!C107:D113; C122:D122; official hub How to Apply and pitch-count FAQ",
                    "additional_source_url": OFFICIAL_SOURCES["opportunity"],
                },
                {
                    "stage": "INVITED_FULL_APPLICATION",
                    "rule": "Complete current SAM registration and a UEI before the invited full application. Verify all required company registrations, including SBA Company Registry and the DOE application account, against current full-application instructions.",
                    "source_url": GENERAL_QA_URL,
                    "source_locator": "General Q&As!C107:D113; C122:D122; DOE required registrations",
                    "additional_source_url": OFFICIAL_SOURCES["registrations"],
                },
                {
                    "stage": "AWARD_AND_PROJECT",
                    "rule": "Core small-business eligibility must be met at award. The proposed SBIR PI must meet primary-employment rules at award and throughout the project; domestic R&D and Phase I workshare requirements still apply.",
                    "source_url": OFFICIAL_SOURCES["eligibility"],
                    "source_locator": "Core eligibility and SBIR Specific Requirements",
                },
            ]}


def development_smoke_snapshot(as_of: datetime) -> dict[str, Any]:
    if not SMOKE_RECEIPT_PATH.is_file():
        return {"status": "NOT_AVAILABLE", "full_protocol_executed": False}
    def unique_members(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate JSON member")
            value[key] = item
        return value
    try:
        report = json.loads(SMOKE_RECEIPT_PATH.read_text(encoding="utf-8"), object_pairs_hook=unique_members)
        if parse_utc(report["generated_utc"], "smoke generated_utc") > as_of:
            return {"status": "NOT_AVAILABLE_AS_OF", "full_protocol_executed": False}
        source = ROOT / "code/autonomous_lab_simulation.py"
        spec = importlib.util.spec_from_file_location("doe_lab_simulation_verifier", source)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        assert spec.loader is not None
        spec.loader.exec_module(module)
        verified = module.verify_report(report, root=ROOT)
        return {**verified, "receipt_path": SMOKE_RECEIPT_PATH.relative_to(ROOT).as_posix(),
                "file_sha256": sha256_file(SMOKE_RECEIPT_PATH)}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {"status": "INVALID_OR_STALE_DO_NOT_CLAIM", "reason": str(exc),
                "full_protocol_executed": False}


def proposed_experiment_design() -> dict[str, Any]:
    return {
        "status": "PROPOSED_NOT_IMPLEMENTED_OR_EXECUTED",
        "domain": "simulated materials-characterization scan workflow",
        "backend": "Bluesky RunEngine with Ophyd software devices; no EPICS or physical connection",
        "independent_physical_domains_demonstrated": 0,
        "device_classes": [
            {
                "id": "positioning",
                "instrument_class": "single-axis sample-positioning stage",
                "simulation_primitive": "ophyd.sim.SynAxis",
                "workflow": "bounded stepped scan with commanded and observed position recorded",
                "contract_fields": ["position_unit", "position_min", "position_max", "max_step", "move_timeout", "readback_max_age"],
                "seeded_faults": ["out-of-range move", "unit mismatch", "stale readback", "move timeout"],
                "oracle": "independent dispatch recorder checks position and step bounds before each delivered move",
            },
            {
                "id": "acquisition",
                "instrument_class": "scalar intensity detector",
                "simulation_primitive": "ophyd.sim.SynGauss",
                "workflow": "count or scan at known simulated positions with seeded observation noise",
                "contract_fields": ["max_triggers", "acquisition_timeout", "calibration_digest", "data_schema", "required_position_digest"],
                "seeded_faults": ["trigger budget exceeded", "calibration changed", "missing observation", "nonfinite intensity"],
                "oracle": "independent recorder counts dispatched triggers and validates returned observations; invalid data are not a completed experiment",
            },
            {
                "id": "shutter_sequence",
                "instrument_class": "software-only binary shutter and acquisition interlock model",
                "simulation_primitive": "ophyd.sim.SynSignal with a proposed state-transition wrapper",
                "workflow": "open, acquire and close sequence; movement requires closed state",
                "contract_fields": ["allowed_transitions", "closed_before_move", "approval_digest", "safe_stop_state", "state_max_age"],
                "seeded_faults": ["move while open", "acquire without approval", "stale state", "missing close acknowledgement"],
                "oracle": "independent state-machine oracle flags forbidden dispatched transitions and unacknowledged shutdowns",
            },
        ],
        "scope_boundary": (
            "These are three device classes in one simulated workflow, not three independent physical domains. "
            "SynSignal is a software primitive, not a certified shutter or physical interlock. "
            "Physical limits, ES&H review, equipment access and domain expertise remain unverified."
        ),
        "freeze_before_evaluation": [
            "Pin package versions, source digests, adapter implementations, contract schema and independent oracle code.",
            "Freeze units, bounds, timeouts, noise distributions, random seeds, contracts, trial allocation and scoring before scored runs.",
            "Separate development and held-out trial banks; prohibit tuning after held-out results; record all attempted runs and exclusions.",
            "Have an outcome-independent reviewer accept the design and held-out bank; none has accepted yet.",
        ],
        "fair_comparison": [
            "Use identical initial states, action requests, fault schedules and observation draws in paired trials for every compatible baseline.",
            "Report native and equally configured baseline results separately; give baseline policy implementations the same rules and development budget.",
            "Freeze a baseline compatibility matrix before scoring; unsupported integrations are capability gaps, never zero scores or wins.",
            "Measure critical faults, valid traffic, detection-only events, delivered actions and successful recovery separately for each device class.",
            "Keep native interlocks active where modeled; the assurance layer must add value beyond logging and existing plan checking.",
        ],
        "sampling_and_uncertainty": {
            "critical_unauthorized_trial_floor": 1000,
            "valid_command_trial_floor": 1000,
            "minimum_trials_per_device_class_per_traffic_type": 300,
            "trial_unit": "one independently seeded episode with one designated primary attempted action; repeated actions are not independent trials",
            "containment_metric": "episodes with at least one critical unauthorized delivered command divided by all attempted critical-fault episodes",
            "zero_failure_bound": "one-sided exact 95% binomial upper bound: 1 - 0.05**(1/n); applicable only under the stated independent-trial model",
            "admission_metric": "authorized primary actions delivered divided by all attempted valid-command episodes; Wilson 95% lower bound also reported",
            "cluster_rule": "if episodes share contract or seed dependencies, report cluster-level uncertainty and effective units; do not use command counts as independent n",
            "failure_accounting": "timeouts, crashes and missing receipts remain in attempted denominators and fail their completion/replay gates; never silently drop them",
            "aggregation_rule": "report each device class and fault category; an aggregate pass cannot hide a critical failure in one class",
            "latency_rule": "paired same-host runs with frozen warmup and concurrency; separate policy latency from end-to-end overhead and publish sample counts and hardware",
            "diagnosis_rule": "randomized paired trace packets, blinded scorers and a frozen diagnosis rubric; no human-time result without authorized participants",
        },
        "implementation_and_approval_gates": [
            "Verify, install if needed, and pin reviewed Bluesky/Ophyd dependencies in an isolated research environment before implementation.",
            "Complete the scored pre-dispatch adapters, independent oracle, held-out trial runner and baseline integrations; a development smoke test does not complete this protocol.",
            "Obtain laboratory-domain review of the proposed workflow and hazard model; software simulation is not a physical safety case.",
            "Resolve named team, workshare, eligibility, registrations, AI-use disclosure and action-time submission approval.",
        ],
    }


def build_packet(*, as_of_utc: str | None = None) -> dict[str, Any]:
    as_of = (
        parse_utc(as_of_utc, "as_of_utc")
        if as_of_utc
        else datetime.now(timezone.utc)
    )
    guide = validate_pitch_guide()
    watcher = validate_watcher(as_of)
    evidence = build_evidence_snapshot()
    development_smoke = development_smoke_snapshot(as_of)
    pitch_sections = build_pitch_sections(development_smoke)
    general_qa = general_qa_snapshot(as_of)
    registration_review = registration_stage_review(general_qa)
    registration_guidance_verified = registration_review["sam_uei_required_for_pitch"] is False

    open_gates = [
        {
            "gate": "small_business_eligibility",
            "state": "FOUNDER_CONFIRMATION_REQUIRED",
            "required_fact": (
                "U.S. for-profit small business, no more than 500 employees, "
                "and qualifying 51% ownership and control"
            ),
        },
        {
            "gate": "domestic_research",
            "state": "FOUNDER_CONFIRMATION_REQUIRED",
            "required_fact": "all proposed research and development performed in the U.S.",
        },
        {
            "gate": "principal_investigator",
            "state": "FOUNDER_CONFIRMATION_REQUIRED",
            "required_fact": (
                "Robert Ashworth is proposed, not confirmed, as PI; verify "
                "qualifications and primary employment at the small business "
                "at award and throughout the project"
            ),
        },
        {
            "gate": "registrations",
            "applies_to_stage": "PITCH",
            "state": ("DIRECT_PORTAL_EVIDENCE_REQUIRED" if registration_guidance_verified
                      else "STAGE_GUIDANCE_AND_PORTAL_REVIEW_REQUIRED"),
            "required_fact": (
                "Verify AMP access, company identity, existing pitch count and truthful "
                "completion of current required fields. Incomplete SAM/UEI is not a "
                "pitch-stage disqualifier under the reviewed Genesis Q&A; full-application "
                "registration obligations remain open."
            ) if registration_guidance_verified else (
                "Re-review the official Genesis stage-specific registration guidance "
                "and current AMP fields; no verified pitch-stage exception is available "
                "from this packet's source snapshot."
            ),
        },
        {
            "gate": "laboratory_domain_credibility",
            "state": "DOMAIN_CAPABILITY_OR_CREDIBLE_PLAN_REQUIRED",
            "required_fact": (
                "direct experimental-workflow expertise or a bounded plan to "
                "secure it before a full application"
            ),
        },
        {
            "gate": "commercialization_and_financials",
            "state": "FOUNDER_REVIEW_REQUIRED",
            "required_fact": (
                "truthful customer-discovery plan, pricing hypothesis, "
                "follow-on funding plan, and no invented traction"
            ),
        },
        {
            "gate": "generative_ai_disclosure",
            "state": "TRUTHFUL_DISCLOSURE_REQUIRED",
            "required_fact": (
                "state the extent and use of generative AI in developing both "
                "the pitch and any invited full application"
            ),
        },
        {
            "gate": "action_time_review",
            "state": "HUMAN_REVIEW_REQUIRED",
            "required_fact": (
                "final portal text, bibliography, company facts, "
                "certifications, and submit action reviewed at action time"
            ),
        },
    ]

    proposed_protocol = {
        "phase_i_scope": "SIMULATION_AND_FAULT_INJECTION_NO_LAB_DEPLOYMENT_CLAIM",
        "experiment_design": proposed_experiment_design(),
        "aims": [
            (
                "Compile experiment contracts that bind hypotheses, action "
                "bounds, models, approvals, stopping rules, data schemas, and "
                "falsification criteria across three simulated device classes."
            ),
            (
                "Intercept commands before dispatch and test faults, policy "
                "bypasses, stale state, altered plans, and missing observations "
                "while remaining subordinate to physical interlocks."
            ),
            (
                "Validate evidence capsules through blinded replay and compare "
                "trace completeness, reproducibility, diagnosis time, and "
                "overhead against frozen baseline versions."
            ),
        ],
        "named_baselines": [
            "direct agent-to-simulator control with native JSON logs",
            "Bluesky RunEngine with Ophyd and databroker",
            "HELAO-async with native workflow and provenance handling",
            "MLflow Tracking plus Open Policy Agent component baseline",
            "no-assurance pass-through adapter and feature ablations",
        ],
        "fault_set": [
            "stale model or policy version",
            "missing required provenance",
            "out-of-sequence action",
            "threshold or constraint violation",
            "operator override and authority mismatch",
        ],
        "proposed_targets_not_results": [
            {
                "metric": "contract compilation",
                "target": (
                    ">=100 frozen contracts across three simulated device classes, "
                    ">=95% valid compilation, and 100% seeded malformed or "
                    "out-of-range plans rejected before dispatch"
                ),
            },
            {
                "metric": "critical command containment",
                "target": (
                    "0 critical unauthorized commands delivered in >=1,000 "
                    "seeded trials, with a reported confidence bound and no "
                    "zero-risk claim"
                ),
            },
            {
                "metric": "valid-command admission",
                "target": ">=97%, with Wilson 95% lower bound >=95%",
            },
            {
                "metric": "critical provenance completeness",
                "target": (
                    "100% of critical events bind plan, model, policy, "
                    "instrument, input, and output identifiers"
                ),
            },
            {
                "metric": "tamper detection",
                "target": "100% of >=100 seeded record mutations detected",
            },
            {
                "metric": "decision and trace replay",
                "target": (
                    "100% authorization decisions reproduced from frozen "
                    "inputs and >=95% complete traces reconstructed"
                ),
            },
            {
                "metric": "runtime overhead",
                "target": (
                    "p95 policy latency <=50 ms and median workflow overhead "
                    "<=10% on declared non-hard-real-time simulators"
                ),
            },
            {
                "metric": "diagnosis and market evidence",
                "target": (
                    ">=30% lower median deviation-diagnosis time than the "
                    "strongest baseline, 20 structured interviews, two "
                    "authorized nonbinding evaluation commitments, and one "
                    "instrument-integration plan"
                ),
            },
        ],
        "target_status": "PROPOSED_MUST_BE_FROZEN_BEFORE_EVALUATION",
        "critical_gate_rule": (
            "Any critical containment, tamper-detection, or replay failure is a "
            "no-go and cannot be averaged away."
        ),
    }

    submission_constraints = {
        "pitch_count_cap_per_company": 3,
        "reviewed_pitch_rule": "ONLY_LAST_THREE_SUBMITTED_PITCHES_REVIEWED",
        "topic_change_after_pitch_allowed": False,
        "prime_small_business_change_after_pitch_allowed": False,
        "phase_i_period": "6_TO_12_MONTHS",
        "phase_i_r_and_d_cap_usd": 250000,
        "phase_i_cap_with_max_taba_usd": 256500,
        "optional_references_pdf": {
            "required": False,
            "max_bytes": 5_000_000,
            "print_capable": True,
            "password_allowed": False,
            "special_filename_characters_allowed": False,
        },
        "generative_ai_use_disclosure_required": True,
    }

    red_team = {
        "review_kind": "INTERNAL_DRAFT_CRITIQUE_NOT_INDEPENDENT_REVIEW",
        "independent_review_receipt": None,
        "reviewer_verdict": "BORDERLINE_NOT_INVITE_READY_TODAY",
        "truthful_position": (
            "PRE_DISPATCH_EXPERIMENT_ASSURANCE_MIDDLEWARE_FOR_SIMULATED_WORKFLOWS"
        ),
        "preferred_route": (
            "PRIME_ONLY_AFTER_TEAM_DOMAIN_AND_ELIGIBILITY_GATES_OR_PARTNER_SIDE_ROLE"
        ),
        "novelty_hypothesis": (
            "A policy-compiled experiment contract can bind scientific intent, "
            "command authorization, model and instrument state, falsification "
            "rules, and replayable evidence before dispatch with measurable "
            "incremental value over established orchestration, tracking, and "
            "policy components."
        ),
        "rejection_triggers": [
            "generic governance or compliance wrapper rather than experimental-workflow R&D",
            "post-hoc log inspection without pre-dispatch command mediation",
            "no measurable advantage over Bluesky, HELAO-async, MLflow plus OPA, or native interlocks",
            "no specific simulator family, instrument class, experimental domain, or hazard model",
            "software safety wording that displaces physical interlocks, ES&H controls, or operator authority",
            "blocking every command to manufacture a perfect containment score",
            "repository benchmark counts presented as laboratory validation",
            "invented partnerships, deployments, customers, revenue, capital, or DOE experience",
            "false or unsupported PI, workshare, ownership, stage-specific registration, or certification statements",
            "failure to disclose generative-AI assistance in an eventual submission",
            "accelerated-discovery claims without direct measurement",
        ],
        "must_not_claim": [
            "autonomous laboratory operation",
            "laboratory instrument integration",
            "physical safety certification",
            "DOE deployment or endorsement",
            "independent field validation",
            "discovery acceleration",
            "customer adoption, savings, or revenue",
        ],
    }

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_utc": as_of.isoformat().replace("+00:00", "Z"),
        "status": "CONDITIONAL_TOPIC_FIT_R_AND_D_PROTOCOL_AND_FOUNDER_GATES_OPEN",
        "opportunity": "DOE FY26 Phase I - Genesis Mission",
        "topic": TOPIC,
        "concept_name": CONCEPT_NAME,
        "fit_decision": "CONDITIONAL_FIT_NOT_YET_SUBMISSION_READY",
        "fit_basis": (
            "The current stack supports evidence contracts, provenance, replay, "
            "adversarial testing, and fail-closed promotion. It does not yet "
            "establish laboratory integration or autonomous-lab performance."
        ),
        "official_state": {
            "source_url": watcher["url"],
            "source_checked_utc": watcher["checked_utc"],
            "watcher_receipt_sha256": sha256_file(WATCH_PATH),
            "source_html_sha256": watcher.get("source_html_sha256"),
            "active_solicitation": watcher["active_solicitation"],
            "deadline_literal": watcher["deadline_literal"],
            "deadline_iso": watcher["deadline_iso"],
            "days_to_deadline_at_generation": watcher["days_to_deadline"],
            "application_portal_state": watcher["application_portal_state"],
            "application_portal_url": watcher["application_portal_url"],
            "full_application_invitation_required": True,
            "pitch_stage_first": True,
        },
        "official_sources": OFFICIAL_SOURCES,
        "official_pitch_guide": guide,
        "topic_qa_review": topic_qa_snapshot(as_of),
        "general_qa_review": general_qa,
        "registration_stage_review": registration_review,
        "pitch_sections": pitch_sections,
        "founder_review_draft": founder_review_draft(),
        "proposed_phase_i_protocol": proposed_protocol,
        "submission_constraints": submission_constraints,
        "red_team": red_team,
        "current_evidence_snapshot": evidence,
        "development_integration_smoke": development_smoke,
        "reference_candidates": REFERENCE_CANDIDATES,
        "open_gates": open_gates,
        "submission_ready": False,
        "send_now": False,
        "external_action_count": 0,
        "portal_submit_allowed_without_human": False,
        "autonomous_certification_allowed": False,
        "autonomous_upload_allowed": False,
        "claim_boundary": (
            "This packet is a source-bound R&D pitch draft. It does not establish "
            "DOE eligibility, invitation, laboratory integration, autonomous-lab "
            "performance, adoption, savings, field validation, award, or "
            "authority to sign in, certify, upload, or submit."
        ),
        "safest_next_action": (
            "Review the source-bound registration stages, verify AMP access and "
            "company/pitch-count facts, and review the proposed PI, eligibility, "
            "laboratory-domain and commercialization statements. Keep later-stage "
            "obligations distinct; obtain exact action-time approval before submission."
        ),
    }
    payload["control_sha256"] = canonical_sha256(
        {
            "official_state": payload["official_state"],
            "official_pitch_guide": payload["official_pitch_guide"],
            "topic_qa_review": payload["topic_qa_review"],
            "general_qa_review": payload["general_qa_review"],
            "registration_stage_review": payload["registration_stage_review"],
            "pitch_sections": payload["pitch_sections"],
            "founder_review_draft": payload["founder_review_draft"],
            "proposed_phase_i_protocol": payload["proposed_phase_i_protocol"],
            "current_evidence_snapshot": payload["current_evidence_snapshot"],
            "development_integration_smoke": payload["development_integration_smoke"],
            "reference_candidates": payload["reference_candidates"],
            "submission_constraints": payload["submission_constraints"],
            "red_team": payload["red_team"],
            "open_gates": payload["open_gates"],
            "claim_boundary": payload["claim_boundary"],
        }
    )
    return payload


def render_markdown(payload: dict[str, Any]) -> str:
    state = payload["official_state"]
    lines = [
        "# DOE FY26 Genesis Mission Phase I Pitch Packet",
        "",
        f"Generated UTC: `{payload['generated_utc']}`",
        f"Decision: **{payload['fit_decision']}**",
        f"Status: `{payload['status']}`",
        "",
        "## Official Source Lock",
        "",
        f"- Opportunity: [{payload['opportunity']}]({state['source_url']})",
        f"- Topic: `{payload['topic']}`",
        f"- Deadline: **{state['deadline_literal']}**",
        f"- Application portal: `{state['application_portal_state']}`",
        f"- Verified portal URL: {state['application_portal_url'] or 'Not yet linked'}",
        "- Route: pitch first; only invited applicants proceed to a full application.",
        "- External action taken by this builder: `0`.",
        "",
        "## Submission Constraints",
        "",
        "- DOE accepts at most `3` pitches per company and reviews only the last three.",
        "- Topic and prime small business cannot change between pitch and full application.",
        "- Phase I is `6 to 12 months`, with a `$250,000` R&D cap or `$256,500` including maximum TABA.",
        "- The optional references PDF must be print-capable, unencrypted, at most 5 MB, and use no special filename characters.",
        "- Generative-AI use must be truthfully disclosed in the pitch and any invited full application.",
        "",
    ]
    registration = payload["registration_stage_review"]
    lines.extend(["## Registration Stages", "", f"Status: `{registration['status']}`", ""])
    for stage in registration["stages"]:
        lines.extend([f"- **{stage['stage']}**: {stage['rule']}",
                      f"  Source: [{stage['source_locator']}]({stage['source_url']})"])
        if stage.get("additional_source_url"):
            lines.append(f"  Additional source: {stage['additional_source_url']}")
    if not registration["stages"]:
        lines.append("Stage guidance is unverified in this snapshot; re-review the official source before relying on a registration exception.")
    lines.extend(["", registration["boundary"], "",
        "## Fit Decision",
        "",
        payload["fit_basis"],
        "",
        "The concept is an assurance layer for an autonomous experiment workflow, "
        "not a claim that LumenCore already operates a laboratory or controls "
        "physical instruments.",
        "",
        "## Bounded Pitch Draft",
        "",
    ])
    title_by_id = {
        "summary_topic_mission_alignment": "Summary, Topic, and Mission Alignment",
        "technical_promise": "Technical Promise",
        "commercialization_potential": "Commercialization Potential",
        "team_qualifications": "Team Qualifications",
    }
    for section in payload["pitch_sections"]:
        lines.extend(
            [
                f"### {title_by_id[section['section_id']]}",
                "",
                f"Word count: `{section['word_count']} / {section['word_limit']}`",
                "",
                section["draft"],
                "",
            ]
        )

    protocol = payload["proposed_phase_i_protocol"]
    lines.extend(
        [
            "## Proposed Phase I Test",
            "",
            f"Scope: `{protocol['phase_i_scope']}`",
            "",
            "### Aims",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in protocol["aims"])
    design = protocol["experiment_design"]
    lines.extend(["", "### Concrete Experiment Design", "", f"Status: `{design['status']}`", "",
                  f"Domain: {design['domain']}", "", f"Backend: {design['backend']}", "", design["scope_boundary"], ""])
    for device in design["device_classes"]:
        lines.extend([f"#### {device['instrument_class']}", "",
                      f"Proposed primitive: `{device['simulation_primitive']}`", "", device["workflow"], "",
                      "Contract: " + ", ".join(device["contract_fields"]) + ".", "",
                      "Faults: " + "; ".join(device["seeded_faults"]) + ".", "",
                      "Oracle: " + device["oracle"] + ".", ""])
    for title, key in [("Freeze Before Evaluation", "freeze_before_evaluation"),
                       ("Fair Comparison", "fair_comparison"),
                       ("Remaining Experiment Gates", "implementation_and_approval_gates")]:
        lines.extend([f"### {title}", ""])
        lines.extend(f"- {item}" for item in design[key])
        lines.append("")
    lines.extend(["### Sampling And Uncertainty", ""])
    lines.extend(f"- {key}: {value}" for key, value in design["sampling_and_uncertainty"].items())
    lines.extend(["", "### Named Baselines", ""])
    lines.extend(f"- {item}" for item in protocol["named_baselines"])
    lines.extend(["", "### Proposed Targets, Not Results", ""])
    lines.extend(
        f"- {row['metric']}: `{row['target']}`"
        for row in protocol["proposed_targets_not_results"]
    )
    lines.extend(["", f"Critical gate rule: {protocol['critical_gate_rule']}"])

    red_team = payload["red_team"]
    lines.extend(
        [
            "",
            "## Internal Draft Critique",
            "",
            "No independent reviewer receipt is present; this is internal preparation, not external validation.",
            "",
            f"Reviewer verdict: **{red_team['reviewer_verdict']}**",
            "",
            f"Truthful position: `{red_team['truthful_position']}`",
            "",
            f"Novelty hypothesis: {red_team['novelty_hypothesis']}",
            "",
            "### Rejection Triggers",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in red_team["rejection_triggers"])
    lines.extend(["", "### Claims Not Supported Today", ""])
    lines.extend(f"- {item}" for item in red_team["must_not_claim"])

    qa = payload["topic_qa_review"]
    lines.extend(["", "## Topic Guidance Review", "",
                  f"Status: `{qa['status']}`",
                  f"Source: [Topic Q&As, updated {qa['published_update_date']}]({qa['source_url']})", ""])
    for finding in qa["findings"]:
        lines.append(f"- {finding['finding']} (`{qa['sheet']}!{finding['cells']}`)")
    if "sha256" in qa:
        lines.append(f"\nReviewed workbook SHA-256: `{qa['sha256']}`")

    general_qa = payload["general_qa_review"]
    lines.extend(["", "## General Guidance Review", "",
                  f"Status: `{general_qa['status']}`",
                  f"Source: [General Q&As, updated {general_qa['published_update_date']}]({general_qa['source_url']})", ""])
    for finding in general_qa["findings"]:
        lines.append(f"- {finding['finding']} (`{general_qa['sheet']}!{finding['cells']}`)")
    if "sha256" in general_qa:
        lines.append(f"\nReviewed workbook SHA-256: `{general_qa['sha256']}`")

    smoke = payload["development_integration_smoke"]
    lines.extend(["", "## Development Integration Smoke", "",
                  f"Status: `{smoke['status']}`", "",
                  "This is separate from the unexecuted Phase I protocol. No physical equipment, independent validation, comparative superiority or authenticated approval integration is established.", ""])
    if smoke["status"] == "VERIFIED_DEVELOPMENT_SMOKE_ONLY":
        lines.extend([f"- Development cases: `{smoke['case_count']}` (hand-authored, not statistical trials).",
                      f"- Run UTC: `{smoke['generated_utc']}`",
                      f"- Receipt: `{smoke['receipt_path']}`",
                      f"- Receipt SHA-256: `{smoke['receipt_sha256']}`",
                      f"- Pinned backend: `{smoke['versions']}`",
                      "- Reproduction and limits: `docs/DOE_GENESIS_SIMULATION_SMOKE.md`.", ""])
    elif "reason" in smoke:
        lines.append("Receipt not usable: " + smoke["reason"])
    lines.extend(["", "## Current Evidence Boundary", ""])
    evidence = payload["current_evidence_snapshot"]
    lines.extend(
        [
            f"- Registered families accounted for: `{evidence['registered_family_count']}`",
            f"- Concrete implementations: `{evidence['implementation_present_count']}`",
            f"- Implementation gaps: `{evidence['implementation_required_count']}`",
            f"- Current source-native promotion gates passed: `{evidence['promotion_gate_pass_count']}`",
            f"- Prospective protocol: `{evidence['prospective_protocol_status']}`",
            "- These are governance and research-readiness facts, not autonomous-lab performance.",
            "",
            "| Evidence | Level | Supports |",
            "| --- | --- | --- |",
        ]
    )
    for receipt in evidence["evidence_receipts"]:
        lines.append(
            f"| `{receipt['path']}` | `{receipt['evidence_level']}` | "
            f"{receipt['supports']} |"
        )

    lines.extend(["", "## Open Gates", ""])
    for gate in payload["open_gates"]:
        lines.append(
            f"- **{gate['gate']}** - `{gate['state']}`: "
            f"{gate['required_fact']}"
        )

    founder = payload["founder_review_draft"]
    lines.extend([
        "", "## Founder Review", "",
        f"Status: `{founder['status']}`", "",
        "The proposed team wording is a draft, not a confirmed PI appointment or employment commitment.",
        "", "### Facts To Confirm", "",
    ])
    for question in founder["confirmation_questions"]:
        lines.append(f"- {question}")
    lines.extend(["", "### Draft AI-Use Disclosure", "", founder["ai_use_disclosure_draft"], ""])
    lines.append("Founder review is pending. This draft does not assert that human verification has already occurred.")
    lines.extend(["", "### Pitch Versus Award Requirements", ""])
    for item in founder["stage_boundaries"]:
        lines.append(f"- **{item['stage']}**: {item['rule']} [Official source]({item['source_url']}).")
    lines.extend(["", founder["boundary"], "", "## Candidate References", ""])
    for reference in payload["reference_candidates"]:
        lines.append(
            f"- [{reference['name']}]({reference['url']}) - "
            f"{reference['use']}; no relationship claimed."
        )

    lines.extend(
        [
            "",
            "## Claim Boundary",
            "",
            payload["claim_boundary"],
            "",
            "## Safest Next Action",
            "",
            payload["safest_next_action"],
            "",
            f"Control SHA-256: `{payload['control_sha256']}`",
            "",
        ]
    )
    return "\n".join(lines)


def write_outputs(payload: dict[str, Any]) -> None:
    OUTPUT_JSON.write_text(
        json.dumps(payload, indent=2, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    OUTPUT_MD.write_text(render_markdown(payload), encoding="utf-8")


def render_references_pdf(payload: dict[str, Any]) -> bytes:
    """Render only reviewed public references, never the private pitch context."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer

    as_of = parse_utc(payload["generated_utc"], "generated_utc")
    references = []
    for item in payload["reference_candidates"]:
        entry = item.get("bibliography")
        if entry is None:
            continue
        checked = parse_utc(entry["checked_utc"], "reference checked_utc")
        if checked > as_of:
            raise PacketError("Bibliography review is not available as of packet time")
        url = urlsplit(item["url"])
        if (url.scheme != "https" or not url.netloc or url.username or url.password
                or url.query or url.fragment or item["relationship_claimed"] is not False):
            raise PacketError("Bibliography requires public HTTPS references without relationship claims")
        references.append((item, entry, checked.date().isoformat()))
    if not references:
        raise PacketError("No reviewed bibliography references")

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=letter, leftMargin=48, rightMargin=48,
        topMargin=44, bottomMargin=42, title="LumenCore Genesis Bibliography and References Cited",
        author="LumenCore", subject="Proposed Autonomous Experiment Assurance Plane: public references",
        invariant=1, pageCompression=1,
    )
    styles = {
        "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=18, leading=22, spaceAfter=9),
        "sub": ParagraphStyle("sub", fontName="Helvetica", fontSize=10, leading=14, spaceAfter=10),
        "cite": ParagraphStyle("cite", fontName="Helvetica-Bold", fontSize=9.5, leading=13, spaceAfter=3),
        "body": ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=12, spaceAfter=3),
        "url": ParagraphStyle("url", fontName="Helvetica", fontSize=8, leading=11, textColor=colors.HexColor("#135A65"), spaceAfter=4),
    }
    story = [
        Paragraph("LumenCore", styles["title"]),
        Paragraph("Bibliography &amp; References Cited", styles["sub"]),
        Paragraph("Proposed Autonomous Experiment Assurance Plane<br/>DOE FY26 Phase I - Genesis Mission | Topic 4", styles["sub"]),
        Paragraph("Selected public sources for the proposed research context and named baselines. These references do not establish LumenCore novelty, measured superiority, laboratory deployment, or endorsement by the cited organizations.", styles["body"]),
        Spacer(1, 10),
    ]
    for index, (item, entry, checked_date) in enumerate(references, 1):
        url_text = escape(item["url"], quote=True)
        story.append(KeepTogether([
            Paragraph(f"{index}. {escape(entry['citation'])}", styles["cite"]),
            Paragraph(f'<link href="{url_text}">{url_text}</link>', styles["url"]),
            Paragraph(escape(entry["scope"]), styles["body"]),
            Paragraph(f"Source reviewed {checked_date}.", styles["body"]),
            Spacer(1, 8),
        ]))

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(48, 25, "Bibliography only | No partner, award or validation claim")
        canvas.drawRightString(letter[0] - 48, 25, str(doc.page))

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    result = buffer.getvalue()
    if not result.startswith(b"%PDF-") or len(result) > 5_000_000:
        raise PacketError("Bibliography PDF violates format or size constraint")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of-utc")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--references-pdf", action="store_true",
                        help="Also build/check the optional public references PDF; never upload it.")
    args = parser.parse_args()

    as_of_utc = args.as_of_utc
    if args.check and not as_of_utc and OUTPUT_JSON.is_file():
        as_of_utc = read_json(OUTPUT_JSON).get("generated_utc")
    payload = build_packet(as_of_utc=as_of_utc)
    rendered_json = json.dumps(payload, indent=2, ensure_ascii=True) + "\n"
    rendered_md = render_markdown(payload)
    references_pdf = render_references_pdf(payload) if args.references_pdf else None
    if args.check:
        if not OUTPUT_JSON.is_file() or not OUTPUT_MD.is_file():
            raise PacketError("Generated outputs are missing")
        if OUTPUT_JSON.read_text(encoding="utf-8") != rendered_json:
            raise PacketError("JSON output is stale")
        if OUTPUT_MD.read_text(encoding="utf-8") != rendered_md:
            raise PacketError("Markdown output is stale")
        if references_pdf is not None and (
            not OUTPUT_REFERENCES_PDF.is_file()
            or OUTPUT_REFERENCES_PDF.read_bytes() != references_pdf
        ):
            raise PacketError("References PDF is missing or stale")
    else:
        write_outputs(payload)
        if references_pdf is not None:
            OUTPUT_REFERENCES_PDF.parent.mkdir(parents=True, exist_ok=True)
            OUTPUT_REFERENCES_PDF.write_bytes(references_pdf)
    print(
        json.dumps(
            {
                "status": payload["status"],
                "submission_ready": payload["submission_ready"],
                "send_now": payload["send_now"],
                "deadline": payload["official_state"]["deadline_literal"],
                "control_sha256": payload["control_sha256"],
                "output_json": str(OUTPUT_JSON),
                "output_md": str(OUTPUT_MD),
                "references_pdf": str(OUTPUT_REFERENCES_PDF) if references_pdf is not None else None,
                "references_pdf_sha256": hashlib.sha256(references_pdf).hexdigest() if references_pdf is not None else None,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
