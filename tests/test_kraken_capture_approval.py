"""Real receipt-store/transport integration, synthetic credentials and fake HTTP."""
import base64
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from governance.external_action_gate import ExternalActionGate, ExternalActionGateError, build_receipt_claims
from governance.kraken_capture_approval import (
    ApprovedCaptureSequence, CaptureNonceCoordinator, CaptureRequestApproval,
    capture_request_bindings, capture_source_context_sha256)
from test_kraken_order_evidence_capture import Session, module, prepared, transport


SOURCE = "b" * 64


def context_export(tmp_path, monkeypatch):
    import governance.kraken_capture_approval as adapter
    root = tmp_path / "export"
    root.mkdir()
    prepared(root)
    source = tmp_path / "source"
    for name in adapter.CONTEXT_SOURCES:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Synthetic context source; never imported\n")
    monkeypatch.setattr(adapter, "SOURCE_ROOT", source)
    return root, source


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
    return CaptureRequestApproval(gate, receipt_id, source_sha256=source,
                                  source_context_check=Mock(return_value=source)), receipt_id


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
    second = CaptureRequestApproval(ExternalActionGate(gate.database_path), receipt_id, source_sha256=SOURCE,
                                    source_context_check=Mock(return_value=SOURCE))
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
        approval = CaptureRequestApproval(gate, receipt_id, source_sha256="d" * 64,
                                          source_context_check=Mock(return_value="d" * 64))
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


def test_context_hash_is_readonly_destination_bound_and_allows_capture_outputs(tmp_path, monkeypatch):
    import shutil
    root, _ = context_export(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    digest = capture_source_context_sha256(root)
    assert digest == capture_source_context_sha256(root)
    assert before == {p.name: p.read_bytes() for p in root.iterdir()}
    other = tmp_path / "other"
    shutil.copytree(root, other)
    assert capture_source_context_sha256(other) != digest
    # Preserve spelling even on Windows volumes with case-sensitive directories.
    differently_cased = root.with_name("EXPORT")
    if not differently_cased.exists():
        shutil.copytree(root, differently_cased)
    assert capture_source_context_sha256(differently_cased) != digest
    (root / "query_orders_initial.json").write_text("{}")
    assert capture_source_context_sha256(root) == digest


@pytest.mark.parametrize("name", ["governance/__init__.py", "governance/external_action_gate.py",
    "governance/kraken_capture_approval.py", "execution/__init__.py",
    "execution/kraken_order_evidence_capture.py", "execution/order_submission_journal.py",
    "journal.sqlite", "client_order_id.txt"])
def test_changed_bound_source_denies_before_consuming_or_dispatch(tmp_path, monkeypatch, name):
    root, source = context_export(tmp_path, monkeypatch)
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate, source=digest)
    approval = CaptureRequestApproval.for_prepared_export(gate, receipt_id, source_sha256=digest, bundle_dir=root)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    assert approval.check(scope()) is True
    changed = (source if "/" in name else root) / name
    changed.write_bytes(changed.read_bytes() + b" ")
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls and status(gate, receipt_id) == "approved"


@pytest.mark.parametrize("damage", ["wal", "shm", "journal", "wal_header", "missing", "invalid_client", "oversize_client"])
def test_source_context_rejects_unclosed_or_invalid_exports_without_private_details(tmp_path, monkeypatch, damage):
    root, _ = context_export(tmp_path, monkeypatch)
    if damage in {"wal", "shm", "journal"}:
        (root / ("journal.sqlite-" + damage)).write_bytes(b"")
    elif damage == "wal_header":
        raw = bytearray((root / "journal.sqlite").read_bytes())
        raw[18:20] = b"\2\2"
        (root / "journal.sqlite").write_bytes(raw)
    elif damage == "missing":
        (root / "client_order_id.txt").unlink()
    else:
        (root / "client_order_id.txt").write_text("x" * (101 if damage == "oversize_client" else 10))
    with pytest.raises(ExternalActionGateError, match="^Capture source context unavailable or changed$"):
        capture_source_context_sha256(root)


def test_source_change_during_context_read_is_not_sealed(tmp_path, monkeypatch):
    import governance.kraken_capture_approval as adapter
    root, source = context_export(tmp_path, monkeypatch)
    original = adapter._bundle_file
    calls = 0
    def moving(path, maximum):
        nonlocal calls
        calls += 1
        raw = original(path, maximum)
        if calls == 8:
            (source / "governance/__init__.py").write_text("# changed\n")
        return raw
    monkeypatch.setattr(adapter, "_bundle_file", moving)
    with pytest.raises(ExternalActionGateError, match="Capture source context unavailable or changed"):
        capture_source_context_sha256(root)


@pytest.mark.parametrize("value", [None, True, 1, "", "A" * 64, "d" * 64])
def test_missing_or_invalid_context_callback_cannot_authorize(tmp_path, monkeypatch, value):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate)
    approval = CaptureRequestApproval(gate, receipt_id, source_sha256=SOURCE,
        source_context_check=None if value is None else Mock(return_value=value))
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls and status(gate, receipt_id) == "approved"


@pytest.mark.parametrize("phase", ["check", "before_consume", "after_consume"])
def test_source_changes_around_gate_access_block_dispatch(tmp_path, monkeypatch, phase):
    root, source = context_export(tmp_path, monkeypatch)
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate, source=digest)
    approval = CaptureRequestApproval.for_prepared_export(gate, receipt_id, source_sha256=digest, bundle_dir=root)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    def change():
        (source / "governance/__init__.py").write_text("# drift while waiting for gate\n")
    if phase == "before_consume":
        def consume(request):
            change()
            return approval.consume(request)
        client._consume = consume
    else:
        original = getattr(gate, "check" if phase == "check" else "consume")
        def gate_access(*args, **kwargs):
            result = original(*args, **kwargs)
            change()
            return result
        monkeypatch.setattr(gate, "check" if phase == "check" else "consume", gate_access)
    with pytest.raises(module.CaptureError):
        client.query_order("fixture-order")
    assert not session.calls
    assert status(gate, receipt_id) == ("consumed" if phase == "after_consume" else "approved")


def test_real_source_context_factory_allows_approved_read_only_request(tmp_path, monkeypatch):
    root, _ = context_export(tmp_path, monkeypatch)
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate, source=digest)
    approval = CaptureRequestApproval.for_prepared_export(gate, receipt_id, source_sha256=digest, bundle_dir=root)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    client.query_order("fixture-order")
    assert len(session.calls) == 1 and status(gate, receipt_id) == "consumed"
    with sqlite3.connect(gate.database_path) as connection:
        claims = connection.execute("SELECT claims_json FROM external_action_receipts").fetchone()[0]
    assert str(root) not in claims and (root / "client_order_id.txt").read_text().strip() not in claims


def test_real_context_survives_complete_four_request_capture(tmp_path, monkeypatch):
    root, _ = context_export(tmp_path, monkeypatch)
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    client, session, _ = transport(monkeypatch)
    requests = [scope(), scope("/0/private/QueryTrades", {
        "txid": ",".join(session.values[2]["fixture-order"]["trades"]),
        "trades": "false", "rebase_multiplier": "base"}),
        scope("/0/public/AssetPairs", {"pair": session.values[0]["pair"]}), scope()]
    receipts = [issued(gate, request, source=digest)[1] for request in requests]
    approvals = [CaptureRequestApproval.for_prepared_export(gate, receipt_id,
        source_sha256=digest, bundle_dir=root) for receipt_id in receipts]
    client._destination_check = approvals[0].check_destination
    position = 0
    def check(request):
        return approvals[position].check(request)
    def consume(request):
        nonlocal position
        result = approvals[position].consume(request)
        position += 1
        return result
    client._approve, client._consume = check, consume
    result = module.capture_order_bundle(root, client)
    assert result["status"] == "CAPTURED_CONSISTENT" and position == 4
    assert all(status(gate, receipt_id) == "consumed" for receipt_id in receipts)
    assert capture_source_context_sha256(root) == digest
    assert module.verify_captured_bundle(root)["capture_custody_verified"]


def test_context_provider_exception_is_redacted(tmp_path):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate)
    approval = CaptureRequestApproval(gate, receipt_id, source_sha256=SOURCE,
        source_context_check=Mock(side_effect=OSError("PRIVATE_PATH_OR_ACCOUNT")))
    with pytest.raises(ExternalActionGateError, match="^Capture source context unavailable or changed$"):
        approval.consume(scope())
    assert status(gate, receipt_id) == "approved"


def test_actual_source_context_files_are_required_in_reviewer_policy(tmp_path):
    import governance.kraken_capture_approval as adapter
    root = Path(__file__).resolve().parents[1]
    policy = json.loads((root / "config/trading_operational_review_policy_v1.json").read_text())
    assert {"code/" + name for name in adapter.CONTEXT_SOURCES} <= set(policy["required_sources"])
    export = tmp_path / "export"
    export.mkdir()
    prepared(export)
    digest = capture_source_context_sha256(export)
    assert len(digest) == 64 and digest == capture_source_context_sha256(export)


def test_factory_rejects_capture_to_another_identical_export(tmp_path, monkeypatch):
    import shutil
    root, _ = context_export(tmp_path, monkeypatch)
    other = tmp_path / "other"
    shutil.copytree(root, other)
    before = {p.name: p.read_bytes() for p in other.iterdir()}
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate, source=digest)
    approval = CaptureRequestApproval.for_prepared_export(gate, receipt_id, source_sha256=digest, bundle_dir=root)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    client._destination_check = approval.check_destination
    result = module.capture_order_bundle(other, client)
    assert result["reasons"] == ["capture_destination_not_approved"]
    assert not session.calls and status(gate, receipt_id) == "approved"
    assert before == {p.name: p.read_bytes() for p in other.iterdir()}


def test_unbound_adapter_cannot_approve_a_destination(tmp_path):
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    approval, _ = issued(gate)
    with pytest.raises(ExternalActionGateError, match="^Capture destination unavailable or not approved$"):
        approval.check_destination(tmp_path)


def test_source_drift_after_http_blocks_saving_to_destination(tmp_path, monkeypatch):
    root, source = context_export(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    _, receipt_id = issued(gate, source=digest)
    approval = CaptureRequestApproval.for_prepared_export(gate, receipt_id, source_sha256=digest, bundle_dir=root)
    client, session, _ = transport(monkeypatch)
    bind(client, approval)
    client._destination_check = approval.check_destination
    original = session.post
    def drift(url, **kwargs):
        response = original(url, **kwargs)
        (source / "governance/__init__.py").write_text("# revoked source context\n")
        return response
    session.post = drift
    result = module.capture_order_bundle(root, client)
    assert result["reasons"] == ["capture_manifest_not_persisted"]
    assert result["captured_response_count"] == 0 and len(session.calls) == 1
    assert status(gate, receipt_id) == "consumed"
    assert before == {p.name: p.read_bytes() for p in root.iterdir() if p.name != "capture_attempt.json"}
    assert (root / "capture_attempt.json").is_file()
    assert session.responses[0].closed


def sequence_fixture(tmp_path, monkeypatch, variant="filled"):
    root, _ = context_export(tmp_path, monkeypatch)
    session = Session()
    session.close = Mock()
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    if variant == "unfilled":
        session.values[2]["fixture-order"].update(status="canceled", vol_exec="0", cost="0", fee="0", trades=[])
        session.values[3].clear()
    requests = [scope()]
    if variant != "unfilled":
        requests.append(scope("/0/private/QueryTrades", {
            "txid": ",".join(session.values[2]["fixture-order"]["trades"]),
            "trades": "false", "rebase_multiplier": "base"}))
    requests += [scope("/0/public/AssetPairs", {"pair": session.values[0]["pair"]}), scope()]
    if variant == "wrong_order":
        requests = requests[1:] + requests[:1]
    elif variant == "missing_batch":
        requests.pop(1)
    elif variant == "extra":
        requests.append(scope())
    elif variant == "unknown_fills":
        requests[1]["parameters"]["txid"] = "previously-approved-other-fill"
    digest = capture_source_context_sha256(root)
    gate = ExternalActionGate(tmp_path / "approvals.sqlite")
    receipt_ids = [issued(gate, request, source=digest)[1] for request in requests]
    runner = ApprovedCaptureSequence(gate, receipt_ids, source_sha256=digest, bundle_dir=root)
    return root, gate, receipt_ids, runner, session


def run_sequence(runner):
    return runner.run(api_key="SYNTHETIC_KEY_ONLY", api_secret=base64.b64encode(b"SYNTHETIC_SECRET_ONLY").decode())


def nonce_row(database, fingerprint=None):
    with sqlite3.connect(database) as connection:
        return connection.execute(
            "SELECT last_nonce,owner,state FROM capture_credential_nonces WHERE credential_sha256=?",
            (fingerprint or scope()["credential_sha256"],)).fetchone()


def test_nonce_floor_is_committed_before_return_and_survives_new_owner(tmp_path, monkeypatch):
    import governance.kraken_capture_approval as adapter
    database = tmp_path / "private.sqlite"
    first = CaptureNonceCoordinator(database)
    fingerprint = scope()["credential_sha256"]
    owner = first.acquire(fingerprint)
    monkeypatch.setattr(adapter.time, "time_ns", lambda: 1000)
    assert first.next_nonce(fingerprint, owner) == 1000
    assert nonce_row(database) == (1000, owner, "active")
    monkeypatch.setattr(adapter.time, "time_ns", lambda: 500)
    assert first.next_nonce(fingerprint, owner) == 1001
    first.finish(fingerprint, owner, success=True)
    assert nonce_row(database) == (1001, None, "ready")
    second = CaptureNonceCoordinator(database)
    new_owner = second.acquire(fingerprint)
    assert new_owner != owner
    assert second.next_nonce(fingerprint, new_owner) == 1002
    with pytest.raises(ExternalActionGateError):
        first.next_nonce(fingerprint, owner)


@pytest.mark.parametrize("completion", [None, False])
def test_busy_and_uncertain_credentials_are_not_reclaimed(tmp_path, completion):
    database = tmp_path / "private.sqlite"
    first = CaptureNonceCoordinator(database)
    fingerprint = scope()["credential_sha256"]
    owner = first.acquire(fingerprint)
    if completion is False:
        first.finish(fingerprint, owner, success=False)
    before = nonce_row(database)
    with pytest.raises(ExternalActionGateError, match="requires review"):
        CaptureNonceCoordinator(database).acquire(fingerprint)
    assert nonce_row(database) == before
    other_key = "f" * 64
    assert first.acquire(other_key) != owner


@pytest.mark.parametrize("owner", [None, True, 1, "", "not-an-owner", "A" * 36])
def test_invalid_owner_cannot_advance_or_release(tmp_path, owner):
    database = tmp_path / "private.sqlite"
    coordinator = CaptureNonceCoordinator(database)
    fingerprint = scope()["credential_sha256"]
    coordinator.acquire(fingerprint)
    before = nonce_row(database)
    for action in (lambda: coordinator.next_nonce(fingerprint, owner),
                   lambda: coordinator.finish(fingerprint, owner, success=True)):
        with pytest.raises(ExternalActionGateError):
            action()
    assert nonce_row(database) == before


@pytest.mark.parametrize("clock", [True, 0, -1, 1.0, "1000", 2**63])
def test_invalid_clock_keeps_owner_and_floor(tmp_path, monkeypatch, clock):
    import governance.kraken_capture_approval as adapter
    database = tmp_path / "private.sqlite"
    coordinator = CaptureNonceCoordinator(database)
    fingerprint = scope()["credential_sha256"]
    owner = coordinator.acquire(fingerprint)
    monkeypatch.setattr(adapter.time, "time_ns", lambda: clock)
    with pytest.raises(ExternalActionGateError, match="^Capture nonce unavailable$"):
        coordinator.next_nonce(fingerprint, owner)
    assert nonce_row(database) == (0, owner, "active")


@pytest.mark.parametrize("floor", [-1, "corrupt", 2**63 - 1])
def test_corrupt_or_exhausted_nonce_never_resets_to_clock(tmp_path, monkeypatch, floor):
    import governance.kraken_capture_approval as adapter
    database = tmp_path / "private.sqlite"
    coordinator = CaptureNonceCoordinator(database)
    fingerprint = scope()["credential_sha256"]
    owner = coordinator.acquire(fingerprint)
    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE capture_credential_nonces SET last_nonce=?", (floor,))
    monkeypatch.setattr(adapter.time, "time_ns", lambda: 1000)
    with pytest.raises(ExternalActionGateError):
        coordinator.next_nonce(fingerprint, owner)
    assert nonce_row(database) == (floor, owner, "active")


PROCESS_NONCE_OWNER = r'''
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from governance.kraken_capture_approval import CaptureNonceCoordinator
coordinator = CaptureNonceCoordinator(sys.argv[2])
fingerprint = sys.argv[3]
owner = coordinator.acquire(fingerprint)
nonce = coordinator.next_nonce(fingerprint, owner)
Path(sys.argv[4]).write_text(json.dumps({"nonce": nonce}))
deadline = time.monotonic() + 30
while not Path(sys.argv[5]).exists():
    if time.monotonic() > deadline:
        raise SystemExit(99)
    time.sleep(0.02)
if sys.argv[6] == "crash":
    os._exit(17)
coordinator.finish(fingerprint, owner, success=True)
'''


@pytest.mark.parametrize("exit_mode", ["release", "crash"])
def test_separate_process_ownership_persists_or_releases_explicitly(tmp_path, monkeypatch, exit_mode):
    import governance.kraken_capture_approval as adapter
    database, ready, release = [tmp_path / name for name in ("private.sqlite", "ready.json", "release")]
    fingerprint = scope()["credential_sha256"]
    process = subprocess.Popen([sys.executable, "-c", PROCESS_NONCE_OWNER,
        str(Path(__file__).resolve().parents[1] / "code"), str(database), fingerprint,
        str(ready), str(release), exit_mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 20
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), "child did not acquire credential"
        coordinator = CaptureNonceCoordinator(database)
        with pytest.raises(ExternalActionGateError):
            coordinator.acquire(fingerprint)
        floor = nonce_row(database)[0]
        assert floor > 0
        release.touch()
        stdout, stderr = process.communicate(timeout=15)
        assert process.returncode == (17 if exit_mode == "crash" else 0), (stdout, stderr)
        if exit_mode == "crash":
            with pytest.raises(ExternalActionGateError):
                CaptureNonceCoordinator(database).acquire(fingerprint)
            assert nonce_row(database)[2] == "active"
        else:
            owner = coordinator.acquire(fingerprint)
            monkeypatch.setattr(adapter.time, "time_ns", lambda: 1)
            assert coordinator.next_nonce(fingerprint, owner) == floor + 1
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def test_sequence_checks_persisted_nonce_at_every_private_dispatch(tmp_path, monkeypatch):
    _, gate, _, runner, session = sequence_fixture(tmp_path, monkeypatch)
    seen = []
    original = session.post
    def check(url, **kwargs):
        nonce = int(kwargs["data"]["nonce"])
        floor, owner, state = nonce_row(gate.database_path)
        assert nonce == floor and owner is not None and state == "active"
        assert not seen or seen[-1] < nonce
        seen.append(nonce)
        return original(url, **kwargs)
    session.post = check
    assert run_sequence(runner)["consistent"]
    assert len(seen) == 3
    assert nonce_row(gate.database_path) == (seen[-1], None, "ready")


def test_busy_credential_blocks_sequence_before_claim_or_consumption(tmp_path, monkeypatch):
    root, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch)
    other = CaptureNonceCoordinator(gate.database_path)
    owner = other.acquire(scope()["credential_sha256"])
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    result = run_sequence(runner)
    assert not result["consistent"] and result["completed_request_approvals"] == 0
    assert not session.calls and all(status(gate, receipt) == "approved" for receipt in receipts)
    assert before == {p.name: p.read_bytes() for p in root.iterdir()}
    assert nonce_row(gate.database_path) == (0, owner, "active")
    session.close.assert_called_once()


@pytest.mark.parametrize("failure", ["http", "close", "verification", "nonce_store", "completion_store"])
def test_sequence_failures_keep_credential_unavailable(tmp_path, monkeypatch, failure):
    import execution.kraken_order_evidence_capture as capture_module
    _, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch)
    if failure == "http":
        session.on_request = Mock(side_effect=OSError("PRIVATE_DETAIL"))
    elif failure == "close":
        session.close.side_effect = OSError("PRIVATE_DETAIL")
    elif failure == "verification":
        monkeypatch.setattr(capture_module, "verify_captured_bundle", lambda root: {})
    elif failure == "nonce_store":
        monkeypatch.setattr(runner._nonce_coordinator, "next_nonce", Mock(side_effect=OSError("PRIVATE_DETAIL")))
    else:
        monkeypatch.setattr(runner._nonce_coordinator, "finish", Mock(side_effect=OSError("PRIVATE_DETAIL")))
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED" and not result["consistent"]
    assert "PRIVATE_DETAIL" not in json.dumps(result)
    assert result["execution_authorized"] is False and result["journal_clear_authorized"] is False
    assert nonce_row(gate.database_path)[2] == ("active" if failure == "completion_store" else "review")
    with pytest.raises(ExternalActionGateError):
        CaptureNonceCoordinator(gate.database_path).acquire(scope()["credential_sha256"])
    if failure == "nonce_store":
        assert not session.calls and all(status(gate, receipt) == "approved" for receipt in receipts)
    session.close.assert_called_once()


@pytest.mark.parametrize("variant,count", [("filled", 4), ("unfilled", 3)])
def test_sequence_runs_existing_capture_with_exact_receipts_and_closes(tmp_path, monkeypatch, variant, count):
    root, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch, variant)
    receipts.reverse()  # Caller aliases cannot reorder an already-created plan.
    result = run_sequence(runner)
    assert result["status"] == "CAPTURED_CONSISTENT" and result["consistent"]
    assert result["capture_custody_verified"]
    assert result["completed_request_approvals"] == count == len(session.calls)
    assert all(status(gate, receipt) == "consumed" for receipt in receipts)
    assert module.verify_captured_bundle(root)["capture_custody_verified"]
    session.close.assert_called_once()
    assert result["execution_authorized"] is False and result["accounting_complete"] is False
    raw = json.dumps(result)
    assert str(root) not in raw and "SYNTHETIC" not in raw and "fixture-order" not in raw
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    assert run_sequence(runner)["reasons"] == ["capture_sequence_already_started"]
    assert before == {p.name: p.read_bytes() for p in root.iterdir()}
    assert len(session.calls) == count


@pytest.mark.parametrize("variant,count", [("wrong_order", 0), ("missing_batch", 1), ("unknown_fills", 1)])
def test_sequence_stops_at_first_unapproved_request_without_issuing_more(tmp_path, monkeypatch, variant, count):
    _, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch, variant)
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED" and result["reasons"] == ["exact_capture_approval_required"]
    assert len(session.calls) == count == result["completed_request_approvals"]
    assert sum(status(gate, receipt) == "consumed" for receipt in receipts) == count
    assert result["receipt_audit_required"] is True
    session.close.assert_called_once()


def test_sequence_does_not_call_a_partial_plan_complete(tmp_path, monkeypatch):
    _, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch, "extra")
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED"
    assert result["reasons"] == ["capture_approval_sequence_not_exhausted"]
    assert len(session.calls) == 4 and status(gate, receipts[-1]) == "approved"


@pytest.mark.parametrize("receipts", [[], ["a" * 64] * 3, ["a" * 64] * 54,
    ["a" * 64, "b" * 64], [True, "a" * 64, "b" * 64], "a" * 64,
    ["a" * 64, "b" * 64, "NOT_AN_ID"]])
def test_sequence_rejects_malformed_duplicate_or_unbounded_receipts(tmp_path, receipts):
    with pytest.raises(ExternalActionGateError, match="Invalid capture approval sequence"):
        ApprovedCaptureSequence(None, receipts, source_sha256=SOURCE, bundle_dir=tmp_path)


def test_failed_sequence_does_not_retry_or_restore_consumed_approval(tmp_path, monkeypatch):
    _, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch)
    session.on_request = Mock(side_effect=OSError("PRIVATE_CONNECTION_DETAIL"))
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED" and result["completed_request_approvals"] == 1
    assert status(gate, receipts[0]) == "consumed" and len(session.calls) == 1
    assert run_sequence(runner)["reasons"] == ["capture_sequence_already_started"]
    assert len(session.calls) == 1 and "PRIVATE" not in json.dumps(result)
    session.close.assert_called_once()


def test_close_failure_is_reported_without_leaking_details(tmp_path, monkeypatch):
    _, _, _, runner, session = sequence_fixture(tmp_path, monkeypatch)
    session.close.side_effect = OSError("PRIVATE_CLOSE_DETAIL")
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED" and not result["consistent"]
    assert result["reasons"] == ["capture_transport_close_failed"]
    assert "PRIVATE" not in json.dumps(result)


def test_sequence_cannot_run_concurrently_or_twice(tmp_path, monkeypatch):
    from threading import Event
    _, _, _, runner, session = sequence_fixture(tmp_path, monkeypatch)
    entered, release = Event(), Event()
    original = session.post
    def wait_once(url, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(15)
        return original(url, **kwargs)
    session.post = wait_once
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(run_sequence, runner)
        try:
            assert entered.wait(15)
            assert run_sequence(runner)["reasons"] == ["capture_sequence_already_started"]
        finally:
            release.set()
        assert future.result(timeout=20)["consistent"]
    assert len(session.calls) == 4


def test_sequence_hooks_are_not_callable_outside_the_active_run(tmp_path, monkeypatch):
    root, _, _, runner, session = sequence_fixture(tmp_path, monkeypatch)
    for call in (lambda: runner._check(scope()), lambda: runner._consume(scope()),
                 lambda: runner._destination(root)):
        with pytest.raises(ExternalActionGateError, match="not active"):
            call()
    assert not session.calls


@pytest.mark.parametrize("damage", ["failed_verification", "source_drift"])
def test_sequence_rechecks_custody_and_source_before_success(tmp_path, monkeypatch, damage):
    import execution.kraken_order_evidence_capture as capture_module
    _, gate, receipts, runner, session = sequence_fixture(tmp_path, monkeypatch)
    original = capture_module.verify_captured_bundle
    def verify(root):
        review = original(root)
        assert review["capture_custody_verified"]
        if damage == "source_drift":
            (tmp_path / "source/governance/__init__.py").write_text("# changed during verification\n")
            return review
        return {"capture_custody_verified": False, "consistent": False}
    monkeypatch.setattr(capture_module, "verify_captured_bundle", verify)
    result = run_sequence(runner)
    assert result["status"] == "BLOCKED" and not result["consistent"]
    assert result["receipt_audit_required"] is True
    assert len(session.calls) == 4 and all(status(gate, receipt) == "consumed" for receipt in receipts)
    session.close.assert_called_once()
