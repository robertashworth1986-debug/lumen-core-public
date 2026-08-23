from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_FBLH_PROVIDER_UNIVERSE_SNAPSHOT.py"
UNIVERSE = ROOT / "config" / "trading_fblh_universe_v1.json"


def load_module():
    spec = importlib.util.spec_from_file_location("fblh_provider_universe_snapshot", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def eligible_asset(symbol: str) -> dict[str, object]:
    return {
        "symbol": symbol,
        "class": "us_equity",
        "status": "active",
        "tradable": True,
        "fractionable": True,
        "shortable": True,
        "easy_to_borrow": True,
    }


def test_snapshot_accepts_only_the_exact_compliant_panel():
    module = load_module()
    universe = module.load_json(UNIVERSE)
    assets = [eligible_asset(symbol) for symbol in universe["symbols"]]

    snapshot = module.build_snapshot(
        universe,
        assets,
        reference=datetime(2026, 8, 22, 12, tzinfo=timezone.utc),
    )

    assert snapshot["gate_pass"] is True
    assert snapshot["expected_symbols"] == universe["symbols"]
    assert [row["symbol"] for row in snapshot["accepted_assets"]] == universe["symbols"]
    assert snapshot["rejected_assets"] == []
    assert snapshot["credentials_recorded"] is False
    assert snapshot["execution_authorized"] is False
    assert snapshot["capital_movement_allowed"] is False


def test_snapshot_rejects_missing_short_and_borrow_eligibility():
    module = load_module()
    universe = module.load_json(UNIVERSE)
    assets = [eligible_asset(symbol) for symbol in universe["symbols"]]
    assets[0]["shortable"] = False
    assets[0]["easy_to_borrow"] = False

    snapshot = module.build_snapshot(universe, assets)

    assert snapshot["gate_pass"] is False
    assert snapshot["rejected_assets"] == [
        {
            "symbol": universe["symbols"][0],
            "reasons": ["SHORTABLE_REQUIRED", "EASY_TO_BORROW_REQUIRED"],
        }
    ]
