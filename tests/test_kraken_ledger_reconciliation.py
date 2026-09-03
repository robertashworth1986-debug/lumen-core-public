import copy
import json
import subprocess
import sys
from decimal import getcontext
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from execution import kraken_ledger_reconciliation as ledger


def raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def case(count=3):
    window = {"schema": ledger.SCHEMA, "wallet_scope": "fixture-private-wallet",
              "start": 1000, "end": 2000, "pages": []}
    opening = {"schema": ledger.SNAPSHOT_SCHEMA, "wallet_scope": window["wallet_scope"],
               "as_of_unix": 1000, "balances": {"ZUSD": "100", "XXBT": "1"}}
    closing = copy.deepcopy(opening)
    closing["as_of_unix"] = 2000
    closing["balances"]["ZUSD"] = str(100 + count * 2)
    entries = [(f"PRIVATE-LEDGER-{i}", {"refid": f"PRIVATE-EVENT-{i}", "time": 1001 + i / 100,
               "type": "deposit", "subtype": "", "aclass": "currency", "asset": "ZUSD",
               "amount": "3", "fee": "1", "balance": str(102+i*2)}) for i in range(count)]
    entries.reverse()  # Actual endpoint defaults to newest first.
    pages = []
    for index in range(max(1, (count + 49) // 50)):
        window["pages"].append({"file": f"ledger_{index:04d}.json", "wallet_scope": window["wallet_scope"],
            "parameters": {"asset": "all", "aclass": "currency", "type": "all", "start": 1000,
                           "end": 2000, "ofs": index*50, "without_count": False, "rebase_multiplier": "base"}})
        pages.append({"error": [], "result": {"count": count, "ledger": dict(entries[index*50:(index+1)*50])}})
    return window, opening, closing, pages


def run(data):
    window, opening, closing, pages = data
    return ledger.reconcile_ledger_records(raw(window), raw(opening), raw(closing), [raw(p) for p in pages])


def no_authority(result):
    for key in ("execution_authorized", "journal_clear_authorized", "accounting_complete",
                "provider_authenticity_verified", "account_freshness_verified",
                "late_corrections_verified", "realized_pnl_calculated"):
        assert result[key] is False
    assert result["network_calls_performed"] == 0


@pytest.mark.parametrize("count", [0, 1, 49, 50, 51, 101, 1000])
def test_full_pages_replay_every_movement_and_do_not_promote(count):
    data = case(count)
    result = run(data)
    assert result["consistent"], result
    assert result["ledger_count"] == count and result["asset_count"] == 2
    assert len(result["input_hashes"]) == 3 + len(data[3])
    assert "PRIVATE" not in json.dumps(result)
    assert "ZUSD" not in json.dumps(result)
    no_authority(result)


@pytest.mark.parametrize("part,key,value,reason", [
    (0, "schema", "other", "window_schema_invalid"),
    (0, "wallet_scope", "", "wallet_scope_required"),
    (0, "start", True, "window_time_invalid"),
    (0, "end", 999, "window_time_invalid"),
    (1, "wallet_scope", "different", "boundary_scope_invalid"),
    (2, "as_of_unix", 2001, "boundary_time_invalid"),
    (1, "as_of_unix", "1000", "boundary_time_invalid"),
    (0, "pages", [], "page_count_invalid"),
])
def test_bad_boundaries_fail_closed(part, key, value, reason):
    data = case()
    data[part][key] = value
    result = run(data)
    assert result["reasons"] == [reason]
    no_authority(result)


@pytest.mark.parametrize("key,value", [("asset", "ZUSD"), ("type", "trade"), ("aclass", "other"),
    ("start", 999), ("end", 2001), ("ofs", False), ("without_count", 0),
    ("rebase_multiplier", "rebased"), ("ofs", 1), ("extra", "private")])
def test_filters_offsets_and_representation_cannot_hide_movements(key, value):
    data = case()
    data[0]["pages"][0]["parameters"][key] = value
    assert run(data)["reasons"] == ["page_query_scope_invalid"]


@pytest.mark.parametrize("mode,reason", [("missing", "ledger_pages_incomplete"),
    ("count_change", "ledger_count_changed"), ("duplicate", "duplicate_ledger_id"),
    ("missing_row", "ledger_page_size_invalid"), ("wrong_file", "page_scope_invalid"),
    ("wrong_wallet", "page_scope_invalid"), ("no_count", "ledger_count_invalid")])
def test_pagination_failures(mode, reason):
    window, opening, closing, pages = case(51)
    if mode == "missing":
        window["pages"].pop()
        pages.pop()
    elif mode == "count_change":
        pages[1]["result"]["count"] = 50
    elif mode == "duplicate":
        key, row = next(iter(pages[0]["result"]["ledger"].items()))
        pages[1]["result"]["ledger"] = {key: row}
    elif mode == "missing_row":
        pages[0]["result"]["ledger"].popitem()
    elif mode == "wrong_file":
        window["pages"][0]["file"] = "../secret.json"
    elif mode == "wrong_wallet":
        window["pages"][1]["wallet_scope"] = "different"
    else:
        pages[0]["result"].pop("count")
    assert run((window, opening, closing, pages))["reasons"] == [reason]


@pytest.mark.parametrize("key,value,reason", [
    ("time", 1000, "ledger_outside_window"), ("time", 2001, "ledger_outside_window"),
    ("time", True, "ledger_time_invalid"), ("time", "1001", "ledger_time_invalid"),
    ("amount", 3, "decimal_string_required"), ("amount", "NaN", "decimal_format_invalid"),
    ("amount", "1e3", "decimal_format_invalid"), ("fee", "-1", "negative_fee_unsupported"),
    ("balance", "999999", "ledger_balance_chain_broken"),
    ("asset", "ZUSD.F", "ledger_asset_scope_invalid"),
    ("aclass", "other", "ledger_asset_scope_invalid"),
    ("refid", "", "ledger_identity_invalid"), ("type", "", "ledger_identity_invalid"),
    ("fee", "0.0000000000000000001", "decimal_range_invalid"),
    ("amount", "1000000000000000001", "decimal_range_invalid"),
])
def test_invalid_entries_block(key, value, reason):
    data = case(1)
    next(iter(data[3][0]["result"]["ledger"].values()))[key] = value
    assert run(data)["reasons"] == [reason]


def test_close_balance_and_untouched_assets_must_match():
    data = case()
    data[2]["balances"]["XXBT"] = "0"
    assert run(data)["reasons"] == ["closing_balance_mismatch"]
    data[2]["balances"].pop("XXBT")
    assert run(data)["reasons"] == ["boundary_asset_set_mismatch"]


def test_intermediate_corruption_detected_even_when_final_sum_matches():
    data = case()
    rows = data[3][0]["result"]["ledger"]
    rows["PRIVATE-LEDGER-1"]["amount"] = "4"
    rows["PRIVATE-LEDGER-0"]["amount"] = "2"
    assert run(data)["reasons"] == ["ledger_balance_chain_broken"]


def test_tied_timestamps_follow_unique_balances_not_key_order():
    data = case()
    for row in data[3][0]["result"]["ledger"].values():
        row["time"] = 1500
    assert run(data)["consistent"]
    for row in data[3][0]["result"]["ledger"].values():
        row.update(amount="0", fee="0", balance="100")
    data[2]["balances"]["ZUSD"] = "100"
    assert run(data)["reasons"] == ["ledger_tie_order_ambiguous"]


def test_maximum_window_with_tied_timestamps_is_bounded():
    data = case(ledger.MAX_ROWS)
    for page in data[3]:
        for row in page["result"]["ledger"].values():
            row["time"] = 1500
    result = run(data)
    assert result["consistent"] and result["ledger_count"] == ledger.MAX_ROWS


def test_deposit_trade_fee_withdrawal_and_reversal_are_not_profit():
    data = case(5)
    rows = list(data[3][0]["result"]["ledger"].values())[::-1]
    for row, kind, amount, fee, balance in zip(rows,
        ["deposit", "trade", "withdrawal", "adjustment", "custom_event"],
        ["100", "-20", "-10", "-100", "0"], ["0", "0.5", "1", "0", "0"],
        ["200", "179.5", "168.5", "68.5", "68.5"]):
        row.update(type=kind, amount=amount, fee=fee, balance=balance)
    data[2]["balances"]["ZUSD"] = "68.5"
    result = run(data)
    assert result["consistent"] and result["event_type_count"] == 5
    no_authority(result)


def test_decimal_precision_independent_of_global_context():
    data = case(1)
    data[1]["balances"]["ZUSD"] = "100000000000000000"
    data[2]["balances"]["ZUSD"] = "100000000000000000.000000000000000001"
    next(iter(data[3][0]["result"]["ledger"].values())).update(
        amount="0.000000000000000002", fee="0.000000000000000001",
        balance=data[2]["balances"]["ZUSD"])
    previous = getcontext().prec
    try:
        getcontext().prec = 6
        assert run(data)["consistent"]
    finally:
        getcontext().prec = previous


def test_duplicate_and_nonfinite_json_never_escape_private_values():
    data = case()
    window, opening, closing, pages = data
    for bad in [b'{"PRIVATE":1,"PRIVATE":2}', b'{"PRIVATE":NaN}', b'not-json-PRIVATE']:
        result = ledger.reconcile_ledger_records(bad, raw(opening), raw(closing), [raw(pages[0])])
        assert not result["consistent"] and "PRIVATE" not in json.dumps(result)
        no_authority(result)


def write_bundle(path, data):
    window, opening, closing, pages = data
    path.mkdir()
    for name, value in [("ledger_window.json", window), ("opening.json", opening), ("closing.json", closing)]:
        (path / name).write_bytes(raw(value))
    for index, value in enumerate(pages):
        (path / f"ledger_{index:04d}.json").write_bytes(raw(value))


def test_actual_cli_is_readonly_and_redacted(tmp_path):
    folder = tmp_path / "PRIVATE-ACCOUNT"
    write_bundle(folder, case(51))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    proc = subprocess.run([sys.executable, str(Path(ledger.__file__)), "--bundle", str(folder)],
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["consistent"] and "PRIVATE" not in proc.stdout
    no_authority(result)
    assert before == {p.name: p.read_bytes() for p in folder.iterdir()}


def test_missing_bundle_is_not_created(tmp_path):
    missing = tmp_path / "missing"
    assert not ledger.reconcile_bundle(missing)["consistent"]
    assert not missing.exists()


def test_changing_input_fails_and_does_not_retain_success(tmp_path, monkeypatch):
    folder = tmp_path / "private"
    write_bundle(folder, case())
    original = ledger._bundle_file
    calls = 0
    def changing(path, maximum):
        nonlocal calls
        calls += 1
        value = original(path, maximum)
        return value + b" " if calls == 5 else value
    monkeypatch.setattr(ledger, "_bundle_file", changing)
    result = ledger.reconcile_bundle(folder)
    assert result["reasons"] == ["bundle_changed_during_review"]
    assert not result["consistent"] and not result["balance_chain_consistent"]


def test_offline_code_does_not_import_provider_or_network_clients():
    source = Path(ledger.__file__).read_text()
    for forbidden in ["import requests", "import ccxt", "live_executor", "os.environ", "winreg"]:
        assert forbidden not in source


def test_multicurrency_trade_preserves_fee_asset_and_suffixed_balance():
    data = case(2)
    data[1]["balances"].update({"XXBT.F": "0.5", "KFEE": "8"})
    data[2]["balances"].update({"XXBT.F": "0.5", "KFEE": "8", "XXBT": "1.099", "ZUSD": "80"})
    rows = list(data[3][0]["result"]["ledger"].values())
    rows[0].update(type="trade", refid="SAME-FILL", asset="XXBT", amount="0.1", fee="0.001", balance="1.099")
    rows[1].update(type="trade", refid="SAME-FILL", amount="-20", fee="0", balance="80")
    assert run(data)["consistent"]
    # Never merge reward/staking suffixes into a spendable base asset.
    data[2]["balances"]["XXBT.F"] = "0.6"
    assert run(data)["reasons"] == ["closing_balance_mismatch"]


def test_exact_exclusive_start_and_inclusive_end():
    data = case(1)
    row = next(iter(data[3][0]["result"]["ledger"].values()))
    row["time"] = 2000
    assert run(data)["consistent"]
    encoded = raw(data[3][0]).replace(b'"time":2000', b'"time":1000.000000001')
    result = ledger.reconcile_ledger_records(raw(data[0]), raw(data[1]), raw(data[2]), [encoded])
    assert result["consistent"]
    encoded = encoded.replace(b'1000.000000001', b'1000.000000000')
    result = ledger.reconcile_ledger_records(raw(data[0]), raw(data[1]), raw(data[2]), [encoded])
    assert result["reasons"] == ["ledger_outside_window"]


def test_large_export_rejected_before_replay(tmp_path, monkeypatch):
    data = case()
    folder = tmp_path / "private"
    write_bundle(folder, data)
    monkeypatch.setattr(ledger, "MAX_EXPORT_BYTES", 100)
    assert run(data)["reasons"] == ["export_size_exceeded"]
    assert ledger.reconcile_bundle(folder)["reasons"] == ["export_size_exceeded"]


def test_redirected_file_rejected(tmp_path):
    folder = tmp_path / "private"
    write_bundle(folder, case())
    target = folder / "opening.json"
    original = tmp_path / "source.json"
    target.replace(original)
    try:
        target.symlink_to(original)
    except OSError:
        pytest.skip("symlink creation not available")
    assert ledger.reconcile_bundle(folder)["reasons"] == ["private_ledger_bundle_unavailable_or_invalid"]


@pytest.mark.parametrize("bad", [None, [], {"error": ["private-provider-error"], "result": {}},
                              {"error": [], "result": {"count": True, "ledger": {}}}])
def test_bad_envelopes_do_not_leak(bad):
    data = case(1)
    result = ledger.reconcile_ledger_records(raw(data[0]), raw(data[1]), raw(data[2]), [raw(bad)])
    assert not result["consistent"] and "private-provider" not in json.dumps(result)
    no_authority(result)
