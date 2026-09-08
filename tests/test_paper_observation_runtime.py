import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "execution" / "paper_observation_runtime.py"


def load_module():
    spec = importlib.util.spec_from_file_location("paper_observation_runtime_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def safe_runtime() -> dict:
    return {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    }


def safe_status(now: datetime) -> dict:
    return {
        "generated_utc": now.isoformat(),
        "mode": "ALPACA_PAPER",
        "observation_only": True,
        "observation_completed": True,
        "paper_enabled": True,
        "allow_live_orders": False,
    }


def test_pass_heartbeat_is_redacted_and_never_authorizes_execution(tmp_path):
    module = load_module()
    status_path = tmp_path / "status.json"
    now = datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc)
    status = safe_status(now)
    status["account"] = {"secret_account_identifier": "must-not-be-copied"}
    write_json(status_path, status)

    heartbeat = module.build_heartbeat(
        runtime=safe_runtime(),
        status=status,
        return_code=0,
        started_utc=now - timedelta(seconds=2),
        finished_utc=now,
        status_path=status_path,
        status_sha256=module.sha256_file(status_path),
    )

    assert heartbeat["status"] == "PASS"
    assert heartbeat["child_args"] == ["--no-orders"]
    assert heartbeat["order_submission_authorized"] is False
    assert heartbeat["execution_authorized"] is False
    assert "must-not-be-copied" not in json.dumps(heartbeat)


def test_runtime_authority_fails_closed_on_live_or_disengaged_kill_switch(tmp_path):
    module = load_module()
    status_path = tmp_path / "status.json"
    now = datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc)
    status = safe_status(now)
    write_json(status_path, status)
    runtime = safe_runtime()
    runtime["allow_live_orders"] = True
    runtime["kill_switch"] = False

    heartbeat = module.build_heartbeat(
        runtime=runtime,
        status=status,
        return_code=0,
        started_utc=now,
        finished_utc=now,
        status_path=status_path,
        status_sha256=module.sha256_file(status_path),
    )

    assert heartbeat["status"] == "BLOCKED"
    assert "allow_live_orders_true" in heartbeat["blockers"]
    assert "kill_switch_not_engaged" in heartbeat["blockers"]
    assert heartbeat["execution_authorized"] is False


def test_unexpected_order_result_blocks_observation_receipt(tmp_path):
    module = load_module()
    status_path = tmp_path / "status.json"
    now = datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc)
    status = safe_status(now)
    status["last_order_result"] = {"status": "accepted"}
    write_json(status_path, status)

    heartbeat = module.build_heartbeat(
        runtime=safe_runtime(),
        status=status,
        return_code=0,
        started_utc=now,
        finished_utc=now,
        status_path=status_path,
        status_sha256=module.sha256_file(status_path),
    )

    assert heartbeat["status"] == "BLOCKED"
    assert "unexpected_order_result" in heartbeat["blockers"]


def test_stale_status_cannot_be_reused_as_current_cycle_evidence(tmp_path):
    module = load_module()
    status_path = tmp_path / "status.json"
    now = datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc)
    status = safe_status(now - timedelta(minutes=30))
    write_json(status_path, status)

    heartbeat = module.build_heartbeat(
        runtime=safe_runtime(),
        status=status,
        return_code=0,
        started_utc=now,
        finished_utc=now + timedelta(seconds=1),
        status_path=status_path,
        status_sha256=module.sha256_file(status_path),
    )

    assert heartbeat["status"] == "BLOCKED"
    assert "status_not_generated_in_current_cycle" in heartbeat["blockers"]
    assert heartbeat["execution_authorized"] is False


def test_scheduled_launch_can_exit_cleanly_when_lock_owner_is_active(tmp_path, monkeypatch):
    module = load_module()
    lock = tmp_path / "paper_observation.lock"
    write_json(lock, {"pid": 42})
    monkeypatch.setattr(module, "LOCK_FILE", lock)
    monkeypatch.setattr(module, "process_is_running", lambda pid: pid == 42)

    assert module.acquire_lock(exit_if_active=True) is False

    try:
        module.acquire_lock()
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("active paper-observation owner was not rejected")


@pytest.mark.parametrize("field", ["observation_only", "observation_completed"])
@pytest.mark.parametrize("value", [None, False, 1, "true", {}, []])
def test_positive_completion_requires_exact_booleans(field, value):
    module = load_module()
    status = safe_status(datetime.now(timezone.utc))
    status[field] = value
    assert module.validate_observation_status(status)


@pytest.mark.parametrize("field", ["allow_live_orders", "paper_enabled", "kill_switch"])
@pytest.mark.parametrize("value", [None, 0, 1, "true", "false", {}, []])
def test_runtime_requires_exact_boolean_authority(field, value):
    module = load_module()
    runtime = safe_runtime()
    runtime[field] = value
    assert f"runtime_flag_invalid:{field}" in module.validate_runtime_authority(runtime)


@pytest.mark.parametrize("changes, expected", [
    ({"error": "private-value"}, "observation_child_reported_failure"),
    ({"error_type": "private-value"}, "observation_child_reported_failure"),
    ({"failure_code": "private-value"}, "observation_child_reported_failure"),
    ({"failure_code": {"private-value": 1}}, "observation_child_reported_failure"),
    ({"failure_code": ["private-value"]}, "observation_child_reported_failure"),
    ({"status": "NETWORK_RETRY_WAIT"}, "observation_child_reported_failure"),
    ({"status": {"private-value": 1}}, "status_state_invalid"),
    ({"last_order_results": {"private-value": 1}}, "order_results_invalid"),
])
def test_failure_never_passes_with_success_flags_or_leaks_details(tmp_path, changes, expected):
    module = load_module()
    now = datetime.now(timezone.utc)
    status = {**safe_status(now), **changes}
    path = tmp_path / "status.json"
    write_json(path, status)
    heartbeat = module.build_heartbeat(runtime=safe_runtime(), status=status, return_code=0,
                                       started_utc=now, finished_utc=now, status_path=path,
                                       status_sha256=module.sha256_file(path))
    assert heartbeat["status"] == "BLOCKED"
    assert expected in heartbeat["blockers"]
    assert "private-value" not in json.dumps(heartbeat)


def test_future_status_cannot_prove_current_completion(tmp_path):
    module = load_module()
    now = datetime.now(timezone.utc)
    status = safe_status(now + timedelta(minutes=1))
    path = tmp_path / "status.json"
    write_json(path, status)
    heartbeat = module.build_heartbeat(runtime=safe_runtime(), status=status, return_code=0,
                                       started_utc=now, finished_utc=now, status_path=path,
                                       status_sha256=module.sha256_file(path))
    assert "status_timestamp_in_future" in heartbeat["blockers"]


def test_unsafe_runtime_never_starts_child(tmp_path, monkeypatch):
    module = load_module()
    runtime = tmp_path / "runtime.json"
    write_json(runtime, {**safe_runtime(), "kill_switch": "true"})
    monkeypatch.setattr(module, "RUNTIME_FILE", runtime)
    monkeypatch.setattr(module, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(module, "HEARTBEAT_FILE", tmp_path / "heartbeat.json")
    def forbidden(*args, **kwargs):
        pytest.fail("Unsafe authority started an observation child")
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert "runtime_flag_invalid:kill_switch" in result["blockers"]


@pytest.mark.parametrize("failure", [False, True])
def test_cycle_consumes_fresh_child_completion_and_failure(tmp_path, monkeypatch, failure):
    module = load_module()
    runtime_path, status_path = tmp_path / "runtime.json", tmp_path / "status.json"
    write_json(runtime_path, safe_runtime())
    monkeypatch.setattr(module, "RUNTIME_FILE", runtime_path)
    monkeypatch.setattr(module, "STATUS_FILE", status_path)
    monkeypatch.setattr(module, "HEARTBEAT_FILE", tmp_path / "heartbeat.json")
    def fake_child(command, **kwargs):
        assert command[-1] == "--no-orders"
        assert kwargs["capture_output"] is True
        assert kwargs["env"]["LUMA_STACK_ROOT"] == str(module.ROOT)
        status = safe_status(datetime.now(timezone.utc))
        if failure:
            status.update(observation_completed=False, failure_code="dns_resolution_error")
        write_json(status_path, status)
        from types import SimpleNamespace
        return SimpleNamespace(returncode=1 if failure else 0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    result = module.run_cycle()
    assert result["status"] == ("BLOCKED" if failure else "PASS")
    assert result["execution_authorized"] is False
    if failure:
        assert "child_return_code_1" in result["blockers"]
        assert result["source_status"]["failure_code"] == "dns_resolution_error"


@pytest.mark.parametrize("configured", [False, True])
def test_supervisor_root_defaults_to_its_installation_or_explicit_root(tmp_path, monkeypatch, configured):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LUMA_STACK_ROOT", str(tmp_path) if configured else "")
    module = load_module()
    assert module.ROOT == (tmp_path if configured else ROOT).resolve()


def isolated_cycle(tmp_path, monkeypatch):
    module = load_module()
    for name in ("RUNTIME_FILE", "STATUS_FILE", "HEARTBEAT_FILE"):
        monkeypatch.setattr(module, name, tmp_path / (name.lower() + ".json"))
    write_json(module.RUNTIME_FILE, safe_runtime())
    write_json(module.HEARTBEAT_FILE, {"status": "PASS", "previous_cycle": True})
    return module


@pytest.mark.parametrize("raw", [
    b'{"private-value":', b'[]', b'\xff',
    b'{"mode":"paper","paper_enabled":true,"kill_switch":true,'
    b'"allow_live_orders":true,"allow_live_orders":false}',
    b'{"mode":"paper","paper_enabled":true,"kill_switch":true,'
    b'"allow_live_orders":false,"unused":NaN}',
    b'{"unused":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}',
    b' ' * (1024 * 1024 + 1),
], ids=["truncated", "array", "invalid_utf8", "duplicate_authority", "nonfinite", "deep", "oversized"])
def test_invalid_runtime_replaces_old_success_without_starting_child(tmp_path, monkeypatch, raw):
    module = isolated_cycle(tmp_path, monkeypatch)
    module.RUNTIME_FILE.write_bytes(raw)
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid runtime started a child")
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert any(reason.startswith("runtime_input_") for reason in result["blockers"])
    assert result["execution_authorized"] is False
    saved = json.loads(module.HEARTBEAT_FILE.read_text())
    assert saved == result
    assert "previous_cycle" not in saved
    assert "private-value" not in json.dumps(saved)


def test_unreadable_runtime_records_failure_instead_of_exiting(tmp_path, monkeypatch):
    module = isolated_cycle(tmp_path, monkeypatch)
    module.RUNTIME_FILE.unlink()
    module.RUNTIME_FILE.mkdir()
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **k: pytest.fail("child started"))
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert "runtime_input_unreadable" in result["blockers"]


@pytest.mark.parametrize("new_runtime", [
    {**safe_runtime(), "allow_live_orders": True},
    {**safe_runtime(), "kill_switch": False},
    {**safe_runtime(), "unused_setting": "changed"},
    None,
])
def test_changed_runtime_during_child_cannot_produce_pass(tmp_path, monkeypatch, new_runtime):
    module = isolated_cycle(tmp_path, monkeypatch)
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        write_json(module.STATUS_FILE, safe_status(datetime.now(timezone.utc)))
        if new_runtime is None:
            module.RUNTIME_FILE.write_text('{"private-value":', encoding="utf-8")
        else:
            write_json(module.RUNTIME_FILE, new_runtime)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert any(reason.startswith("runtime_recheck_") for reason in result["blockers"])
    assert result["execution_authorized"] is False
    assert "private-value" not in json.dumps(result)


def test_loop_recovers_after_invalid_runtime_without_reusing_success(tmp_path, monkeypatch):
    module = isolated_cycle(tmp_path, monkeypatch)
    module.RUNTIME_FILE.write_text('{"private-value":', encoding="utf-8")
    calls = []
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        calls.append(args[0])
        write_json(module.STATUS_FILE, safe_status(datetime.now(timezone.utc)))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    blocked = module.run_cycle()
    assert not calls
    write_json(module.RUNTIME_FILE, safe_runtime())
    recovered = module.run_cycle()
    assert blocked["status"] == "BLOCKED"
    assert recovered["status"] == "PASS"
    assert len(calls) == 1 and calls[0][-1] == "--no-orders"
    assert recovered["execution_authorized"] is False


def test_untrusted_mode_and_timestamp_never_enter_failure_heartbeat(tmp_path, monkeypatch):
    module = isolated_cycle(tmp_path, monkeypatch)
    write_json(module.RUNTIME_FILE, {**safe_runtime(), "mode": "private-value"})
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert "private-value" not in json.dumps(result)


@pytest.mark.parametrize("raw", [None, b'{"private-value":', b'[]', b'\xff',
    b'{"observation_completed":false,"observation_completed":true}',
    b'{"unused":Infinity}', b' ' * (1024 * 1024 + 1),
    b'{"unused":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}',
], ids=["missing", "truncated", "array", "encoding", "duplicate", "nonfinite", "oversized", "deep"])
def test_invalid_child_status_is_a_fresh_sanitized_failure(tmp_path, monkeypatch, raw):
    module = isolated_cycle(tmp_path, monkeypatch)
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        if raw is not None:
            module.STATUS_FILE.write_bytes(raw)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert any(reason.startswith("status_input_") for reason in result["blockers"])
    assert result["source_status"]["sha256"] is None
    assert "private-value" not in json.dumps(result)
    assert json.loads(module.HEARTBEAT_FILE.read_text()) == result


def test_status_hash_describes_parsed_bytes_not_later_replacement(tmp_path, monkeypatch):
    module = isolated_cycle(tmp_path, monkeypatch)
    captures = []
    original_reader = module.read_input_snapshot
    def capture_then_replace(path):
        value = original_reader(path)
        if path == module.STATUS_FILE:
            captures.append(path.read_bytes())
            path.write_text('{"private-value":', encoding="utf-8")
        return value
    monkeypatch.setattr(module, "read_input_snapshot", capture_then_replace)
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        write_json(module.STATUS_FILE, safe_status(datetime.now(timezone.utc)))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    result = module.run_cycle()
    assert result["status"] == "PASS"
    assert result["source_status"]["sha256"] == hashlib.sha256(captures[0]).hexdigest()
    assert result["source_status"]["sha256"] != module.sha256_file(module.STATUS_FILE)
    assert "private-value" not in json.dumps(result)


def test_main_loop_continues_after_invalid_runtime(tmp_path, monkeypatch, capsys):
    module = isolated_cycle(tmp_path, monkeypatch)
    module.RUNTIME_FILE.write_text('{"private-value":', encoding="utf-8")
    results = []
    class StopLoop(Exception):
        pass
    def wait_then_repair(seconds):
        assert seconds >= 30
        results.append(json.loads(module.HEARTBEAT_FILE.read_text())["status"])
        if len(results) == 2:
            raise StopLoop
        write_json(module.RUNTIME_FILE, safe_runtime())
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        write_json(module.STATUS_FILE, safe_status(datetime.now(timezone.utc)))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    monkeypatch.setattr(module, "acquire_lock", lambda **kwargs: True)
    monkeypatch.setattr(module.time, "sleep", wait_then_repair)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--loop"])
    with pytest.raises(StopLoop):
        module.main()
    assert results == ["BLOCKED", "PASS"]
    assert "private-value" not in capsys.readouterr().out


def test_real_isolated_process_survives_bad_input_and_runs_no_orders_child(tmp_path):
    root = tmp_path / "isolated observation stack"
    source = root / "code" / "execution" / SCRIPT.name
    source.parent.mkdir(parents=True)
    shutil.copy2(SCRIPT, source)
    (root / "config").mkdir()
    (root / "config" / "runtime_control.json").write_text('{"private-value":', encoding="utf-8")
    child = root / "code" / "execution" / "alpaca_paper_executor.py"
    child.write_text('''import json, os, sys
from pathlib import Path
from datetime import datetime, timezone
assert sys.argv[1:] == ["--no-orders"]
root = Path(os.environ["LUMA_STACK_ROOT"])
path = root / "out" / "execution" / "alpaca_paper_status.json"
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps({"generated_utc": datetime.now(timezone.utc).isoformat(),
    "mode": "ALPACA_PAPER", "observation_only": True, "observation_completed": True,
    "paper_enabled": True, "allow_live_orders": False}), encoding="utf-8")
print("private-child-output-not-forwarded")
''', encoding="utf-8")
    probe = '''import json, runpy, socket, sys
from pathlib import Path
def forbidden(*args, **kwargs):
    raise AssertionError("network attempted")
socket.create_connection = forbidden
m = runpy.run_path(sys.argv[1], run_name="isolated_observer")
root = m["ROOT"]
first = m["run_cycle"]()
assert first["status"] == "BLOCKED"
assert not m["STATUS_FILE"].exists()
m["RUNTIME_FILE"].write_text(json.dumps({"mode":"paper","paper_enabled":True,
    "allow_live_orders":False,"kill_switch":True}), encoding="utf-8")
second = m["run_cycle"]()
assert second["status"] == "PASS"
assert second["runtime_capture"]["unchanged"] is True
assert second["execution_authorized"] is False
assert not (root / "out" / "paper_trade_ledger.jsonl").exists()
print(json.dumps({"statuses":[first["status"],second["status"]],
    "child_args":second["child_args"],"execution_authorized":False,
    "fixture_only":True}))
'''
    env = {name: os.environ[name] for name in ("SystemRoot", "TEMP", "TMP", "PATH")
           if name in os.environ}
    env["LUMA_STACK_ROOT"] = str(root)
    completed = subprocess.run([sys.executable, "-I", "-c", probe, str(source)],
                               cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20)
    assert completed.returncode == 0, completed.stderr
    assert "private-" not in completed.stdout + completed.stderr
    assert json.loads(completed.stdout) == {"statuses": ["BLOCKED", "PASS"],
        "child_args": ["--no-orders"], "execution_authorized": False, "fixture_only": True}


@pytest.mark.parametrize("raw", [b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}',
                                b'{"x":1e999}', b'{"x":-1e999}',
                                b'{"nested":{"allow":false,"allow":true}}'])
def test_input_snapshot_rejects_ambiguous_or_nonfinite_numbers(tmp_path, raw):
    module = load_module()
    path = tmp_path / "input.json"
    path.write_bytes(raw)
    with pytest.raises(module.InputCaptureError, match="^invalid_json$"):
        module.read_input_snapshot(path)


def test_input_snapshot_preserves_finite_values_and_exact_raw_hash(tmp_path):
    module = load_module()
    path = tmp_path / "input.json"
    raw = b'\xef\xbb\xbf{"x":1.25,"y":1e2,"n":5,"ok":true}\n'
    path.write_bytes(raw)
    value, digest = module.read_input_snapshot(path)
    assert value == {"x": 1.25, "y": 100.0, "n": 5, "ok": True}
    assert digest == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("timestamp", ["0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59"])
def test_out_of_range_child_timestamp_records_blocked_cycle(tmp_path, monkeypatch, timestamp):
    module = isolated_cycle(tmp_path, monkeypatch)
    def fake_child(*args, **kwargs):
        from types import SimpleNamespace
        write_json(module.STATUS_FILE, {**safe_status(datetime.now(timezone.utc)),
                                       "generated_utc": timestamp})
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(module.subprocess, "run", fake_child)
    result = module.run_cycle()
    assert result["status"] == "BLOCKED"
    assert "status_not_generated_in_current_cycle" in result["blockers"]
    assert result["source_status"]["generated_utc"] is None
