from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
CODE = ROOT / "code"
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))

from execution.alpaca_paper_executor import AlpacaPaperClient, load_api_keys
from execution.symbol_universe_guard import normalize_symbols, symbol_set_sha256


UNIVERSE_FILE = ROOT / "config" / "trading_fblh_universe_v1.json"
OUTPUT_FILE = ROOT / "docs" / "receipts" / "FBLH_PROVIDER_UNIVERSE_SNAPSHOT_2026-08-22.json"
SCHEMA = "fblh_provider_universe_snapshot_v1"


def load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_snapshot(
    universe: dict[str, Any],
    assets: list[dict[str, Any]],
    reference: datetime | None = None,
) -> dict[str, Any]:
    reference = reference or datetime.now(timezone.utc)
    expected = normalize_symbols(universe.get("symbols") or [])
    requirements = universe.get("provider_asset_requirements") or {}
    by_symbol = {
        str(row.get("symbol") or "").upper().strip(): row
        for row in assets
        if isinstance(row, dict) and str(row.get("symbol") or "").strip()
    }
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for symbol in expected:
        source = by_symbol.get(symbol)
        reasons: list[str] = []
        if source is None:
            reasons.append("MISSING_FROM_PROVIDER_INVENTORY")
        else:
            if str(source.get("status") or "active").lower() != str(requirements.get("status") or "active").lower():
                reasons.append("NOT_ACTIVE")
            if str(source.get("class") or source.get("asset_class") or "").lower() not in {"us_equity", "equity"}:
                reasons.append("WRONG_ASSET_CLASS")
            for field in ("tradable", "fractionable", "shortable", "easy_to_borrow"):
                if requirements.get(field) is True and source.get(field) is not True:
                    reasons.append(f"{field.upper()}_REQUIRED")
        if reasons:
            rejected.append({"symbol": symbol, "reasons": reasons})
        else:
            accepted.append(
                {
                    "symbol": symbol,
                    "asset_class": str(source.get("class") or source.get("asset_class")),
                    "status": str(source.get("status") or "active"),
                    "tradable": bool(source.get("tradable")),
                    "fractionable": bool(source.get("fractionable")),
                    "shortable": bool(source.get("shortable")),
                    "easy_to_borrow": bool(source.get("easy_to_borrow")),
                }
            )
    provider_symbols = normalize_symbols(by_symbol)
    accepted_symbols = [row["symbol"] for row in accepted]
    normalized_rows = json.dumps(accepted, sort_keys=True, separators=(",", ":"))
    gate_pass = bool(expected) and accepted_symbols == expected and not rejected
    return {
        "schema": SCHEMA,
        "generated_utc": reference.astimezone(timezone.utc).isoformat(),
        "candidate_id": universe.get("candidate_id"),
        "venue": universe.get("venue"),
        "provider": "ALPACA_PAPER_ACTIVE_US_EQUITY_ASSETS",
        "provider_endpoint": "https://paper-api.alpaca.markets/v2/assets",
        "intended_universe_path": "config/trading_fblh_universe_v1.json",
        "intended_universe_sha256": sha256_file(UNIVERSE_FILE),
        "expected_symbols": expected,
        "accepted_assets": accepted,
        "rejected_assets": rejected,
        "provider_inventory_count": len(provider_symbols),
        "provider_symbols_sha256": symbol_set_sha256(provider_symbols),
        "accepted_assets_sha256": hashlib.sha256(normalized_rows.encode("utf-8")).hexdigest(),
        "gate_pass": gate_pass,
        "credentials_recorded": False,
        "execution_authorized": False,
        "capital_movement_allowed": False,
        "public_performance_claim_allowed": False,
        "claim_boundary": "Current provider asset eligibility for a bounded paper-research universe only; not data-history validation, alpha evidence, a protocol freeze, or permission to trade.",
    }


def atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main() -> int:
    universe = load_json(UNIVERSE_FILE)
    keys = load_api_keys()
    client = AlpacaPaperClient(
        keys.get("ALPACA_API_KEY", ""),
        keys.get("ALPACA_API_SECRET", ""),
        trading_base=keys.get("ALPACA_PAPER_BASE_URL", ""),
        data_base=keys.get("ALPACA_DATA_BASE_URL", ""),
    )
    if not client.is_configured():
        raise RuntimeError("Alpaca paper credentials are unavailable for read-only provider verification")
    snapshot = build_snapshot(universe, client.list_active_us_equity_assets())
    atomic_write(OUTPUT_FILE, snapshot)
    print(json.dumps({"gate_pass": snapshot["gate_pass"], "expected": len(snapshot["expected_symbols"]), "accepted": len(snapshot["accepted_assets"]), "rejected": len(snapshot["rejected_assets"]), "output": str(OUTPUT_FILE)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
