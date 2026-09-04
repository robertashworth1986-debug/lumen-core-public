"""Explicitly approved read-only capture for the existing offline order reviewer.

Nothing runs on import. No credential discovery, live-client import or order API.
Raw responses, request scopes and the capture manifest are private account evidence.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests

if __package__:
    from .order_submission_journal import _bundle_file, parse_private_response, reconcile_bundle
else:
    from order_submission_journal import _bundle_file, parse_private_response, reconcile_bundle


ORIGIN = "https://api.kraken.com"
MAX_RESPONSE = 4_000_000
ID = re.compile(r"[A-Za-z0-9-]{1,100}\Z")
REASONS = {
    "specific_record_ids_required", "specific_pair_required", "capture_endpoint_not_allowed",
    "capture_parameters_not_allowed", "exact_capture_approval_required", "nonce_out_of_range",
    "provider_http_response_rejected", "provider_response_too_large", "capture_transport_failed",
    "transport_receipt_invalid", "provider_record_error", "fresh_prepared_export_required",
    "closed_journal_export_required", "prepared_client_identity_invalid",
    "acknowledged_prepared_export_required", "prepared_order_identity_invalid",
    "unsupported_prepared_order", "captured_order_identity_mismatch", "captured_order_not_terminal",
    "captured_fill_set_invalid", "captured_fill_set_mismatch", "order_changed_during_capture",
    "prepared_export_changed", "aggregate_response_too_large", "single_use_capture_approval_required",
    "capture_destination_not_approved", "capture_transport_in_use", "capture_attempt_already_claimed",
    "capture_nonce_provider_required", "capture_nonce_unavailable",
}


class CaptureError(ValueError):
    pass


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _ids(values, maximum):
    if (not isinstance(values, list) or not 1 <= len(values) <= maximum
            or any(not isinstance(value, str) or not ID.fullmatch(value) for value in values)
            or len(set(values)) != len(values)):
        raise CaptureError("specific_record_ids_required")
    return ",".join(values)


def _claim_capture_attempt(root, transport, prepared_hashes):
    """An exclusive, never-deleted claim prevents competing/restarted writers."""
    transport.require_capture_destination(root)
    raw = _json({"schema": "kraken_capture_attempt_v1", "attempt_id": str(uuid.uuid4()),
                 "prepared_source_hashes": prepared_hashes})
    try:
        with (root / "capture_attempt.json").open("xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        raise CaptureError("capture_attempt_already_claimed") from None
    transport._capture_attempt_raw = raw
    transport.require_capture_destination(root)
    return raw


class KrakenOrderEvidenceTransport:
    """A caller supplies credentials and a trusted, action-time approval callback.

    The callback receives the exact endpoint, parameters and credential fingerprint.
    Both checks and the final approval_consume hook must return literal True.
    A missing consumer denies dispatch. Hooks are trusted controller boundaries,
    not proof of human consent by themselves; use the receipt-store adapter.
    Private requests also require a trusted, durable nonce_provider. There is no
    clock-only fallback; the controller owns cross-process credential exclusion.
    """
    def __init__(self, *, api_key, api_secret, approval_check, approval_consume=None,
                 destination_check=None, nonce_provider=None):
        if (not isinstance(api_key, str) or not api_key or not isinstance(api_secret, str)
                or not api_secret or not callable(approval_check)):
            raise CaptureError("capture_configuration_invalid")
        self._api_key = api_key
        try:
            self._secret = base64.b64decode(api_secret, validate=True)
        except (ValueError, TypeError):
            raise CaptureError("capture_configuration_invalid") from None
        if not self._secret:
            raise CaptureError("capture_configuration_invalid")
        self._approve = approval_check
        self._consume = approval_consume
        self._destination_check = destination_check
        self._capture_lock = threading.Lock()
        self._capture_root = None
        self._capture_owner = None
        self._capture_attempt_raw = None
        self._fingerprint = _hash(api_key.encode())
        self._nonce = 0
        self._nonce_provider = nonce_provider
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._session.trust_env = False

    def close(self):
        self._session.close()

    def require_capture_destination(self, root):
        try:
            root = Path(root).absolute()
            allowed = (self._capture_root is not None and str(root) == str(self._capture_root)
                       and self._capture_owner == threading.get_ident()
                       and callable(self._destination_check)
                       and self._destination_check(str(root)) is True)
            if allowed and self._capture_attempt_raw is not None:
                allowed = _bundle_file(root / "capture_attempt.json", 2048) == self._capture_attempt_raw
        except Exception:
            allowed = False
        if not allowed:
            raise CaptureError("capture_destination_not_approved")

    @contextmanager
    def capture_destination(self, root):
        if not self._capture_lock.acquire(blocking=False):
            raise CaptureError("capture_transport_in_use")
        try:
            self._capture_root = Path(root).absolute()
            self._capture_owner = threading.get_ident()
            self.require_capture_destination(self._capture_root)
            yield
        finally:
            self._capture_root = None
            self._capture_owner = None
            self._capture_attempt_raw = None
            self._capture_lock.release()

    def _approved(self, scope):
        try:
            return self._approve(json.loads(json.dumps(scope))) is True
        except Exception:
            return False

    def query_order(self, order_id):
        return self._fetch("/0/private/QueryOrders", {
            "txid": _ids([order_id], 1), "trades": "true",
            "consolidate_taker": "false", "rebase_multiplier": "base"})

    def query_trades(self, fill_ids):
        return self._fetch("/0/private/QueryTrades", {
            "txid": _ids(fill_ids, 20), "trades": "false", "rebase_multiplier": "base"})

    def asset_pairs(self, pair):
        if not isinstance(pair, str) or not re.fullmatch(r"[A-Za-z0-9./-]{1,50}", pair):
            raise CaptureError("specific_pair_required")
        return self._fetch("/0/public/AssetPairs", {"pair": pair})

    def _fetch(self, endpoint, parameters):
        # This second boundary also protects direct callers of the helper.
        if type(parameters) is not dict:
            raise CaptureError("capture_parameters_not_allowed")
        # Snapshot before validation/approval: caller aliases must not change the
        # signed request after the callback approved a different parameter set.
        parameters = parameters.copy()
        if any(type(key) is not str or type(value) is not str for key, value in parameters.items()):
            raise CaptureError("capture_parameters_not_allowed")
        if type(endpoint) is not str:
            raise CaptureError("capture_endpoint_not_allowed")
        if endpoint == "/0/private/QueryOrders":
            expected = {"txid", "trades", "consolidate_taker", "rebase_multiplier"}
            valid = (set(parameters) == expected and parameters.get("trades") == "true"
                     and parameters.get("consolidate_taker") == "false"
                     and parameters.get("rebase_multiplier") == "base")
            _ids(parameters.get("txid", "").split(","), 1)
        elif endpoint == "/0/private/QueryTrades":
            valid = (set(parameters) == {"txid", "trades", "rebase_multiplier"}
                     and parameters.get("trades") == "false" and parameters.get("rebase_multiplier") == "base")
            _ids(parameters.get("txid", "").split(","), 20)
        elif endpoint == "/0/public/AssetPairs":
            valid = (set(parameters) == {"pair"} and isinstance(parameters.get("pair"), str)
                     and re.fullmatch(r"[A-Za-z0-9./-]{1,50}", parameters["pair"]))
        else:
            raise CaptureError("capture_endpoint_not_allowed")
        if not valid:
            raise CaptureError("capture_parameters_not_allowed")
        scope = {"purpose": "single_order_readonly_evidence", "origin": ORIGIN,
                 "endpoint": endpoint, "parameters": dict(parameters),
                 "credential_sha256": self._fingerprint}
        try:
            with self._lock:
                if self._capture_root is not None:
                    self.require_capture_destination(self._capture_root)
                if not self._approved(scope):
                    raise CaptureError("exact_capture_approval_required")
                data = dict(parameters)
                headers = {}
                if endpoint.startswith("/0/private/"):
                    if not callable(self._nonce_provider):
                        raise CaptureError("capture_nonce_provider_required")
                    try:
                        nonce = self._nonce_provider(self._fingerprint)
                    except Exception:
                        raise CaptureError("capture_nonce_unavailable") from None
                    if type(nonce) is not int or not self._nonce < nonce < 2**63:
                        raise CaptureError("nonce_out_of_range")
                    self._nonce = nonce
                    data["nonce"] = str(self._nonce)
                    body = urlencode(data)
                    message = endpoint.encode() + hashlib.sha256((data["nonce"] + body).encode()).digest()
                    headers = {"API-Key": self._api_key,
                               "API-Sign": base64.b64encode(hmac.new(self._secret, message, hashlib.sha512).digest()).decode()}
                if not self._approved(scope):
                    raise CaptureError("exact_capture_approval_required")
                # Commit a single-use receipt before any possible external effect.
                # A later timeout/failure never restores authority for a retry.
                try:
                    consumed = callable(self._consume) and self._consume(json.loads(json.dumps(scope))) is True
                except Exception:
                    consumed = False
                if not consumed:
                    raise CaptureError("single_use_capture_approval_required")
                if self._capture_root is not None:
                    self.require_capture_destination(self._capture_root)
                started = _utc()
                options = {"headers": headers, "timeout": (10, 20), "allow_redirects": False,
                           "verify": True, "stream": True}
                if endpoint.startswith("/0/private/"):
                    response = self._session.post(ORIGIN + endpoint, data=data, **options)
                else:
                    response = self._session.get(ORIGIN + endpoint, params=data, **options)
                try:
                    if response.status_code != 200 or response.history:
                        raise CaptureError("provider_http_response_rejected")
                    raw = bytearray()
                    for chunk in response.iter_content(65536):
                        if len(raw) + len(chunk) > MAX_RESPONSE:
                            raise CaptureError("provider_response_too_large")
                        raw.extend(chunk)
                    completed = _utc()
                finally:
                    response.close()
                return bytes(raw), {**scope, "started_utc": started, "completed_utc": completed,
                                    "http_status": 200, "response_sha256": _hash(raw),
                                    "byte_count": len(raw), "tls_verification_requested": True}
        except CaptureError:
            raise
        except Exception:
            raise CaptureError("capture_transport_failed") from None


def _empty_capture_result():
    return {"schema": "kraken_order_capture_result_v1", "status": "BLOCKED",
            "consistent": False, "reasons": [], "captured_response_count": 0,
            "execution_authorized": False, "journal_clear_authorized": False,
            "accounting_complete": False, "provider_authenticity_verified": False,
            "credential_permissions_verified": False}


def capture_order_bundle(bundle_dir, transport):
    """Require an approved destination and exclusive transport lease for capture."""
    try:
        with transport.capture_destination(bundle_dir):
            return _capture_order_bundle(bundle_dir, transport)
    except CaptureError as exc:
        reason = str(exc) if str(exc) in REASONS else "capture_failed"
    except Exception:
        reason = "capture_destination_not_approved"
    return {**_empty_capture_result(), "reasons": [reason]}


def _capture_order_bundle(bundle_dir, transport):
    """Fill a prepared private export once, retaining partial evidence on failure.

    The directory must initially contain only a clean journal.sqlite and its
    client_order_id.txt. They are never changed. No current runtime is inspected.
    """
    summary = _empty_capture_result()
    manifest = {"schema": "kraken_order_capture_manifest_v2", "responses": [],
                "started_utc": _utc(), "status": "INCOMPLETE", "derived_files": {}}
    root = Path(bundle_dir).absolute()
    prepared = False

    def save(name, raw):
        transport.require_capture_destination(root)
        with (root / name).open("xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())

    def capture(name, call):
        raw, receipt = call()
        if (not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE
                or receipt.get("response_sha256") != _hash(raw)
                or type(receipt.get("byte_count")) is not int
                or receipt.get("byte_count") != len(raw)):
            raise CaptureError("transport_receipt_invalid")
        save(name, raw)
        manifest["responses"].append({**receipt, "file": name})
        summary["captured_response_count"] += 1
        parsed = parse_private_response(raw)
        if parsed["error"]:
            raise CaptureError("provider_record_error")
        return parsed["result"]

    try:
        transport.require_capture_destination(root)
        if {path.name for path in root.iterdir()} != {"journal.sqlite", "client_order_id.txt"}:
            raise CaptureError("fresh_prepared_export_required")
        journal_raw = _bundle_file(root / "journal.sqlite", 64_000_000)
        client_raw = _bundle_file(root / "client_order_id.txt", 100)
        if journal_raw[:16] != b"SQLite format 3\0" or journal_raw[18:20] != b"\1\1":
            raise CaptureError("closed_journal_export_required")
        client_id = client_raw.decode("ascii").strip()
        if str(uuid.UUID(client_id)) != client_id:
            raise CaptureError("prepared_client_identity_invalid")
        with closing(sqlite3.connect((root / "journal.sqlite").as_uri() + "?mode=ro", uri=True, timeout=5)) as connection:
            row = connection.execute(
                "SELECT state,request_json,request_sha256,response_json,response_sha256 "
                "FROM attempts WHERE client_order_id=?", (client_id,)).fetchone()
        if (not row or row[0] != "ACKNOWLEDGED"
                or any(not isinstance(raw, str) or _hash(raw.encode()) != digest
                       for raw, digest in ((row[1], row[2]), (row[3], row[4])))):
            raise CaptureError("acknowledged_prepared_export_required")
        request = parse_private_response(b'{"error":[],"result":' + row[1].encode() + b'}')["result"]
        ack = parse_private_response(b'{"error":[],"result":' + row[3].encode() + b'}')["result"]
        if request.get("cl_ord_id") != client_id or ack.get("error"):
            raise CaptureError("prepared_order_identity_invalid")
        order_id = _ids(ack.get("txid"), 1)
        if (not set(request).issubset({"pair", "type", "ordertype", "volume", "price", "cl_ord_id"})
                or request.get("ordertype") not in {"market", "limit"} or request.get("type") not in {"buy", "sell"}):
            raise CaptureError("unsupported_prepared_order")
        manifest["prepared_source_hashes"] = {"journal.sqlite": _hash(journal_raw), "client_order_id.txt": _hash(client_raw)}
        attempt_raw = _claim_capture_attempt(root, transport, manifest["prepared_source_hashes"])
        manifest["capture_attempt_sha256"] = _hash(attempt_raw)
        prepared = True
        manifest["order_request"] = request
        first = capture("query_orders_initial.json", lambda: transport.query_order(order_id))
        if set(first) != {order_id} or not isinstance(first[order_id], dict):
            raise CaptureError("captured_order_identity_mismatch")
        order = first[order_id]
        if order.get("status") not in {"closed", "canceled", "expired"}:
            raise CaptureError("captured_order_not_terminal")
        fill_ids = order.get("trades")
        if not isinstance(fill_ids, list) or len(fill_ids) > 1000:
            raise CaptureError("captured_fill_set_invalid")
        if fill_ids:
            _ids(fill_ids, 1000)
        all_fills = {}
        for start in range(0, len(fill_ids), 20):
            batch = fill_ids[start:start + 20]
            trades = capture(f"query_trades_batch_{start // 20:03d}.json", lambda: transport.query_trades(batch))
            if set(trades) != set(batch) or set(trades) & set(all_fills):
                raise CaptureError("captured_fill_set_mismatch")
            all_fills.update(trades)
        capture("asset_pairs.json", lambda: transport.asset_pairs(request.get("pair")))
        final = capture("query_orders.json", lambda: transport.query_order(order_id))
        # Canonical JSON preserves value types (unlike Python's True == 1).
        if _json(final) != _json(first):
            raise CaptureError("order_changed_during_capture")
        if (_bundle_file(root / "journal.sqlite", 64_000_000) != journal_raw
                or _bundle_file(root / "client_order_id.txt", 100) != client_raw):
            raise CaptureError("prepared_export_changed")
        aggregate = _json({"error": [], "result": all_fills})
        if len(aggregate) > MAX_RESPONSE:
            raise CaptureError("aggregate_response_too_large")
        save("query_trades.json", aggregate)
        manifest["derived_files"]["query_trades.json"] = {
            "sha256": _hash(aggregate), "derivation": "exact_disjoint_union_of_captured_trade_batches",
            "empty_fill_set_from_order": not fill_ids}
        review = reconcile_bundle(root)
        summary.update(consistent=review["consistent"], reasons=review["reasons"],
                       status="CAPTURED_CONSISTENT" if review["consistent"] else "CAPTURED_INCONSISTENT")
        manifest["offline_review"] = review
    except CaptureError as exc:
        summary["reasons"] = [str(exc) if str(exc) in REASONS else "capture_failed"]
    except Exception:
        summary["reasons"] = ["capture_input_or_storage_failed"]
    finally:
        if prepared:
            manifest.update(status=summary["status"], completed_utc=_utc(), summary=summary.copy())
            try:
                save("capture_manifest.json", _json(manifest))
            except Exception:
                summary.update(status="BLOCKED", consistent=False, reasons=["capture_manifest_not_persisted"])
    return summary


def verify_captured_bundle(bundle_dir):
    """Offline custody verification, including raw batches behind the derived fill file."""
    failed = {"consistent": False, "capture_custody_verified": False,
              "reasons": ["capture_custody_unverified"], "execution_authorized": False,
              "journal_clear_authorized": False, "provider_authenticity_verified": False,
              "accounting_complete": False, "account_freshness_verified": False}
    try:
        root = Path(bundle_dir).absolute()
        raw = _bundle_file(root / "capture_manifest.json", MAX_RESPONSE)
        manifest = parse_private_response(b'{"error":[],"result":' + raw + b'}')["result"]
        if (manifest.get("schema") != "kraken_order_capture_manifest_v2"
                or manifest.get("status") not in {"CAPTURED_CONSISTENT", "CAPTURED_INCONSISTENT"}):
            return failed
        attempt_raw = _bundle_file(root / "capture_attempt.json", 2048)
        attempt = parse_private_response(b'{"error":[],"result":' + attempt_raw + b'}')["result"]
        if (set(attempt) != {"schema", "attempt_id", "prepared_source_hashes"}
                or attempt["schema"] != "kraken_capture_attempt_v1"
                or str(uuid.UUID(attempt["attempt_id"])) != attempt["attempt_id"]
                or manifest["capture_attempt_sha256"] != _hash(attempt_raw)
                or _json(attempt["prepared_source_hashes"]) != _json(manifest["prepared_source_hashes"])):
            return failed
        prepared = manifest["prepared_source_hashes"]
        if set(prepared) != {"journal.sqlite", "client_order_id.txt"}:
            return failed
        for name, limit in (("journal.sqlite", 64_000_000), ("client_order_id.txt", 100)):
            if _hash(_bundle_file(root / name, limit)) != prepared[name]:
                return failed
        responses = manifest["responses"]
        if not isinstance(responses, list) or not 3 <= len(responses) <= 53:
            return failed
        parsed, metadata, fingerprints, captured_hashes = {}, {}, set(), {}
        previous_time = None
        for receipt in responses:
            name = receipt["file"]
            if (not isinstance(name, str) or not re.fullmatch(
                    r"(?:query_orders_initial|query_orders|asset_pairs|query_trades_batch_\d{3})\.json", name)
                    or name in parsed):
                return failed
            captured = _bundle_file(root / name, MAX_RESPONSE)
            if (receipt["response_sha256"] != _hash(captured)
                    or type(receipt["byte_count"]) is not int or receipt["byte_count"] != len(captured)
                    or type(receipt["http_status"]) is not int
                    or receipt["origin"] != ORIGIN or receipt["http_status"] != 200
                    or receipt["tls_verification_requested"] is not True
                    or receipt["purpose"] != "single_order_readonly_evidence"
                    or not re.fullmatch(r"[a-f0-9]{64}", receipt["credential_sha256"])):
                return failed
            start, end = (datetime.fromisoformat(receipt[key]) for key in ("started_utc", "completed_utc"))
            if (start.utcoffset() is None or end.utcoffset() is None or end < start
                    or previous_time is not None and start < previous_time):
                return failed
            previous_time = end
            value = parse_private_response(captured)
            if value["error"]:
                return failed
            parsed[name], metadata[name] = value["result"], receipt
            captured_hashes[name] = _hash(captured)
            fingerprints.add(receipt["credential_sha256"])
        if (len(fingerprints) != 1
                or _json(parsed["query_orders_initial.json"]) != _json(parsed["query_orders.json"])):
            return failed
        final = parsed["query_orders.json"]
        if len(final) != 1:
            return failed
        order_id, order = next(iter(final.items()))
        expected_order_params = {"txid": order_id, "trades": "true", "consolidate_taker": "false", "rebase_multiplier": "base"}
        for name in ("query_orders_initial.json", "query_orders.json"):
            if (metadata[name]["endpoint"] != "/0/private/QueryOrders"
                    or metadata[name]["parameters"] != expected_order_params):
                return failed
        if metadata["asset_pairs.json"]["endpoint"] != "/0/public/AssetPairs":
            return failed
        fills = order["trades"]
        _ids(fills, 1000) if fills else None
        union = {}
        batch_names = []
        for offset in range(0, len(fills), 20):
            name = f"query_trades_batch_{offset // 20:03d}.json"
            batch_names.append(name)
            ids = fills[offset:offset + 20]
            if (metadata[name]["endpoint"] != "/0/private/QueryTrades"
                    or metadata[name]["parameters"] != {"txid": ",".join(ids), "trades": "false", "rebase_multiplier": "base"}
                    or set(parsed[name]) != set(ids) or set(union) & set(ids)):
                return failed
            union.update(parsed[name])
        if [r["file"] for r in responses] != ["query_orders_initial.json", *batch_names, "asset_pairs.json", "query_orders.json"]:
            return failed
        if {path.name for path in root.glob("query_trades_batch_*.json")} != set(batch_names):
            return failed
        aggregate = _bundle_file(root / "query_trades.json", MAX_RESPONSE)
        if (_json(manifest["derived_files"]) != _json({"query_trades.json": {
                "sha256": _hash(aggregate), "derivation": "exact_disjoint_union_of_captured_trade_batches",
                "empty_fill_set_from_order": not fills}})
                or _json(parse_private_response(aggregate)) != _json({"error": [], "result": union})):
            return failed
        review = reconcile_bundle(root)
        if _json(review) != _json(manifest["offline_review"]):
            return failed
        expected_status = "CAPTURED_CONSISTENT" if review["consistent"] else "CAPTURED_INCONSISTENT"
        if (manifest["status"] != expected_status
                or manifest["summary"]["status"] != expected_status
                or manifest["summary"]["consistent"] is not review["consistent"]
                or type(manifest["summary"]["captured_response_count"]) is not int
                or manifest["summary"]["captured_response_count"] != len(responses)
                or manifest["summary"]["reasons"] != review["reasons"]
                or any(manifest["summary"].get(flag) is not False for flag in (
                    "execution_authorized", "journal_clear_authorized", "accounting_complete",
                    "provider_authenticity_verified", "credential_permissions_verified"))
                or _hash(_json(manifest["order_request"])) != review["source_hashes"]["request"]
                or metadata["asset_pairs.json"]["parameters"] != {"pair": manifest["order_request"]["pair"]}):
            return failed
        if _bundle_file(root / "capture_manifest.json", MAX_RESPONSE) != raw:
            return failed
        if _bundle_file(root / "capture_attempt.json", 2048) != attempt_raw:
            return failed
        if any(review["input_hashes"][name] != digest for name, digest in captured_hashes.items()
               if name in review["input_hashes"]):
            return failed
        input_hashes = {**review["input_hashes"], **captured_hashes,
                        "capture_manifest.json": _hash(raw), "capture_attempt.json": _hash(attempt_raw)}
        if (any(input_hashes.get(name) != digest for name, digest in prepared.items())
                or input_hashes.get("query_trades.json") != _hash(aggregate)):
            return failed
        if any(_hash(_bundle_file(root / name, 64_000_000 if name == "journal.sqlite" else MAX_RESPONSE)) != digest
               for name, digest in input_hashes.items()):
            return failed
        return {**review, "capture_custody_verified": True, "capture_manifest_sha256": _hash(raw),
                "capture_input_hashes": input_hashes}
    except Exception:
        return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify a private capture offline; this command never connects to Kraken.")
    parser.add_argument("--verify-bundle", required=True)
    args = parser.parse_args(argv)
    result = verify_captured_bundle(args.verify_bundle)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("consistent") is True and result.get("capture_custody_verified") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
