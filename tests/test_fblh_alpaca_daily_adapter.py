from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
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
        payload = self.payloads.pop(0)
        return payload if isinstance(payload, FakeResponse) else FakeResponse(payload)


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


def test_normalization_filters_unapproved_symbols():
    module = load_module()
    payload = {
        "bars": {
            "SPY": [bar("2026-08-20T04:00:00Z")],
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


def fetch_fixture(module, session, **kwargs):
    return module.fetch_daily_bars(session, {}, ["SPY"],
        "2026-08-20T00:00:00Z", "2026-08-22T00:00:00Z", **kwargs)


def test_conflicting_duplicates_are_not_silently_overwritten():
    module = load_module()
    session = FakeSession([
        {"bars": {"SPY": [bar("2026-08-20T04:00:00Z")]}, "next_page_token": "p2"},
        {"bars": {"SPY": [bar("2026-08-20T00:00:00-04:00", 101.0)]}},
    ])
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        fetch_fixture(module, session)


def test_equivalent_timestamp_formats_deduplicate_identical_bars():
    module = load_module()
    session = FakeSession([{"bars": {"SPY": [
        bar("2026-08-20T04:00:00Z"), bar("2026-08-20T00:00:00-04:00")
    ]}}])
    assert len(fetch_fixture(module, session)) == 1


def test_repeated_page_token_stops_without_returning_partial_rows():
    module = load_module()
    session = FakeSession([{"bars": {}, "next_page_token": "p2"}] * 2)
    with pytest.raises(RuntimeError, match="pagination cycle"):
        fetch_fixture(module, session)
    assert len(session.calls) == 2


def test_page_budget_stops_without_requesting_another_page():
    module = load_module()
    session = FakeSession([{"bars": {}, "next_page_token": "p2"}])
    with pytest.raises(RuntimeError, match="page budget"):
        fetch_fixture(module, session, max_pages=1)
    assert len(session.calls) == 1


def test_rate_limit_retry_budget_is_bounded_across_pages(monkeypatch):
    module = load_module()
    sleeps = []
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    session = FakeSession([FakeResponse({}, 429), {"bars": {}, "next_page_token": "p2"},
                           FakeResponse({}, 429)])
    with pytest.raises(RuntimeError, match="retry budget"):
        fetch_fixture(module, session, max_rate_limit_retries=1)
    assert len(session.calls) == 3
    assert sleeps == [2]


@pytest.mark.parametrize("payload", [[], {}, {"bars": None}, {"bars": []}])
def test_malformed_page_is_not_an_empty_success(payload):
    module = load_module()
    with pytest.raises(ValueError, match="schema"):
        fetch_fixture(module, FakeSession([payload]))


@pytest.mark.parametrize("kwargs", [{"max_pages": 0}, {"max_pages": True},
                                    {"max_rate_limit_retries": -1}])
def test_invalid_budgets_fail_before_network_access(kwargs):
    module = load_module()
    session = FakeSession([])
    with pytest.raises(ValueError):
        fetch_fixture(module, session, **kwargs)
    assert session.calls == []


@pytest.mark.parametrize("field,value", [
    ("o", True), ("c", float("nan")), ("h", float("inf")),
    ("vw", float("nan")), ("vw", None), ("vw", 0),
    ("v", -1), ("v", False), ("o", 0), ("c", -1),
    ("h", 98), ("l", 101), ("n", -1), ("n", True),
    ("n", 1.5), ("n", None), ("t", None),
    ("t", "2026-08-20T04:00:00"), ("t", "not-a-date"),
])
def test_malformed_bar_rejects_entire_fetch_after_valid_page(field, value):
    module = load_module()
    session = FakeSession([
        {"bars": {"SPY": [bar("2026-08-20T04:00:00Z")]}, "next_page_token": "p2"},
        {"bars": {"SPY": [{**bar("2026-08-21T04:00:00Z"), field: value}]}},
    ])
    with pytest.raises(ValueError):
        fetch_fixture(module, session)
    assert len(session.calls) == 2


@pytest.mark.parametrize("rows", [None, {}, [None], ["invalid"]])
def test_malformed_symbol_rows_are_not_silently_dropped(rows):
    module = load_module()
    with pytest.raises(ValueError):
        fetch_fixture(module, FakeSession([{"bars": {"SPY": rows}}]))


@pytest.mark.parametrize("timestamp", ["2026-08-19T23:59:59Z", "2026-08-22T00:00:01Z"])
def test_response_outside_requested_window_rejected(timestamp):
    module = load_module()
    with pytest.raises(ValueError, match="outside the eligible"):
        fetch_fixture(module, FakeSession([{"bars": {"SPY": [bar(timestamp)]}}]))


def test_provider_inclusive_window_endpoints_are_accepted():
    module = load_module()
    session = FakeSession([{"bars": {"SPY": [
        bar("2026-08-20T00:00:00Z"), bar("2026-08-22T00:00:00Z")
    ]}}])
    assert len(fetch_fixture(module, session)) == 2


def test_current_day_midnight_is_rejected_even_at_inclusive_end(monkeypatch):
    module = load_module()
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 8, 22, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "datetime", FrozenDatetime)
    with pytest.raises(ValueError, match="outside the eligible"):
        fetch_fixture(module, FakeSession([{"bars": {"SPY": [bar("2026-08-22T00:00:00Z")]}}]))


def test_naive_request_timestamp_rejected_before_network():
    module = load_module()
    session = FakeSession([])
    with pytest.raises(ValueError, match="explicit timezone"):
        module.fetch_daily_bars(session, {}, ["SPY"], "2026-08-20", "2026-08-22")
    assert session.calls == []


def test_rejected_download_does_not_replace_existing_data_or_receipt(tmp_path, monkeypatch):
    module = load_module()
    output, receipt = tmp_path / "bars.jsonl", tmp_path / "receipt.json"
    output.write_text("existing data\n", encoding="utf-8")
    receipt.write_text("existing receipt\n", encoding="utf-8")
    monkeypatch.setattr(module, "load_json", lambda path: {"symbols": ["SPY"]})
    monkeypatch.setattr(module, "load_keys", lambda: ("placeholder", "placeholder"))
    session = FakeSession([{"bars": {"SPY": [{**bar("2026-08-20T04:00:00Z"), "c": True}]}}])
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--start", "2026-08-20T00:00:00Z",
        "--end", "2026-08-22T00:00:00Z", "--output", str(output), "--receipt", str(receipt)])
    with pytest.raises(ValueError, match="invalid numeric"):
        module.main()
    assert output.read_text(encoding="utf-8") == "existing data\n"
    assert receipt.read_text(encoding="utf-8") == "existing receipt\n"
