from __future__ import annotations

import argparse
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RFI = (
    ROOT
    / "tmp"
    / "official_deadlines"
    / "ACME_RFI_001_20260903"
    / "ACME-RFI-001.pdf"
)
DEFAULT_WORKBOOK = (
    ROOT
    / "tmp"
    / "official_deadlines"
    / "ACME_RFI_001_20260903"
    / "Attachment_1_ACME-RFI-001_Vendor_Q_A.xlsx"
)
DEFAULT_PACKET = (
    ROOT
    / "grant_submissions"
    / "ACME_RFI_001"
    / "ACME_RFI_001_FUNCTION2_RESPONSE_PACKET_2026-09-03.md"
)
DEFAULT_JSON = (
    ROOT
    / "grant_submissions"
    / "ACME_RFI_001"
    / "ACME_RFI_001_READINESS_GATE_2026-09-03.json"
)
DEFAULT_MARKDOWN = DEFAULT_JSON.with_suffix(".md")

EXPECTED_RFI_SHA256 = "b47506c0569c00c76d0ad53e8787fc0a604791d46061676f3b623d198b9486cc"
EXPECTED_WORKBOOK_SHA256 = "d0885311305baec41a1f368185aca24ecbccd7185d8177876958e7d8b77e5f21"
OFFICIAL_URL = "https://sam.gov/opp/4be4c80abcdb496790ad871113880a3b/view"

EXPECTED_VENDOR_HEADERS = (
    "Company Name",
    "Cage Code",
    "UEI",
    "Traditional or Non-Traditional Defense Contractor, FFRDC, UARC",
    "Business Size Representation",
    "Socio-economic Categories Size Representation",
    "Facility Clearance Level",
    "Does your company provide any of the listed capabilities commercially?",
    "Primary Capability - Function 1 or 2?",
    "For Function 1 ONLY: Will you require significant teaming or subcontractor support?",
    "Which NAICS code(s) would you determine is appropriate for this requirement?",
)
EXPECTED_CONTRACT_HEADERS = (
    "Relevant to Function 1, 2, or BOTH?",
    "Type of Contract Vehicle (i.e. - GSA, OTA, SEWP, consortium, schedule, Rapid Acq Pathway, etc.)",
    "Contract Number",
    "Commercial/Non-Commercial?",
    "Prime or Subcontractor?",
    "Customer Agency",
    "$ Value",
    "Description of Requirement",
)


class ReadinessError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    path = "xl/sharedStrings.xml"
    if path not in archive.namelist():
        return []
    root = ET.fromstring(archive.read(path))
    namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    return ["".join(node.text or "" for node in item.findall(".//x:t", namespace)) for item in root.findall("x:si", namespace)]


def read_xlsx_rows(path: Path) -> dict[str, list[list[str]]]:
    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    with zipfile.ZipFile(path) as archive:
        shared = _shared_strings(archive)
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            item.attrib["Id"]: item.attrib["Target"]
            for item in relationships.findall(f"{{{package_rel_ns}}}Relationship")
        }
        result: dict[str, list[list[str]]] = {}
        for sheet in workbook.findall(f".//{{{main_ns}}}sheet"):
            name = sheet.attrib["name"]
            target = targets[sheet.attrib[f"{{{rel_ns}}}id"]]
            sheet_path = str(PurePosixPath("xl") / target.lstrip("/"))
            if target.startswith("/xl/"):
                sheet_path = target.lstrip("/")
            root = ET.fromstring(archive.read(sheet_path))
            rows: list[list[str]] = []
            for row in root.findall(f".//{{{main_ns}}}row"):
                values: list[str] = []
                for cell in row.findall(f"{{{main_ns}}}c"):
                    cell_type = cell.attrib.get("t")
                    value_node = cell.find(f"{{{main_ns}}}v")
                    if cell_type == "inlineStr":
                        value = "".join(
                            node.text or "" for node in cell.findall(f".//{{{main_ns}}}t")
                        )
                    elif value_node is None:
                        value = ""
                    elif cell_type == "s":
                        value = shared[int(value_node.text or "0")]
                    else:
                        value = value_node.text or ""
                    values.append(normalize(value))
                rows.append(values)
            result[name] = rows
        return result


def field_gates() -> list[dict[str, str]]:
    return [
        {
            "field": "Company Name",
            "state": "PRIVATE_VALUE_PRESENT_ACTION_TIME_RECHECK_REQUIRED",
            "safe_value": "WITHHELD_FROM_PUBLIC_GATE",
            "evidence": "Current legal-name reconciliation and private official-portal receipt reference",
            "next_action": "Copy the exact current SAM legal entity name during the controlled review session.",
        },
        {
            "field": "Cage Code",
            "state": "PRIVATE_VALUE_PRESENT_ACTION_TIME_RECHECK_REQUIRED",
            "safe_value": "WITHHELD_FROM_PUBLIC_GATE",
            "evidence": "Identifier presence is documented; older public copies are not action-time evidence",
            "next_action": "Copy from the current SAM entity record without publishing it in the gate.",
        },
        {
            "field": "UEI",
            "state": "PRIVATE_VALUE_PRESENT_ACTION_TIME_RECHECK_REQUIRED",
            "safe_value": "WITHHELD_FROM_PUBLIC_GATE",
            "evidence": "Identifier presence is documented; older public copies are not action-time evidence",
            "next_action": "Copy from the current SAM entity record without publishing it in the gate.",
        },
        {
            "field": "Contractor category",
            "state": "UNVERIFIED_LEGAL_CLASSIFICATION",
            "safe_value": "BLANK",
            "evidence": "No current qualified classification receipt located",
            "next_action": "Founder or qualified contracting reviewer selects only a supportable category.",
        },
        {
            "field": "Business Size Representation",
            "state": "ACTION_TIME_SAM_REPRESENTATION_REQUIRED",
            "safe_value": "BLANK",
            "evidence": "Small-business category is a candidate, not an action-time representation",
            "next_action": "Copy the current SAM representation exactly.",
        },
        {
            "field": "Socio-economic Categories Size Representation",
            "state": "ACTION_TIME_SAM_REPRESENTATION_REQUIRED",
            "safe_value": "BLANK",
            "evidence": "No current public-safe representation receipt located",
            "next_action": "Copy the current SAM representation exactly; use none only if the official record says none.",
        },
        {
            "field": "Facility Clearance Level",
            "state": "FOUNDER_CONFIRMATION_REQUIRED_NO_CLEARANCE_CLAIM_ALLOWED",
            "safe_value": "BLANK",
            "evidence": "The capability packet expressly disclaims a verified facility clearance",
            "next_action": "Founder confirms the truthful current answer; do not infer one.",
        },
        {
            "field": "Commercial availability",
            "state": "FOUNDER_CONFIRMATION_REQUIRED",
            "safe_value": "BLANK",
            "evidence": "No receipt establishes a commercially available ACME capability",
            "next_action": "Answer only after defining the listed capability and confirming present availability.",
        },
        {
            "field": "Primary Capability",
            "state": "READY_TO_STAGE",
            "safe_value": "Function 2",
            "evidence": "Bounded response decision and narrative scope",
            "next_action": "Keep the narrative and workbook scoped to Function 2.",
        },
        {
            "field": "Function 1 teaming",
            "state": "READY_TO_STAGE_NOT_APPLICABLE",
            "safe_value": "N/A - responding to Function 2 only",
            "evidence": "The official field applies to Function 1 only",
            "next_action": "Use N/A and do not imply Function 1 integrator capability.",
        },
        {
            "field": "NAICS",
            "state": "QUALIFIED_CONTRACTING_REVIEW_REQUIRED",
            "safe_value": "BLANK",
            "evidence": "No action-time NAICS determination is recorded for this requirement",
            "next_action": "Select the supportable code after reviewing the offered Function 2 scope and current SAM record.",
        },
        {
            "field": "Relevant Contract List",
            "state": "FOUNDER_CONFIRMATION_REQUIRED_NO_INVENTED_HISTORY",
            "safe_value": "BLANK",
            "evidence": "No receipt-backed relevant vehicle or contract was located in the bounded packet",
            "next_action": "Leave blank only after founder confirms there is no qualifying current or recent contract.",
        },
    ]


def build_gate(rfi_path: Path, workbook_path: Path, packet_path: Path) -> dict[str, object]:
    for path in (rfi_path, workbook_path, packet_path):
        if not path.is_file():
            raise ReadinessError(f"Required source is missing: {path}")
    rfi_hash = sha256(rfi_path)
    workbook_hash = sha256(workbook_path)
    if rfi_hash != EXPECTED_RFI_SHA256:
        raise ReadinessError("Official RFI hash does not match the reviewed source")
    if workbook_hash != EXPECTED_WORKBOOK_SHA256:
        raise ReadinessError("Official workbook hash does not match the reviewed source")

    sheets = read_xlsx_rows(workbook_path)
    vendor_rows = sheets.get("Vendor Info_Q&A", [])
    contract_rows = sheets.get("Relevant Contract List", [])
    if not vendor_rows or tuple(map(normalize, vendor_rows[0])) != EXPECTED_VENDOR_HEADERS:
        raise ReadinessError("Vendor workbook headers have drifted")
    if len(contract_rows) < 3 or tuple(map(normalize, contract_rows[2])) != EXPECTED_CONTRACT_HEADERS:
        raise ReadinessError("Relevant-contract workbook headers have drifted")

    packet_text = packet_path.read_text(encoding="utf-8")
    for required in (
        "CONDITIONAL DRAFT - NOT APPROVED OR READY FOR EXTERNAL SEND",
        "Function 2 only",
        "September 4, 2026 at 5:00 PM Eastern / 4:00 PM Central",
    ):
        if required not in packet_text:
            raise ReadinessError(f"Capability packet is missing required control text: {required}")

    gates = field_gates()
    ready = sum(item["state"].startswith("READY_TO_STAGE") for item in gates)
    private_recheck = sum("ACTION_TIME_RECHECK" in item["state"] for item in gates)
    unresolved = len(gates) - ready - private_recheck
    return {
        "schema": "lumencore.acme_rfi_001_readiness_gate.v1",
        "generated_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": "BLOCKED_NOT_SEND_READY",
        "notice_id": "ACME-RFI-001",
        "response_scope": "Function 2 only",
        "response_type": "Voluntary market research; no award results from this RFI response",
        "deadline": {
            "eastern": "2026-09-04T17:00:00-04:00",
            "central": "2026-09-04T16:00:00-05:00",
        },
        "official_url": OFFICIAL_URL,
        "source_bindings": {
            "official_rfi_sha256": rfi_hash,
            "official_workbook_sha256": workbook_hash,
            "capability_packet_sha256": sha256(packet_path),
        },
        "official_workbook_schema": {
            "status": "PASS",
            "sheets": list(sheets),
            "vendor_field_count": len(EXPECTED_VENDOR_HEADERS),
            "contract_field_count": len(EXPECTED_CONTRACT_HEADERS),
        },
        "counts": {
            "ready_to_stage": ready,
            "private_value_action_time_recheck": private_recheck,
            "unresolved": unresolved,
            "total": len(gates),
        },
        "field_gates": gates,
        "submission_controls": {
            "workbook_completed": False,
            "narrative_finalized": False,
            "licensing_position_approved": False,
            "external_send_authorized": False,
            "external_action_count": 0,
        },
        "safest_next_action": "Use one controlled founder session to recheck current SAM fields, resolve the six substantive representations, approve the licensing position, render the three-page narrative, and review exact attachments before any send.",
        "claim_boundary": "This gate proves source identity, workbook schema, and local readiness classification only. It does not establish eligibility, clearance, commercial availability, contract history, submission, selection, award, or performance.",
    }


def render_markdown(gate: dict[str, object]) -> str:
    counts = gate["counts"]
    lines = [
        "# ACME-RFI-001 Function 2 Readiness Gate",
        "",
        f"**Status:** {gate['status']}",
        "",
        "**Deadline:** September 4, 2026 at 5:00 PM Eastern / 4:00 PM Central",
        "",
        f"**Official notice:** {gate['official_url']}",
        "",
        "## Decision",
        "",
        f"Only {counts['ready_to_stage']} of {counts['total']} workbook field groups are ready to stage. {counts['private_value_action_time_recheck']} identifier groups have private evidence but require an action-time SAM recheck, and {counts['unresolved']} substantive groups remain unresolved. The response is not send-ready.",
        "",
        "## Field Gate",
        "",
        "| Field | State | Public-safe staged value | Next action |",
        "|---|---|---|---|",
    ]
    for item in gate["field_gates"]:
        lines.append(
            f"| {item['field']} | `{item['state']}` | {item['safe_value']} | {item['next_action']} |"
        )
    lines.extend(
        [
            "",
            "## Source And Action Controls",
            "",
            f"- Official workbook schema: `{gate['official_workbook_schema']['status']}`.",
            "- No raw UEI, CAGE, private contact value, credential, or portal identifier is copied into this gate.",
            "- The bounded answer remains Function 2 only; no Function 1 integrator, clearance, classified deployment, commercial availability, contract-history, ATO, CMMC, independent-validation, savings, or performance claim is authorized.",
            "- No workbook completion, attachment upload, email, portal action, or submission has occurred.",
            "",
            "## Safest Next Action",
            "",
            str(gate["safest_next_action"]),
            "",
            "## Claim Boundary",
            "",
            str(gate["claim_boundary"]),
            "",
        ]
    )
    return "\n".join(lines)


def write_gate(gate: dict[str, object], json_path: Path, markdown_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(gate), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the fail-closed ACME-RFI-001 readiness gate.")
    parser.add_argument("--rfi", type=Path, default=DEFAULT_RFI)
    parser.add_argument("--workbook", type=Path, default=DEFAULT_WORKBOOK)
    parser.add_argument("--packet", type=Path, default=DEFAULT_PACKET)
    parser.add_argument("--json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--markdown", type=Path, default=DEFAULT_MARKDOWN)
    args = parser.parse_args()
    gate = build_gate(args.rfi, args.workbook, args.packet)
    write_gate(gate, args.json, args.markdown)
    print(json.dumps(gate, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
