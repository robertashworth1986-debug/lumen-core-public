import hashlib
import importlib.util
import json
import sqlite3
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
            "vol": "1", "cost": "99", "fee": "0.2", "margin": "0"}
    trades = {"fixture-fill-1": fill, "fixture-fill-2": {**fill, "cost": "100"}}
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
