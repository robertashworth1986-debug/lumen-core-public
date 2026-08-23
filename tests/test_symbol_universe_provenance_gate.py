import importlib.util
import json
from pathlib import Path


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
