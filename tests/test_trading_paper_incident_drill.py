import importlib.util
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "RUN_TRADING_PAPER_INCIDENT_DRILL.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_paper_incident_drill", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def configure(monkeypatch, module, tmp_path: Path):
    root = tmp_path / "stack"
    runtime = root / "config" / "runtime_control.json"
    source = root / "code" / "detector.py"
    runtime.parent.mkdir(parents=True, exist_ok=True)
    source.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_text('{"mode":"paper","kill_switch":true}\n', encoding="utf-8")
    source.write_text("SAFE = True\n", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "RUNTIME_FILE", runtime)
    monkeypatch.setattr(module, "SOURCE_FILES", (source, runtime))
    return runtime


def test_incident_drill_detects_all_injections_without_mutating_runtime(monkeypatch, tmp_path):
    module = load_module()
    runtime = configure(monkeypatch, module, tmp_path)
    original = runtime.read_bytes()

    result = module.run_drill(datetime.now(timezone.utc))

    assert result["gate_pass"] is True
    assert result["detected_count"] == result["scenario_count"] == 8
    assert result["canonical_runtime_unchanged"] is True
    assert runtime.read_bytes() == original
    assert result["external_calls_made"] is False
    assert result["orders_submitted"] is False
    assert result["execution_authorized"] is False


def test_incident_drill_fails_when_runtime_detector_does_not_block(monkeypatch, tmp_path):
    module = load_module()
    configure(monkeypatch, module, tmp_path)
    monkeypatch.setattr(module, "build_heartbeat", lambda **kwargs: {"status": "PASS", "blockers": []})

    result = module.run_drill(datetime.now(timezone.utc))

    assert result["gate_pass"] is False
    assert "one_or_more_injected_failures_not_detected" in result["blockers"]
    assert result["execution_authorized"] is False
