import hashlib
import json
import subprocess
import sys
from decimal import Decimal, getcontext, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from execution import kraken_spot_cost_basis as fifo
from execution.daily_loss_window import evaluate_daily_loss_window


def raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def fixture(events=None, *, quantity="0", opening_cost="0", fee_asset="ZUSD", quote="ZUSD"):
    if events is None:
        events = [("buy", "3", "10", "1"), ("sell", "1", "5", "0.1"),
                  ("sell", "2", "12", "0.2")]
    window = {"schema": fifo.ledger.SCHEMA, "wallet_scope": "PRIVATE-FIXTURE",
              "start": 1000, "end": 2000, "pages": []}
    balances = {quote: Decimal(1000), "XXBT": Decimal(quantity)}
    if fee_asset not in balances:
        balances[fee_asset] = Decimal(10)
    opening = {"schema": fifo.ledger.SNAPSHOT_SCHEMA, "wallet_scope": window["wallet_scope"],
               "as_of_unix": 1000, "balances": {k: str(v) for k, v in balances.items()}}
    entries, fills = {}, {}
    with localcontext() as context:
        context.prec = 80
        for i, (side, size, cost, fee) in enumerate(events):
            identity, at = f"PRIVATE-FILL-{i}", 1100 + i
            movements = {"XXBT": Decimal(size) * (1 if side == "buy" else -1),
                         quote: Decimal(cost) * (-1 if side == "buy" else 1)}
            movements.setdefault(fee_asset, Decimal(0))
            for j, (asset, movement) in enumerate(movements.items()):
                actual_fee = Decimal(fee) if asset == fee_asset else Decimal(0)
                balances[asset] += movement - actual_fee
                entries[f"PRIVATE-LEDGER-{i}-{j}"] = {"refid": identity, "time": at,
                    "type": "trade", "subtype": "", "aclass": "currency", "asset": asset,
                    "amount": str(movement), "fee": str(actual_fee), "balance": str(balances[asset])}
            fills[identity] = {"ordertxid": f"PRIVATE-ORDER-{i}", "pair": "FIXTUREPAIR",
                "time": at, "type": side, "ordertype": "limit", "vol": size, "cost": cost,
                "price": "1", "fee": "99", "margin": "0", "misc": "", "leverage": "0"}
    closing = {**opening, "as_of_unix": 2000, "balances": {k: str(v) for k, v in balances.items()}}
    values = list(entries.items())[::-1]
    pages = []
    for i in range(max(1, (len(values) + 49) // 50)):
        window["pages"].append({"file": f"ledger_{i:04d}.json", "wallet_scope": window["wallet_scope"],
            "parameters": {"asset": "all", "aclass": "currency", "type": "all", "start": 1000,
                           "end": 2000, "ofs": i * 50, "without_count": False, "rebase_multiplier": "base"}})
        pages.append({"error": [], "result": {"count": len(values),
                                               "ledger": dict(values[i * 50:(i + 1) * 50])}})
    lots = {"schema": fifo.OPENING_SCHEMA, "wallet_scope": window["wallet_scope"],
            "as_of_unix": 1000, "quote_asset": fifo.USD_ASSET, "method": "FIFO",
            "assets": {k: [] for k in opening["balances"] if k != fifo.USD_ASSET}}
    if Decimal(quantity) > 0:
        lots["assets"]["XXBT"] = [{"lot_id": "PRIVATE-OPENING", "acquired_unix": 500,
                                    "quantity": quantity, "cost_usd": opening_cost}]
    return {"window": window, "opening": opening, "closing": closing, "pages": pages,
            "trades": {"error": [], "result": dict(reversed(list(fills.items())))},
            "pairs": {"error": [], "result": {"FIXTUREPAIR": {"base": "XXBT", "quote": quote}}},
            "lots": lots}


def run(data, **kwargs):
    return fifo.review_records(raw(data["window"]), raw(data["opening"]), raw(data["closing"]),
        [raw(page) for page in data["pages"]], trades_raw=raw(data["trades"]),
        pairs_raw=raw(data["pairs"]), opening_lots_raw=raw(data["lots"]), **kwargs)


def rational(receipt):
    return Fraction(int(receipt["numerator"]), int(receipt["denominator"]))


def no_authority(result):
    for key in ("opening_cost_basis_verified", "provider_authenticity_verified", "accounting_complete",
                "late_corrections_verified", "daily_loss_window_eligible", "execution_authorized",
                "tax_reporting_eligible"):
        assert result[key] is False
    assert result["network_calls_performed"] == 0


def assert_failed(result, reason):
    assert result["consistent"] is result["diagnostic_calculated"] is False
    assert result["includes_private_financial_data"] is False
    assert "private_details" not in result and "input_hashes" not in result
    assert result["reasons"] == [reason]
    assert "PRIVATE" not in json.dumps(result)
    no_authority(result)


def test_partial_lots_exact_fee_conservation_and_default_redaction():
    data = fixture()
    result = run(data)
    assert result["consistent"] and result["fill_count"] == 3
    assert result["buy_count"] == 1 and result["sell_count"] == 2
    assert result["closing_lot_count"] == 0
    assert result["cost_conservation_consistent"] and result["inventory_quantity_consistent"]
    assert not result["includes_private_financial_data"]
    assert "PRIVATE" not in json.dumps(result) and "private_details" not in result
    assert len(result["input_hashes"]) == 7
    assert result["input_hashes"][fifo.OPENING_FILE] == hashlib.sha256(raw(data["lots"])).hexdigest()
    no_authority(result)
    private = run(data, include_private_details=True)
    detail = private["private_details"]
    assert rational(detail["purchases_including_fees_usd"]) == 11
    assert rational(detail["ledger_trade_fees_usd"]) == Fraction(13, 10)
    assert rational(detail["realized_pnl_usd"]) == Fraction(57, 10)
    assert rational(detail["sales"][0]["allocated_cost_usd"]) == Fraction(11, 3)
    assert rational(detail["sales"][1]["allocated_cost_usd"]) == Fraction(22, 3)
    assert rational(detail["closing_inventory_cost_usd"]) == 0
    no_authority(private)
    assert evaluate_daily_loss_window(private, account_scope="PRIVATE-FIXTURE")["valid"] is False


def test_fifo_consumes_opening_lots_before_new_buys_and_keeps_remaining_basis():
    data = fixture([("buy", "2", "20", "1"), ("sell", "4", "50", "2")],
                   quantity="3", opening_cost="9")
    result = run(data, include_private_details=True)
    assert result["consistent"], result
    detail = result["private_details"]
    assert rational(detail["disposed_cost_usd"]) == Fraction(39, 2)
    assert rational(detail["realized_pnl_usd"]) == Fraction(57, 2)
    assert rational(detail["closing_inventory_cost_usd"]) == Fraction(21, 2)
    assert rational(detail["closing_lots"]["XXBT"][0]["quantity"]) == 1
    assert detail["sales"][0]["matches"][0]["lot_id"] == "PRIVATE-OPENING"


def test_multiple_opening_lots_use_fifo_not_average():
    data = fixture([("sell", "1.5", "20", "1")], quantity="2")
    data["lots"]["assets"]["XXBT"] = [
        {"lot_id": "PRIVATE-A", "acquired_unix": 400, "quantity": "1", "cost_usd": "4"},
        {"lot_id": "PRIVATE-B", "acquired_unix": 500, "quantity": "1", "cost_usd": "10"}]
    result = run(data, include_private_details=True)
    assert result["consistent"], result
    assert rational(result["private_details"]["disposed_cost_usd"]) == 9
    assert rational(result["private_details"]["realized_pnl_usd"]) == 10


@pytest.mark.parametrize("events,quantity,cost,pnl", [
    ([], "0", "0", Fraction(0)),
    ([], "1", "100", Fraction(0)),
    ([("buy", "1", "100", "1")], "0", "0", Fraction(0)),
    ([("sell", "1", "50", "2")], "1", "100", Fraction(-52)),
    ([("sell", "1", "50", "2")], "1", "0", Fraction(48)),
])
def test_empty_buy_only_zero_cost_and_losses_are_retained(events, quantity, cost, pnl):
    result = run(fixture(events, quantity=quantity, opening_cost=cost), include_private_details=True)
    assert result["consistent"], result
    assert rational(result["private_details"]["realized_pnl_usd"]) == pnl
    no_authority(result)


def test_fifo_independent_of_decimal_context_and_input_order():
    data = fixture()
    expected = run(data, include_private_details=True)
    original = getcontext().prec
    try:
        getcontext().prec = 6
        assert run(data, include_private_details=True) == expected
    finally:
        getcontext().prec = original
    data["trades"]["result"] = dict(reversed(list(data["trades"]["result"].items())))
    data["pages"][0]["result"]["ledger"] = dict(reversed(list(data["pages"][0]["result"]["ledger"].items())))
    assert run(data, include_private_details=True)["private_details"] == expected["private_details"]


@pytest.mark.parametrize("field,value,reason", [
    ("schema", "other", "opening_lot_contract_invalid"),
    ("method", "AVERAGE", "opening_lot_contract_invalid"),
    ("quote_asset", "USDT", "opening_lot_contract_invalid"),
    ("wallet_scope", "OTHER", "opening_lot_scope_invalid"),
    ("as_of_unix", 999, "opening_lot_scope_invalid"),
    ("as_of_unix", True, "opening_lot_scope_invalid"),
    ("assets", {}, "opening_lot_asset_set_mismatch"),
    ("assets", [], "opening_lot_asset_set_mismatch"),
    ("assets", {"XXBT": None}, "opening_lot_list_required"),
])
def test_opening_contract_rejected(field, value, reason):
    data = fixture()
    data["lots"][field] = value
    assert_failed(run(data, include_private_details=True), reason)


@pytest.mark.parametrize("field,value,reason", [
    ("lot_id", "", "opening_lot_identity_invalid"),
    ("acquired_unix", True, "ledger_time_invalid"),
    ("acquired_unix", 1001, "opening_lot_order_ambiguous_or_invalid"),
    ("quantity", "0", "opening_lot_amount_invalid"),
    ("quantity", "2", "opening_lot_quantity_mismatch"),
    ("quantity", 1, "decimal_string_required"),
    ("cost_usd", "-1", "opening_lot_amount_invalid"),
    ("cost_usd", "NaN", "decimal_format_invalid"),
    ("cost_usd", "1e99", "decimal_format_invalid"),
])
def test_opening_lots_rejected(field, value, reason):
    data = fixture([], quantity="1", opening_cost="10")
    data["lots"]["assets"]["XXBT"][0][field] = value
    assert_failed(run(data, include_private_details=True), reason)


@pytest.mark.parametrize("mode,reason", [
    ("duplicate", "opening_lot_duplicate_identity"),
    ("tied", "opening_lot_order_ambiguous_or_invalid"),
    ("reversed", "opening_lot_order_ambiguous_or_invalid"),
    ("missing", "opening_lot_quantity_mismatch"),
])
def test_missing_and_ambiguous_opening_history(mode, reason):
    data = fixture([], quantity="2")
    first = {"lot_id": "PRIVATE-A", "acquired_unix": 400, "quantity": "1", "cost_usd": "2"}
    second = {**first, "lot_id": "PRIVATE-B", "acquired_unix": 500}
    if mode == "duplicate":
        second["lot_id"] = first["lot_id"]
    elif mode == "tied":
        second["acquired_unix"] = 400
    elif mode == "reversed":
        first, second = second, first
    data["lots"]["assets"]["XXBT"] = [] if mode == "missing" else [first, second]
    assert_failed(run(data, include_private_details=True), reason)


@pytest.mark.parametrize("fee_asset", ["XXBT", "KFEE"])
def test_nonusd_fees_never_receive_invented_usd_valuation(fee_asset):
    data = fixture([("buy", "1", "10", "0.1")], fee_asset=fee_asset)
    if fee_asset == "KFEE":
        data["lots"]["assets"]["KFEE"] = [{"lot_id": "PRIVATE-FEE-CREDIT", "acquired_unix": 300,
                                                "quantity": "10", "cost_usd": "0"}]
    assert_failed(run(data, include_private_details=True), "nonusd_fee_unsupported")


@pytest.mark.parametrize("quote", ["ZEUR", "USDT", "USDC"])
def test_nonusd_quotes_never_assume_parity(quote):
    data = fixture([("buy", "1", "10", "0")], quote=quote, fee_asset=quote)
    assert_failed(run(data, include_private_details=True), "usd_cash_boundary_missing")


@pytest.mark.parametrize("event_type", ["deposit", "withdrawal", "adjustment", "transfer", "staking", "unknown"])
def test_balanced_nontrade_movements_are_not_profit(event_type):
    data = fixture()
    data["pages"][0]["result"]["ledger"]["PRIVATE-OTHER"] = {
        "refid": "PRIVATE-OTHER-EVENT", "time": 1900, "type": event_type, "subtype": "",
        "aclass": "currency", "asset": "ZUSD", "amount": "1", "fee": "0",
        "balance": "1006.7"}
    data["closing"]["balances"]["ZUSD"] = "1006.7"
    data["pages"][0]["result"]["count"] += 1
    assert_failed(run(data, include_private_details=True), "nontrade_movement_unsupported")


@pytest.mark.parametrize("field,value,reason", [
    ("margin", "1", "ledger_or_fill_review_failed"),
    ("leverage", "2", "spot_fill_flags_unsupported"),
    ("misc", "closing", "spot_fill_flags_unsupported"),
    ("time", 1100, "spot_fill_order_ambiguous"),
    ("cost", "100", "ledger_or_fill_review_failed"),
])
def test_fill_scope_and_linkage_fail_closed(field, value, reason):
    data = fixture()
    data["trades"]["result"]["PRIVATE-FILL-1"][field] = value
    assert_failed(run(data, include_private_details=True), reason)


def test_short_position_and_negative_cash_rejected():
    assert_failed(run(fixture([("sell", "1", "10", "0")])), "negative_spot_balance_unsupported")
    assert_failed(run(fixture([("buy", "1", "1001", "0")])), "negative_spot_balance_unsupported")


def test_new_purchase_cannot_reuse_opening_lot_identity():
    data = fixture([("buy", "1", "10", "0")], quantity="1", opening_cost="5")
    data["lots"]["assets"]["XXBT"][0]["lot_id"] = "fill:PRIVATE-FILL-0"
    assert_failed(run(data, include_private_details=True), "spot_lot_identity_reused")


def test_nonusd_quote_rejected_even_when_usd_cash_is_present():
    data = fixture([("buy", "1", "10", "0")], quote="USDT", fee_asset="USDT")
    for boundary in (data["opening"], data["closing"]):
        boundary["balances"]["ZUSD"] = "100"
    data["lots"]["assets"]["USDT"] = [{"lot_id": "PRIVATE-STABLE", "acquired_unix": 100,
                                         "quantity": "1000", "cost_usd": "1000"}]
    assert_failed(run(data, include_private_details=True), "nonusd_pair_unsupported")


def test_same_time_fills_on_different_assets_can_be_reviewed():
    data = fixture([("buy", "1", "10", "0"), ("buy", "2", "20", "0")])
    data["opening"]["balances"]["XETH"] = "0"
    data["closing"]["balances"].update(XXBT="1", XETH="2")
    data["lots"]["assets"]["XETH"] = []
    data["pairs"]["result"]["ETHPAIR"] = {"base": "XETH", "quote": "ZUSD"}
    data["trades"]["result"]["PRIVATE-FILL-1"].update(pair="ETHPAIR", time=1100)
    for row in data["pages"][0]["result"]["ledger"].values():
        row["time"] = 1100
        if row["refid"] == "PRIVATE-FILL-1" and row["asset"] == "XXBT":
            row.update(asset="XETH", balance="2")
    result = run(data, include_private_details=True)
    assert result["consistent"], result
    assert result["closing_lot_count"] == 2
    assert rational(result["private_details"]["closing_inventory_cost_usd"]) == 30


def test_foreign_fifo_method_is_not_silently_selected():
    data = fixture([], quantity="1")
    data["lots"]["method"] = "HIFO"
    assert_failed(run(data), "opening_lot_contract_invalid")


@pytest.mark.parametrize("value", [None, 0, 1, "true", {}, []])
def test_private_option_requires_literal_boolean(value):
    assert_failed(run(fixture(), include_private_details=value), "private_details_option_invalid")


def write_bundle(path, data):
    path.mkdir()
    files = {"ledger_window.json": data["window"], "opening.json": data["opening"],
             "closing.json": data["closing"], "query_trades.json": data["trades"],
             "asset_pairs.json": data["pairs"], fifo.OPENING_FILE: data["lots"]}
    files.update({f"ledger_{i:04d}.json": page for i, page in enumerate(data["pages"])})
    for name, value in files.items():
        (path / name).write_bytes(raw(value))


def test_actual_offline_cli_and_private_opt_in(tmp_path):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture())
    before = {path.name: path.read_bytes() for path in bundle.iterdir()}
    command = [sys.executable, str(ROOT / "code/execution/kraken_spot_cost_basis.py"), "--bundle", str(bundle)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["consistent"] and "PRIVATE" not in result.stdout
    private = subprocess.run(command + ["--include-private-details"], capture_output=True, text=True, timeout=30)
    assert private.returncode == 0, private.stderr
    assert json.loads(private.stdout)["includes_private_financial_data"] is True
    assert before == {path.name: path.read_bytes() for path in bundle.iterdir()}
    (bundle / fifo.OPENING_FILE).unlink()
    failed = subprocess.run(command, capture_output=True, text=True, timeout=30)
    assert failed.returncode == 1
    assert_failed(json.loads(failed.stdout), "private_cost_basis_bundle_unavailable_or_invalid")


def test_bound_source_change_clears_private_result(tmp_path, monkeypatch):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture())
    original = fifo.review_records

    def changing(*args, **kwargs):
        result = original(*args, **kwargs)
        assert result["includes_private_financial_data"]
        (bundle / fifo.OPENING_FILE).write_bytes(b"{}")
        return result

    monkeypatch.setattr(fifo, "review_records", changing)
    assert_failed(fifo.review_bundle(bundle, include_private_details=True), "cost_basis_bundle_changed")


def test_duplicate_json_members_and_invalid_path_fail_closed(tmp_path):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture())
    (bundle / fifo.OPENING_FILE).write_bytes(b'{"schema":"a","schema":"b"}')
    assert_failed(fifo.review_bundle(bundle), "duplicate_json_member")
    assert_failed(fifo.review_bundle(None), "private_cost_basis_bundle_unavailable_or_invalid")


def test_links_are_rejected_before_private_read(tmp_path):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture())
    real = bundle / "lots_original.json"
    (bundle / fifo.OPENING_FILE).rename(real)
    try:
        (bundle / fifo.OPENING_FILE).symlink_to(real)
    except OSError:
        pytest.skip("OS denies temporary symlink creation")
    assert_failed(fifo.review_bundle(bundle, include_private_details=True),
                  "private_cost_basis_bundle_unavailable_or_invalid")


def test_empty_history_does_not_skip_malformed_opening_costs(tmp_path):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture([]))
    (bundle / fifo.OPENING_FILE).write_bytes(b'NaN')
    assert_failed(fifo.review_bundle(bundle), "nonfinite_number")


def test_individual_opening_file_size_limit(tmp_path, monkeypatch):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture([]))
    monkeypatch.setattr(fifo.ledger, "MAX_BYTES", 2000)
    (bundle / fifo.OPENING_FILE).write_bytes(b" " * 2001)
    assert_failed(fifo.review_bundle(bundle), "private_cost_basis_bundle_unavailable_or_invalid")


def test_byte_lot_and_rational_limits(tmp_path, monkeypatch):
    bundle = tmp_path / "fixture"
    write_bundle(bundle, fixture([], quantity="1"))
    monkeypatch.setattr(fifo, "MAX_LOTS", 0)
    assert_failed(fifo.review_bundle(bundle), "opening_lot_limit")
    monkeypatch.setattr(fifo, "MAX_LOTS", 1)
    assert_failed(run(fixture([("buy", "1", "2", "0"), ("buy", "1", "2", "0")])), "spot_lot_limit")
    monkeypatch.setattr(fifo.ledger, "MAX_EXPORT_BYTES", 100)
    assert_failed(fifo.review_bundle(bundle), "cost_basis_export_size_exceeded")
    monkeypatch.setattr(fifo, "MAX_RATIONAL_BITS", 3)
    with pytest.raises(fifo.ledger.LedgerError, match="cost_basis_arithmetic_limit"):
        fifo.quantity_receipt(Fraction(1, 11))


def test_multiple_ledger_pages_are_all_consumed():
    events = [("buy", "1", "2", "0.1") for _ in range(26)] + [("sell", "26", "60", "1")]
    result = run(fixture(events), include_private_details=True)
    assert result["consistent"] and result["fill_count"] == 27
    assert "ledger_0001.json" in result["input_hashes"]
    assert rational(result["private_details"]["realized_pnl_usd"]) == Fraction(22, 5)


@pytest.mark.parametrize("units", range(2, 12))
def test_partitioned_sells_conserve_total_basis_exactly(units):
    events = [("buy", str(units), "7", "0.3")] + [("sell", "1", "2", "0.1") for _ in range(units)]
    result = run(fixture(events), include_private_details=True)
    assert result["consistent"], result
    detail = result["private_details"]
    assert rational(detail["disposed_cost_usd"]) == Fraction(73, 10)
    assert rational(detail["realized_pnl_usd"]) == Fraction(19 * units - 73, 10)
    assert rational(detail["closing_inventory_cost_usd"]) == 0
