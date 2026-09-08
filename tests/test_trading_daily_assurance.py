import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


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
            "schema": "trading_security_review_v1",
            "review_scope": "PAPER_CONTROL_PLANE_ONLY",
            "generated_utc": reference.isoformat(),
            "gate_pass": True,
            "execution_authorized": False,
        },
    )
    write_json(
        incident,
        {
            "schema": "trading_paper_incident_drill_v1",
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


def current_runner(paths, reference, *, change=None):
    pending = iter(enumerate(paths))

    def run(command):
        index, path = next(pending)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["generated_utc"] = reference.isoformat()
        payload["test_refresh_sequence"] = index
        write_json(path, payload)
        if change is not None:
            change(index, path, payload)
        return 0

    return run


def test_daily_assurance_passes_only_current_bounded_receipts(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 3, 18, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    commands: list[list[str]] = []
    runner = current_runner(paths, reference)

    result = module.refresh_assurance(
        reference,
        command_runner=lambda command: commands.append(command) or runner(command),
    )

    assert result["status"] == "PASS"
    assert result["gate_pass"] is True
    assert len(commands) == 3
    assert result["external_calls_made"] is False
    assert result["orders_submitted"] is False
    assert result["execution_authorized"] is False
    assert all(step["receipt_changed"] for step in result["steps"])
    assert all(len(step["receipt_sha256"]) == 64 for step in result["steps"])
    assert result["source_hashes"] == result["source_hashes_after"]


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


def test_noop_cannot_reuse_even_same_timestamp_receipts(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    configure(monkeypatch, module, tmp_path, reference)
    result = module.refresh_assurance(reference, command_runner=lambda command: 0)
    assert all(s["receipt_generated_in_current_run"] for s in result["steps"])
    assert "all_receipts_changed" in result["blockers"]
    assert result["gate_pass"] is False


@pytest.mark.parametrize("stamp", ["2099-01-01T00:00:00Z", "2026-09-08T02:59:59Z",
                                    "2026-09-08T03:00:00", "not a date", None])
def test_only_timestamps_inside_command_window_are_accepted(monkeypatch, tmp_path, stamp):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    def change(index, path, payload):
        if index == 1:
            write_json(path, {**payload, "generated_utc": stamp})

    result = module.refresh_assurance(reference, command_runner=current_runner(paths, reference, change=change))
    assert "all_receipts_generated_in_current_run" in result["blockers"]
    assert result["gate_pass"] is False


def test_step_receipt_cannot_borrow_an_earlier_steps_time(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    clock = iter(reference + timedelta(seconds=s) for s in (0, 1, 2, 3, 4, 5, 6))
    monkeypatch.setattr(module, "now_utc", lambda: next(clock))
    result = module.refresh_assurance(reference, command_runner=current_runner(paths, reference))
    assert result["steps"][0]["receipt_generated_in_current_run"] is True
    assert result["steps"][1]["receipt_generated_in_current_run"] is False
    assert result["gate_pass"] is False


@pytest.mark.parametrize("count", [None, False, True, -1, 1, "0", 0.0, "not a count", "missing"])
def test_finding_count_must_be_explicit_integer_zero(monkeypatch, tmp_path, count):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    def change(index, path, payload):
        if index == 0:
            if count == "missing":
                payload.pop("finding_count")
            else:
                payload["finding_count"] = count
            write_json(path, payload)

    result = module.refresh_assurance(reference, command_runner=current_runner(paths, reference, change=change))
    assert "secret_audit_clean_without_value_disclosure" in result["blockers"]
    assert result["gate_pass"] is False


@pytest.mark.parametrize("bad", [b'{bad secret-value-must-not-leak', b'[]', b'null', b'\xff',
                                 b'{"gate_pass":false,"gate_pass":true}', b'{"value":NaN}',
                                 b'{"nested":{"x":1,"x":2}}', b'x' * (1024 * 1024 + 1), None],
                         ids=["malformed", "array", "null", "invalid_utf8", "duplicate",
                              "nonfinite", "nested_duplicate", "oversized", "missing"])
def test_unreadable_receipt_produces_fresh_blocked_summary(monkeypatch, tmp_path, bad):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    def change(index, path, payload):
        if index == 1:
            if bad is None:
                path.unlink()
            else:
                path.write_bytes(bad)

    result = module.refresh_assurance(reference, command_runner=current_runner(paths, reference, change=change))
    assert len(result["steps"]) == 3
    assert result["generated_utc"] == module.iso_utc(reference)
    assert "all_receipts_readable" in result["blockers"]
    assert result["steps"][1]["receipt_error_type"]
    assert result["steps"][1]["receipt_sha256"] is None
    assert result["status"] == "BLOCKED"
    assert "secret-value-must-not-leak" not in json.dumps(result)
    assert result["execution_authorized"] is False
    output = tmp_path / "summary.json"
    module.atomic_json(output, {"status": "PASS", "gate_pass": True})
    module.atomic_json(output, result)
    assert json.loads(output.read_text())["gate_pass"] is False


@pytest.mark.parametrize("index,key,value", [(0, "schema", "wrong"), (1, "schema", "wrong"),
                                            (1, "review_scope", "LIVE"), (2, "schema", "wrong")])
def test_other_receipt_schemas_and_scopes_cannot_pass(monkeypatch, tmp_path, index, key, value):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    def change(step, path, payload):
        if step == index:
            write_json(path, {**payload, key: value})

    result = module.refresh_assurance(reference, command_runner=current_runner(paths, reference, change=change))
    assert result["gate_pass"] is False


@pytest.mark.parametrize("fault", ["missing_source", "changed_source", "command_error", "command_exception"])
def test_source_and_command_failures_cannot_pass(monkeypatch, tmp_path, fault):
    module = load_module()
    reference = datetime(2026, 9, 8, 3, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    if fault == "missing_source":
        module.SECURITY_REVIEW_SCRIPT.unlink()
    runner = current_runner(paths, reference)

    def run(command):
        result = runner(command)
        if command[1] == str(module.SECURITY_REVIEW_SCRIPT):
            if fault == "changed_source":
                module.SECURITY_REVIEW_SCRIPT.write_text("CHANGED = True\n")
            if fault == "command_exception":
                raise RuntimeError("secret-value-must-not-leak")
            if fault == "command_error":
                return 1
        return result

    result = module.refresh_assurance(reference, command_runner=run)
    assert result["gate_pass"] is False
    assert "secret-value-must-not-leak" not in json.dumps(result)
    assert len(result["steps"]) == 3
    if fault.endswith("source"):
        assert "critical_sources_present_and_unchanged" in result["blockers"]
    else:
        assert "all_steps_completed" in result["blockers"]
