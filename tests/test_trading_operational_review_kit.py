import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "code" / "ops" / "BUILD_TRADING_OPERATIONAL_REVIEW_KIT.py"
VERIFIER = ROOT / "code" / "ops" / "VERIFY_TRADING_OPERATIONAL_REVIEW_RETURN.py"


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def configure(tmp_path: Path, monkeypatch):
    builder = load_module(BUILDER, "operational_review_builder")
    verifier = load_module(VERIFIER, "operational_review_verifier")
    root = tmp_path / "stack"
    policy = root / "config" / "review_policy.json"
    runtime = root / "config" / "runtime.json"
    source = root / "code" / "source.py"
    history = root / "out" / "ops" / "trading_production_slo_history.jsonl"
    slo = root / "out" / "ops" / "slo.json"
    recovery = root / "out" / "ops" / "recovery.json"
    prospective = root / "out" / "ops" / "prospective.json"
    output_root = root / "out" / "review"
    kit_receipt = root / "out" / "ops" / "kit_receipt.json"
    review_receipt = root / "out" / "ops" / "review_receipt.json"
    source.parent.mkdir(parents=True)
    source.write_text("SAFE = True\n", encoding="utf-8")
    write_json(runtime, {"mode": "paper", "paper_enabled": True, "allow_live_orders": False, "kill_switch": True})

    core = {
        "schema": "trading_production_slo_sample_v1",
        "observed_utc": "2026-08-20T00:00:00Z",
        "bucket_utc": "2026-08-20T00:00:00Z",
        "interval_seconds": 300,
        "healthy": True,
        "unsafe_claim_observed": False,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": "0" * 64,
    }
    sample_hash = verifier.sha256_value(core)
    terminal = __import__("hashlib").sha256(f"{'0' * 64}|{sample_hash}".encode("ascii")).hexdigest()
    row = {**core, "sample_sha256": sample_hash, "terminal_sha256": terminal}
    history.parent.mkdir(parents=True)
    history.write_text(json.dumps(row, sort_keys=True) + "\n", encoding="utf-8")
    write_json(
        slo,
        {
            "history_sealed": True,
            "production_history_gate_pass": True,
            "history": {"chain_valid": True, "terminal_sha256": terminal},
            "metrics": {"sample_count": 1, "healthy_sample_count": 1},
        },
    )
    write_json(
        prospective,
        {
            "schema": "trading_prospective_after_cost_alpha_receipt_v1",
            "generated_utc": "2026-08-20T00:00:00Z",
            "status": "BLOCKED_PROTOCOL_NOT_FROZEN",
            "protocol_id": "fixture_protocol_v1",
            "protocol_sha256": "1" * 64,
            "candidate_id": "fixture_candidate_v1",
            "configured_venue": "ALPACA_PAPER",
            "protocol_frozen": False,
            "evaluation_complete": False,
            "gate_pass": False,
            "after_cost": False,
            "prospective": False,
            "independent_evaluator_validation": {
                "status": "TRADING_EVALUATOR_ACCEPTANCE_FAIL_CLOSED",
                "gate_pass": False,
                "failed_checks": ["acceptance_receipt_hash_bound"],
            },
            "execution_authorized": False,
            "capital_movement_allowed": False,
        },
    )
    write_json(
        recovery,
        {
            "schema": "trading_recovery_window_readout_v1",
            "generated_utc": "2026-08-20T00:05:00Z",
            "status": "ACCUMULATING_CURRENT_HEALTHY_STREAK",
            "epoch_id": "fixture_epoch_v1",
            "history_terminal_sha256": terminal,
            "recovery_window": {
                "status": "ACCUMULATING_CURRENT_HEALTHY_STREAK",
                "visibility_only": True,
                "authoritative_history_gate_override": False,
                "metrics": {
                    "sample_count": 1,
                    "healthy_sample_count": 1,
                    "availability_pct": 100.0,
                    "observation_hours": 0.0,
                    "maximum_gap_seconds": 0.0,
                    "unsafe_claim_observation_count": 0,
                    "execution_authorized_observation_count": 0,
                },
                "paper_window_complete": False,
                "production_window_complete": False,
            },
            "authoritative_history_gate_override": False,
            "execution_authorized": False,
        },
    )
    required_true = [
        "independence_declared",
        "input_manifest_verified",
        "history_chain_verified",
        "paper_authority_verified",
        "monitor_recovery_reviewed",
        "security_review_examined",
        "incident_drill_examined",
        "prospective_protocol_examined",
        "prospective_evaluator_gate_examined",
        "no_alpha_claim_inferred_from_operational_review",
        "no_material_exceptions",
    ]
    write_json(
        policy,
        {
            "required_sources": ["code/source.py"],
            "required_receipts": [
                "out/ops/trading_production_slo_history.jsonl",
                "out/ops/slo.json",
                "out/ops/recovery.json",
                "out/ops/prospective.json",
            ],
            "required_true_attestations": required_true,
            "claim_boundary": "fixture boundary",
        },
    )

    monkeypatch.setattr(builder, "ROOT", root)
    monkeypatch.setattr(builder, "POLICY_FILE", policy)
    monkeypatch.setattr(builder, "RUNTIME_FILE", runtime)
    monkeypatch.setattr(builder, "SLO_FILE", slo)
    monkeypatch.setattr(builder, "RECOVERY_FILE", recovery)
    monkeypatch.setattr(builder, "PROSPECTIVE_ALPHA_FILE", prospective)
    monkeypatch.setattr(builder, "OUTPUT_ROOT", output_root)
    monkeypatch.setattr(builder, "RECEIPT_FILE", kit_receipt)
    monkeypatch.setattr(builder, "SOURCE_FILES", (source,))
    monkeypatch.setattr(verifier, "ROOT", root)
    monkeypatch.setattr(verifier, "POLICY_FILE", policy)
    monkeypatch.setattr(verifier, "SLO_FILE", slo)
    monkeypatch.setattr(verifier, "RECOVERY_FILE", recovery)
    monkeypatch.setattr(verifier, "PROSPECTIVE_ALPHA_FILE", prospective)
    monkeypatch.setattr(verifier, "KIT_RECEIPT_FILE", kit_receipt)
    monkeypatch.setattr(verifier, "OUTPUT_FILE", review_receipt)
    monkeypatch.setattr(verifier, "SOURCE_FILES", (source,))
    return builder, verifier, terminal, review_receipt


def test_review_kit_fails_closed_then_accepts_complete_hash_locked_return(tmp_path, monkeypatch):
    builder, verifier, terminal, review_receipt = configure(tmp_path, monkeypatch)
    receipt = builder.build_kit(kit_id="operational_review_fixture")
    kit = Path(receipt["kit_dir"])

    assert receipt["reviewable_for_production"] is True
    assert receipt["execution_authorized"] is False
    assert receipt["prospective_economic_gate"]["gate_pass"] is False
    assert receipt["prospective_economic_gate"]["independent_evaluator_validation"]["gate_pass"] is False
    context = json.loads((kit / "review_context.json").read_text(encoding="utf-8"))
    manifest = json.loads((kit / "input_manifest.json").read_text(encoding="utf-8"))
    assert context["prospective_economic_gate"]["protocol_id"] == "fixture_protocol_v1"
    assert context["prospective_economic_gate"]["execution_authorized"] is False
    assert context["recovery_window"]["sample_count"] == 1
    assert context["recovery_window"]["availability_pct"] == 100.0
    assert context["recovery_window"]["authoritative_history_gate_override"] is False
    assert context["recovery_window"]["execution_authorized"] is False
    assert receipt["reviewed_prospective_receipt_sha256"] == manifest["reviewed_prospective_receipt_sha256"]
    assert "does not establish alpha" in (kit / "README.md").read_text(encoding="utf-8")
    assert "visibility-only" in (kit / "README.md").read_text(encoding="utf-8")
    blank = verifier.verify_return(kit, output_file=review_receipt)
    assert blank["independent_review_pass"] is False

    attestation_path = kit / "reviewer_attestation.json"
    attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
    attestation.update(
        {
            "reviewer_name": "Independent Fixture Reviewer",
            "reviewer_organization": "Fixture Laboratory",
            "relationship_to_lumencore": "No financial or employment relationship",
            "conflicts_disclosed": [],
            "review_started_utc": "2026-08-20T01:00:00Z",
            "review_completed_utc": "2026-08-20T02:00:00Z",
            "reviewed_history_terminal_sha256": terminal,
            "reviewed_prospective_receipt_sha256": manifest["reviewed_prospective_receipt_sha256"],
            "reviewed_kit_manifest_terminal_sha256": manifest["terminal_chain_sha256"],
            "signature": "Independent Fixture Reviewer",
            "signature_date": "2026-08-20",
        }
    )
    for key in json.loads((verifier.POLICY_FILE).read_text(encoding="utf-8"))["required_true_attestations"]:
        attestation[key] = True
    write_json(attestation_path, attestation)

    verified = verifier.verify_return(kit, output_file=review_receipt)
    assert verified["independent_review_pass"] is True
    assert verified["reviewed_history_terminal_sha256"] == terminal
    assert verified["checks"]["current_prospective_receipt_matches_reviewed_snapshot"] is True
    assert verified["checks"]["prospective_snapshot_preserves_no_execution_authority"] is True
    assert verified["checks"]["recovery_snapshot_matches_reviewed_history_terminal"] is True
    assert verified["checks"]["recovery_snapshot_preserves_visibility_only_authority"] is True
    assert verified["checks"]["required_source_snapshots_current"] is True
    assert verified["execution_authorized"] is False
    assert "Independent Fixture Reviewer" not in json.dumps(verified)

    source_path = builder.ROOT / "code" / "source.py"
    source_original = source_path.read_text(encoding="utf-8")
    source_path.write_text("SAFE = False\n", encoding="utf-8")
    source_stale = verifier.verify_return(kit, output_file=review_receipt)
    assert source_stale["independent_review_pass"] is False
    assert source_stale["checks"]["required_source_snapshots_current"] is False
    assert source_stale["required_source_errors"] == ["current_source_drift:code/source.py"]
    source_path.write_text(source_original, encoding="utf-8")

    prospective_original = builder.PROSPECTIVE_ALPHA_FILE.read_text(encoding="utf-8")
    prospective_changed = json.loads(prospective_original)
    prospective_changed["status"] = "CHANGED_DURING_REVIEW"
    write_json(builder.PROSPECTIVE_ALPHA_FILE, prospective_changed)
    stale = verifier.verify_return(kit, output_file=review_receipt)
    assert stale["independent_review_pass"] is False
    assert stale["checks"]["current_prospective_receipt_matches_reviewed_snapshot"] is False
    builder.PROSPECTIVE_ALPHA_FILE.write_text(prospective_original, encoding="utf-8")

    (kit / "snapshot" / "code" / "source.py").write_text("TAMPERED = True\n", encoding="utf-8")
    tampered = verifier.verify_return(kit, output_file=review_receipt)
    assert tampered["independent_review_pass"] is False
    assert tampered["checks"]["manifest_valid"] is False

    forged_manifest = builder.manifest_for(kit)
    forged_manifest.update(
        {
            "kit_id": manifest["kit_id"],
            "reviewable_for_production": True,
            "reviewed_history_terminal_sha256": terminal,
            "mutable_reviewer_files": ["reviewer_attestation.json"],
        }
    )
    write_json(kit / "input_manifest.json", forged_manifest)
    forged = verifier.verify_return(kit, output_file=review_receipt)
    assert forged["checks"]["manifest_valid"] is True
    assert forged["checks"]["manifest_terminal_matches_authoritative_receipt"] is False
    assert forged["independent_review_pass"] is False


def test_preliminary_history_cannot_produce_passing_review(tmp_path, monkeypatch):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    slo = json.loads(builder.SLO_FILE.read_text(encoding="utf-8"))
    slo["history_sealed"] = False
    slo["production_history_gate_pass"] = False
    write_json(builder.SLO_FILE, slo)

    blocked = builder.build_kit(kit_id="blocked_fixture")
    assert blocked["kit_built"] is False
    preliminary = builder.build_kit(kit_id="preliminary_fixture", allow_preliminary=True)
    result = verifier.verify_return(Path(preliminary["kit_dir"]), output_file=review_receipt)
    assert preliminary["reviewable_for_production"] is False
    assert result["independent_review_pass"] is False
    assert result["checks"]["kit_is_production_reviewable"] is False


def test_stale_recovery_terminal_cannot_produce_production_reviewable_kit(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    recovery = json.loads(builder.RECOVERY_FILE.read_text(encoding="utf-8"))
    recovery["history_terminal_sha256"] = "f" * 64
    write_json(builder.RECOVERY_FILE, recovery)

    blocked = builder.build_kit(kit_id="stale_recovery_blocked")
    preliminary = builder.build_kit(
        kit_id="stale_recovery_preliminary",
        allow_preliminary=True,
    )

    assert blocked["kit_built"] is False
    assert preliminary["reviewable_for_production"] is False
    assert preliminary["recovery_window"]["history_terminal_matches_authoritative_slo"] is False
    assert preliminary["recovery_window"]["authoritative_history_gate_override"] is False


def test_epoch_review_kit_carries_and_verifies_predecessor_anchor(tmp_path, monkeypatch):
    builder, verifier, prior_terminal, review_receipt = configure(tmp_path, monkeypatch)
    root = builder.ROOT
    prior_path = root / "out" / "ops" / "trading_production_slo_history.jsonl"
    active_relative = Path("out/ops/trading_production_slo_epochs/provider_gate_v1/history.jsonl")
    active_path = root / active_relative
    active_core = {
        "schema": "trading_production_slo_sample_v1",
        "epoch_id": "provider_gate_v1",
        "observed_utc": "2026-08-22T23:45:00Z",
        "bucket_utc": "2026-08-22T23:45:00Z",
        "interval_seconds": 300,
        "healthy": True,
        "unsafe_claim_observed": False,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": prior_terminal,
    }
    sample_hash = verifier.sha256_value(active_core)
    active_terminal = __import__("hashlib").sha256(
        f"{prior_terminal}|{sample_hash}".encode("ascii")
    ).hexdigest()
    active_path.parent.mkdir(parents=True)
    active_path.write_text(
        json.dumps({**active_core, "sample_sha256": sample_hash, "terminal_sha256": active_terminal}) + "\n",
        encoding="utf-8",
    )
    slo = json.loads(builder.SLO_FILE.read_text(encoding="utf-8"))
    slo["history"]["terminal_sha256"] = active_terminal
    slo["metrics"] = {"sample_count": 1, "healthy_sample_count": 1}
    slo["epoch"] = {
        "schema": "trading_production_slo_epoch_v1",
        "epoch_id": "provider_gate_v1",
        "status": "ACTIVE",
        "valid": True,
        "started_utc": "2026-08-22T23:45:00Z",
        "active_history_path": active_relative.as_posix(),
        "genesis_previous_terminal_sha256": prior_terminal,
        "prior_history": {
            "path": "out/ops/trading_production_slo_history.jsonl",
            "file_sha256": verifier.sha256_file(prior_path),
            "sample_count": 1,
            "terminal_sha256": prior_terminal,
            "chain_valid": True,
        },
    }
    write_json(builder.SLO_FILE, slo)
    recovery = json.loads(builder.RECOVERY_FILE.read_text(encoding="utf-8"))
    recovery["history_terminal_sha256"] = active_terminal
    recovery["recovery_window"]["metrics"]["sample_count"] = 1
    recovery["recovery_window"]["metrics"]["healthy_sample_count"] = 1
    write_json(builder.RECOVERY_FILE, recovery)

    receipt = builder.build_kit(kit_id="epoch_fixture")
    result = verifier.verify_return(Path(receipt["kit_dir"]), output_file=review_receipt)

    assert receipt["active_history_path"] == active_relative.as_posix()
    assert receipt["genesis_previous_terminal_sha256"] == prior_terminal
    assert result["checks"]["history_chain_valid"] is True
    assert result["checks"]["history_terminal_matches_manifest"] is True
    assert result["checks"]["prior_history_chain_valid"] is True
    assert result["checks"]["prior_history_file_hash_matches"] is True
    assert result["checks"]["prior_history_anchor_matches"] is True


def add_protocol_fixture(builder):
    qualification = "docs/receipts/qualification.json"
    candidate = "config/candidate.json"
    protocol = "config/protocol.json"
    write_json(builder.ROOT / qualification, {"historical_only": True})
    write_json(builder.ROOT / candidate, {
        "candidate_scope": {"provider_aligned_market_data_adapter": {
            "qualification_receipt_path": qualification,
            "qualification_receipt_sha256": builder.sha256_file(builder.ROOT / qualification),
        }},
    })
    write_json(builder.ROOT / protocol, {"candidate": {
        "parameter_manifest_path": candidate,
        "parameter_manifest_sha256": builder.sha256_file(builder.ROOT / candidate),
        "source_hashes": {"code/source.py": builder.sha256_file(builder.ROOT / "code/source.py")},
    }})
    policy = builder.load_object(builder.POLICY_FILE)
    policy["prospective_protocol_path"] = protocol
    policy["required_sources"].extend([protocol, candidate, qualification])
    write_json(builder.POLICY_FILE, policy)
    return protocol, candidate, qualification


def test_kit_includes_bound_sources_and_rejects_return_after_qualification_drift(tmp_path, monkeypatch):
    import subprocess
    import sys

    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    _, _, qualification = add_protocol_fixture(builder)
    result = builder.build_kit(kit_id="bound_sources")
    kit = Path(result["kit_dir"])
    context = builder.load_object(kit / "review_context.json")
    assert len(context["verified_protocol_source_hashes"]) == 3
    for path, digest in context["verified_protocol_source_hashes"].items():
        assert builder.sha256_file(kit / "snapshot" / path) == digest
    completed = subprocess.run([sys.executable, str(kit / "VERIFY_INPUTS.py")], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stdout
    write_json(builder.ROOT / qualification, {"historical_only": False})
    returned = verifier.verify_return(kit, output_file=review_receipt)
    assert returned["checks"]["required_source_snapshots_current"] is False
    assert f"current_source_drift:{qualification}" in returned["required_source_errors"]


@pytest.mark.parametrize("failure", ["missing", "hash", "unapproved", "traversal", "empty", "qualification_binding"])
def test_bad_protocol_sources_fail_before_kit_creation(tmp_path, monkeypatch, failure):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    protocol_path, candidate, qualification = add_protocol_fixture(builder)
    protocol = builder.load_object(builder.ROOT / protocol_path)
    if failure == "missing":
        (builder.ROOT / qualification).unlink()
    elif failure == "hash":
        write_json(builder.ROOT / qualification, {"changed": True})
    elif failure == "unapproved":
        policy = builder.load_object(builder.POLICY_FILE)
        policy["required_sources"].remove(qualification)
        write_json(builder.POLICY_FILE, policy)
    elif failure == "traversal":
        protocol["candidate"]["source_hashes"] = {"../private.json": "f" * 64}
        write_json(builder.ROOT / protocol_path, protocol)
    elif failure == "empty":
        write_json(builder.ROOT / protocol_path, {})
    else:
        write_json(builder.ROOT / candidate, {"candidate_scope": {}})
        protocol["candidate"]["parameter_manifest_sha256"] = builder.sha256_file(builder.ROOT / candidate)
        write_json(builder.ROOT / protocol_path, protocol)
    with pytest.raises((ValueError, FileNotFoundError)):
        builder.build_kit(kit_id="invalid_sources")
    assert not (builder.OUTPUT_ROOT / "invalid_sources").exists()
    assert not builder.RECEIPT_FILE.exists()


def test_copy_time_source_change_cannot_publish_kit(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    add_protocol_fixture(builder)
    original_copy = builder.shutil.copy2

    def changed_copy(source, target):
        result = original_copy(source, target)
        if source.name == "source.py":
            target.write_text("CHANGED = True\n", encoding="utf-8")
        return result

    monkeypatch.setattr(builder.shutil, "copy2", changed_copy)
    with pytest.raises(ValueError, match="hash mismatch"):
        builder.build_kit(kit_id="copy_changed")
    assert not builder.RECEIPT_FILE.exists()
    assert not (builder.OUTPUT_ROOT / "copy_changed.zip").exists()


def test_prospective_context_and_attestation_use_copied_receipt(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    original_sanitize = builder.sanitized_receipt
    expected_hash = builder.sha256_file(builder.PROSPECTIVE_ALPHA_FILE)

    def changed_live_receipt(relative, source):
        result = original_sanitize(relative, source)
        if source == builder.PROSPECTIVE_ALPHA_FILE:
            write_json(source, {"status": "CHANGED_AFTER_COPY"})
        return result

    monkeypatch.setattr(builder, "sanitized_receipt", changed_live_receipt)
    result = builder.build_kit(kit_id="consistent_receipt")
    assert result["reviewed_prospective_receipt_sha256"] == expected_hash
    assert result["prospective_economic_gate"]["status"] == "BLOCKED_PROTOCOL_NOT_FROZEN"


@pytest.mark.parametrize("changed_input", ["slo", "recovery", "runtime", "policy", "history"])
def test_changed_decision_input_cannot_leave_a_ready_review_receipt(tmp_path, monkeypatch, changed_input):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    original = builder.sanitized_receipt
    paths = {
        "slo": builder.SLO_FILE, "recovery": builder.RECOVERY_FILE,
        "runtime": builder.RUNTIME_FILE, "policy": builder.POLICY_FILE,
        "history": builder.ROOT / "out/ops/trading_production_slo_history.jsonl",
    }
    changed = False

    def changing_receipt(relative, source):
        nonlocal changed
        if not changed:
            changed = True
            victim = paths[changed_input]
            if changed_input == "history":
                victim.write_text(victim.read_text(encoding="utf-8") + '{"invalid": true}\n', encoding="utf-8")
            else:
                payload = builder.load_object(victim)
                payload["changed_during_capture"] = True
                if changed_input == "slo": payload["production_history_gate_pass"] = False
                if changed_input == "runtime": payload["allow_live_orders"] = True
                write_json(victim, payload)
        return original(relative, source)

    write_json(builder.RECEIPT_FILE, {
        "status": "READY_FOR_INDEPENDENT_REVIEW", "kit_built": True,
        "reviewable_for_production": True, "kit_zip": "previous.zip",
    })
    monkeypatch.setattr(builder, "sanitized_receipt", changing_receipt)
    with pytest.raises(ValueError, match="snapshot consistency"):
        builder.build_kit(kit_id="decision_race", allow_preliminary=True)
    result = builder.load_object(builder.RECEIPT_FILE)
    assert result["status"] == "BLOCKED_INPUT_SNAPSHOT_INCONSISTENT"
    assert result["kit_built"] is False
    assert result["reviewable_for_production"] is False
    assert result["execution_authorized"] is False
    assert "kit_zip" not in result
    assert not (builder.OUTPUT_ROOT / "decision_race.zip").exists()


def test_review_source_hashes_describe_copied_bytes_not_later_live_source(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    source = builder.SOURCE_FILES[0]
    expected = builder.sha256_file(source)
    original = builder.shutil.copy2

    def changing_live_source(src, target):
        result = original(src, target)
        if src == source:
            src.write_text("NEWER_SOURCE = True\n", encoding="utf-8")
        return result

    monkeypatch.setattr(builder.shutil, "copy2", changing_live_source)
    result = builder.build_kit(kit_id="source_snapshot")
    relative = source.relative_to(builder.ROOT).as_posix()
    assert result["source_hashes"][relative] == expected
    assert builder.sha256_file(Path(result["kit_dir"]) / "snapshot" / relative) == expected
    assert builder.sha256_file(source) != expected


@pytest.mark.parametrize("failure", ["missing_policy", "invalid_slo", "ambiguous_runtime"])
def test_failed_initial_capture_clears_previous_success(tmp_path, monkeypatch, failure):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    write_json(builder.RECEIPT_FILE, {"status": "READY_FOR_INDEPENDENT_REVIEW", "kit_zip": "previous.zip"})
    if failure == "missing_policy": builder.POLICY_FILE.unlink()
    elif failure == "invalid_slo": builder.SLO_FILE.write_text("{invalid", encoding="utf-8")
    else: builder.RUNTIME_FILE.write_text('{"mode":"live","mode":"paper"}', encoding="utf-8")
    with pytest.raises(ValueError, match="input capture failed"):
        builder.build_kit(kit_id="bad_capture", allow_preliminary=True)
    result = builder.load_object(builder.RECEIPT_FILE)
    assert result["status"] == "BLOCKED_INPUT_CAPTURE_INVALID"
    assert result["kit_built"] is False
    assert result["reviewable_for_production"] is False
    assert "kit_zip" not in result
    assert not (builder.OUTPUT_ROOT / "bad_capture").exists()


def test_captured_runtime_projection_hash_is_bound_without_exposing_extra_fields(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    runtime = builder.load_object(builder.RUNTIME_FILE)
    runtime["private_fixture_field"] = "PRIVATE_RUNTIME_BODY_NOT_FOR_EXPORT"
    write_json(builder.RUNTIME_FILE, runtime)
    expected = builder.sha256_file(builder.RUNTIME_FILE)
    result = builder.build_kit(kit_id="runtime_capture")
    context = builder.load_object(Path(result["kit_dir"]) / "review_context.json")
    assert context["runtime_authority"]["runtime_file_sha256"] == expected
    assert context["input_snapshot_consistency"]["passed"] is True
    assert context["input_snapshot_consistency"]["history_chain_verified"] is True
    assert context["input_snapshot_consistency"]["history_rows"] == 1
    assert "PRIVATE_RUNTIME_BODY_NOT_FOR_EXPORT" not in json.dumps(context)
    import zipfile
    with zipfile.ZipFile(result["kit_zip"]) as archive:
        assert all(b"PRIVATE_RUNTIME_BODY_NOT_FOR_EXPORT" not in archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("failure", ["duplicate_history_member", "wrong_row_count", "wrong_terminal"])
def test_review_build_verifies_actual_history_not_only_slo_flags(tmp_path, monkeypatch, failure):
    builder, verifier, _, _ = configure(tmp_path, monkeypatch)
    history = builder.ROOT / "out/ops/trading_production_slo_history.jsonl"
    if failure == "duplicate_history_member":
        text = history.read_text(encoding="utf-8")
        history.write_text(text.replace('"healthy": true', '"healthy": false, "healthy": true'), encoding="utf-8")
        assert verifier.verify_history(history)[0] is False
    else:
        slo = builder.load_object(builder.SLO_FILE)
        if failure == "wrong_row_count": slo["metrics"]["sample_count"] = 2
        else:
            slo["history"]["terminal_sha256"] = "f" * 64
            recovery = builder.load_object(builder.RECOVERY_FILE)
            recovery["history_terminal_sha256"] = "f" * 64
            write_json(builder.RECOVERY_FILE, recovery)
        write_json(builder.SLO_FILE, slo)
    with pytest.raises(ValueError, match="snapshot consistency"):
        builder.build_kit(kit_id="invalid_history", allow_preliminary=True)
    result = builder.load_object(builder.RECEIPT_FILE)
    assert result["status"] == "BLOCKED_INPUT_SNAPSHOT_INCONSISTENT"
    assert result["failed_checks"] == ["history_snapshot_unbound"]
    assert not (builder.OUTPUT_ROOT / "invalid_history.zip").exists()


def rewrite_fixture_history(verifier, path, cores):
    previous = verifier.ZERO_HASH
    rows = []
    for core in cores:
        core = {key: value for key, value in core.items()
                if key not in {"sample_sha256", "terminal_sha256"}}
        core["previous_terminal_sha256"] = previous
        sample_hash = verifier.sha256_value(core)
        terminal = __import__("hashlib").sha256(f"{previous}|{sample_hash}".encode("ascii")).hexdigest()
        rows.append({**core, "sample_sha256": sample_hash, "terminal_sha256": terminal})
        previous = terminal
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return previous


@pytest.mark.parametrize("failure", [
    "schema", "health_string", "unsafe_integer", "authority_null", "interval_bool",
    "interval_zero", "interval_large", "naive_time", "invalid_time", "offset_overflow",
    "misaligned_bucket", "duplicate_bucket", "reverse_time", "nan", "infinity",
    "before_epoch", "wrong_epoch", "missing_epoch_start", "invalid_epoch_start",
])
def test_hash_valid_invalid_history_cannot_become_reviewable(tmp_path, monkeypatch, failure):
    builder, verifier, _, _ = configure(tmp_path, monkeypatch)
    history = builder.ROOT / "out/ops/trading_production_slo_history.jsonl"
    row = json.loads(history.read_text(encoding="utf-8"))
    changes = {
        "schema": ("schema", "other"), "health_string": ("healthy", "false"),
        "unsafe_integer": ("unsafe_claim_observed", 0),
        "authority_null": ("execution_authorized_observed", None),
        "interval_bool": ("interval_seconds", True), "interval_zero": ("interval_seconds", 0),
        "interval_large": ("interval_seconds", 86401),
        "naive_time": ("observed_utc", "2026-08-20T00:00:00"),
        "invalid_time": ("observed_utc", "not-a-timestamp"),
        "offset_overflow": ("observed_utc", "0001-01-01T00:00:00+23:00"),
        "misaligned_bucket": ("bucket_utc", "2026-08-20T00:00:01Z"),
        "nan": ("extra", float("nan")), "infinity": ("extra", float("inf")),
    }
    if failure in changes:
        key, value = changes[failure]
        row[key] = value
    rows = [row]
    if failure in {"duplicate_bucket", "reverse_time"}:
        other = dict(row)
        if failure == "reverse_time":
            other.update(observed_utc="2026-08-19T23:55:00Z", bucket_utc="2026-08-19T23:55:00Z")
        rows.append(other)
    slo = builder.load_object(builder.SLO_FILE)
    if failure in {"before_epoch", "wrong_epoch", "missing_epoch_start", "invalid_epoch_start"}:
        row["epoch_id"] = "fixture"
        slo["epoch"] = {
            "schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture",
            "valid": True, "started_utc": "2026-08-20T00:00:00Z",
            "active_history_path": history.relative_to(builder.ROOT).as_posix(),
            "genesis_previous_terminal_sha256": verifier.ZERO_HASH,
        }
        if failure == "before_epoch":
            slo["epoch"]["started_utc"] = "2026-08-20T00:00:04.485012Z"
        elif failure == "wrong_epoch":
            row["epoch_id"] = "unrelated_epoch"
        elif failure == "missing_epoch_start":
            del slo["epoch"]["started_utc"]
        else:
            slo["epoch"]["started_utc"] = "not-a-timestamp"
    terminal = rewrite_fixture_history(verifier, history, rows)
    slo["history"]["terminal_sha256"] = terminal
    slo["metrics"]["sample_count"] = len(rows)
    write_json(builder.SLO_FILE, slo)
    recovery = builder.load_object(builder.RECOVERY_FILE)
    recovery["history_terminal_sha256"] = terminal
    write_json(builder.RECOVERY_FILE, recovery)
    with pytest.raises(ValueError, match="snapshot consistency"):
        builder.build_kit(kit_id="invalid_admission", allow_preliminary=True)
    result = builder.load_object(builder.RECEIPT_FILE)
    assert result["reviewable_for_production"] is False
    assert result["kit_built"] is False
    assert not (builder.OUTPUT_ROOT / "invalid_admission.zip").exists()


@pytest.mark.parametrize("raw", [b'{"x": NaN}', b'{"x": Infinity}', b'{"x": -Infinity}', b'{"x": 1e9999}'])
def test_review_contract_rejects_nonfinite_json(tmp_path, raw):
    contract = load_module(VERIFIER.with_name("VERIFY_TRADING_REVIEW_INPUTS.py"), "finite_review_contract")
    path = tmp_path / "input.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        contract.load_object(path)


@pytest.mark.parametrize("failure", ["health_string", "before_epoch", "missing_epoch"])
def test_return_checks_admission_despite_a_consistent_manifest(tmp_path, monkeypatch, failure):
    builder, verifier, _, output = configure(tmp_path, monkeypatch)
    receipt = builder.build_kit(kit_id="return_admission")
    kit = Path(receipt["kit_dir"])
    history = kit / "snapshot/out/ops/trading_production_slo_history.jsonl"
    row = json.loads(history.read_text(encoding="utf-8"))
    context = builder.load_object(kit / "review_context.json")
    if failure == "health_string":
        row["healthy"] = "false"
    elif failure == "before_epoch":
        row["epoch_id"] = "fixture"
        context["epoch"] = {
            "schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture",
            "valid": True, "started_utc": "2026-08-20T00:00:04.485012Z",
            "genesis_previous_terminal_sha256": verifier.ZERO_HASH,
        }
    else:
        epoch_relative = "config/trading_production_slo_epoch_v1.json"
        write_json(builder.ROOT / epoch_relative, {"schema": "fixture_not_an_epoch"})
        write_json(kit / "snapshot" / epoch_relative, {"schema": "fixture_not_an_epoch"})
        policy = builder.load_object(builder.POLICY_FILE)
        policy["required_sources"].append(epoch_relative)
        write_json(builder.POLICY_FILE, policy)
    terminal = rewrite_fixture_history(verifier, history, [row])
    write_json(kit / "review_context.json", context)
    manifest = builder.load_object(kit / "input_manifest.json")
    manifest.update(builder.manifest_for(kit))
    manifest["reviewed_history_terminal_sha256"] = terminal
    write_json(kit / "input_manifest.json", manifest)
    result = verifier.verify_return(kit, output_file=output)
    assert result["checks"]["manifest_valid"] is True
    assert result["checks"]["history_chain_valid"] is False
    assert result["independent_review_pass"] is False
    assert result["execution_authorized"] is False


@pytest.mark.parametrize("failure", ["missing", "utf8", "array", "line_limit", "total_limit", "deep"])
def test_history_capture_is_bounded_and_returns_failures(tmp_path, monkeypatch, failure):
    builder, verifier, _, _ = configure(tmp_path, monkeypatch)
    history = builder.ROOT / "out/ops/trading_production_slo_history.jsonl"
    original = history.read_bytes()
    if failure == "missing":
        history.unlink()
    elif failure == "utf8":
        history.write_bytes(b"\xff\n")
    elif failure == "array":
        history.write_text("[]\n", encoding="utf-8")
    elif failure == "line_limit":
        monkeypatch.setattr(verifier.INPUT_CONTRACT, "MAX_OBJECT_BYTES", 64)
    elif failure == "total_limit":
        monkeypatch.setattr(verifier.INPUT_CONTRACT, "MAX_HISTORY_BYTES", len(original) - 1)
    else:
        history.write_text("[" * 3000 + "]" * 3000 + "\n", encoding="utf-8")
    result = verifier.verify_history(history)
    assert result[0] is False
    assert 1 <= len(result[3]) <= 20


def test_review_object_capture_limit_is_enforced(tmp_path, monkeypatch):
    contract = load_module(VERIFIER.with_name("VERIFY_TRADING_REVIEW_INPUTS.py"), "bounded_review_contract")
    monkeypatch.setattr(contract, "MAX_OBJECT_BYTES", 16)
    path = tmp_path / "input.json"
    path.write_text(json.dumps({"data": "x" * 100}), encoding="utf-8")
    with pytest.raises(ValueError, match="capture limit"):
        contract.load_object(path)


def test_admission_accepts_offset_times_and_retains_negative_observations(tmp_path, monkeypatch):
    builder, verifier, _, _ = configure(tmp_path, monkeypatch)
    history = builder.ROOT / "out/ops/trading_production_slo_history.jsonl"
    row = json.loads(history.read_text(encoding="utf-8"))
    row.update(epoch_id="fixture", observed_utc="2026-08-19T19:00:00-05:00",
               healthy=False, unsafe_claim_observed=True, execution_authorized_observed=False)
    terminal = rewrite_fixture_history(verifier, history, [row])
    epoch = {"schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture", "valid": True,
             "started_utc": "2026-08-20T00:00:00Z", "genesis_previous_terminal_sha256": verifier.ZERO_HASH}
    before = history.read_bytes()
    result = verifier.verify_history(history, epoch=epoch, require_epoch=True)
    assert result[:3] == (True, terminal, 1)
    assert result[3] == []
    assert history.read_bytes() == before


@pytest.mark.parametrize("failure", [None, "start", "epoch_id", "config_hash", "prior_count", "prior_bool", "missing_prior_field"])
def test_declared_epoch_must_match_snapshot_config(tmp_path, monkeypatch, failure):
    builder, verifier, _, _ = configure(tmp_path, monkeypatch)
    epoch_relative = "config/trading_production_slo_epoch_v1.json"
    config = {
        "schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture",
        "started_utc": "2026-08-20T00:00:00Z",
        "active_history_path": "out/ops/trading_production_slo_history.jsonl",
        "genesis_previous_terminal_sha256": verifier.ZERO_HASH,
        "prior_history_path": "out/ops/empty_predecessor.jsonl",
        "prior_history_file_sha256": "a" * 64,
        "prior_history_sample_count": 0,
        "prior_history_terminal_sha256": verifier.ZERO_HASH,
    }
    write_json(builder.ROOT / epoch_relative, config)
    epoch = {**config, "valid": True, "config_sha256": verifier.sha256_file(builder.ROOT / epoch_relative),
             "prior_history": {"path": config["prior_history_path"], "file_sha256": "a" * 64,
                               "sample_count": 0, "terminal_sha256": verifier.ZERO_HASH}}
    if failure == "start":
        epoch["started_utc"] = "2026-08-19T23:59:00Z"
    elif failure == "epoch_id":
        epoch["epoch_id"] = "other"
    elif failure == "config_hash":
        epoch["config_sha256"] = "b" * 64
    elif failure == "prior_count":
        epoch["prior_history"]["sample_count"] = 1
    elif failure == "prior_bool":
        epoch["prior_history"]["sample_count"] = False
    elif failure == "missing_prior_field":
        del epoch["prior_history"]["terminal_sha256"]
    assert verifier.INPUT_CONTRACT.verify_epoch_binding(builder.ROOT, epoch) is (failure is None)
    if failure is None:
        return
    history = builder.ROOT / config["active_history_path"]
    row = json.loads(history.read_text(encoding="utf-8"))
    row["epoch_id"] = epoch["epoch_id"]
    terminal = rewrite_fixture_history(verifier, history, [row])
    policy = builder.load_object(builder.POLICY_FILE)
    policy["required_sources"].append(epoch_relative)
    write_json(builder.POLICY_FILE, policy)
    slo = builder.load_object(builder.SLO_FILE)
    slo["epoch"] = epoch
    slo["history"]["terminal_sha256"] = terminal
    write_json(builder.SLO_FILE, slo)
    recovery = builder.load_object(builder.RECOVERY_FILE)
    recovery["history_terminal_sha256"] = terminal
    write_json(builder.RECOVERY_FILE, recovery)
    with pytest.raises(ValueError, match="epoch_snapshot_unbound"):
        builder.build_kit(kit_id="unbound_epoch", allow_preliminary=True)
    assert builder.load_object(builder.RECEIPT_FILE)["kit_built"] is False


def test_standalone_rejects_empty_manifest(tmp_path, monkeypatch):
    import subprocess
    import sys

    builder, _, _, _ = configure(tmp_path, monkeypatch)
    kit = tmp_path / "empty_kit"
    kit.mkdir()
    (kit / "VERIFY_INPUTS.py").write_text(builder.input_verifier_script(), encoding="utf-8")
    write_json(kit / "input_manifest.json", {
        "schema": "trading_operational_review_manifest_v1",
        "entries": [], "entry_count": 0, "terminal_chain_sha256": "0" * 64,
    })
    completed = subprocess.run([sys.executable, str(kit / "VERIFY_INPUTS.py")], capture_output=True, text=True)
    assert completed.returncode == 1, completed.stdout
    assert json.loads(completed.stdout)["status"] == "FAIL"


@pytest.mark.parametrize("failure", [
    "empty", "not_list", "bad_entry", "duplicate", "case_alias", "count_string",
    "count_bool", "size_bool", "hash_invalid", "schema", "traversal", "absolute",
    "drive_relative", "backslash", "dot_alias", "ads", "reserved", "missing",
    "omitted_context", "extra_file", "nested_mutable_name",
])
def test_both_input_checkers_reject_malformed_or_incomplete_package(tmp_path, monkeypatch, failure):
    import subprocess
    import sys

    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    kit = Path(builder.build_kit(kit_id="bad_manifest")["kit_dir"])
    manifest = builder.load_object(kit / "input_manifest.json")
    entry = manifest["entries"][0]
    bad_paths = {
        "traversal": "../private.json", "absolute": "/private.json",
        "drive_relative": "C:private.json", "backslash": "snapshot\\code\\source.py",
        "dot_alias": "./README.md", "ads": "README.md:private", "reserved": "CON",
    }
    if failure == "empty":
        manifest.update(entries=[], entry_count=0, terminal_chain_sha256="0" * 64)
    elif failure == "not_list":
        manifest["entries"] = {"path": "README.md"}
    elif failure == "bad_entry":
        manifest["entries"][0] = None
    elif failure in {"duplicate", "case_alias"}:
        manifest["entries"].append({**entry, "path": entry["path"].upper() if failure == "case_alias" else entry["path"]})
        manifest["entry_count"] += 1
    elif failure == "count_string":
        manifest["entry_count"] = str(manifest["entry_count"])
    elif failure == "count_bool":
        manifest["entry_count"] = True
    elif failure == "size_bool":
        entry["bytes"] = True
    elif failure == "hash_invalid":
        entry["sha256"] = "z" * 64
    elif failure == "schema":
        manifest["schema"] = "unrelated_schema"
    elif failure in bad_paths:
        entry["path"] = bad_paths[failure]
    elif failure == "missing":
        (kit / entry["path"]).unlink()
    elif failure == "omitted_context":
        manifest["entries"] = [e for e in manifest["entries"] if e["path"] != "review_context.json"]
        manifest["entry_count"] -= 1
    else:
        extra = kit / ("snapshot/reviewer_attestation.json" if failure == "nested_mutable_name" else "extra.txt")
        extra.write_text("Unlisted evidence\n", encoding="utf-8")
    write_json(kit / "input_manifest.json", manifest)
    direct = verifier.verify_manifest(kit, manifest)
    assert direct[0] is False
    completed = subprocess.run([sys.executable, str(kit / "VERIFY_INPUTS.py")], capture_output=True, text=True)
    assert completed.returncode == 1, completed.stdout + completed.stderr
    portable = json.loads(completed.stdout)
    assert portable["errors"] == direct[2]
    write_json(review_receipt, {"status": "PASS", "independent_review_pass": True})
    returned = verifier.verify_return(kit, output_file=review_receipt)
    assert returned["status"] == "FAIL"
    assert returned["execution_authorized"] is False
    assert builder.load_object(review_receipt)["independent_review_pass"] is False


@pytest.mark.parametrize("target", ["input_manifest.json", "review_context.json", "reviewer_attestation.json"])
def test_duplicate_json_members_cannot_retain_old_passing_return(tmp_path, monkeypatch, target):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    kit = Path(builder.build_kit(kit_id="duplicate_json")["kit_dir"])
    path = kit / target
    original = path.read_text(encoding="utf-8")
    path.write_text('{"duplicate": false, "duplicate": true,' + original[1:], encoding="utf-8")
    write_json(review_receipt, {"status": "PASS", "independent_review_pass": True})
    returned = verifier.verify_return(kit, output_file=review_receipt)
    assert returned["status"] == "FAIL"
    assert builder.load_object(review_receipt)["independent_review_pass"] is False


def test_required_snapshot_cannot_be_omitted_even_in_self_consistent_manifest(tmp_path, monkeypatch):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    kit = Path(builder.build_kit(kit_id="missing_receipt")["kit_dir"])
    original = builder.load_object(kit / "input_manifest.json")
    (kit / "snapshot" / "out" / "ops" / "slo.json").unlink()
    manifest = {**original, **builder.manifest_for(kit)}
    write_json(kit / "input_manifest.json", manifest)
    assert verifier.verify_manifest(kit, manifest)[0] is True
    returned = verifier.verify_return(kit, output_file=review_receipt)
    assert returned["status"] == "FAIL"
    assert "required_path_not_bound:snapshot/out/ops/slo.json" in returned["manifest_errors"]


@pytest.mark.parametrize("target", ["source_file", "snapshot_directory"])
def test_redirected_package_rejected_without_reading_target(tmp_path, monkeypatch, target):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    kit = Path(builder.build_kit(kit_id="redirected")["kit_dir"])
    external = tmp_path / "private"
    external.mkdir()
    (external / "source.py").write_text("SAFE = True\n", encoding="utf-8")
    source = kit / "snapshot" / "code" / "source.py"
    source.unlink()
    link = source
    destination = external / "source.py"
    if target == "snapshot_directory":
        link = source.parent
        link.rmdir()
        destination = external
    try:
        link.symlink_to(destination, target_is_directory=target == "snapshot_directory")
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc.winerror}")
    original_hash = verifier.INPUT_CONTRACT.sha256_file

    def guarded_hash(path):
        assert not path.resolve().is_relative_to(external), "read escaped package"
        return original_hash(path)

    monkeypatch.setattr(verifier.INPUT_CONTRACT, "sha256_file", guarded_hash)
    result = verifier.verify_return(kit, output_file=review_receipt)
    assert result["status"] == "FAIL"
    assert "unsafe_manifest_path" in result["manifest_errors"]


@pytest.mark.parametrize("history_path", ["C:private.json", "../private.json", "review_context.json"])
def test_history_metadata_cannot_redirect_to_unbound_path(tmp_path, monkeypatch, history_path):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    kit = Path(builder.build_kit(kit_id="bad_history_path")["kit_dir"])
    manifest = builder.load_object(kit / "input_manifest.json")
    manifest["active_history_path"] = history_path
    write_json(kit / "input_manifest.json", manifest)
    assert verifier.verify_manifest(kit, manifest)[0] is True
    result = verifier.verify_return(kit, output_file=review_receipt)
    assert result["status"] == "FAIL"
    assert result["manifest_errors"] == ["review_input_unreadable_or_invalid"]


def add_reconciliation_sources(builder):
    policy = builder.load_object(builder.POLICY_FILE)
    production_policy = builder.load_object(ROOT / "config/trading_operational_review_policy_v1.json")
    for relative in builder.RECONCILIATION_SOURCES:
        assert relative in production_policy["required_sources"]
        source = builder.ROOT / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes((ROOT / relative).read_bytes())
        policy["required_sources"].append(relative)
    write_json(builder.POLICY_FILE, policy)


def test_reconciliation_snapshot_is_bound_without_real_account_or_test_claim(tmp_path, monkeypatch):
    import subprocess
    import sys
    import zipfile

    builder, _, _, _ = configure(tmp_path, monkeypatch)
    add_reconciliation_sources(builder)
    result = builder.build_kit(kit_id="reconciliation_sources")
    kit = Path(result["kit_dir"])
    context = builder.load_object(kit / "review_context.json")
    scope = context["provider_reconciliation_review"]
    assert result["provider_reconciliation_review"] == scope
    assert scope["status"] == "SOURCE_SNAPSHOT_INCLUDED"
    assert scope["missing_sources"] == []
    assert scope["evidence_class"] == "SOURCE_AND_SYNTHETIC_TESTS_ONLY"
    for key in (
        "tests_executed_by_kit_builder", "authenticated_account_reconciliation_verified",
        "accounting_complete", "independently_reviewed", "journal_clear_authorized", "execution_authorized",
    ):
        assert scope[key] is False
    manifest = builder.load_object(kit / "input_manifest.json")
    hashes = {e["path"]: e["sha256"] for e in manifest["entries"]}
    with zipfile.ZipFile(result["kit_zip"]) as archive:
        for relative in builder.RECONCILIATION_SOURCES:
            assert scope["source_hashes"][relative] == hashes["snapshot/" + relative]
            assert archive.read("snapshot/" + relative) == (ROOT / relative).read_bytes()
    completed = subprocess.run([sys.executable, str(kit / "VERIFY_INPUTS.py")], capture_output=True, text=True)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "does not run the tests" in (kit / "README.md").read_text(encoding="utf-8")
    for relative in (
        "code/execution/kraken_spot_cost_basis.py", "tests/test_kraken_spot_cost_basis.py",
        "code/execution/daily_loss_window.py", "code/execution/risk_kernel.py",
        "tests/test_daily_loss_window.py", "tests/test_execution_daily_accounting.py",
        "tests/test_risk_kernel.py",
    ):
        assert relative in scope["source_hashes"]
    guide = (kit / "README.md").read_text(encoding="utf-8")
    assert "USD spot FIFO diagnostic" in guide
    assert "ineligible for the live daily-loss window" in guide


@pytest.mark.parametrize("relative", load_module(BUILDER, "review_source_list").RECONCILIATION_SOURCES)
def test_each_reconciliation_source_is_required_and_drift_checked(tmp_path, monkeypatch, relative):
    builder, verifier, _, review_receipt = configure(tmp_path, monkeypatch)
    add_reconciliation_sources(builder)
    source = builder.ROOT / relative
    original = source.read_bytes()
    source.unlink()
    with pytest.raises(FileNotFoundError, match="required review artifacts missing"):
        builder.build_kit(kit_id="missing_reconciliation")
    assert not (builder.OUTPUT_ROOT / "missing_reconciliation").exists()
    source.write_bytes(original)
    kit = Path(builder.build_kit(kit_id="reconciliation_drift")["kit_dir"])
    source.write_bytes(original + b"\n# source drift\n")
    returned = verifier.verify_return(kit, output_file=review_receipt)
    assert returned["checks"]["required_source_snapshots_current"] is False
    assert f"current_source_drift:{relative}" in returned["required_source_errors"]
    assert returned["independent_review_pass"] is False


def test_partial_source_policy_does_not_claim_full_reconciliation_snapshot(tmp_path, monkeypatch):
    builder, _, _, _ = configure(tmp_path, monkeypatch)
    result = builder.build_kit(kit_id="no_reconciliation_sources")
    scope = result["provider_reconciliation_review"]
    assert scope["status"] == "SOURCE_SNAPSHOT_INCOMPLETE"
    assert scope["source_hashes"] == {}
    assert scope["missing_sources"] == list(builder.RECONCILIATION_SOURCES)
