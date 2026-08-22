import importlib.util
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
    )

    assert resolution["symbols"] == ["AAPL"]
    assert resolution["gate_pass"] is True
    assert resolution["requested_count"] == 4
    assert resolution["rejected_count"] == 3
    assert resolution["provider_symbol_count"] == 2


def test_executor_fails_closed_when_provider_inventory_is_unavailable():
    executor = load_module("alpaca_paper_executor_symbol_gate_empty", EXECUTOR)

    resolution = executor.resolve_symbol_universe(
        FakeClient([]),
        {"symbols": ["AAPL", "MSFT"]},
    )

    assert resolution["symbols"] == []
    assert resolution["gate_pass"] is False
    assert resolution["rejected_count"] == 2
    assert resolution["provider_symbol_count"] == 0


def test_executor_uses_provider_inventory_when_no_universe_is_requested():
    executor = load_module("alpaca_paper_executor_symbol_gate_fallback", EXECUTOR)

    resolution = executor.resolve_symbol_universe(
        FakeClient(
            [
                {"symbol": "AAPL", "class": "us_equity", "tradable": True, "fractionable": True},
                {"symbol": "MSFT", "class": "us_equity", "tradable": True, "fractionable": True},
            ]
        ),
        {"symbols": [], "symbol_mode": "STATIC"},
    )

    assert resolution["symbols"] == ["AAPL", "MSFT"]
    assert resolution["gate_pass"] is True
    assert resolution["source"] == "alpaca_active_assets"
