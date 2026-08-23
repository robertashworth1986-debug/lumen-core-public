from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "execution" / "fblh_alpaca_daily_adapter.py"
CANDIDATE = ROOT / "config" / "trading_fblh_candidate_v1.json"


def load_module():
    spec = importlib.util.spec_from_file_location("fblh_alpaca_daily_adapter", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, payload: dict[str, object], status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict[str, object]:
        return self.payload


class FakeSession:
    def __init__(self, payloads: list[dict[str, object]]):
        self.payloads = list(payloads)
        self.calls: list[dict[str, object]] = []

    def get(self, url, *, headers, params, timeout):
        self.calls.append({"url": url, "headers": headers, "params": dict(params), "timeout": timeout})
        return FakeResponse(self.payloads.pop(0))


def bar(timestamp: str, close: float = 100.0) -> dict[str, object]:
    return {
        "t": timestamp,
        "o": close - 1.0,
        "h": close + 1.0,
        "l": close - 2.0,
        "c": close,
        "v": 1000,
        "n": 10,
        "vw": close - 0.25,
    }


def test_window_excludes_current_potentially_incomplete_daily_bar():
    module = load_module()
    reference = datetime(2026, 8, 22, 15, tzinfo=timezone.utc)

    module.validate_window("2026-08-20T00:00:00Z", "2026-08-22T00:00:00Z", reference)
    with pytest.raises(ValueError, match="exclude the current"):
        module.validate_window("2026-08-20T00:00:00Z", "2026-08-22T00:00:01Z", reference)


def test_normalization_filters_unapproved_and_nonfinite_rows():
    module = load_module()
    payload = {
        "bars": {
            "SPY": [bar("2026-08-20T04:00:00Z"), {**bar("2026-08-21T04:00:00Z"), "c": float("nan")}],
            "NOT_APPROVED": [bar("2026-08-20T04:00:00Z")],
        }
    }

    rows = module.normalize_bars(payload, {"SPY"})

    assert len(rows) == 1
    assert rows[0]["symbol"] == "SPY"
    assert rows[0]["timestamp_utc"] == "2026-08-20T04:00:00Z"


def test_fetch_paginates_and_deduplicates_without_order_actions():
    module = load_module()
    first = bar("2026-08-20T04:00:00Z")
    second = bar("2026-08-21T04:00:00Z", 101.0)
    session = FakeSession(
        [
            {"bars": {"SPY": [first]}, "next_page_token": "page-2"},
            {"bars": {"SPY": [first, second]}, "next_page_token": None},
        ]
    )

    rows = module.fetch_daily_bars(
        session,
        {"APCA-API-KEY-ID": "placeholder", "APCA-API-SECRET-KEY": "placeholder"},
        ["SPY"],
        "2026-08-20T00:00:00Z",
        "2026-08-22T00:00:00Z",
    )

    assert len(rows) == 2
    assert len(session.calls) == 2
    assert session.calls[0]["url"] == "https://data.alpaca.markets/v2/stocks/bars"
    assert session.calls[0]["params"]["feed"] == "iex"
    assert session.calls[0]["params"]["adjustment"] == "all"
    assert session.calls[1]["params"]["page_token"] == "page-2"


def test_candidate_hashes_bind_current_adapter_and_qualification_receipt():
    candidate = json.loads(CANDIDATE.read_text(encoding="utf-8"))
    reference = candidate["candidate_scope"]["provider_aligned_market_data_adapter"]
    source = ROOT / reference["source_path"]
    receipt_path = ROOT / reference["qualification_receipt_path"]
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    assert hashlib.sha256(source.read_bytes()).hexdigest() == reference["source_sha256"]
    assert hashlib.sha256(receipt_path.read_bytes()).hexdigest() == reference["qualification_receipt_sha256"]
    assert receipt["adapter_source_sha256"] == reference["source_sha256"]
    assert receipt["provider_alignment_gate_pass"] is True
    assert receipt["execution_authorized"] is False
