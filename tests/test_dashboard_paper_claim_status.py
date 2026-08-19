import importlib.util
import json
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "code" / "dashboard_unified_refresh.py"


def load_module():
    spec = importlib.util.spec_from_file_location("dashboard_unified_refresh_claim_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_paper_ledger_does_not_claim_live_execution(tmp_path, monkeypatch):
    module = load_module()
    state = tmp_path / "paper_state.json"
    runtime = tmp_path / "paper_runtime.json"
    authority = tmp_path / "runtime_control.json"
    ledger = tmp_path / "paper_ledger.jsonl"
    output = tmp_path / "rolling_performance.json"

    write_json(state, {"mode": "paper", "paper_enabled": True})
    write_json(runtime, {"mode": "paper", "paper_enabled": True, "enabled": True})
    write_json(
        authority,
        {
            "mode": "paper",
            "paper_enabled": True,
            "allow_live_orders": False,
            "kill_switch": True,
        },
    )
    ledger.write_text('{"equity": 100000, "pnl": 0}\n', encoding="utf-8")

    monkeypatch.setattr(module, "PAPER_STATE_CANDIDATES", [state])
    monkeypatch.setattr(module, "PAPER_RUNTIME_CANDIDATES", [runtime])
    monkeypatch.setattr(module, "PAPER_LEDGER_CANDIDATES", [ledger])
    monkeypatch.setattr(module, "CTRL_PATH", authority)
    monkeypatch.setattr(module, "ROLLING_PERF_PATH", output)

    result = module.build_paper_metrics()

    assert result["runtime_active"] is True
    assert result["paper_enabled"] is True
    assert result["live_now"] is False
    assert result["live_orders_enabled"] is False
    assert result["execution_mode"] == "paper"
    assert result["claim_status"] == "PAPER_ONLY"


def test_live_claim_requires_both_authority_and_runtime_opt_in(tmp_path, monkeypatch):
    module = load_module()
    state = tmp_path / "live_state.json"
    runtime = tmp_path / "live_runtime.json"
    authority = tmp_path / "runtime_control.json"
    ledger = tmp_path / "ledger.jsonl"
    output = tmp_path / "rolling_performance.json"

    write_json(state, {"mode": "live"})
    write_json(runtime, {"mode": "live", "allow_live_orders": True})
    write_json(
        authority,
        {"mode": "live", "allow_live_orders": True, "kill_switch": False},
    )
    ledger.write_text("", encoding="utf-8")

    monkeypatch.setattr(module, "PAPER_STATE_CANDIDATES", [state])
    monkeypatch.setattr(module, "PAPER_RUNTIME_CANDIDATES", [runtime])
    monkeypatch.setattr(module, "PAPER_LEDGER_CANDIDATES", [ledger])
    monkeypatch.setattr(module, "CTRL_PATH", authority)
    monkeypatch.setattr(module, "ROLLING_PERF_PATH", output)

    result = module.build_paper_metrics()

    assert result["live_now"] is True
    assert result["live_orders_enabled"] is True
    assert result["claim_status"] == "LIVE_ORDERS_ENABLED"
