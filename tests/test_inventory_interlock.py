"""Inventory stops tested only against synthetic runtime files and fake transport."""
import ast
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from test_kraken_private_transport_boundary import SOURCE, MUTATIONS, authority, client_fixture, write_authority


def trip(runtime):
    return authority.trip_inventory_interlock(runtime, reason="fixture_discrepancy", symbol="TEST",
                                             now=datetime.now(timezone.utc))


def fresh_authority():
    spec = importlib.util.spec_from_file_location("fresh_interlock_fixture", Path(authority.__file__))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_durable_stop_survives_restart_and_runtime_rearm(tmp_path):
    runtime, receipt = write_authority(tmp_path)
    assert authority.validate_live_action_authority(runtime, receipt)["authorized"] is True
    result = trip(runtime)
    assert result["persisted"] is True and result["applied"] is True
    data = json.loads(runtime.read_text())
    assert data["kill_switch"] is True and data["allow_live_orders"] is False
    marker = runtime.with_name(runtime.name + ".inventory-halt")
    before = marker.read_bytes()
    trip(runtime)
    assert marker.read_bytes() == before
    write_authority(tmp_path)  # A new runtime/consent file cannot clear the incident.
    fresh = fresh_authority()
    assert fresh.inventory_interlock_status(runtime) == {"blocked": True, "process_latched": False}
    checked = fresh.validate_live_action_authority(runtime, receipt)
    assert checked["authorized"] is False
    assert "inventory_reconciliation_interlock" in checked["reasons"]


@pytest.mark.parametrize("endpoint", MUTATIONS)
def test_inventory_stop_reaches_actual_private_transport(tmp_path, endpoint):
    runtime, _ = write_authority(tmp_path)
    trip(runtime)
    write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    assert "error" in client._private(endpoint, {})
    client._sign.assert_not_called()
    client.session.post.assert_not_called()


def test_total_write_failure_latches_current_process_and_redacts_errors(tmp_path, monkeypatch):
    runtime, receipt = write_authority(tmp_path)
    before = runtime.read_bytes()
    original = Path.open
    def fail_marker(path, *args, **kwargs):
        if str(path).endswith(".inventory-halt"):
            raise PermissionError("PRIVATE_FAILURE_DETAIL")
        return original(path, *args, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", fail_marker)
        scoped.setattr(authority.tempfile, "NamedTemporaryFile", Mock(side_effect=OSError("PRIVATE_FAILURE_DETAIL")))
        result = trip(runtime)
    assert result["persisted"] is False and result["applied"] is False
    assert result["process_latched"] is True
    assert "PRIVATE_FAILURE_DETAIL" not in str(result)
    assert runtime.read_bytes() == before
    assert "inventory_reconciliation_interlock" in authority.validate_live_action_authority(runtime, receipt)["reasons"]
    client, _ = client_fixture(tmp_path)
    client._private("/0/private/AddOrder", {})
    client.session.post.assert_not_called()


@pytest.mark.parametrize("defect", ["replace_failure", "changed_runtime", "invalid_runtime", "fsync_failure"])
def test_persistence_failure_never_removes_stop_or_clobbers_changed_runtime(tmp_path, monkeypatch, defect):
    runtime, _ = write_authority(tmp_path)
    before = runtime.read_bytes()
    if defect == "invalid_runtime":
        runtime.write_text('{"mode":"live","mode":"paper"}')
        before = runtime.read_bytes()
    with monkeypatch.context() as scoped:
        if defect == "replace_failure":
            scoped.setattr(authority.os, "replace", Mock(side_effect=OSError("fixture")))
        if defect == "fsync_failure":
            scoped.setattr(authority.os, "fsync", Mock(side_effect=OSError("fixture")))
        if defect == "changed_runtime":
            original = Path.read_bytes
            reads = []
            def changing_read(path):
                data = original(path)
                if path == runtime:
                    reads.append(1)
                    if len(reads) == 2:
                        runtime.write_bytes(b'{"concurrent_change":true}')
                        return b'{"concurrent_change":true}'
                return data
            scoped.setattr(Path, "read_bytes", changing_read)
            before = b'{"concurrent_change":true}'
        result = trip(runtime)
    assert result["applied"] is False
    assert runtime.read_bytes() == before
    assert fresh_authority().inventory_interlock_status(runtime)["blocked"] is True
    assert not list(runtime.parent.glob(".inventory-stop-*.tmp"))


@pytest.mark.parametrize("contents", [b"", b"not json", b'{"clear":true}'])
def test_marker_content_cannot_clear_interlock(tmp_path, contents):
    runtime, receipt = write_authority(tmp_path)
    runtime.with_name(runtime.name + ".inventory-halt").write_bytes(contents)
    assert authority.validate_live_action_authority(runtime, receipt)["authorized"] is False


@pytest.mark.parametrize("disabled,cooldown", [(True, True), (True, False), (False, True)])
def test_executor_trip_ignores_old_disable_and_cooldown_settings(tmp_path, disabled, cooldown):
    runtime, _ = write_authority(tmp_path)
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RobustLiveExecutor")
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "_trip_runtime_kill_switch")
    wrapper = ast.ClassDef(name="Executor", bases=[], keywords=[], body=[method], decorator_list=[])
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), wrapper], type_ignores=[])
    namespace = {"RUNTIME_CONTROL_FILE": runtime, "trip_inventory_interlock": authority.trip_inventory_interlock}
    exec(compile(ast.fix_missing_locations(module), str(SOURCE), "exec"), namespace)
    executor = namespace["Executor"]()
    executor.runtime_cfg = {"kill_switch": False, "allow_live_orders": True}
    executor.auto_trip_kill_switch_on_inventory_discrepancy = not disabled
    executor._auto_kill_switch_cooldown_active = Mock(return_value=cooldown)
    result = executor._trip_runtime_kill_switch(datetime.now(timezone.utc), reason="fixture", symbol="TEST")
    assert result["persisted"] is True and result["applied"] is True
    assert executor.runtime_cfg["kill_switch"] is True
    executor._auto_kill_switch_cooldown_active.assert_not_called()


def test_launcher_rejects_incident_before_live_arm():
    source = SOURCE.with_name("RUN_LIVE_COMPOUNDING_STACK.ps1").read_text(encoding="utf-8-sig")
    gate = source.index('Test-Path -LiteralPath "$runtimeControlPath.inventory-halt" -ErrorAction Stop')
    assert source.index("function Assert-LiveExecutionHumanUnlock") < gate
    assert gate < source.index('if ($ActionTimeApproval -cne $requiredApprovalPhrase)')
    assert gate < source.index('$runtime.allow_live_orders = $true')


def test_unreadable_marker_state_is_not_permission_to_trade(tmp_path, monkeypatch):
    runtime, receipt = write_authority(tmp_path)
    original = Path.lstat
    def denied(path, *args, **kwargs):
        if str(path).endswith(".inventory-halt"):
            raise PermissionError("fixture")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "lstat", denied)
    assert "inventory_reconciliation_interlock" in authority.validate_live_action_authority(runtime, receipt)["reasons"]


def test_stop_during_signing_prevents_dispatch(tmp_path):
    runtime, _ = write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    def stop_before_send(*args, **kwargs):
        trip(runtime)
        return "FAKE_TEST_SIGNATURE"
    client._sign.side_effect = stop_before_send
    result = client._private("/0/private/AddOrder", {})
    assert result["submission_state"] == "NOT_SENT"
    client.session.post.assert_not_called()


def test_removing_marker_does_not_release_current_process(tmp_path):
    runtime, receipt = write_authority(tmp_path)
    trip(runtime)
    runtime.with_name(runtime.name + ".inventory-halt").unlink()
    write_authority(tmp_path)
    assert authority.inventory_interlock_status(runtime) == {"blocked": True, "process_latched": True}
    assert authority.validate_live_action_authority(runtime, receipt)["authorized"] is False
