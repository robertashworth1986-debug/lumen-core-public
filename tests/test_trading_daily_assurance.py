import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "REFRESH_TRADING_DAILY_ASSURANCE.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_daily_assurance", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def configure(monkeypatch, module, tmp_path: Path, reference: datetime):
    root = tmp_path / "stack"
    scripts = [root / "secret.py", root / "security.py", root / "incident.py"]
    for script in scripts:
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("SAFE = True\n", encoding="utf-8")
    secret = root / "out" / "secret.json"
    security = root / "out" / "security.json"
    incident = root / "out" / "incident.json"
    write_json(
        secret,
        {
            "schema": "lumencore.workspace_secret_value_audit.v1",
            "generated_utc": reference.isoformat(),
            "mode": "check",
            "finding_count": 0,
            "values_omitted": True,
        },
    )
    write_json(
        security,
        {
            "generated_utc": reference.isoformat(),
            "gate_pass": True,
            "execution_authorized": False,
        },
    )
    write_json(
        incident,
        {
            "generated_utc": reference.isoformat(),
            "gate_pass": True,
            "canonical_runtime_unchanged": True,
            "external_calls_made": False,
            "orders_submitted": False,
            "execution_authorized": False,
        },
    )
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "SECRET_AUDIT_SCRIPT", scripts[0])
    monkeypatch.setattr(module, "SECURITY_REVIEW_SCRIPT", scripts[1])
    monkeypatch.setattr(module, "INCIDENT_DRILL_SCRIPT", scripts[2])
    monkeypatch.setattr(module, "SECRET_AUDIT_RECEIPT", secret)
    monkeypatch.setattr(module, "SECURITY_REVIEW_RECEIPT", security)
    monkeypatch.setattr(module, "INCIDENT_DRILL_RECEIPT", incident)
    monkeypatch.setattr(module, "SOURCE_FILES", tuple(scripts))
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    return secret, security, incident


def test_daily_assurance_passes_only_current_bounded_receipts(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 3, 18, 0, tzinfo=timezone.utc)
    configure(monkeypatch, module, tmp_path, reference)
    commands: list[list[str]] = []

    result = module.refresh_assurance(
        reference,
        command_runner=lambda command: commands.append(command) or 0,
    )

    assert result["status"] == "PASS"
    assert result["gate_pass"] is True
    assert len(commands) == 3
    assert result["external_calls_made"] is False
    assert result["orders_submitted"] is False
    assert result["execution_authorized"] is False


def test_daily_assurance_fails_closed_on_stale_or_unsafe_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 3, 18, 0, tzinfo=timezone.utc)
    _, security, _ = configure(monkeypatch, module, tmp_path, reference)
    payload = json.loads(security.read_text(encoding="utf-8"))
    payload["generated_utc"] = "2026-09-02T18:00:00Z"
    payload["execution_authorized"] = True
    write_json(security, payload)

    result = module.refresh_assurance(reference, command_runner=lambda command: 0)

    assert result["gate_pass"] is False
    assert "all_receipts_generated_in_current_run" in result["blockers"]
    assert "security_review_passed_without_execution_authority" in result["blockers"]
    assert result["execution_authorized"] is False
