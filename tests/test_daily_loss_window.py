import hashlib
import importlib.util
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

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


@pytest.mark.parametrize("target", ["window.json", "provider_accounting/opening.json", "provider_accounting/current.json"])
def test_oversized_file_fails_before_opening_it(tmp_path, monkeypatch, target):
    path = tmp_path / "window.json"
    write_bound_window(path, window())
    maximum = 8000
    monkeypatch.setattr(daily, "MAX_FILE_BYTES", maximum)
    victim = tmp_path / target
    victim.write_bytes(b" " * (maximum + 1))
    original_open = Path.open

    def refuse_oversized_open(file, *args, **kwargs):
        if file == victim:
            raise AssertionError("oversized source was opened")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_oversized_open)
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None


def test_reads_are_bounded_and_all_three_files_are_rechecked(tmp_path, monkeypatch):
    path = tmp_path / "window.json"
    write_bound_window(path, window())
    original_open = Path.open
    reads = []

    class BoundedReader:
        def __init__(self, file, handle):
            self.file, self.handle = file, handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.handle.close()

        def read(self, maximum):
            assert maximum == daily.MAX_FILE_BYTES + 1
            reads.append(self.file.name)
            return self.handle.read(maximum)

    monkeypatch.setattr(Path, "open", lambda file, *a, **kw: BoundedReader(file, original_open(file, *a, **kw)))
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert result["valid"] is True
    assert reads == ["window.json", "opening.json", "current.json"] * 2


def test_file_growth_after_stat_is_bounded_and_rejected(tmp_path, monkeypatch):
    path = tmp_path / "window.json"
    write_bound_window(path, window())
    monkeypatch.setattr(daily, "MAX_FILE_BYTES", 8000)
    original_open = Path.open
    changed = False

    def grow_on_open(file, *args, **kwargs):
        nonlocal changed
        if file == path and not changed:
            changed = True
            with original_open(file, "ab") as output:
                output.write(b" " * 8001)
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", grow_on_open)
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert changed
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None


@pytest.mark.parametrize("component", ["file", "source_directory", "ancestor"])
def test_windows_reparse_marker_rejected_before_open(tmp_path, monkeypatch, component):
    path = tmp_path / "provider_accounting" / "current.json"
    path.parent.mkdir()
    path.write_text("{}", encoding="utf-8")
    victim = {"file": path, "source_directory": path.parent, "ancestor": tmp_path}[component]
    original_lstat = Path.lstat

    def marked_lstat(file, *args, **kwargs):
        info = original_lstat(file, *args, **kwargs)
        if file == victim:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
        return info

    def forbidden_open(*args, **kwargs):
        raise AssertionError("redirected source was opened")

    monkeypatch.setattr(Path, "lstat", marked_lstat)
    monkeypatch.setattr(Path, "open", forbidden_open)
    with pytest.raises(ValueError, match="redirected_source"):
        daily._read_bound_file(path)


@pytest.mark.parametrize("first,last,reason", [
    (NOW, NOW + timedelta(seconds=61), "current_snapshot_stale_or_future"),
    (NOW.replace(hour=23, minute=59, second=59), NOW.replace(hour=0) + timedelta(days=1, seconds=1),
     "opening_not_current_utc_day_boundary"),
])
def test_wall_clock_is_rechecked_after_source_reads(tmp_path, monkeypatch, first, last, reason):
    path = tmp_path / "window.json"
    write_bound_window(path, window(now=first))
    times = iter([first, last])

    class AdvancingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(next(times).timestamp(), tz=timezone.utc)

    monkeypatch.setattr(daily, "datetime", AdvancingClock)
    result = daily.read_daily_loss_window(path, account_scope="fixture-account")
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None
    assert reason in result["reasons"]
    assert "window_start_utc" not in result


@pytest.mark.parametrize("path_kind", ["null", "directory"])
def test_invalid_input_path_is_a_bounded_failure(tmp_path, path_kind):
    result = daily.read_daily_loss_window(None if path_kind == "null" else tmp_path,
                                         account_scope="fixture-account", now=NOW)
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None
    assert str(tmp_path) not in json.dumps(result)


def test_failed_read_does_not_poison_a_later_valid_snapshot(tmp_path):
    path = tmp_path / "window.json"
    write_bound_window(path, window())
    (tmp_path / "provider_accounting/current.json").write_text("{}", encoding="utf-8")
    assert not daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)["valid"]
    write_bound_window(path, window(current="1005"))
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert result["valid"] is True
    assert result["day_pnl_usd"] == "5"


def test_shared_source_path_cannot_replace_earlier_captured_bytes(tmp_path, monkeypatch):
    path = tmp_path / "window.json"
    payload = write_bound_window(path, window(current="1005"))
    later_bytes = (tmp_path / "provider_accounting/current.json").read_bytes()
    payload["current"]["source_name"] = "opening.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    original_open = Path.open
    reads = 0

    def replace_shared_source(file, *args, **kwargs):
        nonlocal reads
        if file.name == "opening.json":
            reads += 1
            if reads == 2:
                with original_open(file, "wb") as output:
                    output.write(later_bytes)
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", replace_shared_source)
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None


def test_identical_midnight_snapshot_can_share_one_immutable_source(tmp_path):
    path = tmp_path / "window.json"
    midnight = NOW.replace(hour=0)
    payload = write_bound_window(path, window(now=midnight, opening="1000", current="1000"))
    payload["opening"]["source_name"] = "current.json"
    payload["opening"]["source_sha256"] = payload["current"]["source_sha256"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=midnight)
    assert result["valid"] is True
    assert result["day_pnl_usd"] == "0"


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


@pytest.mark.parametrize("target", ["window.json", "provider_accounting/opening.json"])
@pytest.mark.parametrize("change", ["replace", "delete"])
def test_earlier_file_change_during_read_invalidates_result(tmp_path, monkeypatch, target, change):
    path = tmp_path / "window.json"
    write_bound_window(path, window(current="1005"))
    original_open = Path.open
    changed = False

    def change_before_current(file, *args, **kwargs):
        nonlocal changed
        if file.name == "current.json" and not changed:
            changed = True
            victim = tmp_path / target
            if change == "delete":
                victim.unlink()
            else:
                victim.write_text("{}", encoding="utf-8")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", change_before_current)
    result = daily.read_daily_loss_window(path, account_scope="fixture-account", now=NOW)
    assert changed
    assert result["valid"] is False
    assert result["day_pnl_usd"] is None
    assert result["execution_authorized"] is False
