import ast
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from test_kraken_private_transport_boundary import SOURCE, _journal, client_fixture, write_authority


REQUEST = {"pair": "TESTUSD", "type": "buy", "ordertype": "market", "volume": "1"}


@pytest.mark.parametrize("field", ["api_key", "secret", "nonce", "cl_ord_id", "userref", "leverage"])
def test_unreviewed_request_fields_rejected_before_persistence(tmp_path, field):
    path = tmp_path / "attempts.sqlite"
    transport = Mock()
    result = _journal.OrderSubmissionJournal(path).submit({**REQUEST, field: "NOT_FOR_STORAGE"}, transport)
    assert result["submission_state"] == "NOT_SENT"
    assert not path.exists()
    transport.assert_not_called()


@pytest.mark.parametrize("state", ["ACKNOWLEDGED", "UNKNOWN", "BLOCKED_PENDING"])
def test_legacy_pending_branches_stop_before_fill_or_failure_bookkeeping(state):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    branches = [node for node in ast.walk(tree) if isinstance(node, ast.If)
                and 'result.get("submission_state")' in ast.unparse(node.test).replace("'", '"')]
    assert len(branches) == 2
    for branch in branches:
        # Run the exact production branch alone; never import/start the live engine.
        function = ast.parse("def check():\n    for _ in [0]:\n        pass\n").body[0]
        function.body[0].body = [branch, ast.Expr(ast.Call(
            func=ast.Name(id="bookkeep", ctx=ast.Load()), args=[], keywords=[]))]
        heartbeat, bookkeep = Mock(), Mock()
        namespace = {"result": {"error": "order_reconciliation_required", "submission_state": state},
                     "symbol": "TEST", "_write_live_heartbeat": heartbeat, "bookkeep": bookkeep}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])),
                     str(SOURCE), "exec"), namespace)
        namespace["check"]()
        bookkeep.assert_not_called()
        assert heartbeat.call_args.args[0]["status"] == "pending_reconciliation"


def rows(path):
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT state,request_json,request_sha256,response_json FROM attempts").fetchall()


@pytest.mark.parametrize("response,state", [
    ({"txid": ["TEST_ORDER"]}, "ACKNOWLEDGED"),
    ({}, "UNKNOWN"), (None, "UNKNOWN"),
    ({"txid": []}, "UNKNOWN"), ({"txid": "TEST_ORDER"}, "UNKNOWN"),
    ({"txid": ["SAME", "SAME"]}, "UNKNOWN"), ({"txid": [""]}, "UNKNOWN"),
    ({"error": ["EService:Deadline elapsed"]}, "UNKNOWN"),
    ({"error": ["EGeneral:Internal error"]}, "UNKNOWN"),
    ({"error": ["EOrder:Reduce only:Position is closed"]}, "UNKNOWN"),
])
def test_pending_outcomes_survive_restart_and_block_duplicate_orders(tmp_path, response, state):
    path = tmp_path / "attempts.sqlite"
    transport = Mock(return_value=response)
    result = _journal.OrderSubmissionJournal(path).submit(REQUEST, transport)
    assert result["submission_state"] == state
    assert result["fill_confirmed"] is False and "error" in result and "txid" not in result
    persisted = rows(path)
    assert persisted[0][0] == state
    assert hashlib.sha256(persisted[0][1].encode()).hexdigest() == persisted[0][2]
    request = json.loads(persisted[0][1])
    assert request["cl_ord_id"] == transport.call_args.args[0]["cl_ord_id"]
    again = _journal.OrderSubmissionJournal(path).submit({**REQUEST, "volume": "2"}, transport)
    assert again["submission_state"] == "BLOCKED_PENDING"
    transport.assert_called_once()


def test_timeout_is_unknown_not_a_retry_or_rejection(tmp_path):
    path = tmp_path / "attempts.sqlite"
    transport = Mock(side_effect=TimeoutError("DO_NOT_PUBLISH"))
    assert _journal.OrderSubmissionJournal(path).submit(REQUEST, transport)["submission_state"] == "UNKNOWN"
    assert "DO_NOT_PUBLISH" not in str(rows(path))
    assert _journal.OrderSubmissionJournal(path).submit(REQUEST, transport)["submission_state"] == "BLOCKED_PENDING"
    transport.assert_called_once()


@pytest.mark.parametrize("response,state", [
    ({"error": ["EOrder:Insufficient funds"]}, "REJECTED"),
    ({"error": "live_action_time_authority_required"}, "NOT_SENT"),
])
def test_known_nonaccepted_requests_do_not_become_phantom_closures(tmp_path, response, state):
    path = tmp_path / "attempts.sqlite"
    result = _journal.OrderSubmissionJournal(path).submit(REQUEST, Mock(return_value=response))
    assert result["submission_state"] == state
    assert "insufficient funds" not in str(result).lower()
    assert "txid" not in result and result["fill_confirmed"] is False
    assert rows(path)[0][0] == state


def test_concurrent_clients_admit_only_one_unresolved_order(tmp_path):
    path = tmp_path / "attempts.sqlite"
    transport = Mock(return_value={"txid": ["TEST_ORDER"]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _journal.OrderSubmissionJournal(path).submit(REQUEST, transport), range(2)))
    assert sum(item["submission_state"] == "ACKNOWLEDGED" for item in results) == 1
    assert len(rows(path)) == 1
    transport.assert_called_once()


def test_journal_failure_before_and_after_transport_never_retries(tmp_path, monkeypatch):
    path = tmp_path / "attempts.sqlite"
    journal = _journal.OrderSubmissionJournal(path)
    transport = Mock(return_value={"txid": ["TEST_ORDER"]})
    monkeypatch.setattr(journal, "_finish", Mock(side_effect=OSError("disk full")))
    assert journal.submit(REQUEST, transport)["submission_state"] == "UNKNOWN"
    assert rows(path)[0][0] == "IN_FLIGHT"
    assert _journal.OrderSubmissionJournal(path).submit(REQUEST, transport)["submission_state"] == "BLOCKED_PENDING"
    transport.assert_called_once()
    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a database")
    never = Mock()
    assert _journal.OrderSubmissionJournal(corrupt).submit(REQUEST, never)["submission_state"] == "NOT_SENT"
    never.assert_not_called()


@pytest.mark.parametrize("raw", [b'{}', b'[]', b'{"error":false}', b'{"error":[],"error":[]}',
                                  b'{"error":[],"result":{"x":NaN}}',
                                  b'{"error":[],"result":{"x":1e999}}',
                                  b'{"error":["EAPI:Invalid nonce"],"result":{"txid":["X"]}}'])
def test_ambiguous_response_envelopes_rejected(raw):
    with pytest.raises(ValueError):
        _journal.parse_private_response(raw)


def test_actual_private_path_retains_acknowledgement_but_does_not_return_a_fill(tmp_path):
    write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    client.session.post.return_value.content = b'{"error":[],"result":{"txid":["TEST_ORDER"]}}'
    result = client._private("/0/private/AddOrder", REQUEST)
    assert result == {"error": "order_reconciliation_required", "submission_state": "ACKNOWLEDGED", "fill_confirmed": False}
    assert client._private("/0/private/AddOrder", REQUEST)["submission_state"] == "BLOCKED_PENDING"
    client.session.post.assert_called_once()


def test_nonce_retry_keeps_client_id_but_mixed_error_never_retries(tmp_path):
    write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    requests = []
    def respond(*args, **kwargs):
        requests.append(dict(kwargs["data"]))
        return Mock(status_code=200, content=(b'{"error":["EAPI:Invalid nonce"]}' if len(requests) == 1
                    else b'{"error":[],"result":{"txid":["TEST_ORDER"]}}'))
    client.session.post.side_effect = respond
    assert client._private("/0/private/AddOrder", REQUEST)["submission_state"] == "ACKNOWLEDGED"
    assert len(requests) == 2 and requests[0]["cl_ord_id"] == requests[1]["cl_ord_id"]
    other = tmp_path / "other"
    write_authority(other)
    client, _ = client_fixture(other)
    client.session.post.return_value.content = b'{"error":["EAPI:Invalid nonce","EService:Deadline elapsed"]}'
    assert client._private("/0/private/AddOrder", REQUEST)["submission_state"] == "UNKNOWN"
    client.session.post.assert_called_once()
