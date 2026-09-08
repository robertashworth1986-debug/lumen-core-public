from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "metadata_receipt_reviewer", ROOT / "code/ops/BUILD_QUANT_HUB_REVIEWER_CONTEXT.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def seal(payload):
    payload.pop("receipt_sha256", None)
    payload["receipt_sha256"] = MODULE.stable_json_sha256(payload)
    return payload


def legacy_receipt():
    generation = "generation_" + "1" * 32
    method = {
        "federation_mode": "zero_copy_manifest_federation",
        "freshness": "mixed_freshness",
        "manifest_input_count_reverified": 1,
        "effective_root_attribution": "most_specific_declared_root",
        "lane_classification_method": "filename_extension_and_manifest_metadata_heuristics_only",
        "sqlite_temp_store": "memory_not_system_volume",
        **{key: False for key in (
            "full_live_reconciliation", "manifest_referenced_file_bytes_read",
            "referenced_historical_asset_files_opened", "explicit_file_contents_parsed_or_extracted",
            "referenced_historical_asset_contents_parsed_or_extracted", "broad_roots_scanned",
            "archives_unpacked", "historical_hashes_reverified", "lane_counts_are_content_validated",
            "explicit_file_bytes_read_for_sha256", "explicit_user_supplied_files_hashed",
        )},
        **{key: True for key in (
            "source_manifest_files_read_and_parsed", "source_provenance_preserved",
            "manifest_initial_hash_stat_stable", "manifest_inputs_rehashed_after_import",
            "manifest_inputs_unchanged_after_import", "public_receipt_path_free",
        )},
        "output_volume_preflight": {
            "gate_passed": True, "minimum_free_percent": 10, "observed_free_percent": 40,
            "observed_free_bytes": 100000, "estimated_database_bytes": 20000,
            "absolute_reserve_bytes": 30000, "required_free_bytes": 50000,
            "database_estimate_multiplier": 3,
            "database_estimate_basis": "aggregate_manifest_bytes_times_multiplier_with_minimum_floor",
            "nearest_existing_ancestor_checked_before_output_creation": True,
            "output_volume_only": True, "input_volume_gate_required": False,
            "input_scope": "manifest_only_plus_individually_authorized_explicit_files",
        },
    }
    transformation = {
        "builder_sha256": "a" * 64, "parser_schema_version": "lumencore_private_universe_parser_v2",
        "sqlite_version": "3.49.1", "manifest_post_import_rehash_passed": True,
        "generation_id": generation, "builder_git_commit": "b" * 40,
        "builder_git_state": "tracked_clean", "builder_git_dirty": False,
        "builder_source_is_committed_snapshot": True, "sqlite_quick_check": "ok",
        "staged_database_quick_check_passed": True,
    }
    summary = {
        "source_manifest_count": 1, "source_observation_count": 2, "unique_asset_count": 1,
        "duplicate_observation_count": 1, "historical_content_sha256_observation_count": 2,
        "historical_metadata_sha256_observation_count": 0,
        "historical_content_sha256_conflict_asset_count": 0,
        "explicit_file_count": 0, "explicit_file_sha256_coverage_count": 0,
        "root_alias_count": 1, "root_registry_entry_count": 1, "candidate_lane_count": 1,
        "archive_reference_asset_count": 0, "unmapped_observation_count": 0,
        "reported_root_mismatch_observation_count": 0,
    }
    custody = {
        "generation_id": generation, "database_sha256": "c" * 64, "database_bytes": 4096,
        "locator_alias": "private_proof_vault_estate_index_latest", "publish_set_artifact_count": 4,
        "atomic_per_artifact_replace": True, "rollback_protected_publish_set": True,
        "staged_database_quick_check_passed": True,
    }
    for artifact in ("database", "private_receipt"):
        custody.update({f"prior_latest_{artifact}_present": False,
                        f"prior_latest_{artifact}_preserved": False,
                        f"prior_latest_{artifact}_sha256": "", f"prior_latest_{artifact}_bytes": 0})
    return seal({
        "schema": "lumencore_private_universe_receipt_v1", "generation_id": generation,
        "generated_utc": "2026-07-14T00:00:00+00:00",
        "status": "PRIVATE_UNIVERSE_ZERO_COPY_FEDERATION_READY_LIMITED",
        "methodology": method, "transformation_identity": transformation, "summary": summary,
        "source_summary": [{
            "source_kind": "fixture_manifest", "source_sha256": "d" * 64, "source_bytes": 100,
            "source_modified_utc": "2026-07-13T00:00:00+00:00", "manifest_row_count": 2,
            "observation_count": 2, "invalid_observation_count": 0,
            "manifest_referenced_file_bytes_read": False, "historical_hashes_reverified": False,
        }],
        "candidate_lane_counts": {"hardware_geometry": 1},
        "root_summary": {"coverage_is_current_live_truth": False,
                         "coverage_quality_counts": {"historical_manifest_only": 1},
                         "registry_role_counts": {"ACTIVE_FIELD_LAB": 1}},
        "claim_boundaries": {key: False for key in (
            "complete_universe_claim_allowed", "current_file_existence_claim_allowed",
            "content_ownership_claim_allowed", "field_validation_claim_allowed",
            "technical_readiness_claim_allowed", "valuation_claim_allowed",
            "public_filename_disclosure_allowed", "private_path_disclosure_allowed",
        )},
        "private_index_custody": custody,
    })


def metadata_receipt():
    historical = legacy_receipt()
    generation = "generation_" + "2" * 32
    scan = {
        "schema": "lumencore_metadata_scan_summary_v1", "scan_id": "3" * 32,
        "status": "PARTIAL", "invocation_count": 1, "root_count": 2,
        "entry_count": 5, "file_count": 2, "directory_count": 3,
        "logical_bytes_observed": 1234, "placeholder_count": 1,
        "excluded_entry_count": 0, "reparse_boundary_count": 0,
        "pending_directory_count": 2, "error_count": 0, "entries_added_this_invocation": 5,
        "existing_entries_skipped_this_invocation": 0, "resume_progress_stalled": False,
        "enumeration_finished": False, "coverage_complete_without_exclusions": False,
        **{key: False for key in (
            "file_contents_opened", "content_hashes_computed", "cloud_hydration_requested",
            "deletions_inferred", "atomic_filesystem_snapshot", "physical_bytes_deduplicated",
            "concurrent_path_replacement_race_eliminated",
        )},
    }
    preflight = copy.deepcopy(historical["methodology"]["output_volume_preflight"])
    preflight.update({
        "database_estimate_multiplier": 2,
        "database_estimate_basis": "existing_database_clone_plus_metadata_growth_and_history_reserve",
        "input_scope": "existing_private_index_plus_filesystem_metadata_only",
    })
    transformation = copy.deepcopy(historical["transformation_identity"])
    transformation.pop("manifest_post_import_rehash_passed")
    transformation.update({"parser_schema_version": "lumencore_private_universe_metadata_v1",
                           "generation_id": generation, "scanner_sha256": "e" * 64})
    custody = copy.deepcopy(historical["private_index_custody"])
    custody.update({"generation_id": generation, "database_sha256": "f" * 64, "database_bytes": 8192})
    for artifact in ("database", "private_receipt"):
        custody.update({f"prior_latest_{artifact}_present": True,
                        f"prior_latest_{artifact}_preserved": True,
                        f"prior_latest_{artifact}_sha256": "c" * 64,
                        f"prior_latest_{artifact}_bytes": 4096})
    return seal({
        "schema": "lumencore_private_universe_receipt_v2", "generation_id": generation,
        "generated_utc": "2026-09-08T00:00:00+00:00", "status": "PRIVATE_UNIVERSE_METADATA_SCAN_PARTIAL",
        "historical_federation": historical, "summary": copy.deepcopy(historical["summary"]),
        "summary_scope": "preserved_historical_manifest_observations_only", "metadata_scan": scan,
        "methodology": {
            "federation_mode": "preserved_historical_federation_with_live_metadata",
            "freshness": "historical_content_with_live_namespace_metadata", "broad_roots_scanned": True,
            **{key: False for key in (
                "full_live_reconciliation", "file_contents_opened", "content_hashes_computed",
                "cloud_hydration_requested", "historical_manifest_reimported_this_run",
                "historical_hashes_reverified", "deletions_inferred",
            )},
            "output_volume_preflight": preflight,
        },
        "transformation_identity": transformation, "private_index_custody": custody,
        "claim_boundaries": copy.deepcopy(historical["claim_boundaries"]),
        "lineage": {"previous_generation_id": historical["generation_id"],
                    "previous_receipt_sha256": historical["receipt_sha256"],
                    "historical_federation_generated_utc": historical["generated_utc"],
                    "previous_database_verified_before_clone": True,
                    "public_projection_reconciled": False,
                    "previous_public_projection_sha256": historical["receipt_sha256"]},
    })


def test_legacy_v1_remains_accepted_without_scan_claims():
    facts = MODULE.derive_private_universe_evidence(legacy_receipt())
    assert facts["source_observation_count"] == 2
    assert facts["broad_roots_scanned"] is False
    assert "metadata_scan" not in facts


def test_metadata_evidence_keeps_original_provenance_explicitly_historical():
    receipt = metadata_receipt()
    before = copy.deepcopy(receipt)
    facts = MODULE.derive_private_universe_evidence(receipt)
    assert receipt == before
    assert facts["historical_federation"]["source_observation_count"] == 2
    assert facts["historical_federation"]["generation_id"] == receipt["historical_federation"]["generation_id"]
    assert facts["generation_id"] != facts["historical_federation"]["generation_id"]
    assert facts["metadata_scan"]["entry_count"] == 5
    assert facts["broad_roots_scanned"] is True
    assert facts["fresh_full_scan_completed"] is False
    assert facts["historical_hashes_reverified"] is False
    assert "historical_content_sha256_observation_count" not in facts


@pytest.mark.parametrize("path,value", [
    (("metadata_scan", "content_hashes_computed"), True),
    (("metadata_scan", "atomic_filesystem_snapshot"), True),
    (("metadata_scan", "concurrent_path_replacement_race_eliminated"), True),
    (("metadata_scan", "file_count"), 7),
    (("metadata_scan", "placeholder_count"), 6),
    (("metadata_scan", "entries_added_this_invocation"), 6),
    (("metadata_scan", "root_count"), 0),
    (("metadata_scan", "entry_count"), True),
    (("metadata_scan", "logical_bytes_observed"), -1),
    (("metadata_scan", "status"), "COMPLETE"),
    (("metadata_scan", "enumeration_finished"), True),
    (("metadata_scan", "coverage_complete_without_exclusions"), True),
    (("metadata_scan", "file_contents_opened"), "false"),
    (("methodology", "historical_hashes_reverified"), True),
    (("methodology", "output_volume_preflight", "observed_free_percent"), 1),
    (("methodology", "output_volume_preflight", "required_free_bytes"), 1),
    (("transformation_identity", "generation_id"), "generation_" + "4" * 32),
    (("transformation_identity", "builder_source_is_committed_snapshot"), False),
    (("transformation_identity", "sqlite_quick_check"), "bad"),
    (("transformation_identity", "scanner_sha256"), "missing"),
    (("private_index_custody", "prior_latest_database_preserved"), False),
    (("private_index_custody", "prior_latest_private_receipt_present"), False),
    (("private_index_custody", "database_bytes"), 0),
    (("lineage", "previous_database_verified_before_clone"), False),
    (("lineage", "public_projection_reconciled"), "false"),
    (("lineage", "previous_public_projection_sha256"), "invalid"),
    (("lineage", "previous_receipt_sha256"), "0" * 64),
    (("lineage", "historical_federation_generated_utc"), "2026-01-01T00:00:00Z"),
    (("summary", "source_observation_count"), 7),
    (("claim_boundaries", "field_validation_claim_allowed"), True),
    (("generated_utc",), "yesterday"),
    (("generated_utc",), "2026-09-08T00:00:00"),
    (("status",), "PRIVATE_UNIVERSE_METADATA_SCAN_COMPLETE"),
])
def test_resealed_false_assurances_are_rejected(path, value):
    receipt = metadata_receipt()
    target = receipt
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    seal(receipt)
    with pytest.raises(ValueError):
        MODULE.derive_private_universe_evidence(receipt)


def test_original_historical_hash_must_verify_even_if_outer_resealed():
    receipt = metadata_receipt()
    receipt["historical_federation"]["summary"]["unique_asset_count"] = 99
    seal(receipt)
    with pytest.raises(ValueError, match="receipt_sha256"):
        MODULE.derive_private_universe_evidence(receipt)


def test_recursive_v2_historical_nesting_is_rejected():
    receipt = metadata_receipt()
    receipt["historical_federation"] = metadata_receipt()
    seal(receipt)
    with pytest.raises(ValueError, match="schema"):
        MODULE.derive_private_universe_evidence(receipt)


@pytest.mark.parametrize("path", ["C:/secret/file.txt", "/home/private/file", "\\\\host\\private"])
def test_private_paths_and_unrecognized_fields_are_rejected(path):
    receipt = metadata_receipt()
    receipt["metadata_scan"]["private_path"] = path
    seal(receipt)
    with pytest.raises(ValueError):
        MODULE.derive_private_universe_evidence(receipt)


@pytest.mark.parametrize("errors,excluded,pending,status", [
    (0, 0, 0, "COMPLETE"), (1, 0, 0, "COMPLETE_WITH_GAPS"),
    (0, 1, 0, "COMPLETE_WITH_EXCLUSIONS"), (1, 1, 1, "PARTIAL"),
])
def test_completion_status_remains_bound_to_gaps_and_exclusions(errors, excluded, pending, status):
    receipt = metadata_receipt()
    receipt["metadata_scan"].update({
        "error_count": errors, "excluded_entry_count": excluded, "pending_directory_count": pending,
        "status": status, "enumeration_finished": pending == 0,
        "coverage_complete_without_exclusions": not (errors or excluded or pending),
    })
    receipt["status"] = "PRIVATE_UNIVERSE_METADATA_SCAN_" + status
    facts = MODULE.derive_private_universe_evidence(seal(receipt))
    assert facts["status"].endswith(status)
    assert facts["fresh_full_scan_completed"] is False


def test_successor_generation_keeps_original_v1_not_prior_v2():
    receipt = metadata_receipt()
    receipt["lineage"].update({"previous_generation_id": "generation_" + "4" * 32,
                               "previous_receipt_sha256": "5" * 64,
                               "previous_public_projection_sha256": "5" * 64})
    receipt["metadata_scan"]["invocation_count"] = 2
    receipt["metadata_scan"]["entries_added_this_invocation"] = 0
    receipt["metadata_scan"]["resume_progress_stalled"] = True
    facts = MODULE.derive_private_universe_evidence(seal(receipt))
    assert facts["historical_federation"]["generation_id"] == "generation_" + "1" * 32
    assert facts["metadata_scan"]["invocation_count"] == 2


def test_reviewer_context_has_metadata_aware_card_and_boundaries(tmp_path, monkeypatch):
    receipt = metadata_receipt()
    path = tmp_path / "receipt.json"
    import json
    path.write_text(json.dumps(receipt), encoding="utf-8")
    monkeypatch.setitem(MODULE.OPTIONAL_SOURCE_PATHS, "private_universe_receipt", path)
    original_repo_path = MODULE.repo_path
    monkeypatch.setattr(MODULE, "repo_path", lambda candidate: "fixture/receipt.json" if candidate == path else original_repo_path(candidate))
    context = MODULE.build_context()
    card = next(card for card in context["proof_cards"] if card["proof_id"] == "private_universe_zero_copy_custody")
    assert "bounded metadata scan" in card["title"]
    assert "Historical manifest provenance" in card["claim_boundary"]
    assert card["facts"]["metadata_scan"]["file_contents_opened"] is False
    assert card["attained_maturity_level"] == 1


@pytest.mark.parametrize("reconcile", [False, True])
def test_real_producer_partial_resume_and_projection_reconciliation(tmp_path, reconcile):
    # Reuse the producer's synthetic disk fixture, not user data or the dirty
    # reviewer test module. This proves compatibility with its exact output.
    spec = importlib.util.spec_from_file_location(
        "metadata_producer_test_fixture", ROOT / "tests/test_lumencore_private_universe_index.py"
    )
    fixtures = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(fixtures)
    producer, config, historical, _ = fixtures.metadata_fixture(tmp_path)
    config.metadata_max_entries = 1
    partial = producer.build_private_metadata_scan(config)
    facts = MODULE.derive_private_universe_evidence(partial)
    assert facts["metadata_scan"]["status"] == "PARTIAL"
    config.metadata_max_entries = 0
    if reconcile:
        import json
        config.public_receipt.write_text(json.dumps(historical), encoding="utf-8")
        config.reconcile_stale_public_receipt = True
    complete = producer.build_private_metadata_scan(config)
    facts = MODULE.derive_private_universe_evidence(complete)
    assert facts["metadata_scan"]["status"] == "COMPLETE"
    assert facts["historical_federation"]["receipt_sha256"] == historical["receipt_sha256"]
    assert facts["lineage"]["public_projection_reconciled"] is reconcile


def test_real_producer_missing_directory_recovery_preserves_error_and_custody(tmp_path, monkeypatch):
    """A recovered listing is current metadata, not rewritten historical proof."""
    import os
    import sqlite3
    from contextlib import closing

    spec = importlib.util.spec_from_file_location(
        "metadata_recovery_producer_fixture", ROOT / "tests/test_lumencore_private_universe_index.py"
    )
    fixtures = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(fixtures)
    producer, config, historical, _ = fixtures.metadata_fixture(tmp_path)
    scan_root = config.metadata_roots[0]
    original_loader = producer._load_metadata_scanner
    real_scandir = os.scandir

    with monkeypatch.context() as patch:
        def loader_with_one_listing_failure():
            scanner, scanner_path = original_loader()
            exact_fixture_paths = {str(scan_root)}
            if os.name == "nt":
                exact_fixture_paths.add(scanner._native_path(str(scan_root)))

            def fail_exact_fixture_root(path):
                if os.fspath(path) in exact_fixture_paths:
                    error = FileNotFoundError(2, "synthetic missing-directory listing", os.fspath(path))
                    error.winerror = 3
                    raise error
                return real_scandir(path)

            patch.setattr(scanner.os, "scandir", fail_exact_fixture_root)
            return scanner, scanner_path

        patch.setattr(producer, "_load_metadata_scanner", loader_with_one_listing_failure)
        failed = producer.build_private_metadata_scan(config)

    first_facts = MODULE.derive_private_universe_evidence(failed)
    assert first_facts["metadata_scan"]["schema"] == "lumencore_metadata_scan_summary_v1"
    assert first_facts["metadata_scan"]["status"] == "COMPLETE_WITH_GAPS"
    assert first_facts["metadata_scan"]["error_count"] == 1
    failed_database_hash = failed["private_index_custody"]["database_sha256"]
    failed_private_receipt_hash = MODULE.sha256_file(config.private_receipt_path)
    with closing(sqlite3.connect(config.database_path)) as connection:
        original_error = connection.execute(
            "SELECT scan_id,path_key,operation,error_type,error_code,private_message,observed_utc "
            "FROM metadata_scan_errors"
        ).fetchone()
        original_observations = connection.execute("SELECT * FROM observations ORDER BY observation_id").fetchall()
    assert original_error is not None
    assert original_error[2:5] == ("scandir", "FileNotFoundError", 3)

    config.metadata_retry_missing_directories = True
    recovered = producer.build_private_metadata_scan(config)
    facts = MODULE.derive_private_universe_evidence(recovered)
    assert recovered["metadata_scan"]["schema"] == "lumencore_metadata_scan_summary_v1"
    assert facts["metadata_scan"]["scan_id"] == first_facts["metadata_scan"]["scan_id"]
    assert facts["metadata_scan"]["invocation_count"] == 2
    assert facts["metadata_scan"]["status"] == "COMPLETE"
    assert facts["metadata_scan"]["error_count"] == 0
    assert facts["metadata_scan"]["file_count"] == 1
    assert facts["metadata_scan"]["directory_count"] == 2
    assert facts["fresh_full_scan_completed"] is False
    assert recovered["historical_federation"] == historical
    assert recovered["summary"] == historical["summary"]
    assert recovered["lineage"]["previous_receipt_sha256"] == failed["receipt_sha256"]
    custody = recovered["private_index_custody"]
    assert custody["prior_latest_database_preserved"] is True
    assert custody["prior_latest_database_sha256"] == failed_database_hash
    assert custody["prior_latest_private_receipt_preserved"] is True
    assert custody["prior_latest_private_receipt_sha256"] == failed_private_receipt_hash
    with closing(sqlite3.connect(config.database_path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM metadata_scan_errors").fetchone()[0] == 0
        assert connection.execute("SELECT * FROM observations ORDER BY observation_id").fetchall() == original_observations
        history_columns = [row[1] for row in connection.execute("PRAGMA table_info(metadata_scan_error_history)")]
        history_rows = [dict(zip(history_columns, row)) for row in connection.execute("SELECT * FROM metadata_scan_error_history")]
    assert len(history_rows) == 1
    history = history_rows[0]
    original_columns = ("scan_id", "path_key", "operation", "error_type", "error_code", "private_message", "observed_utc")
    assert tuple(history[column] for column in original_columns) == original_error
    assert history["outcome"] == "resolved"
    assert history["retry_invocation"] == 2
    assert history["requested_utc"]
    assert history["finished_utc"]
