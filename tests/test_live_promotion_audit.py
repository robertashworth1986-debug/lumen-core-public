import ast
import copy
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from live_promotion_fixtures import REQUIREMENTS, eligible_audit


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code/execution/live_action_authority.py"
spec = importlib.util.spec_from_file_location("promotion_under_test", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
NOW = datetime(2026, 9, 3, 20, 0, tzinfo=timezone.utc)


def write_audit(tmp_path, audit):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(audit), encoding="utf-8")
    return path


def test_current_builder_and_validator_stage_contracts_agree():
    tree = ast.parse((ROOT / "code/ops/BUILD_TRADING_STACK_SAFETY_AUDIT.py").read_text(encoding="utf-8-sig"))
    stages = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "readiness_stage":
            stages[node.args[0].value] = {row.elts[0].value for row in node.args[1].elts}
    assert module.PROMOTION_REQUIREMENTS == {key: set(value) for key, value in REQUIREMENTS.items()}
    for key, expected in module.PROMOTION_REQUIREMENTS.items():
        assert stages[key] == expected


def test_eligibility_check_is_read_only_and_not_execution_authority(tmp_path):
    path = write_audit(tmp_path, eligible_audit(NOW.isoformat()))
    original = path.read_bytes()
    result = module.validate_promotion_audit(path, expected_sha256=hashlib.sha256(original).hexdigest(), now=NOW)
    assert result["eligible"] is True
    assert result["execution_authorized"] is False
    assert result["reasons"] == []
    assert path.read_bytes() == original


@pytest.mark.parametrize("stage_id", list(REQUIREMENTS))
@pytest.mark.parametrize("failure", ["missing", "duplicate", "failed", "string_true", "empty_requirements", "missing_requirement", "duplicate_requirement", "failed_requirement", "requirement_string_true", "blockers"])
def test_every_required_stage_must_be_unique_complete_and_explicitly_passed(tmp_path, stage_id, failure):
    audit = eligible_audit(NOW.isoformat())
    stages = audit["institutional_readiness"]["stages"]
    stage = next(row for row in stages if row["stage"] == stage_id)
    if failure == "missing":
        stages.remove(stage)
    elif failure == "duplicate":
        stages.append(copy.deepcopy(stage))
    elif failure == "failed":
        stage["passed"] = False
    elif failure == "string_true":
        stage["passed"] = "true"
    elif failure == "empty_requirements":
        stage["requirements"] = []
    elif failure == "missing_requirement":
        stage["requirements"].pop()
    elif failure == "duplicate_requirement":
        stage["requirements"].append(copy.deepcopy(stage["requirements"][0]))
    elif failure == "failed_requirement":
        stage["requirements"][0]["passed"] = False
    elif failure == "requirement_string_true":
        stage["requirements"][0]["passed"] = "true"
    else:
        stage["blockers"] = ["unresolved"]
    assert module.validate_promotion_audit(write_audit(tmp_path, audit), now=NOW)["eligible"] is False


@pytest.mark.parametrize("delta", [-1, 301])
def test_stale_or_future_receipt_rejected(tmp_path, delta):
    path = write_audit(tmp_path, eligible_audit((NOW - timedelta(seconds=delta)).isoformat()))
    result = module.validate_promotion_audit(path, now=NOW)
    assert "promotion_audit_stale_or_future" in result["reasons"]


def test_changed_audit_and_timezone_free_timestamp_rejected(tmp_path):
    path = write_audit(tmp_path, eligible_audit(NOW.replace(tzinfo=None).isoformat()))
    result = module.validate_promotion_audit(path, expected_sha256="0" * 64, now=NOW)
    assert result["eligible"] is False
    assert "promotion_audit_hash_mismatch" in result["reasons"]
    assert "promotion_audit_timestamp_invalid" in result["reasons"]


@pytest.mark.parametrize("payload", ['{}', '[]', '{"posture":"PAPER_OK","posture":"UNSAFE"}', '{'])
def test_missing_or_ambiguous_audit_is_not_eligibility(tmp_path, payload):
    path = tmp_path / "audit.json"
    path.write_text(payload, encoding="utf-8")
    assert module.validate_promotion_audit(path, now=NOW)["eligible"] is False


def test_bound_approval_is_rejected_after_audit_change(tmp_path):
    runtime_path = tmp_path / "config/runtime_control.json"
    runtime_path.parent.mkdir()
    runtime_path.write_text(json.dumps({"mode": "live", "allow_live_orders": True,
                                      "paper_enabled": False, "kill_switch": False}), encoding="utf-8")
    audit_path = tmp_path / "out/ops/trading_stack_safety_audit_latest.json"
    audit_path.parent.mkdir(parents=True)
    audit_path.write_text(json.dumps(eligible_audit(NOW.isoformat())), encoding="utf-8")
    receipt = {
        "schema": module.RECEIPT_SCHEMA, "controller": "test", "generated_utc": NOW.isoformat(),
        "human_unlock_verified": True, "exact_action_time_phrase_verified": True,
        "authorization_scope": module.AUTHORIZATION_SCOPE, "reusable_for_restart": False,
        "process_binding": module.process_binding(),
        "runtime_control_path": module.CANONICAL_RUNTIME_PATH,
        "armed_runtime_sha256": module.sha256_file(runtime_path),
        "safety_audit_sha256": module.sha256_file(audit_path),
    }
    receipt_path = tmp_path / "approval.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    assert module.validate_live_action_authority(runtime_path, receipt_path, now=NOW)["authorized"] is True
    audit_path.write_text(json.dumps(eligible_audit((NOW - timedelta(seconds=1)).isoformat())), encoding="utf-8")
    result = module.validate_live_action_authority(runtime_path, receipt_path, now=NOW)
    assert result["authorized"] is False
    assert "promotion_audit_hash_mismatch" in result["reasons"]
    receipt.pop("safety_audit_sha256")
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    assert "action_receipt_safety_audit_hash_invalid" in module.validate_live_action_authority(runtime_path, receipt_path, now=NOW)["reasons"]


def test_launcher_parses_and_checks_eligibility_before_any_runtime_arm():
    path = ROOT / "code/execution/RUN_LIVE_COMPOUNDING_STACK.ps1"
    source = path.read_text(encoding="utf-8-sig")
    assert source.index("--check-promotion-audit") < source.index('$runtime.mode = "live"')
    assert source.index("$safetyAuditSha256 -cne $script:approvedSafetyAuditSha256") < source.index('$runtime.mode = "live"')
    assert "$promotion.eligible -isnot [bool]" in source
    assert "$runtime.max_open_positions =" not in source
    assert "$runtime.loop_seconds =" not in source
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell, "PowerShell required to validate the actual launcher syntax"
    command = "$e=$null; $t=$null; [System.Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$t,[ref]$e) > $null; if ($e.Count) {exit 1}"
    # Parse only. Never dot-source or execute the launcher.
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command",
                             command.replace("$args[0]", "'" + str(path).replace("'", "''") + "'")],
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


@pytest.mark.parametrize("flag", ["allow_live_orders", "paper_enabled", "kill_switch"])
@pytest.mark.parametrize("value", [None, "false", 0, 1])
def test_runtime_flags_are_not_inferred_from_missing_or_nonboolean_values(tmp_path, flag, value):
    runtime = {"mode": "live", "allow_live_orders": True, "paper_enabled": False, "kill_switch": False}
    runtime[flag] = value
    runtime_path = tmp_path / "runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    result = module.validate_live_action_authority(runtime_path, tmp_path / "absent.json", now=NOW)
    assert result["authorized"] is False
    assert f"runtime_flag_invalid:{flag}" in result["reasons"]


def test_duplicate_receipt_and_runtime_members_rejected(tmp_path):
    runtime_path = tmp_path / "runtime.json"
    receipt_path = tmp_path / "receipt.json"
    runtime_path.write_text('{"mode":"paper","mode":"live"}', encoding="utf-8")
    receipt_path.write_text('{"controller":"a","controller":"b"}', encoding="utf-8")
    result = module.validate_live_action_authority(runtime_path, receipt_path, now=NOW)
    assert "runtime_unreadable" in result["reasons"]
    assert "action_receipt_unreadable" in result["reasons"]


def test_invalid_receipt_time_returns_denial_instead_of_raising(tmp_path):
    from test_kraken_private_transport_boundary import write_authority
    runtime, receipt = write_authority(tmp_path)
    payload = json.loads(receipt.read_text())
    payload["generated_utc"] = None
    receipt.write_text(json.dumps(payload))
    result = module.validate_live_action_authority(runtime, receipt)
    assert result["authorized"] is False
    assert "action_receipt_timestamp_invalid" in result["reasons"]


def test_promotion_checker_and_launcher_are_in_security_and_reviewer_source_contracts():
    required = {"live_action_authority.py", "RUN_LIVE_COMPOUNDING_STACK.ps1",
                "risk_kernel.py", "live_executor.py", "execution_orchestrator.py", "daily_loss_window.py",
                "order_submission_journal.py"}
    for filename, assignment in (("BUILD_TRADING_SECURITY_REVIEW.py", "SOURCE_FILES"),
                                 ("BUILD_TRADING_STACK_SAFETY_AUDIT.py", "SECURITY_REVIEW_REQUIRED_SOURCES")):
        tree = ast.parse((ROOT / "code/ops" / filename).read_text(encoding="utf-8-sig"))
        node = next(node for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == assignment for target in node.targets))
        values = {value.value for value in ast.walk(node.value) if isinstance(value, ast.Constant)
                  and isinstance(value.value, str)}
        assert required.issubset(values)
    policy = json.loads((ROOT / "config/trading_operational_review_policy_v1.json").read_text(encoding="utf-8"))
    assert {"code/execution/" + value for value in required}.issubset(policy["required_sources"])


@pytest.mark.parametrize("case", ["eligible", "paper_only", "nonboolean_prearm"])
def test_actual_launcher_guard_in_isolation_never_arms_or_starts_processes(tmp_path, case):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell
    launcher = ROOT / "code/execution/RUN_LIVE_COMPOUNDING_STACK.ps1"
    audit = eligible_audit(datetime.now(timezone.utc).isoformat())
    if case == "paper_only":
        audit["institutional_readiness"]["stages"][-1]["passed"] = False
    audit_path = write_audit(tmp_path, audit)
    runtime_path = tmp_path / "runtime.json"
    runtime = {"mode": "paper", "allow_live_orders": False, "paper_enabled": True, "kill_switch": True}
    if case == "nonboolean_prearm":
        runtime["allow_live_orders"] = "false"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    command = f"""
$ErrorActionPreference = 'Stop'
$e = $null
$t = $null
$tree = [System.Management.Automation.Language.Parser]::ParseFile({quote(launcher)}, [ref]$t, [ref]$e)
if ($e.Count) {{ exit 9 }}
$functions = @($tree.FindAll({{param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-LiveExecutionHumanUnlock'}}, $true))
if ($functions.Count -ne 1) {{ exit 9 }}
Invoke-Expression $functions[0].Extent.Text
$ActionTimeApproval = 'ISOLATED_TEST_ONLY'
$requiredApprovalPhrase = $ActionTimeApproval
$env:LUMA_HUMAN_UNLOCK_TOKEN = 'TEST_ONLY_NOT_A_CREDENTIAL_0123456789'
$ExpectedRuntimeSha256 = '{hashlib.sha256(runtime_path.read_bytes()).hexdigest()}'
$runtimeControlPath = {quote(runtime_path)}
$safetyAuditPath = {quote(audit_path)}
$execDir = {quote(ROOT / 'code/execution')}
$daemonPy = {quote(sys.executable)}
try {{ Assert-LiveExecutionHumanUnlock > $null; exit 0 }} catch {{ Write-Output $_.Exception.Message; exit 8 }}
"""
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, timeout=30)
    assert result.returncode == (0 if case == "eligible" else 8), (result.stdout + result.stderr).decode(errors="replace")
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
