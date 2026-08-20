import importlib.util
import json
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
