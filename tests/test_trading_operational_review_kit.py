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
