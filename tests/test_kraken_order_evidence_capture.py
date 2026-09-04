"""Production capture code with fake HTTP only. No credentials or accounts used."""
import base64
import hashlib
import importlib.util
import json
import sqlite3
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
import time
from unittest.mock import Mock

import pytest

from test_order_record_reconciliation import records, encode, bundle as full_bundle


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code/execution"))
spec = importlib.util.spec_from_file_location("kraken_evidence_capture_test", ROOT / "code/execution/kraken_order_evidence_capture.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Response:
    status_code = 200
    history = []
    def __init__(self, raw):
        self.raw = raw
        self.closed = False
    def iter_content(self, size):
        yield self.raw
    def close(self):
        self.closed = True


class Session:
    def __init__(self):
        self.values = records()
        self.calls = []
        self.responses = []
        self.trust_env = True
        self.order_calls = 0
        self.on_request = None
    def _response(self, url, kwargs):
        self.calls.append((url, deepcopy(kwargs)))
        if self.on_request:
            return self.on_request(url, kwargs)
        if url.endswith("/QueryOrders"):
            self.order_calls += 1
            raw = encode(self.values[2])
        elif url.endswith("/QueryTrades"):
            raw = encode({key: self.values[3][key] for key in kwargs["data"]["txid"].split(",")})
        elif url.endswith("/AssetPairs"):
            raw = encode(self.values[4])
        else:
            raise AssertionError("Unapproved endpoint")
        response = Response(raw)
        self.responses.append(response)
        return response
    def post(self, url, **kwargs):
        return self._response(url, kwargs)
    def get(self, url, **kwargs):
        return self._response(url, kwargs)
    def close(self):
        pass


def transport(monkeypatch, approval=None):
    session = Session()
    monkeypatch.setattr(module.requests, "Session", lambda: session)
    approve = approval if approval is not None else Mock(return_value=True)
    floor = [0]
    def synthetic_nonce(fingerprint):
        floor[0] = max(time.time_ns(), floor[0] + 1)
        return floor[0]
    client = module.KrakenOrderEvidenceTransport(api_key="SYNTHETIC_KEY_ONLY",
        api_secret=base64.b64encode(b"SYNTHETIC_SECRET_ONLY").decode(), approval_check=approve,
        approval_consume=Mock(return_value=True), destination_check=Mock(return_value=True),
        nonce_provider=synthetic_nonce)
    return client, session, approve


def prepared(tmp_path):
    client_id = full_bundle(tmp_path)
    for name in ("query_orders.json", "query_trades.json", "asset_pairs.json"):
        (tmp_path / name).unlink()
    return client_id


PROCESS_CAPTURE = r'''
import base64, json, os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_kraken_order_evidence_capture import module, Session
root, control, name, mode = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
session = Session()
module.requests.Session = lambda: session
client = module.KrakenOrderEvidenceTransport(
    api_key="SYNTHETIC_KEY_ONLY", api_secret=base64.b64encode(b"SYNTHETIC_SECRET_ONLY").decode(),
    approval_check=lambda scope: True, approval_consume=lambda scope: True,
    destination_check=lambda root: True, nonce_provider=lambda key: time.time_ns())
original = module._claim_capture_attempt
def claim(root, transport, hashes):
    if mode == "compete":
        (control / (name + ".ready")).touch()
        until = time.monotonic() + 20
        while not (control / "release").exists():
            if time.monotonic() > until:
                raise RuntimeError("test barrier timeout")
            time.sleep(0.01)
    raw = original(root, transport, hashes)
    if mode == "crash":
        os._exit(17)
    return raw
module._claim_capture_attempt = claim
result = module.capture_order_bundle(root, client)
print(json.dumps({"result": result, "calls": len(session.calls)}), flush=True)
'''


def spawn_capture(root, control, name, mode):
    return subprocess.Popen([sys.executable, "-c", PROCESS_CAPTURE, str(ROOT / "tests"),
                             str(root), str(control), name, mode],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_two_processes_competing_after_freshness_check_have_one_writer(tmp_path):
    root = tmp_path / "bundle"
    root.mkdir()
    prepared(root)
    children = []
    try:
        children = [spawn_capture(root, tmp_path, name, "compete") for name in ("a", "b")]
        until = time.monotonic() + 15
        while not all((tmp_path / (name + ".ready")).exists() for name in ("a", "b")):
            assert all(p.poll() is None for p in children), "capture worker exited before barrier"
            assert time.monotonic() < until, "capture workers did not reach barrier"
            time.sleep(0.01)
        (tmp_path / "release").touch()
        results = []
        for child in children:
            stdout, stderr = child.communicate(timeout=30)
            assert child.returncode == 0, stderr
            results.append(json.loads(stdout))
        assert sorted(item["calls"] for item in results) == [0, 4]
        loser = next(item for item in results if item["calls"] == 0)
        assert loser["result"]["reasons"] == ["capture_attempt_already_claimed"]
        assert sum(item["result"]["consistent"] for item in results) == 1
        assert module.verify_captured_bundle(root)["capture_custody_verified"]
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=10)


def test_crashed_process_leaves_claim_and_restart_cannot_capture(tmp_path, monkeypatch):
    root = tmp_path / "bundle"
    root.mkdir()
    prepared(root)
    child = spawn_capture(root, tmp_path, "crash", "crash")
    try:
        _, stderr = child.communicate(timeout=30)
        assert child.returncode == 17, stderr
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)
    assert {p.name for p in root.iterdir()} == {"journal.sqlite", "client_order_id.txt", "capture_attempt.json"}
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    client, session, _ = transport(monkeypatch)
    result = module.capture_order_bundle(root, client)
    assert result["reasons"] == ["fresh_prepared_export_required"] and not session.calls
    assert before == {p.name: p.read_bytes() for p in root.iterdir()}
    assert module.verify_captured_bundle(root)["capture_custody_verified"] is False


@pytest.mark.parametrize("change", ["missing", "tampered", "rehashed_wrong_sources", "invalid_id", "legacy_schema"])
def test_attempt_marker_is_required_and_bound_by_custody_verifier(tmp_path, monkeypatch, change):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    path = tmp_path / "capture_attempt.json"
    manifest_path = tmp_path / "capture_manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    if change == "missing":
        path.unlink()
    elif change == "legacy_schema":
        manifest["schema"] = "kraken_order_capture_manifest_v1"
    else:
        attempt = json.loads(path.read_bytes())
        if change == "invalid_id":
            attempt["attempt_id"] = "not-a-uuid"
        else:
            attempt["prepared_source_hashes"]["journal.sqlite"] = "0" * 64
        path.write_bytes(module._json(attempt))
        if change != "tampered":
            manifest["capture_attempt_sha256"] = module._hash(path.read_bytes())
    manifest_path.write_bytes(module._json(manifest))
    assert module.verify_captured_bundle(tmp_path)["capture_custody_verified"] is False


def test_claim_sync_failure_retains_tombstone_without_http_or_manifest(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    monkeypatch.setattr(module.os, "fsync", Mock(side_effect=OSError("PRIVATE_SYNC_DETAIL")))
    result = module.capture_order_bundle(tmp_path, client)
    assert result["status"] == "BLOCKED" and not session.calls
    assert (tmp_path / "capture_attempt.json").exists()
    assert not (tmp_path / "capture_manifest.json").exists()
    assert "PRIVATE" not in json.dumps(result)


def test_claim_removed_after_consumption_blocks_http_and_all_output_writes(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    def consume(scope):
        (tmp_path / "capture_attempt.json").unlink()
        return True
    client._consume = consume
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["capture_manifest_not_persisted"] and not session.calls
    assert {p.name for p in tmp_path.iterdir()} == {"journal.sqlite", "client_order_id.txt"}


def test_approved_capture_flows_into_existing_offline_reviewer_without_clearing(tmp_path, monkeypatch):
    client_id = prepared(tmp_path)
    journal_before = (tmp_path / "journal.sqlite").read_bytes()
    client, session, approval = transport(monkeypatch)
    result = module.capture_order_bundle(tmp_path, client)
    assert result["status"] == "CAPTURED_CONSISTENT" and result["consistent"]
    assert result["captured_response_count"] == 4
    assert len(session.calls) == 4 and approval.call_count == 8
    assert session.trust_env is False
    assert all(response.closed for response in session.responses)
    for url, kwargs in session.calls:
        assert url.startswith("https://api.kraken.com/0/")
        assert kwargs["allow_redirects"] is False and kwargs["verify"] is True
        assert kwargs["stream"] is True
        if "/public/" in url:
            assert kwargs["headers"] == {}
    manifest = json.loads((tmp_path / "capture_manifest.json").read_bytes())
    assert manifest["status"] == "CAPTURED_CONSISTENT"
    for receipt in manifest["responses"]:
        raw = (tmp_path / receipt["file"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == receipt["response_sha256"]
        assert receipt["started_utc"] <= receipt["completed_utc"]
        assert "nonce" not in receipt["parameters"]
    persisted = b"".join(p.read_bytes() for p in tmp_path.iterdir())
    assert b"SYNTHETIC_KEY_ONLY" not in persisted and b"SYNTHETIC_SECRET_ONLY" not in persisted
    assert client_id not in json.dumps(result) and "fixture-order" not in json.dumps(result)
    assert (tmp_path / "journal.sqlite").read_bytes() == journal_before
    assert module.reconcile_bundle(tmp_path)["consistent"]
    assert module.verify_captured_bundle(tmp_path)["capture_custody_verified"]
    from order_submission_journal import OrderSubmissionJournal
    send = Mock()
    assert OrderSubmissionJournal(tmp_path / "journal.sqlite").submit(records()[0], send)["submission_state"] == "BLOCKED_PENDING"
    send.assert_not_called()
    for flag in ("execution_authorized", "journal_clear_authorized", "accounting_complete",
                 "provider_authenticity_verified", "credential_permissions_verified"):
        assert result[flag] is False


@pytest.mark.parametrize("value", [None, False, 1, "true", {"approved": True}, "exception"])
def test_destination_approval_is_required_before_reads_writes_or_http(tmp_path, monkeypatch, value):
    prepared(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    client, session, approval = transport(monkeypatch)
    client._destination_check = (None if value is None else
        Mock(side_effect=OSError("PRIVATE_PATH")) if value == "exception" else Mock(return_value=value))
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["capture_destination_not_approved"]
    assert not session.calls and client._capture_root is None
    approval.assert_not_called()
    client._consume.assert_not_called()
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    client._destination_check = Mock(return_value=True)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]


def test_private_capture_helper_cannot_bypass_destination_lease(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    result = module._capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["capture_destination_not_approved"]
    assert not session.calls and not (tmp_path / "capture_manifest.json").exists()


def test_revoked_destination_after_consumption_stops_dispatch_and_writes(tmp_path, monkeypatch):
    prepared(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    client, session, _ = transport(monkeypatch)
    consumed = []
    def consume(scope):
        consumed.append(scope)
        client._destination_check = Mock(return_value=False)
        return True
    client._consume = consume
    result = module.capture_order_bundle(tmp_path, client)
    assert not result["consistent"] and result["captured_response_count"] == 0
    assert len(consumed) == 1 and not session.calls
    assert result["reasons"] == ["capture_manifest_not_persisted"]
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.name != "capture_attempt.json"}
    assert (tmp_path / "capture_attempt.json").is_file()


def test_same_transport_cannot_capture_two_bundles_concurrently(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    entered, release = Event(), Event()
    original = session.post
    def wait_first(url, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(10)
        return original(url, **kwargs)
    session.post = wait_first
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(module.capture_order_bundle, tmp_path, client)
        try:
            assert entered.wait(10)
            duplicate = module.capture_order_bundle(tmp_path, client)
            assert duplicate["reasons"] == ["capture_transport_in_use"]
        finally:
            release.set()
        assert future.result(timeout=15)["consistent"]
    assert len(session.calls) == 4 and client._capture_root is None


def test_destination_guard_never_accepts_another_root_within_lease(tmp_path, monkeypatch):
    client, _, _ = transport(monkeypatch)
    with client.capture_destination(tmp_path):
        with pytest.raises(module.CaptureError, match="capture_destination_not_approved"):
            client.require_capture_destination(tmp_path / "other")


def test_another_thread_cannot_borrow_an_active_capture_destination(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    client, session, approval = transport(monkeypatch)
    with client.capture_destination(tmp_path):
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(client.query_order, "fixture-order")
            with pytest.raises(module.CaptureError, match="capture_destination_not_approved"):
                future.result(timeout=10)
    approval.assert_not_called()
    assert not session.calls


@pytest.mark.parametrize("approval", [False, 1, "true", None, {"approved": True}])
def test_approval_must_be_exact_true_before_any_http(tmp_path, monkeypatch, approval):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch, Mock(return_value=approval))
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["exact_capture_approval_required"]
    assert not session.calls and result["captured_response_count"] == 0


def test_approval_revocation_between_signing_and_dispatch_blocks_http(monkeypatch):
    client, session, _ = transport(monkeypatch, Mock(side_effect=[True, False]))
    with pytest.raises(module.CaptureError, match="exact_capture_approval_required"):
        client.query_order("fixture-order")
    assert not session.calls


def test_approval_callback_cannot_mutate_the_actual_request(monkeypatch):
    def approve(scope):
        scope["origin"] = "https://attacker.invalid"
        scope["parameters"]["txid"] = "wrong"
        return True
    client, session, _ = transport(monkeypatch, approve)
    client.query_order("fixture-order")
    assert session.calls[0][1]["data"]["txid"] == "fixture-order"
    assert session.calls[0][0] == module.ORIGIN + "/0/private/QueryOrders"


@pytest.mark.parametrize("mutate_on_check", [1, 2])
@pytest.mark.parametrize("endpoint,parameters,field,replacement", [
    ("/0/private/QueryOrders", {"txid": "fixture-order", "trades": "true",
      "consolidate_taker": "false", "rebase_multiplier": "base"}, "txid", "other-order"),
    ("/0/private/QueryTrades", {"txid": "fixture-fill", "trades": "false",
      "rebase_multiplier": "base"}, "txid", "other-fill"),
    ("/0/public/AssetPairs", {"pair": "XBTUSD"}, "pair", "ETHUSD"),
])
def test_caller_parameter_alias_cannot_change_approved_scope(monkeypatch, mutate_on_check,
                                                           endpoint, parameters, field, replacement):
    parameters = dict(parameters)
    original = dict(parameters)
    observed = []
    def approve(scope):
        observed.append(deepcopy(scope))
        if len(observed) == mutate_on_check:
            parameters[field] = replacement
            parameters["nonce"] = "unapproved-nonce"
        return True
    client, session, _ = transport(monkeypatch, approve)
    session.on_request = lambda url, kwargs: Response(b'{"error":[],"result":{}}')
    _, receipt = client._fetch(endpoint, parameters)
    assert len(observed) == 2
    assert observed[0] == observed[1]
    assert observed[0]["parameters"] == original
    assert receipt["parameters"] == original
    sent = session.calls[0][1]
    actual = dict(sent["data"] if "/private/" in endpoint else sent["params"])
    nonce = actual.pop("nonce", None)
    assert actual == original
    if "/private/" in endpoint:
        assert nonce != "unapproved-nonce"
        import hmac
        from urllib.parse import urlencode
        body = urlencode(sent["data"])
        message = endpoint.encode() + hashlib.sha256((nonce + body).encode()).digest()
        expected = base64.b64encode(hmac.new(b"SYNTHETIC_SECRET_ONLY", message, hashlib.sha512).digest()).decode()
        assert sent["headers"]["API-Sign"] == expected


@pytest.mark.parametrize("parameters", [
    {"txid": None}, {"txid": 1}, {"txid": []}, {"txid": {"id": "fixture-order"}},
    {"txid": b"fixture-order"}, {"txid": "fixture-order", "trades": True},
    {1: "fixture-order"}, [], None,
])
def test_malformed_parameter_types_fail_before_approval_and_signing(monkeypatch, parameters):
    client, session, approval = transport(monkeypatch)
    with pytest.raises(module.CaptureError, match="capture_parameters_not_allowed"):
        client._fetch("/0/private/QueryOrders", parameters)
    approval.assert_not_called()
    assert session.calls == []


def test_dictionary_and_string_subclasses_are_not_executed(monkeypatch):
    class DynamicDictionary(dict):
        def copy(self):
            raise AssertionError("untrusted dictionary method executed")
    class DynamicString(str):
        def split(self, *args):
            raise AssertionError("untrusted string method executed")
    client, session, approval = transport(monkeypatch)
    for parameters in (DynamicDictionary(pair="XBTUSD"), {"pair": DynamicString("XBTUSD")}):
        with pytest.raises(module.CaptureError, match="capture_parameters_not_allowed"):
            client._fetch("/0/public/AssetPairs", parameters)
    approval.assert_not_called()
    assert session.calls == []


def test_parameters_are_frozen_before_transport_lock_wait(monkeypatch):
    parameters = {"pair": "XBTUSD"}
    class MutateDuringLockAcquisition:
        def __enter__(self):
            parameters.clear()
            parameters.update(pair="ETHUSD", extra="unapproved")
        def __exit__(self, *args):
            return False
    client, session, approval = transport(monkeypatch)
    client._lock = MutateDuringLockAcquisition()
    _, receipt = client._fetch("/0/public/AssetPairs", parameters)
    assert receipt["parameters"] == {"pair": "XBTUSD"}
    assert session.calls[0][1]["params"] == {"pair": "XBTUSD"}
    assert all(call.args[0]["parameters"] == {"pair": "XBTUSD"} for call in approval.call_args_list)


@pytest.mark.parametrize("endpoint", ["/0/private/AddOrder", "/0/private/CancelOrder", "/0/private/Withdraw",
    "/0/private/QueryOrders?txid=other", "/0/private/../private/AddOrder", "https://attacker.invalid"])
def test_even_direct_helpers_cannot_dispatch_mutations(monkeypatch, endpoint):
    client, session, approval = transport(monkeypatch)
    with pytest.raises(module.CaptureError, match="capture_endpoint_not_allowed"):
        client._fetch(endpoint, {})
    assert not session.calls
    approval.assert_not_called()


@pytest.mark.parametrize("kind", ["redirect", "http_error", "oversize", "network", "nonce_error", "malformed"])
def test_provider_failures_are_not_retried_or_relabelled_consistent(tmp_path, monkeypatch, kind):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    def fail(url, kwargs):
        if kind == "network":
            raise OSError("PRIVATE_EXCEPTION_KEY")
        response = Response(encode(session.values[2]))
        if kind == "redirect":
            response.status_code = 302
        elif kind == "http_error":
            response.status_code = 503
        elif kind == "oversize":
            response.raw = b"x" * (module.MAX_RESPONSE + 1)
        elif kind == "nonce_error":
            response.raw = b'{"error":["EAPI:Invalid nonce"],"result":{}}'
        elif kind == "malformed":
            response.raw = b"PRIVATE_EXCEPTION_KEY"
        return response
    session.on_request = fail
    result = module.capture_order_bundle(tmp_path, client)
    assert not result["consistent"] and result["status"] == "BLOCKED"
    assert len(session.calls) == 1
    assert "PRIVATE_EXCEPTION_KEY" not in json.dumps(result)
    assert (tmp_path / "capture_manifest.json").exists()


def test_full_fill_set_is_captured_in_twenty_id_batches(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    fill = session.values[3]["fixture-fill-1"]
    session.values[3].clear()
    for i in range(40):
        session.values[3][f"fill-{i}"] = {**fill, "vol": "0.05", "price": "99.5", "cost": "4.975", "fee": "0.01"}
    session.values[2]["fixture-order"]["trades"] = list(session.values[3])
    result = module.capture_order_bundle(tmp_path, client)
    assert result["consistent"] and result["captured_response_count"] == 5
    batches = [kwargs["data"]["txid"].split(",") for url, kwargs in session.calls if url.endswith("/QueryTrades")]
    assert list(map(len, batches)) == [20, 20]
    assert set(batches[0]).isdisjoint(batches[1])
    aggregate = json.loads((tmp_path / "query_trades.json").read_bytes())
    assert len(aggregate["result"]) == 40


def test_unfilled_cancellation_records_empty_union_without_querying_all_trades(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    session.values[2]["fixture-order"].update(status="canceled", vol_exec="0", cost="0", fee="0", trades=[])
    session.values[3].clear()
    result = module.capture_order_bundle(tmp_path, client)
    assert result["consistent"] and len(session.calls) == 3
    assert not any(url.endswith("/QueryTrades") for url, _ in session.calls)
    manifest = json.loads((tmp_path / "capture_manifest.json").read_bytes())
    assert manifest["derived_files"]["query_trades.json"]["empty_fill_set_from_order"] is True


def test_changed_order_and_incomplete_fill_response_fail_closed(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    call_count = 0
    def change(url, kwargs):
        nonlocal call_count
        call_count += 1
        if url.endswith("/QueryOrders"):
            order = deepcopy(session.values[2])
            if call_count > 1:
                order["fixture-order"]["fee"] = "1"
            return Response(encode(order))
        if url.endswith("/QueryTrades"):
            return Response(encode(session.values[3]))
        return Response(encode(session.values[4]))
    session.on_request = change
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["order_changed_during_capture"]
    assert not (tmp_path / "query_trades.json").exists()


@pytest.mark.parametrize("before,after", [(1, True), (0, False), (1, 1.0), (0.0, -0.0)])
def test_capture_detects_type_or_numeric_representation_change(tmp_path, monkeypatch, before, after):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    session.values[2]["fixture-order"]["provider_metadata"] = {"sequence": before}
    original = session._response
    def response(url, **kwargs):
        if session.order_calls:
            session.values[2]["fixture-order"]["provider_metadata"]["sequence"] = after
        return original(url, kwargs)
    session.post = response
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["order_changed_during_capture"]
    assert not result["consistent"]
    assert not (tmp_path / "query_trades.json").exists()
    assert not module.verify_captured_bundle(tmp_path)["capture_custody_verified"]


@pytest.mark.parametrize("damage", ["initial_order", "fill_union", "review_boolean", "review_count",
    "empty_fill_flag", "http_status", "byte_count", "response_count"])
def test_custody_rejects_python_equal_json_substitutions(tmp_path, monkeypatch, damage):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    session.values[2]["fixture-order"]["provider_metadata"] = {"sequence": 1}
    session.values[3]["fixture-fill-1"]["provider_metadata"] = {"sequence": 1}
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    path = tmp_path / "capture_manifest.json"
    manifest = json.loads(path.read_bytes())
    if damage == "initial_order":
        first = tmp_path / "query_orders_initial.json"
        value = json.loads(first.read_bytes())
        value["result"]["fixture-order"]["provider_metadata"]["sequence"] = True
        raw = json.dumps(value).encode()
        first.write_bytes(raw)
        manifest["responses"][0].update(response_sha256=hashlib.sha256(raw).hexdigest(), byte_count=len(raw))
    elif damage == "fill_union":
        aggregate = tmp_path / "query_trades.json"
        value = json.loads(aggregate.read_bytes())
        value["result"]["fixture-fill-1"]["provider_metadata"]["sequence"] = True
        raw = json.dumps(value).encode()
        aggregate.write_bytes(raw)
        manifest["derived_files"]["query_trades.json"]["sha256"] = hashlib.sha256(raw).hexdigest()
        manifest["offline_review"] = module.reconcile_bundle(tmp_path)
        assert manifest["offline_review"]["consistent"]
    elif damage == "review_boolean":
        manifest["offline_review"]["execution_authorized"] = 0
    elif damage == "review_count":
        manifest["offline_review"]["fill_count"] = 2.0
    elif damage == "empty_fill_flag":
        manifest["derived_files"]["query_trades.json"]["empty_fill_set_from_order"] = 0
    elif damage == "http_status":
        manifest["responses"][0]["http_status"] = 200.0
    elif damage == "byte_count":
        manifest["responses"][0]["byte_count"] = float(manifest["responses"][0]["byte_count"])
    else:
        manifest["summary"]["captured_response_count"] = 4.0
    path.write_text(json.dumps(manifest))
    result = module.verify_captured_bundle(tmp_path)
    assert result["capture_custody_verified"] is False
    assert result["consistent"] is False and result["execution_authorized"] is False


def test_capture_rejects_noninteger_transport_byte_count(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    original = client.query_order
    def malformed(order_id):
        raw, receipt = original(order_id)
        receipt["byte_count"] = float(receipt["byte_count"])
        return raw, receipt
    client.query_order = malformed
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["transport_receipt_invalid"]
    assert result["captured_response_count"] == 0
    assert not (tmp_path / "query_orders_initial.json").exists()


def test_custody_allows_json_whitespace_and_key_order_changes(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    path = tmp_path / "capture_manifest.json"
    manifest = json.loads(path.read_bytes())
    first = tmp_path / "query_orders_initial.json"
    value = json.loads(first.read_bytes())
    value["result"]["fixture-order"] = dict(reversed(list(value["result"]["fixture-order"].items())))
    raw = json.dumps(value, indent=2).encode()
    first.write_bytes(raw)
    manifest["responses"][0].update(response_sha256=hashlib.sha256(raw).hexdigest(), byte_count=len(raw))
    path.write_text(json.dumps(manifest, indent=4))
    assert module.verify_captured_bundle(tmp_path)["capture_custody_verified"]


def test_capture_never_overwrites_or_reuses_a_previous_attempt(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    session.calls.clear()
    assert module.capture_order_bundle(tmp_path, client)["reasons"] == ["fresh_prepared_export_required"]
    assert not session.calls and before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_prepared_journal_tampering_is_rejected_before_network(tmp_path, monkeypatch):
    prepared(tmp_path)
    with sqlite3.connect(tmp_path / "journal.sqlite") as connection:
        connection.execute("UPDATE attempts SET request_json='{}'")
    client, session, _ = transport(monkeypatch)
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["acknowledged_prepared_export_required"]
    assert not session.calls


@pytest.mark.parametrize("damage", ["raw_batch", "derived_fill", "missing_receipt", "request_scope",
    "timestamp", "fingerprint", "traversal", "stale_review", "duplicate_json", "pair_scope", "summary_authority"])
def test_capture_verifier_rejects_broken_custody(tmp_path, monkeypatch, damage):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    path = tmp_path / "capture_manifest.json"
    manifest = json.loads(path.read_bytes())
    if damage == "raw_batch":
        (tmp_path / "query_trades_batch_000.json").write_bytes(b"changed")
    elif damage == "derived_fill":
        (tmp_path / "query_trades.json").write_bytes(encode({}))
    elif damage == "missing_receipt":
        manifest["responses"].pop(1)
    elif damage == "request_scope":
        manifest["responses"][0]["parameters"]["txid"] = "another-order"
    elif damage == "timestamp":
        manifest["responses"][0]["started_utc"] = "2999-01-01T00:00:00+00:00"
    elif damage == "fingerprint":
        manifest["responses"][1]["credential_sha256"] = "0" * 64
    elif damage == "traversal":
        manifest["responses"][1]["file"] = "../../private-file"
    elif damage == "stale_review":
        manifest["offline_review"]["execution_authorized"] = True
    elif damage == "pair_scope":
        manifest["responses"][-2]["parameters"]["pair"] = "WRONG"
    elif damage == "summary_authority":
        manifest["summary"]["journal_clear_authorized"] = True
    if damage == "duplicate_json":
        raw = json.dumps(manifest)
        path.write_text('{"status":"CAPTURED_CONSISTENT",' + raw[1:])
    else:
        path.write_text(json.dumps(manifest))
    result = module.verify_captured_bundle(tmp_path)
    assert result["capture_custody_verified"] is False and result["consistent"] is False


def test_actual_capture_verifier_cli_is_offline_and_does_not_mutate_bundle(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    completed = subprocess.run([sys.executable, str(ROOT / "code/execution/kraken_order_evidence_capture.py"),
                                "--verify-bundle", str(tmp_path)], capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0 and not completed.stderr
    assert json.loads(completed.stdout)["capture_custody_verified"]
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert str(tmp_path) not in completed.stdout and "fixture-order" not in completed.stdout


def test_capture_verifier_exposes_complete_source_hashes(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    client.close()
    result = module.verify_captured_bundle(tmp_path)
    assert result["capture_custody_verified"]
    assert result["capture_input_hashes"] == {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in tmp_path.iterdir()}
    assert "SYNTHETIC" not in json.dumps(result)


@pytest.mark.parametrize("name", ["journal.sqlite", "client_order_id.txt", "query_trades.json",
                                 "query_orders_initial.json", "query_trades_batch_000.json"])
def test_capture_verifier_rechecks_all_sources_after_manifest_check(tmp_path, monkeypatch, name):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    client.close()
    original = module._bundle_file
    manifest_reads = 0
    def changing(path, maximum):
        nonlocal manifest_reads
        value = original(path, maximum)
        if path.name == "capture_manifest.json":
            manifest_reads += 1
            if manifest_reads == 2:
                with (tmp_path / name).open("ab") as handle:
                    handle.write(b" ")
        return value
    monkeypatch.setattr(module, "_bundle_file", changing)
    result = module.verify_captured_bundle(tmp_path)
    assert result["capture_custody_verified"] is False
    assert result["consistent"] is False
    assert "capture_input_hashes" not in result


def test_missing_fill_in_batch_retains_raw_failure_and_never_builds_union(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    def incomplete(url, kwargs):
        return Response(encode(session.values[2] if url.endswith("/QueryOrders") else {}))
    session.on_request = incomplete
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["captured_fill_set_mismatch"]
    assert len(session.calls) == 2
    assert (tmp_path / "query_trades_batch_000.json").is_file()
    assert not (tmp_path / "query_trades.json").exists()
    assert json.loads((tmp_path / "capture_manifest.json").read_bytes())["status"] == "BLOCKED"


def test_nonterminal_order_stops_after_first_read(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    session.values[2]["fixture-order"]["status"] = "open"
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["captured_order_not_terminal"]
    assert len(session.calls) == 1 and (tmp_path / "query_orders_initial.json").is_file()


def test_storage_failure_does_not_report_a_successful_capture(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch)
    original = Path.open
    def failing_open(path, *args, **kwargs):
        if path.name == "capture_manifest.json":
            raise OSError("PRIVATE_STORAGE_DETAIL")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", failing_open)
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["capture_manifest_not_persisted"]
    assert result["consistent"] is False and result["status"] == "BLOCKED"
    assert "PRIVATE_STORAGE_DETAIL" not in json.dumps(result)


def test_approval_exception_is_redacted_and_cannot_reach_network(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, session, _ = transport(monkeypatch, Mock(side_effect=RuntimeError("PRIVATE_CONTROLLER_DETAIL")))
    result = module.capture_order_bundle(tmp_path, client)
    assert result["reasons"] == ["exact_capture_approval_required"]
    assert not session.calls and "PRIVATE_CONTROLLER_DETAIL" not in json.dumps(result)


def test_private_nonces_increase_and_are_not_saved_in_scope(monkeypatch):
    monkeypatch.setattr(time, "time_ns", lambda: 1000)
    client, session, _ = transport(monkeypatch)
    _, first = client.query_order("fixture-order")
    _, second = client.query_order("fixture-order")
    assert [kwargs["data"]["nonce"] for _, kwargs in session.calls] == ["1000", "1001"]
    assert "nonce" not in first["parameters"] and "nonce" not in second["parameters"]
    assert session.calls[0][1]["headers"]["API-Sign"] != session.calls[1][1]["headers"]["API-Sign"]


@pytest.mark.parametrize("provider,reason", [
    (None, "capture_nonce_provider_required"),
    (lambda key: True, "nonce_out_of_range"),
    (lambda key: 0, "nonce_out_of_range"),
    (lambda key: -1, "nonce_out_of_range"),
    (lambda key: 1.0, "nonce_out_of_range"),
    (lambda key: "1000", "nonce_out_of_range"),
    (lambda key: 2**63, "nonce_out_of_range"),
])
def test_invalid_nonce_provider_cannot_consume_approval_or_dispatch(monkeypatch, provider, reason):
    client, session, _ = transport(monkeypatch)
    consumer = Mock(return_value=True)
    client._consume = consumer
    client._nonce_provider = provider
    with pytest.raises(module.CaptureError, match="^" + reason + "$"):
        client.query_order("fixture-order")
    assert not session.calls
    consumer.assert_not_called()


def test_nonce_store_exception_is_redacted_without_fallback(monkeypatch):
    client, session, _ = transport(monkeypatch)
    client._nonce_provider = Mock(side_effect=OSError("PRIVATE_DATABASE_DETAIL"))
    client._consume = Mock(return_value=True)
    with pytest.raises(module.CaptureError, match="^capture_nonce_unavailable$"):
        client.query_order("fixture-order")
    assert not session.calls
    client._consume.assert_not_called()


def test_nonce_provider_reuse_is_rejected_before_second_consumption(monkeypatch):
    client, session, _ = transport(monkeypatch)
    client._nonce_provider = Mock(return_value=1000)
    client._consume = Mock(return_value=True)
    client.query_order("fixture-order")
    with pytest.raises(module.CaptureError, match="^nonce_out_of_range$"):
        client.query_order("fixture-order")
    assert len(session.calls) == client._consume.call_count == 1
    assert client._nonce_provider.call_args.args == (hashlib.sha256(b"SYNTHETIC_KEY_ONLY").hexdigest(),)


def test_public_request_needs_approval_but_not_a_private_nonce(monkeypatch):
    client, session, _ = transport(monkeypatch)
    client._nonce_provider = Mock(side_effect=AssertionError("must not allocate"))
    client._consume = Mock(return_value=True)
    client.asset_pairs(session.values[0]["pair"])
    assert len(session.calls) == client._consume.call_count == 1
    client._nonce_provider.assert_not_called()
    assert "nonce" not in session.calls[0][1]["params"]


def test_raw_batch_changed_during_offline_review_cannot_retain_custody_pass(tmp_path, monkeypatch):
    prepared(tmp_path)
    client, _, _ = transport(monkeypatch)
    assert module.capture_order_bundle(tmp_path, client)["consistent"]
    original = module.reconcile_bundle
    def change(root):
        result = original(root)
        (root / "query_trades_batch_000.json").write_bytes(b"changed-after-first-read")
        return result
    monkeypatch.setattr(module, "reconcile_bundle", change)
    assert not module.verify_captured_bundle(tmp_path)["capture_custody_verified"]
