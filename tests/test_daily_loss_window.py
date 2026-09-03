import hashlib
import importlib.util
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("daily_loss_window_test", ROOT / "code/execution/daily_loss_window.py")
daily = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily)
NOW = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)


def window(now=NOW, opening="1000", current="980"):
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    base = {"account_scope": "fixture-account", "currency": "USD", "basis": daily.BASIS,
            "origin": "provider_accounting", "accounting_epoch": "fixture-epoch",
            "source_sha256": "a" * 64}
    return {
        "schema": daily.SCHEMA, "account_scope": "fixture-account", "currency": "USD", "basis": daily.BASIS,
        "completeness": {key: True for key in daily.COMPLETENESS_FIELDS}, "unresolved_event_count": 0,
        "coverage_start_utc": start, "coverage_end_utc": now.isoformat(),
        "opening": {**base, "as_of_utc": start, "cumulative_net_realized_pnl_usd": opening},
        "current": {**base, "as_of_utc": now.isoformat(), "cumulative_net_realized_pnl_usd": current},
    }


def write_bound_window(path, payload):
    payload = deepcopy(payload)
    directory = path.parent / "provider_accounting"
    directory.mkdir(parents=True, exist_ok=True)
    for label in ("opening", "current"):
        source = dict(payload[label])
        if label == "current":
            for key in ("coverage_start_utc", "coverage_end_utc", "completeness", "unresolved_event_count"):
                source[key] = payload[key]
        raw = json.dumps(source, sort_keys=True).encode()
        source_path = directory / (label + ".json")
        source_path.write_bytes(raw)
        payload[label]["source_sha256"] = hashlib.sha256(raw).hexdigest()
        payload[label]["source_name"] = source_path.name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


@pytest.mark.parametrize("opening,current,expected", [
    ("1000", "980", "-20"), ("-100", "-95", "5"), ("0.1", "0.3", "0.2"),
    ("1000000000000000000", "999999999999999999.999999999999999999", "-1E-18"),
])
def test_day_delta_is_not_lifetime_total(opening, current, expected):
    result = daily.evaluate_daily_loss_window(window(opening=opening, current=current),
                                             account_scope="fixture-account", now=NOW)
    assert result["valid"] is True
    assert result["day_pnl_usd"] == expected
    assert result["execution_authorized"] is False


@pytest.mark.parametrize("location,key,value", [
    (None, "account_scope", "other"), (None, "currency", "EUR"),
    (None, "unresolved_event_count", 1), (None, "unresolved_event_count", False),
    ("completeness", "fees", False), ("completeness", "fx", "true"),
    ("completeness", "opening_cost_basis", False), ("completeness", "late_corrections", False),
    ("opening", "as_of_utc", "2026-09-02T00:00:00Z"),
    ("opening", "as_of_utc", "2026-09-03T00:00:01Z"),
    ("current", "as_of_utc", "2026-09-03T11:58:59Z"),
    ("current", "as_of_utc", "2026-09-03T12:00:01Z"),
    ("current", "as_of_utc", "2026-09-03T12:00:00"),
    ("current", "basis", "quote_based_pnl"), ("current", "origin", "local_portfolio"),
    ("current", "accounting_epoch", "reset_after_restart"),
    ("current", "source_sha256", ""), ("current", "cumulative_net_realized_pnl_usd", "NaN"),
    ("current", "cumulative_net_realized_pnl_usd", 980),
    ("current", "cumulative_net_realized_pnl_usd", "1000000000000000000.000000000000000001"),
    ("current", "cumulative_net_realized_pnl_usd", "-1000000000000000000.000000000000000001"),
    (None, "coverage_start_utc", "2026-09-03T11:00:00Z"),
    (None, "coverage_end_utc", "2026-09-03T11:59:00Z"),
])
def test_incomplete_or_incomparable_window_is_unknown(location, key, value):
    payload = window()
    target = payload if location is None else payload[location]
    target[key] = value
    result = daily.evaluate_daily_loss_window(payload, account_scope="fixture-account", now=NOW)
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None
    assert result["reasons"]


def test_day_rollover_requires_new_opening_not_restart_reset():
    payload = window()
    next_day = NOW + timedelta(days=1)
    result = daily.evaluate_daily_loss_window(payload, account_scope="fixture-account", now=next_day)
    assert "opening_not_current_utc_day_boundary" in result["reasons"]


def test_bound_sources_are_required_and_rechecked(tmp_path):
    path = tmp_path / "window.json"
    write_bound_window(path, window())
    assert daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)["valid"]
    (tmp_path / "provider_accounting/current.json").write_text("{}")
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None


@pytest.mark.parametrize("edit", ["money", "coverage", "boolean_coverage", "escape", "duplicate"])
def test_window_cannot_override_bound_source(tmp_path, edit):
    path = tmp_path / "window.json"
    payload = write_bound_window(path, window())
    if edit == "money":
        payload["current"]["cumulative_net_realized_pnl_usd"] = "1100"
    elif edit in ("coverage", "boolean_coverage"):
        source_path = tmp_path / "provider_accounting/current.json"
        source = json.loads(source_path.read_text())
        source["completeness"]["fees"] = False if edit == "coverage" else 1
        raw = json.dumps(source).encode()
        source_path.write_bytes(raw)
        payload["current"]["source_sha256"] = hashlib.sha256(raw).hexdigest()
    elif edit == "escape":
        payload["current"]["source_name"] = "../current.json"
    path.write_text(json.dumps(payload))
    if edit == "duplicate":
        path.write_text('{"schema":"bad",' + json.dumps(payload)[1:])
    assert daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)["valid"] is False


def test_missing_source_and_scope_never_default_to_zero(tmp_path):
    assert not daily.read_daily_loss_window(tmp_path / "absent", account_scope=None)["valid"]
    assert not daily.evaluate_daily_loss_window(window(), account_scope="", now=NOW)["valid"]
