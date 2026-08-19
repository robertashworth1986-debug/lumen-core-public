import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_FREQUENCY_CLUSTER_REPRODUCTION_KIT.py"


def load_module():
    spec = importlib.util.spec_from_file_location("frequency_cluster_reproduction_kit", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def output_manifest(run_dir: Path, runner_hash: str, protocol_hash: str) -> dict:
    files = [run_dir / "summary.json"]
    terminal = "0" * 64
    entries = []
    for path in files:
        relative = path.name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        size = path.stat().st_size
        terminal = hashlib.sha256(
            f"{terminal}\n{relative}\n{digest}\n{size}".encode("utf-8")
        ).hexdigest()
        entries.append({"path": relative, "sha256": digest, "bytes": size})
    return {
        "schema": "frequency_cluster_truth_gauntlet_manifest_v1",
        "benchmark_source_sha256": runner_hash,
        "protocol_source_sha256": protocol_hash,
        "entries": entries,
        "terminal_chain_sha256": terminal,
    }


def test_v13_kit_locks_current_runner_and_fails_closed_until_return_is_verified(tmp_path):
    module = load_module()
    gauntlet = tmp_path / "gauntlet"
    primary = gauntlet / "frequency_cluster_truth_gauntlet_primary"
    inputs = primary / "inputs"
    inputs.mkdir(parents=True)
    (inputs / "sample.csv").write_text("timestamp,value\n1,2\n", encoding="utf-8")

    summary = {
        "decision": "NULL_OR_ADVERSE_NOT_PROMOTED_DO_NOT_RUN_ECONOMIC_ACTION",
        "selected_periods_days": [10.0, 30.0],
        "eligible_pair_count": 1,
        "source_authentic": True,
        "benchmark_source_sha256": "0" * 64,
        "evidence_receipt_sha256": "1" * 64,
        "pair_results": [
            {"worst_baseline_improvement_pct": -0.5, "phase_shift_p_holm": 0.4}
        ],
        "aggregate": {
            "aggregate_improvement_pct_vs_strongest_named_baseline": -0.25,
            "aggregate_improvement_pct_pair_bootstrap_ci95": [-1.0, 0.5],
            "positive_pair_count": 0,
            "individually_promoted_pairs": [],
            "gate_checks": {"aggregate_pair_effect_positive": False},
            "pair_count": 1,
            "positive_pair_fraction": 0.0,
            "mean_worst_baseline_effect": -0.01,
            "mean_worst_baseline_effect_pair_bootstrap_ci95": [-0.02, 0.01],
            "minimum_leave_one_pair_out_effect": -0.02,
            "gate_pass": False,
        },
    }
    write_json(primary / "summary.json", summary)
    write_json(
        gauntlet / "run_identity_audit.json",
        {
            "groups": [
                {
                    "primary_run": str(primary),
                    "run_identity_sha256": "2" * 64,
                    "scored_run_count": 1,
                    "duplicate_scored_runs": [],
                    "evidence_receipts_match": True,
                    "members": [{"contains_scored_holdout": True}],
                }
            ]
        },
    )

    protocol = tmp_path / "protocol.json"
    runner = tmp_path / "frequency_cluster_truth_gauntlet.py"
    erratum = tmp_path / "erratum.json"
    reviewer_json = tmp_path / "reviewer.json"
    reviewer_md = tmp_path / "reviewer.md"
    write_json(protocol, {"schema": "fixture_protocol"})
    runner.write_text("print('fixture runner')\n", encoding="utf-8")
    write_json(erratum, {"schema": "fixture_erratum"})

    args = argparse.Namespace(
        gauntlet_root=str(gauntlet),
        protocol=str(protocol),
        runner=str(runner),
        doc=str(reviewer_md),
        reviewer_json=str(reviewer_json),
        erratum=str(erratum),
        kit_id="independent_reproduction_v1_3_fixture",
        zip_name="frequency_cluster_v1_3_fixture.zip",
    )
    receipt = module.build_kit(args)
    kit = Path(receipt["kit_dir"])

    assert receipt["artifact_hash_lock_complete"] is True
    assert receipt["current_runner_matches_kit_runner"] is True
    assert receipt["current_runner_matches_primary_scoring_hash"] is False
    assert receipt["primary_executable_replay_available"] is False
    manifest = json.loads((kit / "input_manifest.json").read_text(encoding="utf-8"))
    assert manifest["mutable_reviewer_files"] == ["signed_reviewer_attestation.json"]
    assert "signed_reviewer_attestation.json" not in {row["path"] for row in manifest["entries"]}

    verify_inputs = subprocess.run(
        [sys.executable, str(kit / "verify_inputs.py")],
        cwd=kit,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_inputs.returncode == 0, verify_inputs.stdout + verify_inputs.stderr

    blank_return = subprocess.run(
        [sys.executable, str(kit / "VERIFY_REVIEWER_RETURN.py")],
        cwd=kit,
        capture_output=True,
        text=True,
        check=False,
    )
    assert blank_return.returncode == 1

    run_dir = kit / "reviewer_output" / "frequency_cluster_truth_gauntlet_fixture"
    write_json(
        run_dir / "summary.json",
        {"decision": "NULL_OR_ADVERSE_NOT_PROMOTED_DO_NOT_RUN_ECONOMIC_ACTION"},
    )
    locked_runner_hash = manifest["runner_sha256"]
    locked_protocol_hash = manifest["protocol_sha256"]
    reviewer_manifest = output_manifest(run_dir, locked_runner_hash, locked_protocol_hash)
    write_json(run_dir / "manifest.sha256.json", reviewer_manifest)

    attestation_path = kit / "signed_reviewer_attestation.json"
    attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
    attestation.update(
        {
            "reviewer_name": "Fixture Reviewer",
            "execution_utc": "2026-08-19T20:00:00Z",
            "operating_system": "fixture-os",
            "python_version": "fixture-python",
            "numpy_version": "fixture-numpy",
            "requests_version": "fixture-requests",
            "input_verification_passed": True,
            "protocol_or_code_modified": False,
            "reviewer_output_manifest_terminal_sha256": reviewer_manifest[
                "terminal_chain_sha256"
            ],
            "reviewer_observed_decision": "NULL_OR_ADVERSE_NOT_PROMOTED_DO_NOT_RUN_ECONOMIC_ACTION",
            "signature": "Fixture Reviewer",
            "signature_date": "2026-08-19",
        }
    )
    write_json(attestation_path, attestation)

    verified_return = subprocess.run(
        [sys.executable, str(kit / "VERIFY_REVIEWER_RETURN.py")],
        cwd=kit,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_return.returncode == 0, verified_return.stdout + verified_return.stderr
    return_receipt = json.loads(
        (kit / "reviewer_return_verification.json").read_text(encoding="utf-8")
    )
    assert return_receipt["status"] == "PASS"
    assert return_receipt["independently_validated"] is True
    assert return_receipt["execution_authorized"] is False
