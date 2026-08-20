import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_production_slo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def configure(monkeypatch, module, tmp_path: Path, reference: datetime) -> dict[str, Path]:
    root = tmp_path / "stack"
    paths = {
        "policy": root / "config" / "policy.json",
        "runtime": root / "config" / "runtime.json",
        "paper": root / "out" / "paper.json",
        "watchdog": root / "out" / "watchdog.json",
        "queue": root / "out" / "queue.json",
        "security": root / "out" / "security.json",
        "incident": root / "out" / "incident.json",
        "rolling": root / "out" / "rolling.json",
        "history": root / "out" / "history.jsonl",
        "output": root / "out" / "latest.json",
        "review": root / "out" / "review.json",
        "source": root / "code" / "collector.py",
    }
    policy = {
        "schema": "trading_production_slo_policy_v1",
        "sample_interval_seconds": 300,
        "source_freshness_seconds": {
            "paper_observation": 900,
            "claim_watchdog": 60,
            "security_review": 86400,
            "incident_drill": 86400,
        },
        "paper_operations_history_gate": {
            "minimum_observation_hours": 24,
            "minimum_samples": 288,
            "minimum_availability_pct": 99,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 30,
            "minimum_samples": 8640,
            "minimum_availability_pct": 99.9,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "claim_boundary": "fixture",
    }
    write_json(paths["policy"], policy)
    write_json(paths["runtime"], {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    })
    write_json(paths["paper"], {
        "generated_utc": reference.isoformat(),
        "status": "PASS",
        "observation_only": True,
        "child_args": ["--no-orders"],
        "execution_authorized": False,
    })
    write_json(paths["watchdog"], {
        "checked_utc": reference.isoformat(),
        "claim_safe": True,
        "rolling_claim_safe": True,
        "portal_claim_safe": True,
        "execution_authorized": False,
    })
    write_json(paths["queue"], {
        "schema": "luma_live_operator_queue_v2",
        "queue_enabled": False,
        "queue_status": "DISABLED",
        "queue_count": 0,
        "tickets": [],
    })
    write_json(paths["security"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["incident"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["rolling"], {
        "live_now": False,
        "live_orders_enabled": False,
        "claim_status": "PAPER_ONLY",
        "execution_mode": "paper",
    })
    paths["source"].parent.mkdir(parents=True, exist_ok=True)
    paths["source"].write_text("SAFE = True\n", encoding="utf-8")

    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "POLICY_FILE", paths["policy"])
    monkeypatch.setattr(module, "RUNTIME_FILE", paths["runtime"])
    monkeypatch.setattr(module, "PAPER_OBSERVATION_FILE", paths["paper"])
    monkeypatch.setattr(module, "CLAIM_WATCHDOG_FILE", paths["watchdog"])
    monkeypatch.setattr(module, "QUEUE_FILE", paths["queue"])
    monkeypatch.setattr(module, "SECURITY_REVIEW_FILE", paths["security"])
    monkeypatch.setattr(module, "INCIDENT_DRILL_FILE", paths["incident"])
    monkeypatch.setattr(module, "ROLLING_PERFORMANCE_FILE", paths["rolling"])
    monkeypatch.setattr(module, "HISTORY_FILE", paths["history"])
    monkeypatch.setattr(module, "OUTPUT_FILE", paths["output"])
    monkeypatch.setattr(module, "INDEPENDENT_REVIEW_FILE", paths["review"])
    monkeypatch.setattr(module, "SOURCE_FILES", (paths["source"], paths["policy"]))
    monkeypatch.setattr(
        module,
        "OBSERVED_FILES",
        (
            paths["runtime"],
            paths["paper"],
            paths["watchdog"],
            paths["queue"],
            paths["security"],
            paths["incident"],
            paths["rolling"],
        ),
    )
    return paths


def test_collect_appends_hash_bound_healthy_sample_but_keeps_production_closed(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])

    assert result["sample_appended"] is True
    assert result["status"] == "ACCUMULATING"
    assert result["gate_pass"] is False
    assert result["independent_review_pass"] is False
    assert result["execution_authorized"] is False
    assert result["metrics"]["sample_count"] == 1
    assert rows[0]["healthy"] is True
    assert len(rows[0]["source_receipt_sha256"]) == 7
    assert verification["chain_valid"] is True


def test_collect_is_idempotent_within_same_bucket(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    first = module.collect(reference)
    second = module.collect(reference + timedelta(seconds=30))
    rows, verification = module.read_history(paths["history"])

    assert first["sample_appended"] is True
    assert second["sample_appended"] is False
    assert len(rows) == 1
    assert verification["chain_valid"] is True


def test_collect_blocks_on_tampered_history(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    rows = paths["history"].read_text(encoding="utf-8").splitlines()
    payload = json.loads(rows[0])
    payload["healthy"] = False
    paths["history"].write_text(json.dumps(payload) + "\n", encoding="utf-8")

    result = module.collect(reference + timedelta(minutes=5))

    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["gate_pass"] is False
    assert result["history"]["chain_valid"] is False
    assert result["execution_authorized"] is False


def test_summary_requires_full_window_and_zero_unsafe_observations():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
    ]
    policy = {
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }

    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is True
    assert summary["production_history_gate_pass"] is True

    rows[1]["unsafe_claim_observed"] = True
    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is False
    assert summary["production_history_gate_pass"] is False


def test_scheduled_launch_can_exit_cleanly_when_collector_owner_is_active(tmp_path, monkeypatch):
    module = load_module()
    lock = tmp_path / "collector.lock"
    write_json(lock, {"pid": 42})
    monkeypatch.setattr(module, "LOCK_FILE", lock)
    monkeypatch.setattr(module, "process_is_running", lambda pid: pid == 42)

    assert module.acquire_lock(exit_if_active=True) is False

    try:
        module.acquire_lock()
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("active SLO collector owner was not rejected")
