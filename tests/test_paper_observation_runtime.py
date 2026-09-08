import importlib.util
import json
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
                                       started_utc=now, finished_utc=now, status_path=path)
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
                                       started_utc=now, finished_utc=now, status_path=path)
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
