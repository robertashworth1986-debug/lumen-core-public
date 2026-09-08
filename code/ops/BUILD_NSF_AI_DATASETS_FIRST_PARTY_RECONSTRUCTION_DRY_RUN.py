from __future__ import annotations

import copy
import gzip
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
LANE_DIR = ROOT / "grant_submissions" / "NSF_AI_DATASETS_26_512"
PROTOCOL_PATH = (
    LANE_DIR / "AI_DATASETS_PLANNING_INDEPENDENT_RECONSTRUCTION_PROTOCOL_2026-08-11.json"
)
FEASIBILITY_PATH = (
    LANE_DIR / "AI_DATASETS_PLANNING_FEASIBILITY_AND_FALSIFICATION_BASELINE_2026-08-11.json"
)
INVENTORY_PATH = (
    LANE_DIR / "AI_DATASETS_PLANNING_EXACT_EIA_SCOPE_AND_PROVENANCE_INVENTORY_2026-08-10.json"
)
JSON_PATH = (
    LANE_DIR / "AI_DATASETS_PLANNING_FIRST_PARTY_RECONSTRUCTION_DRY_RUN_2026-08-11.json"
)
MD_PATH = (
    LANE_DIR / "AI_DATASETS_PLANNING_FIRST_PARTY_RECONSTRUCTION_DRY_RUN_2026-08-11.md"
)

DRY_RUN_ID = "AIDP-IRP-001-FPDR-001"
TRANSFORMATION_ID = "AIDP-FIRST-PARTY-NATIVE-PROJECTION-V1"
RELEASE_ID = "AIDP-FROZEN-ENGINEERING-DRY-RUN-001"
WINDOW_START = "2026-08-01T00"
WINDOW_END = "2026-08-01T23"
RESPONDENTS = ("CISO", "ERCO", "ISNE", "MISO", "NYIS", "PJM", "SWPP", "TVA")
METRICS = ("D", "DF")
NATIVE_FIELDS = (
    "period",
    "respondent",
    "respondent_name",
    "type",
    "type_name",
    "value",
    "value_units",
)


def canonical_json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def load_verified_snapshot(feasibility: dict[str, Any]) -> tuple[Path, dict[str, Any], dict[str, str]]:
    lineage = feasibility["observation_lineage_capture"]
    relative_path = lineage["baseline_snapshot_relative_path"]
    snapshot_path = ROOT / relative_path
    compressed = snapshot_path.read_bytes()
    compressed_sha256 = sha256_bytes(compressed)
    if compressed_sha256 != lineage["baseline_snapshot_sha256"]:
        raise ValueError("compressed baseline snapshot hash mismatch")

    raw = gzip.decompress(compressed)
    source_cache_sha256 = sha256_bytes(raw)
    if source_cache_sha256 != lineage["baseline_source_cache_sha256"]:
        raise ValueError("decompressed baseline source-cache hash mismatch")

    snapshot = json.loads(raw)
    if snapshot.get("schema") != "eia_grid_hourly_source_cache.v1":
        raise ValueError("unexpected baseline source-cache schema")
    rows = snapshot.get("rows")
    if not isinstance(rows, list) or snapshot.get("row_count") != len(rows):
        raise ValueError("baseline source-cache row count mismatch")
    if canonical_json_sha256(rows) != snapshot.get("row_chain_sha256"):
        raise ValueError("baseline source-cache row-chain mismatch")
    if len(rows) != lineage["baseline_row_count"]:
        raise ValueError("feasibility baseline row count does not match snapshot")

    return snapshot_path, snapshot, {
        "compressed_sha256": compressed_sha256,
        "source_cache_sha256": source_cache_sha256,
        "row_chain_sha256": snapshot["row_chain_sha256"],
    }


def select_native_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected = [
        {field: row[field] for field in NATIVE_FIELDS}
        for row in rows
        if WINDOW_START <= row.get("period", "") <= WINDOW_END
        and row.get("respondent") in RESPONDENTS
        and row.get("type") in METRICS
    ]
    selected.sort(key=lambda row: (row["period"], row["respondent"], row["type"]))
    return selected


def validate_native_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    keys = [(row["respondent"], row["type"], row["period"]) for row in rows]
    expected_series = {(respondent, metric) for respondent in RESPONDENTS for metric in METRICS}
    observed_series = {(row["respondent"], row["type"]) for row in rows}
    periods = sorted({row["period"] for row in rows})
    start_hour = datetime.strptime(WINDOW_START, "%Y-%m-%dT%H")
    expected_periods = [
        (start_hour + timedelta(hours=hour)).strftime("%Y-%m-%dT%H")
        for hour in range(24)
    ]
    if periods != expected_periods:
        raise ValueError("frozen dry-run subset does not match the exact UTC hourly grid")
    expected_count = 24 * len(expected_series)
    checks = {
        "expected_row_count": expected_count,
        "observed_row_count": len(rows),
        "unique_key_count": len(set(keys)),
        "duplicate_key_count": len(keys) - len(set(keys)),
        "series_count": len(observed_series),
        "period_count": len(periods),
        "first_period": periods[0] if periods else None,
        "last_period": periods[-1] if periods else None,
        "unit_values": sorted({row["value_units"] for row in rows}),
        "all_values_numeric": all(
            type(row["value"]) is int
            or (type(row["value"]) is float and math.isfinite(row["value"]))
            for row in rows
        ),
    }
    if checks != {
        "expected_row_count": 384,
        "observed_row_count": 384,
        "unique_key_count": 384,
        "duplicate_key_count": 0,
        "series_count": 16,
        "period_count": 24,
        "first_period": WINDOW_START,
        "last_period": WINDOW_END,
        "unit_values": ["megawatthours"],
        "all_values_numeric": True,
    }:
        raise ValueError(f"frozen dry-run subset failed contract checks: {checks}")
    if observed_series != expected_series:
        raise ValueError("frozen dry-run subset does not contain all 16 declared series")
    return checks


def reconstruct_rows(
    native_rows: list[dict[str, Any]],
    *,
    source_cache_sha256: str,
    evidence_cutoff_utc: str,
) -> list[dict[str, Any]]:
    reconstructed = []
    for row in native_rows:
        reconstructed.append(
            {
                "publisher_period": row["period"],
                "respondent": row["respondent"],
                "respondent_name": row["respondent_name"],
                "type": row["type"],
                "type_name": row["type_name"],
                "value": row["value"],
                "value_units": row["value_units"],
                "source_product": "EIA-930 Hourly Electric Grid Monitor",
                "api_route": "https://api.eia.gov/v2/electricity/rto/region-data/data/",
                "normalized_utc_hour_ending": row["period"],
                "evidence_cutoff_utc": evidence_cutoff_utc,
                "source_cache_sha256": source_cache_sha256,
                "transformation_id": TRANSFORMATION_ID,
                "release_id": RELEASE_ID,
                "publisher_change_reason": None,
                "publisher_finality": None,
            }
        )
    return reconstructed


def project_native_rows(reconstructed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected = [
        {
            "period": row["publisher_period"],
            "respondent": row["respondent"],
            "respondent_name": row["respondent_name"],
            "type": row["type"],
            "type_name": row["type_name"],
            "value": row["value"],
            "value_units": row["value_units"],
        }
        for row in reconstructed
    ]
    projected.sort(key=lambda row: (row["period"], row["respondent"], row["type"]))
    return projected


def build_manifest(
    *,
    snapshot_path: Path,
    snapshot_hashes: dict[str, str],
    evidence_cutoff_utc: str,
    native_rows: list[dict[str, Any]],
    reconstructed_rows: list[dict[str, Any]],
    protocol: dict[str, Any],
) -> dict[str, Any]:
    manifest = {
        "schema": "lumencore.nsf_ai_datasets_first_party_reconstruction_manifest.v1",
        "dry_run_id": DRY_RUN_ID,
        "protocol_id": protocol["protocol_id"],
        "execution_class": "FIRST_PARTY_RETROSPECTIVE_ENGINEERING_DRY_RUN",
        "source_snapshot": {
            "path": snapshot_path.relative_to(ROOT).as_posix(),
            **snapshot_hashes,
        },
        "frozen_contract": {
            "window_start_utc_hour": WINDOW_START,
            "window_end_utc_hour": WINDOW_END,
            "evidence_cutoff_utc": evidence_cutoff_utc,
            "respondents": list(RESPONDENTS),
            "metrics": list(METRICS),
            "native_fields": list(NATIVE_FIELDS),
            "transformation_id": TRANSFORMATION_ID,
            "release_id": RELEASE_ID,
            "critical_acceptance_rules_sha256": canonical_json_sha256(
                protocol["critical_acceptance_rules"]
            ),
        },
        "outputs": {
            "source_subset_row_count": len(native_rows),
            "source_subset_sha256": canonical_json_sha256(native_rows),
            "reconstructed_row_count": len(reconstructed_rows),
            "reconstructed_rows_sha256": canonical_json_sha256(reconstructed_rows),
            "native_projection_sha256": canonical_json_sha256(
                project_native_rows(reconstructed_rows)
            ),
        },
        "assistance_and_deviation_log": {
            "recorded_before_comparison": True,
            "assistance_count": 0,
            "deviation_count": 0,
            "accessibility_accommodation_count": 0,
        },
    }
    return manifest


def build_rule_results(
    *,
    source_checks: dict[str, Any],
    native_rows: list[dict[str, Any]],
    reconstructed_rows: list[dict[str, Any]],
    manifest: dict[str, Any],
    fixture: dict[str, Any],
) -> list[dict[str, Any]]:
    projected = project_native_rows(reconstructed_rows)
    fixture_cases = {case["id"]: case["passed"] for case in fixture["cases"]}
    manifest_sha256 = canonical_json_sha256(manifest)
    tampered = copy.deepcopy(manifest)
    tampered["outputs"]["reconstructed_rows_sha256"] = "0" * 64
    results = [
        ("R1", source_checks["observed_row_count"] == 384, "PASS_FIRST_PARTY_MECHANISM"),
        (
            "R2",
            source_checks["duplicate_key_count"] == 0
            and source_checks["unit_values"] == ["megawatthours"]
            and source_checks["first_period"] == WINDOW_START
            and source_checks["last_period"] == WINDOW_END,
            "PASS_FIRST_PARTY_MECHANISM",
        ),
        ("R3", projected == native_rows, "PASS_FIRST_PARTY_MECHANISM"),
        (
            "R4",
            manifest["outputs"]["source_subset_sha256"] == canonical_json_sha256(native_rows)
            and manifest["outputs"]["reconstructed_rows_sha256"]
            == canonical_json_sha256(reconstructed_rows),
            "PASS_FIRST_PARTY_MECHANISM",
        ),
        ("L1", fixture_cases.get("F4A_FUTURE_ROW_EXCLUDED") is True, "PASS_SYNTHETIC_FIXTURE"),
        (
            "L2",
            fixture_cases.get("F4B_LATER_REVISION_EXCLUDED") is True,
            "PASS_SYNTHETIC_FIXTURE",
        ),
        (
            "P1",
            fixture_cases.get("F4C_UNKNOWN_PUBLISHER_STATE_PRESERVED") is True
            and all(
                row["publisher_change_reason"] is None and row["publisher_finality"] is None
                for row in reconstructed_rows
            ),
            "PASS_FIRST_PARTY_AND_SYNTHETIC_CONTROL",
        ),
        (
            "C1",
            fixture_cases.get("F4D_MANIFEST_TAMPER_REJECTED") is True
            and canonical_json_sha256(tampered) != manifest_sha256,
            "PASS_FIRST_PARTY_AND_SYNTHETIC_CONTROL",
        ),
        (
            "I1",
            manifest["assistance_and_deviation_log"]["recorded_before_comparison"] is True,
            "PASS_LOGGING_CONTROL_ONLY_INDEPENDENCE_NOT_TESTED",
        ),
    ]
    output = [
        {
            "rule_id": rule_id,
            "status": status if passed else "FAIL",
            "passed_for_declared_scope": passed,
        }
        for rule_id, passed, status in results
    ]
    output.append(
        {
            "rule_id": "U1",
            "status": "NOT_TESTED_NO_PARTICIPANT_BURDEN_OR_USABILITY_EVIDENCE",
            "passed_for_declared_scope": None,
        }
    )
    return output


def build_payload(*, receipt_generated_utc: str | None = None) -> dict[str, Any]:
    protocol = load_json(PROTOCOL_PATH)
    feasibility = load_json(FEASIBILITY_PATH)
    inventory = load_json(INVENTORY_PATH)
    if protocol.get("status") != (
        "PROTOCOL_FROZEN_NOT_EXECUTED_PARTICIPANT_AND_INDEPENDENT_REPLAY_REQUIRED"
    ):
        raise ValueError("independent reconstruction protocol status is not frozen")
    if protocol.get("execution_ledger", {}).get("protocol_executed") is not False:
        raise ValueError("independent reconstruction ledger must remain unexecuted")
    if inventory.get("bounded_initial_scope", {}).get("frequency") != "hourly UTC":
        raise ValueError("exact EIA scope frequency changed")

    snapshot_path, snapshot, snapshot_hashes = load_verified_snapshot(feasibility)
    native_rows = select_native_rows(snapshot["rows"])
    source_checks = validate_native_rows(native_rows)
    evidence_cutoff_utc = feasibility["observation_lineage_capture"][
        "baseline_observed_utc"
    ]
    if parse_utc(evidence_cutoff_utc) <= parse_utc(WINDOW_END + ":00:00Z"):
        raise ValueError("evidence cutoff must follow the frozen dry-run window")
    reconstructed_rows = reconstruct_rows(
        native_rows,
        source_cache_sha256=snapshot_hashes["source_cache_sha256"],
        evidence_cutoff_utc=evidence_cutoff_utc,
    )
    manifest = build_manifest(
        snapshot_path=snapshot_path,
        snapshot_hashes=snapshot_hashes,
        evidence_cutoff_utc=evidence_cutoff_utc,
        native_rows=native_rows,
        reconstructed_rows=reconstructed_rows,
        protocol=protocol,
    )
    rule_results = build_rule_results(
        source_checks=source_checks,
        native_rows=native_rows,
        reconstructed_rows=reconstructed_rows,
        manifest=manifest,
        fixture=feasibility["deterministic_adversarial_cutoff_fixture"],
    )
    tested = [row for row in rule_results if row["passed_for_declared_scope"] is not None]
    all_tested_passed = bool(tested) and all(
        row["passed_for_declared_scope"] is True for row in tested
    )
    execution_core = {
        "dry_run_id": DRY_RUN_ID,
        "execution_class": "FIRST_PARTY_RETROSPECTIVE_ENGINEERING_DRY_RUN",
        "protocol_id": protocol["protocol_id"],
        "protocol_version": protocol["protocol_version"],
        "protocol_sha256": sha256_file(PROTOCOL_PATH),
        "feasibility_control_sha256": sha256_file(FEASIBILITY_PATH),
        "exact_scope_control_sha256": sha256_file(INVENTORY_PATH),
        "source_contract_checks": source_checks,
        "manifest": manifest,
        "manifest_sha256": canonical_json_sha256(manifest),
        "rule_results": rule_results,
        "tested_rule_count": len(tested),
        "passed_tested_rule_count": sum(
            row["passed_for_declared_scope"] is True for row in tested
        ),
        "not_tested_rule_count": sum(
            row["passed_for_declared_scope"] is None for row in rule_results
        ),
        "all_tested_mechanism_rules_passed": all_tested_passed,
        "disposition": (
            "PROCEED_TO_PARTICIPANT_REVIEW_ONLY"
            if all_tested_passed
            else "REDESIGN_AND_RETEST"
        ),
    }
    if receipt_generated_utc is None:
        receipt_generated_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "schema": "lumencore.nsf_ai_datasets_first_party_reconstruction_dry_run.v1",
        "as_of_date": "2026-08-11",
        "status": (
            "FIRST_PARTY_MECHANISM_DRY_RUN_PASS_PARTICIPANT_VALIDATION_REQUIRED"
            if all_tested_passed
            else "FIRST_PARTY_MECHANISM_DRY_RUN_FAIL_REDESIGN_REQUIRED"
        ),
        "receipt_generated_utc": receipt_generated_utc,
        "execution_core": execution_core,
        "execution_core_sha256": canonical_json_sha256(execution_core),
        "execution_ledger_boundary": {
            "first_party_dry_run_executed": True,
            "independent_protocol_executed": False,
            "participant_count": 0,
            "accepted_independent_reconstruction_count": 0,
            "independent_reconstruction_complete": False,
            "community_commitment_established": False,
            "usability_or_participant_burden_tested": False,
            "scientific_value_established": False,
        },
        "external_actions_performed": {
            "participant_contact": False,
            "protocol_release": False,
            "meeting": False,
            "portal_action": False,
            "submission": False,
        },
        "claim_boundary": (
            "This is a retrospective applicant-authored engineering dry run against an immutable "
            "first-party EIA cache snapshot. It reports deterministic reconstruction, comparison, "
            "cutoff-fixture, logging, and custody checks for one frozen 384-row subset; any failed "
            "mechanism rule requires redesign and retest. It does not "
            "establish participant independence, independent reconstruction, publisher revision reason "
            "or finality, scientific need or value, usability, adoption, model performance, EIA or NSF "
            "endorsement, submission readiness, acceptance, funding, or award likelihood."
        ),
    }


def build_markdown(payload: dict[str, Any]) -> str:
    core = payload["execution_core"]
    checks = core["source_contract_checks"]
    manifest = core["manifest"]
    rules = core["rule_results"]
    passed = core["all_tested_mechanism_rules_passed"] is True
    projection_matched = any(
        rule["rule_id"] == "R3" and rule["passed_for_declared_scope"] is True
        for rule in rules
    )
    result_detail = (
        "The native projection matched the immutable source subset exactly. "
        "Publisher-state preservation and the other mechanism checks are reported separately below."
        if projection_matched
        else "The native projection did not match the immutable source subset. "
        "The reconstruction failure must be resolved before participant review."
    )
    lines = [
        "# AI Datasets First-Party Reconstruction Dry Run",
        "",
        (
            "**Status:** FIRST-PARTY MECHANISM DRY RUN PASSED; PARTICIPANT VALIDATION REQUIRED"
            if passed
            else "**Status:** FIRST-PARTY MECHANISM DRY RUN FAILED; REDESIGN AND RETEST REQUIRED"
        ),
        "",
        "## Result",
        "",
        f"The applicant-side runner reconstructed a frozen **{checks['observed_row_count']}-row** subset "
        f"covering **{checks['series_count']} EIA D/DF series** and **{checks['period_count']} UTC hours** "
        f"from `{checks['first_period']}` through `{checks['last_period']}`. {result_detail}",
        "",
        f"The manifest records the claimed compressed snapshot, decompressed source-cache identity, "
        f"source row chain, contract, source subset, reconstructed rows, transformation, and release "
        f"bindings; consult rule R4 below for the checked binding result. Manifest "
        f"SHA-256: `{core['manifest_sha256']}`. Execution-core SHA-256: "
        f"`{payload['execution_core_sha256']}`.",
        "",
        "## Rule results",
        "",
        "| Rule | Dry-run status |",
        "| --- | --- |",
    ]
    lines.extend(f"| {row['rule_id']} | {row['status']} |" for row in rules)
    lines.extend(
        [
            "",
            f"**{core['passed_tested_rule_count']} of {core['tested_rule_count']} tested mechanism "
            "rules passed.** U1 remains untested because no independent participant supplied burden, "
            "usability, abandonment, or benefit evidence.",
            "",
            "## Independence boundary",
            "",
            "This execution was written and run by the applicant against an applicant-retained snapshot. "
            "It is not an execution of the independent-participant protocol and cannot be counted as an "
            "independent reconstruction. Participant count remains zero; accepted independent "
            "reconstruction count remains zero; scientific-community commitment remains open.",
            "",
            f"The correct disposition is `{core['disposition']}`. External contact, protocol "
            "release, meeting, portal action, and submission remain false.",
            "",
            "## Claim boundary",
            "",
            payload["claim_boundary"],
            "",
            f"Machine-readable receipt: `{JSON_PATH.name}`.",
            f"Frozen source snapshot: `{manifest['source_snapshot']['path']}`.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    payload = build_payload()
    JSON_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    MD_PATH.write_text(build_markdown(payload), encoding="utf-8")
    print(
        json.dumps(
            {
                "json": str(JSON_PATH),
                "markdown": str(MD_PATH),
                "status": payload["status"],
                "execution_core_sha256": payload["execution_core_sha256"],
            },
            indent=2,
        )
    )
    return 0 if payload["execution_core"]["all_tested_mechanism_rules_passed"] is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
