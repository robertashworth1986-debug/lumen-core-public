import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_TRADING_SECURITY_REVIEW.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_security_review", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def configure(monkeypatch, module, tmp_path: Path):
    root = tmp_path / "stack"
    paths = {
        "runtime": root / "config" / "runtime_control.json",
        "secret": root / "out" / "ops" / "secret.json",
        "risk": root / "out" / "ops" / "risk.json",
        "heartbeat": root / "out" / "execution" / "heartbeat.json",
        "queue": root / "out" / "execution" / "queue.json",
        "archive": root / "out" / "execution" / "archive.jsonl",
        "source_a": root / "code" / "source_a.py",
        "source_b": root / "code" / "source_b.py",
    }
    for path in (paths["source_a"], paths["source_b"]):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("SAFE = True\n", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "RUNTIME_FILE", paths["runtime"])
    monkeypatch.setattr(module, "SECRET_AUDIT_FILE", paths["secret"])
    monkeypatch.setattr(module, "CODE_RISK_FILE", paths["risk"])
    monkeypatch.setattr(module, "PAPER_HEARTBEAT_FILE", paths["heartbeat"])
    monkeypatch.setattr(module, "QUEUE_FILE", paths["queue"])
    monkeypatch.setattr(module, "QUEUE_ARCHIVE_FILE", paths["archive"])
    monkeypatch.setattr(module, "SOURCE_FILES", (paths["source_a"], paths["source_b"], paths["runtime"]))
    return paths


def seed_safe(module, paths: dict[str, Path], reference: datetime) -> None:
    write_json(paths["runtime"], {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    })
    write_json(paths["secret"], {
        "schema": "lumencore.workspace_secret_value_audit.v1",
        "generated_utc": reference.isoformat(),
        "mode": "check",
        "finding_count": 0,
        "values_omitted": True,
    })
    write_json(paths["risk"], {
        "posture": "GUARDED_REVIEW",
        "blockers": [],
        "file_count_with_risk_signals": 8,
    })
    write_json(paths["heartbeat"], {
        "generated_utc": reference.isoformat(),
        "status": "PASS",
        "observation_only": True,
        "child_args": ["--no-orders"],
        "order_submission_authorized": False,
        "execution_authorized": False,
    })
    queue = {
        "schema": module.QUEUE_SCHEMA,
        "queue_enabled": False,
        "queue_status": "DISABLED",
        "queue_count": 0,
        "tickets": [],
        "last_reconciliation": {"execution_authorized": False},
    }
    write_json(paths["queue"], queue)
    module.archive_snapshot(
        paths["archive"],
        queue,
        reason="test_reconciliation",
        observed_utc=reference,
        removed_ticket_count=0,
    )


def test_security_review_passes_for_hash_bound_fail_closed_paper_controls(monkeypatch, tmp_path):
    module = load_module()
    paths = configure(monkeypatch, module, tmp_path)
    reference = datetime.now(timezone.utc)
    seed_safe(module, paths, reference)

    review = module.build_review(reference)

    assert review["gate_pass"] is True
    assert review["blockers"] == []
    assert review["execution_authorized"] is False
    assert review["review_scope"] == "PAPER_CONTROL_PLANE_ONLY"


def test_security_review_fails_on_secret_finding_and_archive_tamper(monkeypatch, tmp_path):
    module = load_module()
    paths = configure(monkeypatch, module, tmp_path)
    reference = datetime.now(timezone.utc)
    seed_safe(module, paths, reference)
    secret = json.loads(paths["secret"].read_text(encoding="utf-8"))
    secret["finding_count"] = 1
    write_json(paths["secret"], secret)
    paths["archive"].write_text('{"tampered":true}\n', encoding="utf-8")

    review = module.build_review(reference)

    assert review["gate_pass"] is False
    assert "secret_value_audit_clean_and_current" in review["blockers"]
    assert "operator_archive_chain_valid" in review["blockers"]
    assert review["execution_authorized"] is False


def test_daily_accounting_review_blocker_propagates_without_arming_controls(monkeypatch, tmp_path):
    module = load_module()
    paths = configure(monkeypatch, module, tmp_path)
    reference = datetime.now(timezone.utc)
    seed_safe(module, paths, reference)
    write_json(paths["risk"], {
        "posture": "BLOCK_LEGACY_LIVE",
        "blockers": ["daily-loss input is cumulative PnL"],
        "file_count_with_risk_signals": 3,
    })
    runtime_before = paths["runtime"].read_bytes()
    review = module.build_review(reference)
    assert review["gate_pass"] is False
    assert review["blockers"] == ["legacy_risk_inventory_guarded"]
    assert review["execution_authorized"] is False
    assert paths["runtime"].read_bytes() == runtime_before
