import hashlib
import importlib.util
import json
import sqlite3
import socket
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("order_record_reconciliation", ROOT / "code/execution/order_submission_journal.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def encode(result):
    return json.dumps({"error": [], "result": result}).encode()


def records():
    request = {"pair": "XBTUSD", "type": "buy", "ordertype": "limit", "volume": "2", "price": "100"}
    ack = {"txid": ["fixture-order"]}
    order = {"fixture-order": {"status": "closed", "descr": {"pair": "XBTUSD", "type": "buy",
        "ordertype": "limit", "price": "100", "leverage": "none"}, "vol": "2", "vol_exec": "2",
        "cost": "199", "fee": "0.4", "trades": ["fixture-fill-1", "fixture-fill-2"]}}
    fill = {"ordertxid": "fixture-order", "pair": "XXBTZUSD", "type": "buy", "ordertype": "limit",
            "vol": "1", "price": "99", "cost": "99", "fee": "0.2", "margin": "0"}
    trades = {"fixture-fill-1": fill, "fixture-fill-2": {**fill, "price": "100", "cost": "100"}}
    pairs = {"XXBTZUSD": {"altname": "XBTUSD", "wsname": "XBT/USD"}}
    return request, ack, order, trades, pairs


def check(values):
    request, ack, order, trades, pairs = values
    return module.reconcile_order_records(request, ack, encode(order), encode(trades), encode(pairs))


def test_split_fills_reconcile_but_never_authorize_accounting_or_execution():
    result = check(records())
    assert result["consistent"] and result["fill_count"] == 2
    assert result["order_outcome"] == "filled"
    for key in ("accounting_complete", "execution_authorized", "journal_clear_authorized", "provider_authenticity_verified"):
        assert result[key] is False
    assert "fixture-order" not in json.dumps(result)


@pytest.mark.parametrize("status,executed", [("canceled", "1"), ("expired", "1"), ("canceled", "0")])
def test_terminal_partial_or_unfilled_is_not_full_execution(status, executed):
    values = records()
    order, trades = values[2]["fixture-order"], values[3]
    order.update(status=status, vol_exec=executed)
    del trades["fixture-fill-2"]
    order.update(trades=["fixture-fill-1"], cost="99", fee="0.2")
    if executed == "0":
        trades.clear()
        order.update(trades=[], cost="0", fee="0")
    result = check(values)
    assert result["consistent"]
    assert result["order_outcome"] == ("partial" if executed == "1" else "unfilled")


@pytest.mark.parametrize("field,value,reason", [
    ("status", "open", "order_not_terminal"),
    ("vol", "3", "order_volume_mismatch"),
    ("vol_exec", "1", "closed_order_incomplete"),
    ("vol_exec", "3", "order_volume_mismatch"),
    ("fee", "0.3", "fill_fee_sum_mismatch"),
    ("cost", "200", "fill_cost_sum_mismatch"),
    ("trades", None, "explicit_fill_list_required"),
    ("trades", ["fixture-fill-1"], "fill_set_mismatch"),
    ("trades", ["fixture-fill-1", "fixture-fill-1"], "fill_set_mismatch"),
    ("cl_ord_id", "private-wrong-id", "client_order_identity_mismatch"),
    ("cost", "NaN", "decimal_value_invalid"),
    ("fee", 0.4, "decimal_value_required"),
])
def test_order_mismatch_is_blocked(field, value, reason):
    values = records()
    values[2]["fixture-order"][field] = value
    result = check(values)
    assert not result["consistent"]
    assert result["reasons"] == [reason]
    assert "private-wrong-id" not in json.dumps(result)


@pytest.mark.parametrize("field,value,reason", [
    ("ordertxid", "private-wrong-id", "fill_identity_mismatch"),
    ("pair", "XBTUSDT", "fill_identity_mismatch"),
    ("type", "sell", "fill_identity_mismatch"),
    ("vol", "0.5", "fill_volume_sum_mismatch"),
    ("fee", "0.21", "fill_fee_sum_mismatch"),
    ("cost", "98", "fill_cost_sum_mismatch"),
    ("margin", "1", "margin_fill_not_supported"),
    ("vol", "0", "fill_volume_invalid"),
    ("vol", "-1", "decimal_value_invalid"),
    ("vol", "1e10000", "decimal_value_invalid"),
])
def test_fill_mismatch_is_blocked(field, value, reason):
    values = records()
    values[3]["fixture-fill-1"][field] = value
    result = check(values)
    assert not result["consistent"]
    assert result["reasons"] == [reason]
    assert "private-wrong-id" not in json.dumps(result)


@pytest.mark.parametrize("raw", [b'{"error":[],"error":[],"result":{}}', b"private-token-malformed", b'{"error":["private-error"],"result":{}}'])
def test_invalid_provider_envelopes_are_redacted(raw):
    request, ack, order, trades, pairs = records()
    result = module.reconcile_order_records(request, ack, raw, encode(trades), encode(pairs))
    assert not result["consistent"]
    assert "private-" not in json.dumps(result)


def test_missing_or_ambiguous_pair_metadata_does_not_guess_symbols():
    values = records()
    values[4]["OTHER"] = deepcopy(values[4]["XXBTZUSD"])
    assert check(values)["reasons"] == ["pair_identity_mismatch"]


def test_conditional_close_is_not_silently_treated_as_reconciled():
    values = records()
    values[0]["close[ordertype]"] = "stop-loss"
    assert check(values)["reasons"] == ["unsupported_order_parameters"]


def test_conflicting_acknowledgement_is_rejected():
    values = records()
    values[1]["error"] = ["private-provider-error"]
    assert check(values)["reasons"] == ["acknowledgement_conflict"]


def test_readonly_journal_consistency_never_clears_pending_barrier(tmp_path):
    request, ack, order, trades, pairs = records()
    path = tmp_path / "journal.db"
    journal = module.OrderSubmissionJournal(path)
    journal.submit(request, lambda data: ack)
    with sqlite3.connect(path) as connection:
        client_id = connection.execute("SELECT client_order_id FROM attempts").fetchone()[0]
    before = path.read_bytes()
    result = journal.reconcile_readonly(client_id, order_raw=encode(order), trades_raw=encode(trades), pairs_raw=encode(pairs))
    assert result["consistent"]
    assert result["source_hashes"]["query_orders"] == hashlib.sha256(encode(order)).hexdigest()
    assert path.read_bytes() == before
    transport = Mock()
    assert journal.submit(request, transport)["submission_state"] == "BLOCKED_PENDING"
    transport.assert_not_called()


def test_missing_journal_is_not_created(tmp_path):
    path = tmp_path / "missing" / "journal.db"
    result = module.OrderSubmissionJournal(path).reconcile_readonly("fixture", order_raw=b"", trades_raw=b"", pairs_raw=b"")
    assert not result["consistent"]
    assert not path.parent.exists()


def test_tampered_journal_hash_is_rejected(tmp_path):
    request, ack, order, trades, pairs = records()
    path = tmp_path / "journal.db"
    journal = module.OrderSubmissionJournal(path)
    journal.submit(request, lambda data: ack)
    with sqlite3.connect(path) as connection:
        client_id = connection.execute("SELECT client_order_id FROM attempts").fetchone()[0]
        connection.execute("UPDATE attempts SET request_json='{}'")
    result = journal.reconcile_readonly(client_id, order_raw=encode(order), trades_raw=encode(trades), pairs_raw=encode(pairs))
    assert result["reasons"] == ["journal_evidence_unavailable_or_invalid"]


@pytest.mark.parametrize("side,price,valid", [
    ("buy", "100", True), ("buy", "99", True), ("buy", "101", False),
    ("sell", "100", True), ("sell", "101", True), ("sell", "99", False),
])
def test_each_fill_must_respect_requested_limit_even_when_totals_agree(side, price, valid):
    values = records()
    values[0]["type"] = side
    values[2]["fixture-order"]["descr"]["type"] = side
    for fill in values[3].values():
        fill.update(type=side, price=price, cost=price)
    values[2]["fixture-order"]["cost"] = str(module.Decimal(price) * 2)
    result = check(values)
    assert result["consistent"] is valid
    if not valid:
        assert result["reasons"] == ["fill_limit_price_violation"]


@pytest.mark.parametrize("price", [None, "0", "-1", "NaN", 100])
def test_missing_or_invalid_fill_prices_cannot_reconcile(price):
    values = records()
    values[3]["fixture-fill-1"]["price"] = price
    assert not check(values)["consistent"]


def test_zero_limit_is_rejected_and_market_orders_still_require_positive_fill_prices():
    values = records()
    values[0]["price"] = values[2]["fixture-order"]["descr"]["price"] = "0"
    assert check(values)["reasons"] == ["limit_price_mismatch"]
    values = records()
    values[0]["ordertype"] = values[2]["fixture-order"]["descr"]["ordertype"] = "market"
    del values[0]["price"]
    for fill in values[3].values():
        fill["ordertype"] = "market"
    assert check(values)["consistent"]
    values[3]["fixture-fill-1"]["price"] = "0"
    assert check(values)["reasons"] == ["fill_price_invalid"]


def bundle(tmp_path):
    request, ack, order, trades, pairs = records()
    path = tmp_path / "journal.sqlite"
    module.OrderSubmissionJournal(path).submit(request, lambda data: ack)
    with sqlite3.connect(path) as connection:
        client_id = connection.execute("SELECT client_order_id FROM attempts").fetchone()[0]
    (tmp_path / "client_order_id.txt").write_text(client_id, encoding="ascii")
    for name, value in (("query_orders", order), ("query_trades", trades), ("asset_pairs", pairs)):
        (tmp_path / (name + ".json")).write_bytes(encode(value))
    return client_id


def test_offline_cli_replays_private_bundle_without_mutation_or_identifier_disclosure(tmp_path):
    client_id = bundle(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    process = subprocess.run([sys.executable, str(ROOT / "code/execution/order_submission_journal.py"),
                              "--bundle", str(tmp_path)], capture_output=True, text=True, timeout=15)
    assert process.returncode == 0 and not process.stderr
    result = json.loads(process.stdout)
    assert result["consistent"] and len(result["input_hashes"]) == 5
    assert result["network_calls_performed"] == 0
    for flag in ("execution_authorized", "journal_clear_authorized", "accounting_complete",
                 "provider_authenticity_verified", "account_freshness_verified"):
        assert result[flag] is False
    for private in (client_id, "fixture-order", "fixture-fill", str(tmp_path)):
        assert private not in process.stdout
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    transport = Mock()
    assert module.OrderSubmissionJournal(tmp_path / "journal.sqlite").submit(
        records()[0], transport)["submission_state"] == "BLOCKED_PENDING"
    transport.assert_not_called()


@pytest.mark.parametrize("damage", ["missing", "sidecar", "invalid_id", "bad_json", "oversize", "directory"])
def test_bad_bundle_fails_closed_without_disclosing_inputs(tmp_path, damage):
    bundle(tmp_path)
    if damage == "missing":
        (tmp_path / "query_trades.json").unlink()
    elif damage == "sidecar":
        (tmp_path / "journal.sqlite-wal").write_bytes(b"private")
    elif damage == "invalid_id":
        (tmp_path / "client_order_id.txt").write_text("private-secret")
    elif damage == "bad_json":
        (tmp_path / "query_orders.json").write_bytes(b"private-secret")
    elif damage == "oversize":
        (tmp_path / "query_orders.json").write_bytes(b"x" * 4_000_001)
    else:
        (tmp_path / "query_orders.json").unlink()
        (tmp_path / "query_orders.json").mkdir()
    result = module.reconcile_bundle(tmp_path)
    assert result["consistent"] is False
    assert "private-secret" not in json.dumps(result)
    assert str(tmp_path) not in json.dumps(result)


def test_moving_bundle_is_not_a_reproducible_result(tmp_path, monkeypatch):
    bundle(tmp_path)
    original = module.OrderSubmissionJournal.reconcile_readonly
    def change(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        (tmp_path / "query_orders.json").write_bytes(b"private-change")
        return result
    monkeypatch.setattr(module.OrderSubmissionJournal, "reconcile_readonly", change)
    assert not module.reconcile_bundle(tmp_path)["consistent"]


def test_missing_bundle_is_not_created_and_cli_failure_has_nonzero_exit(tmp_path, capsys):
    missing = tmp_path / "not-created"
    assert module.main(["--bundle", str(missing)]) == 1
    assert not missing.exists()
    assert str(missing) not in capsys.readouterr().out


def test_linked_bundle_input_is_rejected(tmp_path):
    bundle(tmp_path)
    target = tmp_path / "query_orders.json"
    original = tmp_path / "original.json"
    target.rename(original)
    try:
        target.symlink_to(original)
    except OSError:
        pytest.skip("Host does not permit symlink creation")
    assert not module.reconcile_bundle(tmp_path)["consistent"]


def test_offline_reviewer_needs_no_network_even_with_runtime_credentials_present(tmp_path, monkeypatch):
    bundle(tmp_path)
    network = Mock(side_effect=AssertionError("network must not be used"))
    monkeypatch.setattr(socket, "socket", network)
    monkeypatch.setattr(socket, "create_connection", network)
    monkeypatch.setenv("KRAKEN_API_KEY", "private-never-read")
    monkeypatch.setenv("KRAKEN_API_SECRET", "private-never-read")
    result = module.reconcile_bundle(tmp_path)
    assert result["consistent"]
    assert "private-never-read" not in json.dumps(result)
    network.assert_not_called()


def test_closed_wal_database_is_rejected_before_sqlite_can_create_sidecars(tmp_path, monkeypatch):
    bundle(tmp_path)
    with sqlite3.connect(tmp_path / "journal.sqlite") as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    connection.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert "journal.sqlite-wal" not in before
    assert before["journal.sqlite"][18:20] == b"\x02\x02"
    connect = Mock(side_effect=AssertionError("WAL export must not be opened"))
    monkeypatch.setattr(module.sqlite3, "connect", connect)
    result = module.reconcile_bundle(tmp_path)
    assert result["reasons"] == ["closed_journal_export_required"]
    connect.assert_not_called()
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
