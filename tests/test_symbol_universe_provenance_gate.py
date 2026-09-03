import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "code" / "execution" / "symbol_universe_guard.py"
EXECUTOR = ROOT / "code" / "execution" / "alpaca_paper_executor.py"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_dataset_and_registry_only_rows_remain_research_only():
    guard = load_module("symbol_universe_guard_partition", GUARD)
    rows = [
        {"symbol": "AAPL", "sources": ["ALPACA"], "evidence_set": ["LIVE_ENUMERATION"]},
        {"symbol": "BTCUSD", "sources": ["KRAKEN"], "evidence_set": ["LIVE_ENUMERATION"]},
        {"symbol": "CSV", "sources": ["DATASET"], "evidence_set": ["MEASURED_DATASET_SYMBOL"]},
        {"symbol": "TANH", "sources": ["LOCAL_REGISTRY"], "evidence_set": ["LOCAL_REGISTRY"]},
    ]

    executable, held = guard.partition_provider_enumerated_rows(rows)

    assert [row["symbol"] for row in executable] == ["AAPL", "BTCUSD"]
    assert [row["symbol"] for row in held] == ["CSV", "TANH"]
    assert all(row["execution_eligible"] for row in executable)
    assert not any(row["execution_eligible"] for row in held)


def test_normalize_symbols_treats_a_single_string_as_one_symbol():
    guard = load_module("symbol_universe_guard_string", GUARD)

    assert guard.normalize_symbols("AAPL") == ["AAPL"]


class FakeClient:
    def __init__(self, assets):
        self.assets = assets

    def list_active_us_equity_assets(self):
        return self.assets


class ObservationClient(FakeClient):
    def get_account(self):
        return {"equity": "10000", "cash": "10000", "buying_power": "10000"}

    def list_positions(self):
        return []

    def get_snapshots(self, symbols):
        return {}

    def get_clock(self):
        return {"is_open": False}

    def list_open_orders(self):
        return []

    def submit_buy(self, *args, **kwargs):
        raise AssertionError("observation must not submit orders")

    close_position = cancel_order = submit_buy


@pytest.mark.parametrize("mode", ["no_orders", "status_only"])
def test_observation_cycle_cannot_launch_reporting_jobs(tmp_path, monkeypatch, mode):
    executor = load_module("alpaca_observation_reports", EXECUTOR)
    for name in ("STATE_FILE", "STATUS_FILE", "LEDGER_FILE", "EXECUTION_INTENT_FILE", "ADAPTIVE_UNIVERSE_FILE"):
        monkeypatch.setattr(executor, name, tmp_path / f"{name}.json")
    executor.STATE_FILE.write_text(json.dumps({
        "last_report_refresh_ts": 10.0, "last_evidence_pack_refresh_ts": 20.0,
    }), encoding="utf-8")
    executor.EXECUTION_INTENT_FILE.write_text(json.dumps(intent_manifest("AAPL")), encoding="utf-8")

    def forbidden_report(*args, **kwargs):
        raise AssertionError("reporting ran on the observation critical path")

    monkeypatch.setattr(executor, "run_periodic_artifacts", forbidden_report)
    client = ObservationClient([{"symbol": "AAPL", "class": "us_equity", "tradable": True, "fractionable": True}])
    result = executor.execute_once(
        client, {"mode": "paper", "paper_enabled": True, "allow_live_orders": False, "kill_switch": True},
        {"symbols": ["AAPL"], "symbol_mode": "STATIC"}, {},
        SimpleNamespace(no_orders=mode == "no_orders", status_only=mode == "status_only"),
    )
    state = json.loads(executor.STATE_FILE.read_text(encoding="utf-8"))
    assert state["symbol_universe_gate_pass"] is True
    assert state["last_report_refresh_ts"] == 10.0
    assert state["last_evidence_pack_refresh_ts"] == 20.0
    assert "artifact_refresh=deferred_observation_only" in result["status_note"]
    assert result.get("last_order_result") is None
    assert executor.STATUS_FILE.exists()
    assert not executor.LEDGER_FILE.exists()


def test_normal_cycle_keeps_existing_reporting_route(tmp_path, monkeypatch):
    executor = load_module("alpaca_normal_reports", EXECUTOR)
    for name in ("STATE_FILE", "STATUS_FILE", "LEDGER_FILE", "EXECUTION_INTENT_FILE", "ADAPTIVE_UNIVERSE_FILE"):
        monkeypatch.setattr(executor, name, tmp_path / f"{name}.json")
    executor.EXECUTION_INTENT_FILE.write_text(json.dumps(intent_manifest("AAPL")), encoding="utf-8")
    calls = []

    def reports(*args):
        calls.append(args)
        return 50.0, 60.0, ["report_refresh=ok"]

    monkeypatch.setattr(executor, "run_periodic_artifacts", reports)
    executor.execute_once(
        ObservationClient([]), {"mode": "paper", "paper_enabled": False, "allow_live_orders": False},
        {"symbols": ["AAPL"], "enabled": False}, {}, SimpleNamespace(no_orders=False, status_only=False),
    )
    state = json.loads(executor.STATE_FILE.read_text(encoding="utf-8"))
    assert len(calls) == 1
    assert state["last_report_refresh_ts"] == 50.0
    assert state["last_evidence_pack_refresh_ts"] == 60.0


def test_status_replacement_exposes_only_complete_old_or_new_json(tmp_path, monkeypatch):
    executor = load_module("alpaca_atomic_status", EXECUTOR)
    target = tmp_path / "status.json"
    target.write_text('{"generation": "old"}', encoding="utf-8")
    original_replace = executor.os.replace

    def checked_replace(temporary, destination):
        assert destination == target
        assert json.loads(target.read_text(encoding="utf-8")) == {"generation": "old"}
        assert json.loads(Path(temporary).read_text(encoding="utf-8")) == {"generation": "new"}
        original_replace(temporary, destination)

    monkeypatch.setattr(executor.os, "replace", checked_replace)
    executor.save_json(target, {"generation": "new"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"generation": "new"}
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize("failure", ["serialization", "replace"])
def test_failed_status_write_preserves_last_complete_receipt(tmp_path, monkeypatch, failure):
    executor = load_module("alpaca_failed_write", EXECUTOR)
    target = tmp_path / "status.json"
    original = b'{"generation": "old"}'
    target.write_bytes(original)

    def failed_replace(*args):
        raise PermissionError("fixture publication failure")

    if failure == "replace":
        monkeypatch.setattr(executor.os, "replace", failed_replace)
    payload = {"unsupported": object()} if failure == "serialization" else {"generation": "new"}
    with pytest.raises((TypeError, PermissionError)):
        executor.save_json(target, payload)
    assert target.read_bytes() == original
    assert list(tmp_path.glob("*.tmp")) == []


def intent_manifest(*symbols):
    return {
        "schema": "paper_execution_intent_universe_v1",
        "status": "ACTIVE_PAPER_RESEARCH_ONLY",
        "venue": "ALPACA_PAPER",
        "symbols": [
            {"symbol": symbol, "execution_intent_approved": True}
            for symbol in symbols
        ],
        "authority": {
            "paper_observation_only": True,
            "live_orders_allowed": False,
            "capital_movement_allowed": False,
        },
    }


def test_executor_intersects_requested_symbols_with_active_alpaca_inventory():
    executor = load_module("alpaca_paper_executor_symbol_gate", EXECUTOR)
    client = FakeClient(
        [
            {"symbol": "AAPL", "class": "us_equity", "tradable": True, "fractionable": True},
            {"symbol": "MSFT", "class": "us_equity", "tradable": True, "fractionable": True},
            {"symbol": "BRK.B", "class": "us_equity", "tradable": True, "fractionable": False},
        ]
    )

    resolution = executor.resolve_symbol_universe(
        client,
        {"symbols": ["AAPL", "CSV", "TANH", "BTCUSD"], "snapshot_scan_limit": 50},
        intent_manifest("AAPL", "MSFT"),
    )

    assert resolution["symbols"] == ["AAPL"]
    assert resolution["gate_pass"] is True
    assert resolution["requested_count"] == 4
    assert resolution["rejected_count"] == 3
    assert resolution["intent_rejected_count"] == 3
    assert resolution["provider_rejected_count"] == 0
    assert resolution["execution_intent_manifest_valid"] is True
    assert resolution["provider_symbol_count"] == 2


def test_executor_rejects_provider_symbols_without_explicit_execution_intent():
    executor = load_module("alpaca_paper_executor_intent_collision", EXECUTOR)
    provider_symbols = ["SPY", "QQQ", "CSV", "EXP", "TAN"]
    client = FakeClient(
        [
            {"symbol": symbol, "class": "us_equity", "tradable": True, "fractionable": True}
            for symbol in provider_symbols
        ]
    )

    resolution = executor.resolve_symbol_universe(
        client,
        {"symbols": provider_symbols, "snapshot_scan_limit": 50},
        intent_manifest("SPY", "QQQ"),
    )

    assert resolution["symbols"] == ["SPY", "QQQ"]
    assert resolution["gate_pass"] is True
    assert resolution["intent_rejected_count"] == 3
    assert resolution["provider_rejected_count"] == 0


def test_executor_fails_closed_when_provider_inventory_is_unavailable():
    executor = load_module("alpaca_paper_executor_symbol_gate_empty", EXECUTOR)

    resolution = executor.resolve_symbol_universe(
        FakeClient([]),
        {"symbols": ["AAPL", "MSFT"]},
        intent_manifest("AAPL", "MSFT"),
    )

    assert resolution["symbols"] == []
    assert resolution["gate_pass"] is False
    assert resolution["rejected_count"] == 2
    assert resolution["provider_symbol_count"] == 0


def test_executor_uses_explicit_intent_when_no_universe_is_requested():
    executor = load_module("alpaca_paper_executor_symbol_gate_fallback", EXECUTOR)

    resolution = executor.resolve_symbol_universe(
        FakeClient(
            [
                {"symbol": "AAPL", "class": "us_equity", "tradable": True, "fractionable": True},
                {"symbol": "MSFT", "class": "us_equity", "tradable": True, "fractionable": True},
            ]
        ),
        {"symbols": [], "symbol_mode": "STATIC"},
        intent_manifest("AAPL"),
    )

    assert resolution["symbols"] == ["AAPL"]
    assert resolution["gate_pass"] is True
    assert resolution["source"] == "execution_intent_intersect_alpaca_active_assets"


def test_executor_fails_closed_without_valid_execution_intent():
    executor = load_module("alpaca_paper_executor_missing_intent", EXECUTOR)
    resolution = executor.resolve_symbol_universe(
        FakeClient(
            [
                {"symbol": "AAPL", "class": "us_equity", "tradable": True, "fractionable": True},
            ]
        ),
        {"symbols": ["AAPL"]},
        {},
    )

    assert resolution["symbols"] == []
    assert resolution["gate_pass"] is False
    assert resolution["execution_intent_manifest_valid"] is False
    assert resolution["execution_intent_gate"] == "INVALID_OR_MISSING_EXECUTION_INTENT_MANIFEST"


def test_runtime_symbols_match_the_versioned_execution_intent_manifest():
    runtime = json.loads(
        (ROOT / "config" / "paper_trader_runtime.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(
        (ROOT / "config" / "paper_execution_intent_universe_v1.json").read_text(
            encoding="utf-8"
        )
    )
    approved = {
        row["symbol"]
        for row in manifest["symbols"]
        if row.get("execution_intent_approved") is True
    }

    assert set(runtime["symbols"]) == approved
    assert runtime["symbol_count"] == len(approved)
    assert runtime["symbols_count"] == len(approved)
    assert runtime["execution_intent_manifest"] == (
        "config/paper_execution_intent_universe_v1.json"
    )
    assert {"CSV", "EXP", "TAN"}.isdisjoint(approved)
