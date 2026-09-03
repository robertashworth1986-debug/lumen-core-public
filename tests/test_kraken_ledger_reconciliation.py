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
    assert result["order_journal_link_verified"] is False
    assert result["fee_quote_valuation_verified"] is False


def trade_case(side="buy", fee_asset="ZUSD"):
    window, opening, closing, pages = case(0)
    opening["balances"]["KFEE"] = "10"
    closing["balances"] = dict(opening["balances"])
    movements = {"XXBT": "0.1", "ZUSD": "-20"} if side == "buy" else {
        "XXBT": "-0.1", "ZUSD": "20"}
    if fee_asset not in movements:
        movements[fee_asset] = "0"
    entries = {}
    for i, (asset, amount) in enumerate(movements.items()):
        fee = "0.01" if asset == fee_asset else "0"
        balance = ledger.Decimal(opening["balances"][asset]) + ledger.Decimal(amount) - ledger.Decimal(fee)
        closing["balances"][asset] = str(balance)
        entries[f"PRIVATE-LEG-{i}"] = {"refid": "PRIVATE-FILL", "time": 1500,
            "type": "trade", "subtype": "", "aclass": "currency", "asset": asset,
            "amount": amount, "fee": fee, "balance": str(balance)}
    pages[0]["result"] = {"count": len(entries), "ledger": entries}
    trades = {"error": [], "result": {"PRIVATE-FILL": {"ordertxid": "PRIVATE-ORDER",
        "pair": "XBT/USD", "time": 1500, "type": side, "ordertype": "limit",
        "vol": "0.1", "cost": "20", "price": "200", "fee": "0.2", "margin": "0"}}}
    pairs = {"error": [], "result": {"XXBTZUSD": {"base": "XXBT", "quote": "ZUSD",
                                               "altname": "XBTUSD", "wsname": "XBT/USD"}}}
    return (window, opening, closing, pages), trades, pairs


def run_trade(data, trades, pairs):
    window, opening, closing, pages = data
    return ledger.reconcile_ledger_records(raw(window), raw(opening), raw(closing),
        [raw(p) for p in pages], trades_raw=raw(trades), pairs_raw=raw(pairs))


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("fee_asset", ["ZUSD", "XXBT", "KFEE"])
def test_trade_ledger_link_and_actual_native_fees(side, fee_asset):
    fixture = trade_case(side, fee_asset)
    result = run_trade(*fixture)
    assert result["consistent"], result
    assert result["trade_ledger_link_consistent"] is True
    assert result["linked_fill_count"] == result["linked_order_reference_count"] == 1
    assert result["native_fee_asset_count"] == 1
    assert result["linked_movement_count"] == (3 if fee_asset == "KFEE" else 2)
    assert len(result["input_hashes"]) == 6
    assert "PRIVATE" not in json.dumps(result)
    no_authority(result)


@pytest.mark.parametrize("key,value,reason", [
    ("vol", "0.2", "trade_ledger_amount_mismatch"),
    ("cost", "19", "trade_ledger_amount_mismatch"),
    ("type", "sell", "trade_ledger_amount_mismatch"),
    ("type", "settle-position", "trade_fill_scope_unsupported"),
    ("ordertype", "stop-loss", "trade_fill_scope_unsupported"),
    ("margin", "1", "trade_margin_unsupported"),
    ("time", 1000, "trade_fill_outside_window"),
    ("time", 2001, "trade_fill_outside_window"),
    ("time", True, "ledger_time_invalid"),
    ("pair", "XXBTZEUR", "trade_pair_identity_ambiguous_or_missing"),
    ("pair", {}, "trade_pair_identity_ambiguous_or_missing"),
    ("ordertxid", "", "trade_fill_invalid"),
    ("price", "0", "trade_fill_amount_invalid"),
    ("fee", "-1", "trade_fill_amount_invalid"),
])
def test_balanced_ledger_is_not_enough_to_verify_fill(key, value, reason):
    data, trades, pairs = trade_case()
    assert run(data)["consistent"]
    trades["result"]["PRIVATE-FILL"][key] = value
    result = run_trade(data, trades, pairs)
    assert not result["consistent"] and not result["trade_ledger_link_consistent"]
    assert result["reasons"] == [reason]
    no_authority(result)


@pytest.mark.parametrize("mode,reason", [
    ("extra_fill", "trade_ledger_reference_set_mismatch"),
    ("missing_fill", "trade_ledger_reference_set_mismatch"),
    ("wrong_ref", "trade_ledger_reference_set_mismatch"),
    ("pair_alias", "trade_pair_identity_ambiguous_or_missing"),
    ("pair_assets", "trade_pair_assets_invalid"),
    ("subtype", "trade_ledger_subtype_unsupported"),
    ("mixed_type", "trade_reference_mixed_event_types"),
    ("missing_leg", "trade_ledger_principal_leg_missing"),
    ("provider_error", "trade_link_response_invalid"),
])
def test_trade_link_coverage_and_representation_fail_closed(mode, reason):
    data, trades, pairs = trade_case()
    entries = data[3][0]["result"]["ledger"]
    if mode == "extra_fill":
        trades["result"]["OTHER"] = copy.deepcopy(trades["result"]["PRIVATE-FILL"])
    elif mode == "missing_fill":
        trades["result"] = {}
    elif mode == "wrong_ref":
        entries["PRIVATE-LEG-0"]["refid"] = "OTHER"
    elif mode == "pair_alias":
        pairs["result"]["OTHER"] = copy.deepcopy(pairs["result"]["XXBTZUSD"])
    elif mode == "pair_assets":
        pairs["result"]["XXBTZUSD"]["base"] = "ZUSD"
    elif mode == "subtype":
        entries["PRIVATE-LEG-0"]["subtype"] = "private-unsupported"
    elif mode == "mixed_type":
        entries["PRIVATE-LEG-0"]["type"] = "adjustment"
    elif mode == "missing_leg":
        removed = entries.pop("PRIVATE-LEG-0")
        data[3][0]["result"]["count"] -= 1
        data[2]["balances"][removed["asset"]] = data[1]["balances"][removed["asset"]]
    else:
        trades["error"] = ["PRIVATE-ERROR"]
    result = run_trade(data, trades, pairs)
    assert result["reasons"] == [reason], result
    assert not result["consistent"]
    assert "PRIVATE" not in json.dumps(result)
    no_authority(result)


def test_trade_link_requires_both_raw_inputs_and_rejects_duplicate_members():
    data, trades, pairs = trade_case()
    w, o, c, pages = data
    args = (raw(w), raw(o), raw(c), [raw(p) for p in pages])
    assert ledger.reconcile_ledger_records(*args, trades_raw=raw(trades))["reasons"] == [
        "trade_link_inputs_incomplete"]
    bad = b'{"error":[],"result":{},"result":{}}'
    assert ledger.reconcile_ledger_records(*args, trades_raw=bad, pairs_raw=raw(pairs))["reasons"] == [
        "duplicate_json_member"]


def test_unrelated_deposits_remain_balance_movements_not_trade_fills():
    data, trades, pairs = trade_case()
    entries = data[3][0]["result"]["ledger"]
    entries["PRIVATE-DEPOSIT"] = {"refid": "OTHER", "time": 1800, "type": "deposit",
        "asset": "KFEE", "aclass": "currency", "amount": "2", "fee": "0", "balance": "12"}
    data[3][0]["result"]["count"] += 1
    data[2]["balances"]["KFEE"] = "12"
    result = run_trade(data, trades, pairs)
    assert result["consistent"] and result["ledger_count"] == 3
    assert result["linked_movement_count"] == 2
    no_authority(result)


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


def test_trade_link_cli_and_changed_extra_input(tmp_path, monkeypatch):
    data, trades, pairs = trade_case("sell", "KFEE")
    folder = tmp_path / "PRIVATE-TRADE-ACCOUNT"
    write_bundle(folder, data)
    (folder / "query_trades.json").write_bytes(raw(trades))
    (folder / "asset_pairs.json").write_bytes(raw(pairs))
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    proc = subprocess.run([sys.executable, str(Path(ledger.__file__)), "--bundle", str(folder),
                           "--with-trades"], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["trade_ledger_link_consistent"]
    assert "PRIVATE" not in proc.stdout
    assert before == {p.name: p.read_bytes() for p in folder.iterdir()}
    no_authority(result)
    original = ledger._bundle_file
    reads = 0
    def changing(path, maximum):
        nonlocal reads
        value = original(path, maximum)
        if path.name == "query_trades.json":
            reads += 1
            if reads == 2:
                return value + b" "
        return value
    monkeypatch.setattr(ledger, "_bundle_file", changing)
    result = ledger.reconcile_bundle(folder, with_trades=True)
    assert result["reasons"] == ["bundle_changed_during_review"]
    assert not result["consistent"] and not result["trade_ledger_link_consistent"]
    no_authority(result)


def test_trade_link_cli_missing_extra_file_fails(tmp_path):
    folder = tmp_path / "private"
    write_bundle(folder, trade_case()[0])
    proc = subprocess.run([sys.executable, str(Path(ledger.__file__)), "--bundle", str(folder),
                           "--with-trades"], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 1
    assert not json.loads(proc.stdout)["consistent"]
    assert not (folder / "query_trades.json").exists()


def test_balanced_duplicate_principal_leg_cannot_be_counted_twice():
    data, trades, pairs = trade_case()
    entries = data[3][0]["result"]["ledger"]
    first = entries["PRIVATE-LEG-0"]
    first.update(amount="0.05", balance="1.05")
    entries["SECOND"] = {**first, "time": 1501, "balance": "1.1"}
    data[3][0]["result"]["count"] += 1
    trades["result"]["PRIVATE-FILL"]["vol"] = "0.05"
    assert run(data)["consistent"]
    assert run_trade(data, trades, pairs)["reasons"] == ["trade_duplicate_asset_leg"]


def test_extra_non_fee_asset_cannot_hide_in_balanced_trade():
    data, trades, pairs = trade_case("buy", "KFEE")
    entries = data[3][0]["result"]["ledger"]
    entries["PRIVATE-LEG-2"].update(amount="1", balance="10.99")
    data[2]["balances"]["KFEE"] = "10.99"
    assert run(data)["consistent"]
    assert run_trade(data, trades, pairs)["reasons"] == ["trade_ledger_amount_mismatch"]


def test_multiple_fills_same_order_reference_and_low_decimal_precision():
    data, trades, pairs = trade_case()
    entries = data[3][0]["result"]["ledger"]
    for i, row in list(entries.items()):
        second = {**row, "refid": "SECOND-FILL", "time": 1600}
        second["balance"] = str(ledger.Decimal(row["balance"]) + ledger.Decimal(row["amount"])
                                - ledger.Decimal(row["fee"]))
        data[2]["balances"][row["asset"]] = second["balance"]
        entries["SECOND-" + i] = second
    data[3][0]["result"]["count"] = 4
    trades["result"]["SECOND-FILL"] = {**trades["result"]["PRIVATE-FILL"], "time": 1600}
    previous = getcontext().prec
    try:
        getcontext().prec = 2
        result = run_trade(data, trades, pairs)
        assert result["consistent"], result
        assert result["linked_fill_count"] == 2
        assert result["linked_order_reference_count"] == 1
    finally:
        getcontext().prec = previous


def test_empty_trade_set_is_not_fabricated_activity():
    data = case(0)
    result = run_trade(data, {"error": [], "result": {}}, {"error": [], "result": {}})
    assert result["consistent"] and result["linked_fill_count"] == 0
    assert result["linked_movement_count"] == 0
    no_authority(result)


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
