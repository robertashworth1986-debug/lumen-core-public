"""Real receipt-store/transport integration, synthetic credentials and fake HTTP."""
import hashlib
import sqlite3
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from governance.external_action_gate import ExternalActionGate, ExternalActionGateError, build_receipt_claims
from governance.kraken_capture_approval import CaptureRequestApproval, capture_request_bindings
from test_kraken_order_evidence_capture import module, prepared, transport


SOURCE = "b" * 64


def scope(endpoint="/0/private/QueryOrders", parameters=None):
    return {"purpose": "single_order_readonly_evidence", "origin": module.ORIGIN,
            "endpoint": endpoint, "credential_sha256": hashlib.sha256(b"SYNTHETIC_KEY_ONLY").hexdigest(),
            "parameters": parameters if parameters is not None else {
                "txid": "fixture-order", "trades": "true", "consolidate_taker": "false",
                "rebase_multiplier": "base"}}


def issued(gate, request=None, *, approved=None, expires=None, source=SOURCE):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    bindings = capture_request_bindings(request or scope(), source)
    claims = build_receipt_claims(
        **{key.removeprefix("expected_"): value for key, value in bindings.items()},
        approved_utc=(approved or now - timedelta(seconds=5)).isoformat(),
        expires_utc=(expires or now + timedelta(minutes=5)).isoformat(), nonce=str(uuid.uuid4()))
    receipt_id = gate.issue(claims, human_unlock_verified=True)
    return CaptureRequestApproval(gate, receipt_id, source_sha256=source), receipt_id


def status(gate, receipt_id):
    with sqlite3.connect(gate.database_path) as connection:
        return connection.execute("SELECT status FROM external_action_receipts WHERE receipt_id=?",
                                  (receipt_id,)).fetchone()[0]


def bind(client, approval):
    client._approve = approval.check
    client._consume = approval.consume


def test_two_checks_do_not_reserve_but_consumption_is_durable_before_http(tmp_path, monkeypatch):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    approval, receipt_id = issued(gate)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    assert approval.check(scope()) is True and approval.check(scope()) is True
    assert status(gate, receipt_id) == "approved"
    original = session._response
    def assert_consumed(url, kwargs):
        assert status(gate, receipt_id) == "consumed"
        return original(url, kwargs)
    session.post = lambda url, **kwargs: assert_consumed(url, kwargs)
    client.query_order("fixture-order")
    assert len(session.calls) == 1
    # A fresh process/controller instance cannot reuse the committed receipt.
    second = CaptureRequestApproval(ExternalActionGate(gate.database_path), receipt_id, source_sha256=SOURCE)
    bind(client, second)
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert len(session.calls) == 1


@pytest.mark.parametrize("consume", [None, False, 1, "true", {"approved": True}])
def test_missing_or_nonboolean_consumer_blocks_even_with_true_checks(monkeypatch, consume):
    client, session, _ = transport(monkeypatch)
    client._consume = None if consume is None else Mock(return_value=consume)
    with pytest.raises(module.CaptureError, match="single_use_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls


def test_consumer_exception_is_redacted_and_blocks_http(monkeypatch):
    client, session, _ = transport(monkeypatch)
    client._consume = Mock(side_effect=RuntimeError("PRIVATE_IDENTIFIER"))
    with pytest.raises(module.CaptureError, match="^single_use_capture_approval_required$"):
        client.query_order("fixture-order")
    assert not session.calls


@pytest.mark.parametrize("change", ["key", "order", "source", "endpoint"])
def test_exact_scope_mismatch_cannot_dispatch_or_burn_receipt(tmp_path, monkeypatch, change):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    approved = scope()
    if change == "key":
        approved["credential_sha256"] = "c" * 64
    if change == "order":
        approved["parameters"]["txid"] = "Fixture-order"
    if change == "endpoint":
        approved = scope("/0/public/AssetPairs", {"pair": "XBTUSD"})
    approval, receipt_id = issued(gate, approved)
    if change == "source":
        approval = CaptureRequestApproval(gate, receipt_id, source_sha256="d" * 64)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls and status(gate, receipt_id) == "approved"


@pytest.mark.parametrize("timing", ["future", "expired"])
def test_outside_approval_window_cannot_dispatch(tmp_path, monkeypatch, timing):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    now = datetime.now(timezone.utc)
    start = now + timedelta(minutes=1) if timing == "future" else now - timedelta(minutes=2)
    approval, receipt_id = issued(gate, approved=start, expires=start + timedelta(minutes=1))
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls and status(gate, receipt_id) == "approved"


def test_expiry_after_checks_but_before_consumption_blocks_dispatch(tmp_path, monkeypatch):
    import governance.external_action_gate as gate_module
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expiry = now + timedelta(minutes=1)
    approval, receipt_id = issued(gate, expires=expiry)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.current
    Clock.current = now
    monkeypatch.setattr(gate_module, "datetime", Clock)
    client, session, _ = transport(monkeypatch)
    client._approve = approval.check
    def consume(request):
        Clock.current = expiry
        return approval.consume(request)
    client._consume = consume
    with pytest.raises(module.CaptureError, match="single_use_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls and status(gate, receipt_id) == "approved"


def test_two_transports_with_one_receipt_have_one_dispatch(tmp_path, monkeypatch):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    approval, receipt_id = issued(gate)
    clients = [transport(monkeypatch)[:2] for _ in range(2)]
    for client, _ in clients:
        bind(client, approval)
    def run(item):
        try:
            item[0].query_order("fixture-order")
            return True
        except module.CaptureError:
            return False
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(run, clients))
    assert sum(results) == 1 and sum(len(session.calls) for _, session in clients) == 1
    assert status(gate, receipt_id) == "consumed"


def test_http_failure_does_not_restore_or_retry_consumed_receipt(tmp_path, monkeypatch):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    approval, receipt_id = issued(gate)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    session.on_request = Mock(side_effect=OSError("PRIVATE_NETWORK_ERROR"))
    with pytest.raises(module.CaptureError, match="capture_transport_failed"):
        client.query_order("fixture-order")
    assert status(gate, receipt_id) == "consumed"
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert len(session.calls) == 1


@pytest.mark.parametrize("mutation", [
    lambda s: s.update(origin="https://other.invalid"),
    lambda s: s.update(endpoint="/0/private/AddOrder"),
    lambda s: s.update(purpose="live_order"),
    lambda s: s["parameters"].update(txid=""),
    lambda s: s["parameters"].update(txid="one,two"),
    lambda s: s["parameters"].update(trades=True),
    lambda s: s["parameters"].update(nonce="123"),
    lambda s: s.update(extra="anything"),
])
def test_invalid_or_mutating_scopes_cannot_be_bound(mutation):
    request = scope()
    mutation(request)
    with pytest.raises(ExternalActionGateError):
        capture_request_bindings(request, SOURCE)


def test_full_synthetic_capture_needs_four_distinct_issued_receipts(tmp_path, monkeypatch):
    export = tmp_path / "export"
    export.mkdir()
    prepared(export)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    client, session, _ = transport(monkeypatch)
    order = session.values[2]["fixture-order"]
    pair = session.values[0]["pair"]
    requests = [scope(), scope("/0/private/QueryTrades", {
        "txid": ",".join(order["trades"]), "trades": "false", "rebase_multiplier": "base"}),
        scope("/0/public/AssetPairs", {"pair": pair}), scope()]
    approvals = [issued(gate, request) for request in requests]
    position = 0
    def check(request):
        return approvals[position][0].check(request)
    def consume(request):
        nonlocal position
        result = approvals[position][0].consume(request)
        position += 1
        return result
    client._approve, client._consume = check, consume
    result = module.capture_order_bundle(export, client)
    assert result["status"] == "CAPTURED_CONSISTENT"
    assert position == 4 and len(session.calls) == 4
    assert all(status(gate, receipt_id) == "consumed" for _, receipt_id in approvals)
    assert module.verify_captured_bundle(export)["capture_custody_verified"]
    assert result["execution_authorized"] is False and result["journal_clear_authorized"] is False
    with sqlite3.connect(gate.database_path) as connection:
        claims = "".join(row[0] for row in connection.execute("SELECT claims_json FROM external_action_receipts"))
    assert "fixture-order" not in claims and "SYNTHETIC_KEY_ONLY" not in claims
