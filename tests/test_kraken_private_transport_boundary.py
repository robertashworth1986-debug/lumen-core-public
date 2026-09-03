"""Exercise extracted production methods with fake transport, never an account."""
import ast
import json
import importlib.util
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from test_live_promotion_audit import module as authority
from live_promotion_fixtures import write_promotion_audit


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "code/execution/live_executor.py"
MUTATIONS = ["/0/private/AddOrder", "/0/private/CancelOrder", "/0/private/CancelAll"]
_spec = importlib.util.spec_from_file_location("order_journal_test", ROOT / "code/execution/order_submission_journal.py")
_journal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_journal)


def client_fixture(tmp_path):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "KrakenClient")
    methods = [node for node in cls.body if isinstance(node, ast.FunctionDef)
               and node.name in {"_private", "_private_transport", "_mutation_authority"}]
    safe_class = ast.ClassDef(name="Client", bases=[], keywords=[], body=methods, decorator_list=[])
    namespace = {"ROOT": tmp_path, "RUNTIME_CONTROL_FILE": tmp_path / "config/runtime_control.json",
                 "validate_live_action_authority": authority.validate_live_action_authority, "time": time,
                 "OrderSubmissionJournal": _journal.OrderSubmissionJournal,
                 "parse_private_response": _journal.parse_private_response}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[safe_class], type_ignores=[])),
                 str(SOURCE), "exec"), namespace)
    client = namespace["Client"]()
    client.base_url = "https://api.kraken.com"
    client.api_key = "FAKE_TEST_KEY"
    client._next_nonce = Mock(return_value=1)
    client._sign = Mock(return_value="FAKE_TEST_SIGNATURE")
    client._last_nonce = 0
    response = Mock(status_code=200)
    response.json.return_value = {"error": [], "result": {"test_only": True}}
    response.content = json.dumps(response.json.return_value).encode()
    client.session = Mock()
    client.session.post.return_value = response
    return client, namespace


def write_authority(root):
    now = datetime.now(timezone.utc).isoformat()
    runtime = root / "config/runtime_control.json"
    runtime.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_text(json.dumps({"mode": "live", "allow_live_orders": True,
                                  "paper_enabled": False, "kill_switch": False}))
    audit_hash = write_promotion_audit(runtime, now)
    receipt = root / "out/execution/live_action_time_approval_receipt_latest.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps({
        "schema": authority.RECEIPT_SCHEMA, "controller": "SYNTHETIC_TEST_ONLY",
        "generated_utc": now, "human_unlock_verified": True,
        "exact_action_time_phrase_verified": True, "authorization_scope": authority.AUTHORIZATION_SCOPE,
        "reusable_for_restart": False, "runtime_control_path": authority.CANONICAL_RUNTIME_PATH,
        "process_binding": authority.process_binding(),
        "armed_runtime_sha256": authority.sha256_file(runtime), "safety_audit_sha256": audit_hash,
    }))
    return runtime, receipt


@pytest.mark.parametrize("endpoint", MUTATIONS)
def test_direct_mutations_without_authority_do_not_sign_or_dispatch(tmp_path, endpoint):
    client, _ = client_fixture(tmp_path)
    result = client._private(endpoint, {})
    assert "error" in result
    client._next_nonce.assert_not_called()
    client._sign.assert_not_called()
    client.session.post.assert_not_called()


@pytest.mark.parametrize("endpoint", ["/0/private/Withdraw", "/0/private/Balance?x=1",
                                      "/0/private/../private/AddOrder", "/0/private/AmendOrder", None])
def test_unknown_or_nonliteral_routes_are_rejected_even_when_armed(tmp_path, endpoint):
    write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    assert "error" in client._private(endpoint, {})
    client.session.post.assert_not_called()
    client._sign.assert_not_called()


@pytest.mark.parametrize("endpoint", ["/0/private/Balance", "/0/private/OpenOrders"])
def test_existing_read_only_endpoints_do_not_require_live_arm(tmp_path, endpoint):
    client, namespace = client_fixture(tmp_path)
    namespace["validate_live_action_authority"] = Mock(side_effect=AssertionError("must not arm reads"))
    assert client._private(endpoint, {}) == {"test_only": True}
    namespace["validate_live_action_authority"].assert_not_called()
    assert client.session.post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("endpoint", MUTATIONS)
def test_fresh_bound_authority_allows_only_fake_dispatch(tmp_path, endpoint):
    write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    result = client._private(endpoint, {})
    assert result == ({"error": "order_reconciliation_required", "submission_state": "UNKNOWN", "fill_confirmed": False}
                      if endpoint == MUTATIONS[0] else {"test_only": True})
    client.session.post.assert_called_once()
    assert client.session.post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("failure", ["expired", "invalid_timestamp", "runtime_changed", "receipt_deleted"])
def test_invalid_authority_never_reaches_fake_transport(tmp_path, failure):
    runtime, receipt = write_authority(tmp_path)
    if failure == "runtime_changed":
        runtime.write_text('{}')
    elif failure == "receipt_deleted":
        receipt.unlink()
    else:
        payload = json.loads(receipt.read_text())
        payload["generated_utc"] = (datetime.now(timezone.utc) - timedelta(seconds=301)).isoformat() if failure == "expired" else None
        receipt.write_text(json.dumps(payload))
    client, _ = client_fixture(tmp_path)
    assert "error" in client._private(MUTATIONS[0], {})
    client.session.post.assert_not_called()


def test_revocation_during_signing_blocks_dispatch(tmp_path):
    runtime, _ = write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    def revoke(*args):
        runtime.write_text('{}')
        return "FAKE_TEST_SIGNATURE"
    client._sign.side_effect = revoke
    assert "error" in client._private(MUTATIONS[0], {})
    client.session.post.assert_not_called()


def test_nonce_retry_rechecks_authority(tmp_path):
    runtime, _ = write_authority(tmp_path)
    client, _ = client_fixture(tmp_path)
    def reject_nonce(*args, **kwargs):
        runtime.write_text('{}')
        response = Mock(status_code=200)
        response.json.return_value = {"error": ["EAPI:Invalid nonce"]}
        response.content = json.dumps(response.json.return_value).encode()
        return response
    client.session.post.side_effect = reject_nonce
    assert "error" in client._private(MUTATIONS[0], {})
    client.session.post.assert_called_once()
    client._next_nonce.assert_called_once()


def test_changed_destination_is_rejected_before_signing(tmp_path):
    client, _ = client_fixture(tmp_path)
    client.base_url = "https://example.invalid"
    assert "error" in client._private("/0/private/Balance", {})
    client._sign.assert_not_called()
    client.session.post.assert_not_called()


def test_redirect_response_is_not_parsed_or_followed(tmp_path):
    client, _ = client_fixture(tmp_path)
    client.session.post.return_value.status_code = 307
    assert "error" in client._private("/0/private/Balance", {})
    client.session.post.return_value.json.assert_not_called()
    assert client.session.post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("response", [None, True, {"authorized": "true"}, {"authorized": True},
                                      {"authorized": True, "runtime_sha256": "bad"}])
def test_malformed_validator_result_never_authorizes_dispatch(tmp_path, response):
    client, namespace = client_fixture(tmp_path)
    namespace["validate_live_action_authority"] = Mock(return_value=response)
    assert "error" in client._private(MUTATIONS[0], {})
    client._sign.assert_not_called()
    client.session.post.assert_not_called()


def test_validator_failure_is_redacted_and_fail_closed(tmp_path):
    client, namespace = client_fixture(tmp_path)
    namespace["validate_live_action_authority"] = Mock(side_effect=ValueError("DO_NOT_DISCLOSE"))
    result = client._private(MUTATIONS[0], {})
    assert result == {"error": "live_action_time_authority_required"}
    assert "DO_NOT_DISCLOSE" not in json.dumps(result)
    client.session.post.assert_not_called()


def test_runtime_binding_change_during_signing_rejected_even_with_two_valid_approvals(tmp_path):
    client, namespace = client_fixture(tmp_path)
    namespace["validate_live_action_authority"] = Mock(side_effect=[
        {"authorized": True, "runtime_sha256": "a" * 64},
        {"authorized": True, "runtime_sha256": "a" * 64},
        {"authorized": True, "runtime_sha256": "b" * 64},
    ])
    assert client._private(MUTATIONS[0], {})["submission_state"] == "NOT_SENT"
    client.session.post.assert_not_called()


def test_all_current_private_callers_use_reviewed_literal_endpoints():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and node.func.attr == "_private"]
    assert len(calls) == 5
    assert {node.args[0].value for node in calls} == set(MUTATIONS) | {"/0/private/Balance", "/0/private/OpenOrders"}
