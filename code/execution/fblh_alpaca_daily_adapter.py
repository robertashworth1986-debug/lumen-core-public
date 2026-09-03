from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
ENV_FILE = ROOT / "config" / "luma_live_keys.env"
UNIVERSE_FILE = ROOT / "config" / "trading_fblh_universe_v1.json"
DATA_ENDPOINT = "https://data.alpaca.markets/v2/stocks/bars"
SCHEMA = "fblh_alpaca_daily_adapter_receipt_v1"


def load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def load_keys() -> tuple[str, str]:
    values: dict[str, str] = {}
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    key = os.environ.get("ALPACA_API_KEY") or values.get("ALPACA_API_KEY") or ""
    secret = os.environ.get("ALPACA_API_SECRET") or values.get("ALPACA_API_SECRET") or ""
    if not key or not secret:
        raise RuntimeError("Alpaca read-only data credentials are unavailable")
    return key, secret


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_window(start: str, end: str, reference: datetime | None = None) -> None:
    reference = (reference or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_dt = parse_utc(start)
    end_dt = parse_utc(end)
    current_day_start = reference.replace(hour=0, minute=0, second=0, microsecond=0)
    if end_dt <= start_dt:
        raise ValueError("end must be after start")
    if end_dt > current_day_start:
        raise ValueError("end must exclude the current potentially incomplete daily bar")


def normalize_bars(payload: dict[str, Any], allowed_symbols: set[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    bars = payload.get("bars") if isinstance(payload.get("bars"), dict) else {}
    for symbol, raw_rows in bars.items():
        normalized_symbol = str(symbol).upper().strip()
        if normalized_symbol not in allowed_symbols or not isinstance(raw_rows, list):
            continue
        for raw in raw_rows:
            if not isinstance(raw, dict):
                continue
            values = [raw.get(name) for name in ("o", "h", "l", "c", "v")]
            if not all(isinstance(value, (int, float)) and math.isfinite(float(value)) for value in values):
                continue
            rows.append(
                {
                    "symbol": normalized_symbol,
                    "timestamp_utc": str(raw.get("t") or ""),
                    "open": float(raw["o"]),
                    "high": float(raw["h"]),
                    "low": float(raw["l"]),
                    "close": float(raw["c"]),
                    "volume": float(raw["v"]),
                    "trade_count": int(raw.get("n") or 0),
                    "vwap": float(raw.get("vw") or raw["c"]),
                }
            )
    return rows


def fetch_daily_bars(
    session: requests.Session,
    headers: dict[str, str],
    symbols: list[str],
    start: str,
    end: str,
    *,
    max_pages: int = 1000,
    max_rate_limit_retries: int = 3,
) -> list[dict[str, Any]]:
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if type(max_rate_limit_retries) is not int or max_rate_limit_retries < 0:
        raise ValueError("max_rate_limit_retries must be a nonnegative integer")
    validate_window(start, end)
    allowed = {symbol.upper().strip() for symbol in symbols}
    deduplicated: dict[tuple[str, str], dict[str, Any]] = {}
    page_token: str | None = None
    seen_tokens: set[str] = set()
    pages = 0
    rate_limit_retries = 0
    while True:
        params = {
            "symbols": ",".join(symbols),
            "timeframe": "1Day",
            "start": start,
            "end": end,
            "limit": 10000,
            "adjustment": "all",
            "feed": "iex",
            "sort": "asc",
        }
        if page_token:
            params["page_token"] = page_token
        response = session.get(DATA_ENDPOINT, headers=headers, params=params, timeout=30)
        if response.status_code == 429:
            if rate_limit_retries >= max_rate_limit_retries:
                raise RuntimeError("Alpaca data rate-limit retry budget exhausted; no dataset accepted")
            rate_limit_retries += 1
            time.sleep(2)
            continue
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("bars"), dict):
            raise ValueError("Alpaca daily-bar response schema is invalid")
        for row in normalize_bars(payload, allowed):
            timestamp = row["timestamp_utc"]
            if not timestamp:
                raise ValueError("Alpaca daily bar is missing its timestamp")
            parsed_timestamp = parse_utc(timestamp)
            row["timestamp_utc"] = parsed_timestamp.isoformat().replace("+00:00", "Z")
            identity = (row["symbol"], row["timestamp_utc"])
            if identity in deduplicated and deduplicated[identity] != row:
                raise ValueError("Conflicting duplicate Alpaca daily bar; no dataset accepted")
            deduplicated[identity] = row
        pages += 1
        page_token = payload.get("next_page_token")
        if page_token is None or page_token == "":
            break
        if not isinstance(page_token, str):
            raise ValueError("Alpaca pagination token has an invalid type")
        if page_token in seen_tokens:
            raise RuntimeError("Alpaca pagination cycle detected; no dataset accepted")
        seen_tokens.add(page_token)
        if pages >= max_pages:
            raise RuntimeError("Alpaca page budget exhausted; no dataset accepted")
    return [deduplicated[key] for key in sorted(deduplicated)]


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch bounded Alpaca IEX daily bars for FBLH research")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--receipt")
    args = parser.parse_args()

    universe = load_json(UNIVERSE_FILE)
    symbols = [str(value).upper().strip() for value in universe.get("symbols", []) if str(value).strip()]
    key, secret = load_keys()
    rows = fetch_daily_bars(
        requests.Session(),
        {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        symbols,
        args.start,
        args.end,
    )
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(row, separators=(",", ":"), ensure_ascii=True) + "\n" for row in rows)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(body, encoding="utf-8")
    os.replace(temporary, output)
    per_symbol: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        symbol_rows = [row for row in rows if row["symbol"] == symbol]
        timestamps = [row["timestamp_utc"] for row in symbol_rows]
        per_symbol[symbol] = {
            "row_count": len(symbol_rows),
            "first_timestamp_utc": min(timestamps) if timestamps else None,
            "last_timestamp_utc": max(timestamps) if timestamps else None,
        }
    minimum_rows = min((row["row_count"] for row in per_symbol.values()), default=0)
    missing_symbols = [symbol for symbol, row in per_symbol.items() if row["row_count"] == 0]
    receipt = {
        "schema": SCHEMA,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "candidate_id": universe.get("candidate_id"),
        "endpoint": DATA_ENDPOINT,
        "feed": "iex",
        "timeframe": "1Day",
        "adjustment": "all",
        "start_utc": args.start,
        "end_utc": args.end,
        "symbols": symbols,
        "row_count": len(rows),
        "per_symbol": per_symbol,
        "minimum_rows_per_symbol": minimum_rows,
        "missing_symbols": missing_symbols,
        "data_sha256": sha256_bytes(body.encode("utf-8")),
        "adapter_source_path": "code/execution/fblh_alpaca_daily_adapter.py",
        "adapter_source_sha256": sha256_bytes(Path(__file__).read_bytes()),
        "universe_manifest_path": "config/trading_fblh_universe_v1.json",
        "universe_manifest_sha256": sha256_bytes(UNIVERSE_FILE.read_bytes()),
        "provider_alignment_gate_pass": not missing_symbols and minimum_rows >= 90,
        "credentials_recorded": False,
        "execution_authorized": False,
        "claim_boundary": "Read-only provider data receipt; not a prospective result or trading authorization.",
    }
    receipt_path = (
        Path(args.receipt).resolve()
        if args.receipt
        else output.with_suffix(output.suffix + ".receipt.json")
    )
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(
        json.dumps(receipt, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"row_count": len(rows), "symbols": len(symbols), "minimum_rows_per_symbol": minimum_rows, "provider_alignment_gate_pass": receipt["provider_alignment_gate_pass"], "receipt": str(receipt_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
