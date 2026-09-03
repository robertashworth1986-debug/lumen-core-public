"""Real OS identity and isolated subprocess checks; never start a trading engine."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from test_kraken_private_transport_boundary import authority, write_authority, client_fixture


def child_check(runtime, receipt):
    script = """
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('child_authority', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(json.dumps(module.validate_live_action_authority(Path(sys.argv[2]), Path(sys.argv[3]))))
"""
    completed = subprocess.run([sys.executable, "-c", script, authority.__file__, str(runtime), str(receipt)],
                               capture_output=True, text=True, timeout=30, check=True)
    return json.loads(completed.stdout)


def test_current_os_identity_is_stable_and_cli_is_read_only():
    before = authority.process_binding()
    assert before["pid"] == os.getpid()
    completed = subprocess.run([sys.executable, authority.__file__, "--process-identity", str(os.getpid())],
                               capture_output=True, text=True, timeout=30, check=True)
    result = json.loads(completed.stdout)
    assert result == {"process_binding": before, "execution_authorized": False}
    assert before == authority.process_binding()


@pytest.mark.parametrize("pid", [0, -1, True, "123", 1.2, 2**32])
def test_invalid_process_ids_rejected(pid):
    with pytest.raises(ValueError):
        authority.process_binding(pid)


@pytest.mark.parametrize("binding", [None, {}, [], {"pid": True, "creation_identity": "x"},
                                     {"pid": 10, "creation_identity": 99}])
def test_missing_and_malformed_binding_fail_closed(tmp_path, binding):
    runtime, receipt = write_authority(tmp_path)
    data = json.loads(receipt.read_text())
    data["process_binding"] = binding
    receipt.write_text(json.dumps(data))
    result = authority.validate_live_action_authority(runtime, receipt)
    assert result["authorized"] is False
    assert "action_receipt_process_binding_invalid" in result["reasons"]


@pytest.mark.parametrize("field", ["pid", "creation_identity"])
def test_wrong_pid_or_recycled_pid_creation_identity_blocks_transport(tmp_path, field):
    runtime, receipt = write_authority(tmp_path)
    data = json.loads(receipt.read_text())
    data["process_binding"][field] = (os.getpid() + 1 if field == "pid" else "previous-process")
    receipt.write_text(json.dumps(data))
    result = authority.validate_live_action_authority(runtime, receipt)
    assert result["authorized"] is False
    assert "action_receipt_process_mismatch" in result["reasons"]
    client, _ = client_fixture(tmp_path)
    client._private("/0/private/AddOrder", {})
    client._sign.assert_not_called()
    client.session.post.assert_not_called()


def test_fresh_subprocess_cannot_inherit_parent_approval(tmp_path):
    runtime, receipt = write_authority(tmp_path)
    assert authority.validate_live_action_authority(runtime, receipt)["authorized"] is True
    before = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    result = child_check(runtime, receipt)
    assert result["authorized"] is False
    assert result["reasons"] == ["action_receipt_process_mismatch"]
    assert {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_total_incident_write_failure_still_blocks_replacement_process(tmp_path, monkeypatch):
    from test_inventory_interlock import trip

    runtime, receipt = write_authority(tmp_path)
    original = Path.open
    def fail_marker(path, *args, **kwargs):
        if str(path).endswith(".inventory-halt"):
            raise PermissionError("fixture")
        return original(path, *args, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", fail_marker)
        scoped.setattr(authority.tempfile, "NamedTemporaryFile", Mock(side_effect=OSError("fixture")))
        result = trip(runtime)
    assert result["persisted"] is False and result["applied"] is False
    assert not runtime.with_name(runtime.name + ".inventory-halt").exists()
    assert authority.validate_live_action_authority(runtime, receipt)["authorized"] is False
    checked = child_check(runtime, receipt)
    assert checked["authorized"] is False
    assert checked["reasons"] == ["action_receipt_process_mismatch"]


def test_unavailable_identity_is_sanitized_and_denied(tmp_path, monkeypatch):
    runtime, receipt = write_authority(tmp_path)
    monkeypatch.setattr(authority, "process_binding", Mock(side_effect=OSError("PRIVATE OS ERROR")))
    result = authority.validate_live_action_authority(runtime, receipt)
    assert result["authorized"] is False
    assert "action_receipt_process_identity_unavailable" in result["reasons"]
    assert "PRIVATE" not in str(result)


def test_old_receipt_schema_is_not_migrated_into_authority(tmp_path):
    runtime, receipt = write_authority(tmp_path)
    data = json.loads(receipt.read_text())
    data["schema"] = "live_action_time_approval_receipt_v1"
    receipt.write_text(json.dumps(data))
    result = authority.validate_live_action_authority(runtime, receipt)
    assert result["authorized"] is False
    assert "action_receipt_schema_mismatch" in result["reasons"]


def test_linux_identity_uses_boot_and_exact_start_ticks(monkeypatch):
    monkeypatch.setattr(authority.sys, "platform", "linux")
    def read(path, **kwargs):
        if path.as_posix() == "/proc/123/stat":
            return "123 (name with ) spaces) S " + " ".join(["0"] * 18 + ["456789"])
        if path.as_posix() == "/proc/sys/kernel/random/boot_id":
            return "fixture-boot\n"
        raise AssertionError(path)
    monkeypatch.setattr(Path, "read_text", read)
    assert authority.process_binding(123) == {"pid": 123, "creation_identity": "linux:fixture-boot:456789"}


def test_launcher_revokes_before_arm_and_binds_only_after_process_selection():
    source = Path(authority.__file__).with_name("RUN_LIVE_COMPOUNDING_STACK.ps1").read_text(encoding="utf-8-sig")
    revoke = source.index("Remove-Item -LiteralPath $approvalReceiptPath -ErrorAction Stop")
    arm = source.index('$runtime.mode = "live"')
    select = source.index("$executorPid = Ensure-LiveExecutor")
    bind = source.index("--process-identity $executorPid")
    receipt = source.index('schema = "live_action_time_approval_receipt_v2"')
    assert revoke < arm < select < bind < receipt
    assert "process_binding = $identity.process_binding" in source
    assert "@($runtimePy, $executorBasePy) -icontains $_.ExecutablePath" in source
    assert "[regex]::Escape($executorScript)" in source
    assert "Multiple executor processes" in source
    assert source.index("Safety state changed during startup") < receipt


def test_actual_process_selector_finds_venv_worker_not_wrapper(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows launcher process selection")
    shell = shutil.which("pwsh") or shutil.which("powershell")
    assert shell
    root = Path(authority.__file__).resolve().parents[2]
    interpreter = root.parent / "venv3.11/Scripts/python.exe"
    if not interpreter.exists():
        interpreter = Path(sys.executable)
    probe = tmp_path / "inert_worker.py"
    probe.write_text("import os\nprint(os.getpid(), flush=True)\ninput()\n")
    base = subprocess.check_output([str(interpreter), "-c", "import sys; print(sys._base_executable)"],
                                   text=True, timeout=30).strip()
    worker = subprocess.Popen([str(interpreter), str(probe)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        actual_pid = int(worker.stdout.readline().strip())
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        launcher = Path(authority.__file__).with_name("RUN_LIVE_COMPOUNDING_STACK.ps1")
        command = f"""
$ErrorActionPreference = 'Stop'
$e=$null; $t=$null
$tree=[System.Management.Automation.Language.Parser]::ParseFile({quote(launcher)},[ref]$t,[ref]$e)
$f=@($tree.FindAll({{param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-ExecutorProcesses'}},$true))
if ($e.Count -or $f.Count -ne 1) {{ exit 9 }}
Invoke-Expression $f[0].Extent.Text
$executorScript={quote(probe)}
$runtimePy={quote(interpreter)}
$executorBasePy={quote(base)}
$workers=@(Get-ExecutorProcesses)
if ($workers.Count -ne 1) {{ exit 8 }}
Write-Output $workers[0].ProcessId
"""
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, timeout=30, check=True)
        assert int(result.stdout.strip()) == actual_pid
    finally:
        worker.communicate("\n", timeout=30)
