from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = (
    ROOT
    / "code"
    / "ops"
    / "BUILD_NSF_AI_DATASETS_FIRST_PARTY_RECONSTRUCTION_DRY_RUN.py"
)
SPEC = importlib.util.spec_from_file_location("build_nsf_ai_first_party_dry_run", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_first_party_dry_run_reconstructs_frozen_subset_and_stays_bounded() -> None:
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    checks = core["source_contract_checks"]
    boundary = payload["execution_ledger_boundary"]

    assert payload["status"] == (
        "FIRST_PARTY_MECHANISM_DRY_RUN_PASS_PARTICIPANT_VALIDATION_REQUIRED"
    )
    assert checks == {
        "expected_row_count": 384,
        "observed_row_count": 384,
        "unique_key_count": 384,
        "duplicate_key_count": 0,
        "series_count": 16,
        "period_count": 24,
        "first_period": "2026-08-01T00",
        "last_period": "2026-08-01T23",
        "unit_values": ["megawatthours"],
        "all_values_numeric": True,
    }
    assert core["tested_rule_count"] == 9
    assert core["passed_tested_rule_count"] == 9
    assert core["not_tested_rule_count"] == 1
    assert core["all_tested_mechanism_rules_passed"] is True
    assert core["disposition"] == "PROCEED_TO_PARTICIPANT_REVIEW_ONLY"
    assert boundary == {
        "first_party_dry_run_executed": True,
        "independent_protocol_executed": False,
        "participant_count": 0,
        "accepted_independent_reconstruction_count": 0,
        "independent_reconstruction_complete": False,
        "community_commitment_established": False,
        "usability_or_participant_burden_tested": False,
        "scientific_value_established": False,
    }
    assert all(value is False for value in payload["external_actions_performed"].values())
    assert "does not establish participant independence" in payload["claim_boundary"]
    assert "award likelihood" in payload["claim_boundary"]


def test_execution_core_is_deterministic_and_hash_bound() -> None:
    first = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    second = MODULE.build_payload(receipt_generated_utc="2026-08-11T20:00:00Z")

    assert first["execution_core"] == second["execution_core"]
    assert first["execution_core_sha256"] == second["execution_core_sha256"]
    assert first["execution_core_sha256"] == MODULE.canonical_json_sha256(
        first["execution_core"]
    )


def test_manifest_and_tamper_challenge_are_fail_closed() -> None:
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    manifest = core["manifest"]
    rules = {row["rule_id"]: row for row in core["rule_results"]}

    assert core["manifest_sha256"] == MODULE.canonical_json_sha256(manifest)
    tampered = copy.deepcopy(manifest)
    tampered["outputs"]["source_subset_row_count"] = 1
    assert MODULE.canonical_json_sha256(tampered) != core["manifest_sha256"]
    assert rules["C1"]["passed_for_declared_scope"] is True
    assert rules["U1"] == {
        "rule_id": "U1",
        "status": "NOT_TESTED_NO_PARTICIPANT_BURDEN_OR_USABILITY_EVIDENCE",
        "passed_for_declared_scope": None,
    }


def test_duplicate_native_key_is_rejected() -> None:
    feasibility = MODULE.load_json(MODULE.FEASIBILITY_PATH)
    _, snapshot, _ = MODULE.load_verified_snapshot(feasibility)
    rows = MODULE.select_native_rows(snapshot["rows"])
    rows.append(copy.deepcopy(rows[0]))

    try:
        MODULE.validate_native_rows(rows)
    except ValueError as error:
        assert "failed contract checks" in str(error)
    else:
        raise AssertionError("duplicate source key was not rejected")


@pytest.fixture
def native_rows() -> list[dict]:
    return [
        {
            "period": f"2026-08-01T{hour:02d}",
            "respondent": respondent,
            "respondent_name": respondent,
            "type": metric,
            "type_name": metric,
            "value": 1000 + hour,
            "value_units": "megawatthours",
        }
        for hour in range(24)
        for respondent in MODULE.RESPONDENTS
        for metric in MODULE.METRICS
    ]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), True, None, "1000"])
def test_invalid_numeric_source_value_is_rejected(native_rows, value) -> None:
    native_rows[0]["value"] = value
    with pytest.raises(ValueError, match="failed contract checks"):
        MODULE.validate_native_rows(native_rows)


@pytest.mark.parametrize("replacement", ["2026-08-01T10:30", "2026-08-01T10:00Z", "2026-08-01T1x", "2026-08-01T10 "])
def test_equal_count_non_hour_grid_is_rejected(native_rows, replacement) -> None:
    for row in native_rows:
        if row["period"] == "2026-08-01T10":
            row["period"] = replacement
    # Counts, key uniqueness and endpoints alone do not establish 24 hourly cells.
    assert len(native_rows) == 384
    assert len({row["period"] for row in native_rows}) == 24
    with pytest.raises(ValueError, match="hourly grid"):
        MODULE.validate_native_rows(native_rows)


@pytest.mark.parametrize("case_id", [
    "F4A_FUTURE_ROW_EXCLUDED",
    "F4B_LATER_REVISION_EXCLUDED",
    "F4C_UNKNOWN_PUBLISHER_STATE_PRESERVED",
    "F4D_MANIFEST_TAMPER_REJECTED",
])
def test_failed_critical_fixture_blocks_status_disposition_and_markdown(monkeypatch, case_id) -> None:
    original_load = MODULE.load_json

    def load_with_failed_fixture(path):
        payload = original_load(path)
        if path == MODULE.FEASIBILITY_PATH:
            for case in payload["deterministic_adversarial_cutoff_fixture"]["cases"]:
                if case["id"] == case_id:
                    case["passed"] = False
        return payload

    monkeypatch.setattr(MODULE, "load_json", load_with_failed_fixture)
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    assert core["all_tested_mechanism_rules_passed"] is False
    assert core["passed_tested_rule_count"] < core["tested_rule_count"]
    assert core["disposition"] == "REDESIGN_AND_RETEST"
    assert payload["status"] == "FIRST_PARTY_MECHANISM_DRY_RUN_FAIL_REDESIGN_REQUIRED"
    rendered = MODULE.build_markdown(payload)
    assert "MECHANISM DRY RUN FAILED" in rendered
    assert "DRY RUN PASSED" not in rendered
    assert "PROCEED_TO_PARTICIPANT_REVIEW_ONLY" not in rendered
    assert "REDESIGN_AND_RETEST" in rendered
    assert all(value is False for value in payload["external_actions_performed"].values())
    assert payload["execution_ledger_boundary"]["independent_protocol_executed"] is False
    assert payload["execution_ledger_boundary"]["participant_count"] == 0


def test_current_valid_result_preserves_historical_execution_core() -> None:
    historical = MODULE.load_json(MODULE.JSON_PATH)
    current = MODULE.build_payload(receipt_generated_utc="2026-09-08T07:00:00Z")
    assert current["execution_core"] == historical["execution_core"]
    assert current["execution_core_sha256"] == historical["execution_core_sha256"]


def test_failed_cli_writes_negative_result_and_returns_failure(monkeypatch, tmp_path) -> None:
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    payload["status"] = "FIRST_PARTY_MECHANISM_DRY_RUN_FAIL_REDESIGN_REQUIRED"
    core = payload["execution_core"]
    core["all_tested_mechanism_rules_passed"] = False
    core["passed_tested_rule_count"] = 8
    core["disposition"] = "REDESIGN_AND_RETEST"
    core["rule_results"][4]["passed_for_declared_scope"] = False
    core["rule_results"][4]["status"] = "FAIL"
    payload["execution_core_sha256"] = MODULE.canonical_json_sha256(core)
    output_json = tmp_path / "receipt.json"
    output_md = tmp_path / "receipt.md"
    monkeypatch.setattr(MODULE, "build_payload", lambda: payload)
    monkeypatch.setattr(MODULE, "JSON_PATH", output_json)
    monkeypatch.setattr(MODULE, "MD_PATH", output_md)
    assert MODULE.main() == 1
    assert json.loads(output_json.read_text(encoding="utf-8"))["status"] == payload["status"]
    assert "MECHANISM DRY RUN FAILED" in output_md.read_text(encoding="utf-8")


@pytest.mark.parametrize("rule_id", ["R1", "R2", "R3", "R4", "L1", "L2", "P1", "C1", "I1"])
def test_any_failed_mechanism_rule_prevents_proceed(monkeypatch, rule_id) -> None:
    original_rules = MODULE.build_rule_results

    def failing_rules(**kwargs):
        rules = original_rules(**kwargs)
        for rule in rules:
            if rule["rule_id"] == rule_id:
                rule["passed_for_declared_scope"] = False
                rule["status"] = "FAIL"
        return rules

    monkeypatch.setattr(MODULE, "build_rule_results", failing_rules)
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    assert core["disposition"] == "REDESIGN_AND_RETEST"
    assert core["passed_tested_rule_count"] == 8
    assert core["tested_rule_count"] == 9
    assert core["all_tested_mechanism_rules_passed"] is False
    assert payload["status"] == "FIRST_PARTY_MECHANISM_DRY_RUN_FAIL_REDESIGN_REQUIRED"
    assert payload["execution_core_sha256"] == MODULE.canonical_json_sha256(core)
    rendered = MODULE.build_markdown(payload)
    assert "PROCEED_TO_PARTICIPANT_REVIEW_ONLY" not in rendered
    if rule_id == "R3":
        assert "native projection did not match" in rendered
        assert "native projection matched" not in rendered


def test_passing_cli_writes_bounded_result_and_returns_success(monkeypatch, tmp_path) -> None:
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    monkeypatch.setattr(MODULE, "build_payload", lambda: payload)
    monkeypatch.setattr(MODULE, "JSON_PATH", tmp_path / "receipt.json")
    monkeypatch.setattr(MODULE, "MD_PATH", tmp_path / "receipt.md")
    assert MODULE.main() == 0
    written = json.loads(MODULE.JSON_PATH.read_text(encoding="utf-8"))
    assert written["execution_core_sha256"] == payload["execution_core_sha256"]
    assert written["execution_ledger_boundary"]["independent_reconstruction_complete"] is False


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_manifest_hash_rejects_nonfinite_json(value) -> None:
    with pytest.raises(ValueError):
        MODULE.canonical_json_sha256({"value": value})


@pytest.mark.parametrize("field,rule_id", [
    ("value", "R3"),
    ("publisher_finality", "P1"),
    ("publisher_change_reason", "P1"),
])
def test_actual_reconstruction_defect_is_reported_without_success_prose(monkeypatch, field, rule_id) -> None:
    original_reconstruct = MODULE.reconstruct_rows

    def faulty_reconstruct(*args, **kwargs):
        rows = original_reconstruct(*args, **kwargs)
        rows[0][field] = rows[0][field] + 1 if field == "value" else "UNSUPPORTED_STATE"
        return rows

    monkeypatch.setattr(MODULE, "reconstruct_rows", faulty_reconstruct)
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    rules = {rule["rule_id"]: rule for rule in core["rule_results"]}
    assert rules[rule_id]["passed_for_declared_scope"] is False
    assert core["disposition"] == "REDESIGN_AND_RETEST"
    rendered = MODULE.build_markdown(payload)
    assert "MECHANISM DRY RUN FAILED" in rendered
    assert "no duplicate keys, null output substitution, unit change, or publisher-state inference" not in rendered
    if field != "value":
        assert rules["R3"]["passed_for_declared_scope"] is True
    else:
        assert "native projection did not match" in rendered


def test_actual_manifest_binding_defect_is_not_described_as_verified(monkeypatch) -> None:
    original_manifest = MODULE.build_manifest

    def faulty_manifest(**kwargs):
        manifest = original_manifest(**kwargs)
        manifest["outputs"]["source_subset_sha256"] = "0" * 64
        return manifest

    monkeypatch.setattr(MODULE, "build_manifest", faulty_manifest)
    payload = MODULE.build_payload(receipt_generated_utc="2026-08-11T19:00:00Z")
    core = payload["execution_core"]
    rules = {rule["rule_id"]: rule for rule in core["rule_results"]}
    assert rules["R4"]["passed_for_declared_scope"] is False
    assert core["disposition"] == "REDESIGN_AND_RETEST"
    rendered = MODULE.build_markdown(payload)
    assert "MECHANISM DRY RUN FAILED" in rendered
    assert "The manifest binds" not in rendered
    assert "consult rule R4" in rendered
