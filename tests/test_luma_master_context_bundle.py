from __future__ import annotations

import importlib.util
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pytest


MODULE_PATH = Path(__file__).resolve().parents[1] / "code" / "ops" / "BUILD_LUMA_MASTER_CONTEXT_BUNDLE.py"
SPEC = importlib.util.spec_from_file_location("luma_master_context_bundle", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def fixture_registry() -> dict:
    return {
        "schema": "test_registry",
        "private_output": {
            "vault_relative_dir": "PRIVATE_CONTEXT",
            "latest_json": "LUMA_MASTER_CONTEXT_LATEST.json",
            "latest_markdown": "LUMA_MASTER_CONTEXT_LATEST.md",
            "latest_manifest": "LUMA_MASTER_CONTEXT_MANIFEST_LATEST.json",
            "run_dir": "RUNS",
        },
        "startup_order": ["reviewer_evidence", "private_note_context"],
        "sources": [
            {
                "id": "reviewer_context",
                "role": "reviewer_evidence",
                "location": "repo",
                "path": "reviewer.json",
                "builder": "builder.py",
                "status": "current",
                "canonical": True,
                "privacy": "public_safe",
                "max_age_hours": 100000,
            },
            {
                "id": "private_note_capsule",
                "role": "private_note_context",
                "location": "vault",
                "path": "notes.json",
                "builder": "notes.py",
                "status": "current",
                "canonical": True,
                "privacy": "private_metadata",
                "max_age_hours": 100000,
            },
        ],
    }


def test_bundle_keeps_source_bodies_out_and_extracts_only_safe_summary(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(
        repo / "reviewer.json",
        {
            "current_evidence_posture": {
                "highest_repository_wide_supported_level": 3,
                "level_5_attained": False,
            },
            "proof_cards": [{"private_body": "DO_NOT_COPY_THIS_SENTINEL"}],
            "source_input_chain_sha256": "a" * 64,
        },
    )
    write_json(
        vault / "notes.json",
        {
            "source_summary": {
                "record_count": 12,
                "unique_content_hashes": 8,
                "duplicate_file_count": 4,
            },
            "note_bodies": ["DO_NOT_COPY_THIS_SENTINEL"],
        },
    )
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())

    payload = MODULE.build_payload(
        repo_root=repo,
        vault_root=vault,
        registry_path=registry_path,
        generated_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
    )

    serialized = json.dumps(payload)
    assert "DO_NOT_COPY_THIS_SENTINEL" not in serialized
    assert "DO_NOT_COPY_THIS_SENTINEL" not in MODULE.render_markdown(payload)
    assert payload["integrity"]["canonical_gate_passed"] is True
    assert payload["canonical_source_by_role"]["reviewer_evidence"] == "reviewer_context"
    assert set(payload["startup_order"]) == set(payload["canonical_source_by_role"])


def test_namespace_summary_exposes_coverage_not_private_paths(tmp_path: Path) -> None:
    source = tmp_path / "private-receipt.json"
    write_json(source, {
        "metadata_root_coverage": [{"path": "DO_NOT_COPY_THIS_SENTINEL"}],
        "public_summary": {"metadata_scan": {
            "scan_id": "abc", "status": "PARTIAL", "file_count": 10,
            "directory_count": 3, "pending_directory_count": 2,
            "file_contents_opened": False, "private_path": "DO_NOT_COPY_THIS_SENTINEL",
        }},
    })
    summary = MODULE.extract_safe_summary("private_universe_namespace", source)
    assert summary["status"] == "PARTIAL"
    assert summary["directory_count"] == 3
    assert summary["file_contents_opened"] is False
    assert "DO_NOT_COPY_THIS_SENTINEL" not in json.dumps(summary)


def test_namespace_registry_reuses_existing_private_index_receipt():
    registry = MODULE.read_json(MODULE.DEFAULT_REGISTRY)
    sources = [source for source in registry["sources"] if source["role"] == "estate_namespace_inventory"]
    assert len(sources) == 1
    assert sources[0]["path"] == "PRIVATE_CONTEXT/ESTATE_INDEX/lumencore_private_universe_receipt_latest.json"
    assert sources[0]["builder"] is None  # Startup must not accidentally launch a broad scan.


def test_business_action_registry_reuses_exact_existing_brief_without_auto_builder() -> None:
    registry = MODULE.read_json(MODULE.DEFAULT_REGISTRY)
    sources = [source for source in registry["sources"] if source["role"] == "business_action_context"]
    assert sources == [{
        "id": "current_business_action_review", "role": "business_action_context",
        "location": "repo",
        "path": "out/opportunity_control_plane/EMAIL_AND_DEADLINE_CHECK_2026-09-07.md",
        "builder": None, "status": "current", "canonical": True,
        "privacy": "internal_public_tree", "max_age_hours": 24,
    }]
    assert registry["startup_order"].count("business_action_context") == 1
    assert registry["startup_order"][1] == "business_action_context"
    current = [source for source in registry["sources"] if source["canonical"] and source["status"] == "current"]
    assert len({source["role"] for source in current}) == len(current)
    assert set(registry["startup_order"]) == {source["role"] for source in current}
    assert not any("NEAR_DEADLINE_SUBMISSION_COMMAND_BOARD_2026-07-13.md" in source["path"] for source in current)


def business_action_fixture(tmp_path: Path, *, missing: bool = False, stale: bool = False) -> dict:
    repo, vault = tmp_path / "repo", tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry = fixture_registry()
    source = next(source for source in MODULE.read_json(MODULE.DEFAULT_REGISTRY)["sources"]
                  if source["role"] == "business_action_context")
    registry["sources"].append(source)
    registry["startup_order"].insert(1, "business_action_context")
    brief = repo / source["path"]
    brief.parent.mkdir(parents=True)
    if not missing:
        brief.write_text("PRIVATE_BUSINESS_BODY_SENTINEL\n", encoding="utf-8")
    # Neither an apparently newer brief nor the old board is a fallback source.
    (brief.parent / "EMAIL_AND_DEADLINE_CHECK_2099-12-31.md").write_text(
        "UNREGISTERED_NEWER_BODY_SENTINEL\n", encoding="utf-8")
    historical = repo / "grant_submissions/funding_sprint_20260709/NEAR_DEADLINE_SUBMISSION_COMMAND_BOARD_2026-07-13.md"
    historical.parent.mkdir(parents=True)
    historical.write_text("HISTORICAL_BODY_SENTINEL\n", encoding="utf-8")
    registry_path = repo / "registry.json"
    write_json(registry_path, registry)
    observed = datetime.now(timezone.utc) + timedelta(hours=25 if stale else 0)
    return MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path,
                                generated_at=observed)


@pytest.mark.parametrize("missing,stale", [(False, False), (True, False), (False, True)])
def test_business_action_context_never_falls_back_when_current_missing_or_stale(
    tmp_path: Path, missing: bool, stale: bool,
) -> None:
    payload = business_action_fixture(tmp_path, missing=missing, stale=stale)
    source_id = payload["canonical_source_by_role"]["business_action_context"]
    row = next(row for row in payload["source_records"] if row["id"] == source_id)
    assert source_id == "current_business_action_review"
    assert row["path"] == "out/opportunity_control_plane/EMAIL_AND_DEADLINE_CHECK_2026-09-07.md"
    assert row["exists"] is (not missing)
    assert row["stale"] is stale
    assert row["builder"] is None
    assert payload["integrity"]["canonical_gate_passed"] is (not missing)
    assert payload["integrity"]["freshness_gate_passed"] is (not stale)
    assert payload["integrity"]["missing_current_canonical_sources"] == ([source_id] if missing else [])
    assert payload["integrity"]["stale_current_canonical_sources"] == ([source_id] if stale else [])
    serialized = json.dumps(payload)
    assert "2099-12-31" not in serialized
    assert "NEAR_DEADLINE_SUBMISSION_COMMAND_BOARD_2026-07-13.md" not in serialized


def test_business_action_markdown_body_is_not_serialized(tmp_path: Path) -> None:
    payload = business_action_fixture(tmp_path)
    row = next(row for row in payload["source_records"] if row["role"] == "business_action_context")
    assert row["safe_summary"] == {}
    assert row["sha256"] == MODULE.sha256_file(Path(row["resolved_path"]))
    markdown = MODULE.render_markdown(payload)
    for sentinel in ("PRIVATE_BUSINESS_BODY_SENTINEL", "UNREGISTERED_NEWER_BODY_SENTINEL", "HISTORICAL_BODY_SENTINEL"):
        assert sentinel not in json.dumps(payload)
        assert sentinel not in markdown
    assert "business_action_context" in markdown
    assert quote(row["resolved_path"], safe="/:") in markdown


def test_master_contract_distinguishes_file_freshness_from_external_authority(tmp_path: Path) -> None:
    payload = business_action_fixture(tmp_path)
    markdown = MODULE.render_markdown(payload)
    for boundary in (
        "File modification-time freshness is a local maintenance check",
        "not verification of deadlines, inbox state, eligibility, approval, or payment",
        "not newest-filename selection or fallback to a historical deadline board",
        "Historical branch, commit, and next-startup instructions are receipts, not checkout commands",
        "Require action-time HumanUnlock",
    ):
        assert boundary in markdown
        assert boundary in json.dumps(payload["operating_contract"])


def test_agent_startup_routes_current_business_context_and_keeps_july_history() -> None:
    agents = (MODULE_PATH.parents[2] / "AGENTS.md").read_text(encoding="utf-8")
    step_seven = next(line for line in agents.splitlines() if line.startswith("7. "))
    assert "business_action_context" in step_seven
    assert "NEAR_DEADLINE_SUBMISSION_COMMAND_BOARD" not in step_seven
    assert "NEAR_DEADLINE_SUBMISSION_COMMAND_BOARD_2026-07-13.md` remains available for historical reconciliation only" in agents
    assert "not authority to switch or reset the checkout" in agents


def namespace_render_fixture(tmp_path: Path, private_receipt: dict) -> dict:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    write_json(vault / "namespace.json", private_receipt)
    registry = fixture_registry()
    registry["sources"].append({
        "id": "private_universe_namespace", "role": "estate_namespace_inventory",
        "location": "vault", "path": "namespace.json", "builder": None,
        "status": "current", "canonical": True, "privacy": "private_metadata",
        "max_age_hours": None,
    })
    registry_path = repo / "registry.json"
    write_json(registry_path, registry)
    return MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)


def test_namespace_markdown_shows_v2_partial_counts_without_scan_roots(tmp_path: Path) -> None:
    payload = namespace_render_fixture(tmp_path, {
        "schema": "lumencore_private_universe_private_receipt_v2",
        "metadata_root_coverage": [{"path": "DO_NOT_COPY_ROOT_SENTINEL"}],
        "public_summary": {
            "schema": "lumencore_private_universe_receipt_v2",
            "metadata_scan": {
                "status": "PARTIAL", "root_count": 4, "entry_count": 123,
                "file_count": 100, "directory_count": 23, "pending_directory_count": 7,
                "error_count": 2, "excluded_entry_count": 5, "reparse_boundary_count": 3,
                "enumeration_finished": False, "coverage_complete_without_exclusions": False,
                "file_contents_opened": False, "content_hashes_computed": False,
                "cloud_hydration_requested": False, "private_path": "DO_NOT_COPY_ROOT_SENTINEL",
            },
        },
    })
    markdown = MODULE.render_markdown(payload)
    coverage = markdown.split("## Estate Namespace Coverage", 1)[1].split("## Source Locators", 1)[0]
    for label, value in (
        ("Scan status", "PARTIAL"), ("Enumeration finished", "false"),
        ("Coverage complete without exclusions", "false"), ("Declared roots", "4"),
        ("Observed entries", "123"), ("Observed files", "100"), ("Observed directories", "23"),
        ("Pending directories", "7"), ("Recorded errors", "2"), ("Excluded entries", "5"),
        ("Reparse boundaries", "3"), ("File contents opened", "false"),
        ("Content hashes computed", "false"), ("Cloud hydration requested", "false"),
    ):
        assert f"| {label} | `{value}` |" in coverage
    assert "DO_NOT_COPY_ROOT_SENTINEL" not in markdown
    assert str(tmp_path) not in coverage
    assert "namespace.json" not in coverage
    assert "not content understanding" in coverage
    assert "a backup, or a restore check" in coverage
    assert "complete-universe coverage" in coverage


def test_namespace_markdown_v1_without_summary_does_not_invent_current_counts(tmp_path: Path) -> None:
    payload = namespace_render_fixture(tmp_path, {
        "schema": "lumencore_private_universe_private_receipt_v1",
        "public_summary": {"schema": "lumencore_private_universe_receipt_v1",
                           "summary": {"unique_asset_count": 9000}},
    })
    markdown = MODULE.render_markdown(payload)
    coverage = markdown.split("## Estate Namespace Coverage", 1)[1].split("## Source Locators", 1)[0]
    assert "No bounded metadata-scan summary is available" in coverage
    assert "missing counts are unknown, not zero" in coverage
    assert "9000" not in coverage
    assert "| Observed files" not in coverage
    assert "| Enumeration finished" not in coverage
    assert "a backup, or a restore check" in coverage


def test_namespace_markdown_ignores_untyped_values_and_unallowlisted_fields(tmp_path: Path) -> None:
    payload = namespace_render_fixture(tmp_path, {"public_summary": {"metadata_scan": {
        "status": "DO_NOT_COPY_TYPED_SENTINEL", "file_count": "DO_NOT_COPY_TYPED_SENTINEL",
        "directory_count": True, "enumeration_finished": "false",
        "error_count": -1, "private_root": "DO_NOT_COPY_TYPED_SENTINEL",
    }}})
    namespace = next(row for row in payload["source_records"] if row["role"] == "estate_namespace_inventory")
    namespace["safe_summary"]["unregistered_field"] = "DO_NOT_COPY_TYPED_SENTINEL"
    markdown = MODULE.render_markdown(payload)
    assert "DO_NOT_COPY_TYPED_SENTINEL" not in markdown
    for label in ("Scan status", "Observed files", "Observed directories", "Enumeration finished", "Recorded errors"):
        assert f"| {label} | `unavailable` |" in markdown


def test_bundle_detects_parallel_canonical_roles(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry = fixture_registry()
    registry["sources"][1]["role"] = "reviewer_evidence"
    registry_path = repo / "registry.json"
    write_json(registry_path, registry)

    payload = MODULE.build_payload(
        repo_root=repo,
        vault_root=vault,
        registry_path=registry_path,
        generated_at=datetime(2026, 7, 14, tzinfo=timezone.utc),
    )

    assert payload["integrity"]["canonical_gate_passed"] is False
    assert payload["integrity"]["canonical_role_collision_count"] == 1


def test_bundle_detects_stale_current_canonical_sources(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry = fixture_registry()
    for source in registry["sources"]:
        source["max_age_hours"] = 1
    registry_path = repo / "registry.json"
    write_json(registry_path, registry)

    payload = MODULE.build_payload(
        repo_root=repo,
        vault_root=vault,
        registry_path=registry_path,
        generated_at=datetime.now(timezone.utc) + timedelta(hours=2),
    )

    assert payload["integrity"]["canonical_gate_passed"] is True
    assert payload["integrity"]["freshness_gate_passed"] is False
    assert set(payload["integrity"]["stale_current_canonical_sources"]) == {
        "reviewer_context",
        "private_note_capsule",
    }


def test_write_bundle_creates_hash_verified_latest_and_run_receipts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    payload = MODULE.build_payload(
        repo_root=repo,
        vault_root=vault,
        registry_path=registry_path,
        generated_at=datetime(2026, 7, 14, 5, 30, tzinfo=timezone.utc),
    )

    verification = MODULE.write_bundle(payload, vault_root=vault, registry_path=registry_path)

    latest = vault / "PRIVATE_CONTEXT" / "LUMA_MASTER_CONTEXT_LATEST.json"
    manifest = json.loads(
        (vault / "PRIVATE_CONTEXT" / "LUMA_MASTER_CONTEXT_MANIFEST_LATEST.json").read_text(encoding="utf-8")
    )
    assert latest.is_file()
    assert verification["json_sha256"] == manifest["artifacts"][latest.name]
    assert Path(verification["run_dir"]).is_dir()


def test_published_bundle_gate_detects_git_and_artifact_drift(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    payload = MODULE.build_payload(
        repo_root=repo,
        vault_root=vault,
        registry_path=registry_path,
        generated_at=datetime(2026, 7, 14, 5, 30, tzinfo=timezone.utc),
    )
    payload["git"] = {
        "available": True,
        "head": "a" * 40,
        "branch": "reviewer-branch",
        "dirty_path_count": 0,
    }
    MODULE.write_bundle(payload, vault_root=vault, registry_path=registry_path)

    clean = MODULE.verify_published_bundle(payload, vault_root=vault, registry_path=registry_path)
    assert clean["gate_passed"] is True
    assert clean["reasons"] == []

    moved_head = deepcopy(payload)
    moved_head["git"]["head"] = "b" * 40
    stale = MODULE.verify_published_bundle(moved_head, vault_root=vault, registry_path=registry_path)
    assert stale["gate_passed"] is False
    assert stale["reasons"] == ["git_head_mismatch"]

    latest_markdown = vault / "PRIVATE_CONTEXT" / "LUMA_MASTER_CONTEXT_LATEST.md"
    latest_markdown.write_text("tampered\n", encoding="utf-8")
    tampered = MODULE.verify_published_bundle(payload, vault_root=vault, registry_path=registry_path)
    assert tampered["gate_passed"] is False
    assert tampered["reasons"] == ["latest_markdown_hash_mismatch"]


def test_source_locators_use_actual_roots_and_encode_link_destinations(tmp_path: Path) -> None:
    repo = tmp_path / "repo with [brackets]"
    vault = tmp_path / "private vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    payload = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)

    markdown = MODULE.render_markdown(payload)

    for row, expected in zip(payload["source_records"], (repo / "reviewer.json", vault / "notes.json")):
        assert row["resolved_path"] == expected.resolve().as_posix()
        assert f"[Open registered source](<{quote(expected.resolve().as_posix(), safe='/:' )}>)" in markdown
    assert "Registered location: `repo`; path: `reviewer.json`" in markdown
    assert "Registered location: `vault`; path: `notes.json`" in markdown
    assert "Refresh builder: `builder.py`" in markdown
    assert "do not expand scan coverage" in markdown
    assert "not commands to run automatically" in markdown


def test_old_payload_without_resolved_locator_does_not_invent_a_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry = fixture_registry()
    registry["sources"][1]["builder"] = None
    registry_path = repo / "registry.json"
    write_json(registry_path, registry)
    payload = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)
    for row in payload["source_records"]:
        row.pop("resolved_path")

    markdown = MODULE.render_markdown(payload)

    assert "Open registered source" not in markdown
    assert "Resolved location unavailable" in markdown
    assert "No automatic builder registered" in markdown
    assert "Registered location: `vault`; path: `notes.json`" in markdown


def test_published_bundle_detects_changed_source_content(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    before = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)
    MODULE.write_bundle(before, vault_root=vault, registry_path=registry_path)

    write_json(repo / "reviewer.json", {"changed": True})
    current = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)
    result = MODULE.verify_published_bundle(current, vault_root=vault, registry_path=registry_path)

    assert result["gate_passed"] is False
    assert result["reasons"] == ["canonical_source_hash_mismatch"]


def test_published_bundle_detects_dirty_count_drift_without_head_change(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    payload = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)
    payload["git"] = {"available": True, "head": "a" * 40, "branch": "work", "dirty_path_count": 4}
    MODULE.write_bundle(payload, vault_root=vault, registry_path=registry_path)
    current = deepcopy(payload)
    current["git"]["dirty_path_count"] = 5

    result = MODULE.verify_published_bundle(current, vault_root=vault, registry_path=registry_path)

    assert result["gate_passed"] is False
    assert result["reasons"] == ["git_dirty_path_count_mismatch"]


def test_published_bundle_detects_locator_drift_even_with_identical_source_hash(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    vault = tmp_path / "vault"
    repo.mkdir()
    write_json(repo / "reviewer.json", {})
    write_json(vault / "notes.json", {})
    registry_path = repo / "registry.json"
    write_json(registry_path, fixture_registry())
    payload = MODULE.build_payload(repo_root=repo, vault_root=vault, registry_path=registry_path)
    MODULE.write_bundle(payload, vault_root=vault, registry_path=registry_path)
    current = deepcopy(payload)
    current["source_records"][0]["resolved_path"] = (tmp_path / "other" / "reviewer.json").as_posix()

    result = MODULE.verify_published_bundle(current, vault_root=vault, registry_path=registry_path)

    assert result["gate_passed"] is False
    assert result["reasons"] == ["canonical_source_hash_mismatch"]
