"""Durable pending-order barrier. An acknowledgement is never a fill receipt.

No settlement or clearing API is provided: provider reconciliation is still required.
The private database contains order request/response data and must not be published.
"""
import argparse
import hashlib
import json
import math
import sqlite3
import stat
import uuid
from decimal import Decimal, InvalidOperation, localcontext
from datetime import datetime, timezone
from pathlib import Path


DEFINITE_REJECTIONS = {
    "EAPI:Invalid nonce", "EAPI:Invalid key", "EAPI:Invalid signature",
    "EGeneral:Permission denied", "EOrder:Insufficient funds",
    "EOrder:Order minimum not met", "EOrder:Cost minimum not met",
    "EOrder:Tick size check failed", "EOrder:Invalid price",
}


def parse_private_response(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_member")
            result[key] = value
        return result

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite_number")
        return number

    if not isinstance(raw, bytes) or len(raw) > 4_000_000:
        raise ValueError("response_bytes_invalid")
    result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                        parse_constant=finite, parse_float=finite)
    if (not isinstance(result, dict) or not isinstance(result.get("error"), list)
            or not all(isinstance(item, str) for item in result["error"])
            or not isinstance(result.get("result", {}), dict)):
        raise ValueError("response_envelope_invalid")
    if result["error"] and result.get("result", {}).get("txid"):
        raise ValueError("conflicting_acknowledgement")
    return result


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _utc():
    return datetime.now(timezone.utc).isoformat()


def reconcile_order_records(request, acknowledgement, order_raw, trades_raw, pairs_raw):
    """Compare supplied Kraken records, not their authenticity or account completeness.

    QueryOrders must include trades; QueryTrades must use that exact fill set.
    AssetPairs resolves provider pair aliases without guessing from symbol strings.
    """
    result = {"schema": "kraken_order_record_reconciliation_v1", "consistent": False,
              "reasons": [], "fill_count": 0, "terminal": False,
              "execution_authorized": False, "journal_clear_authorized": False,
              "accounting_complete": False, "provider_authenticity_verified": False}

    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    def amount(value):
        require(isinstance(value, str) and 0 < len(value) <= 80, "decimal_value_required")
        number = Decimal(value)
        require(number.is_finite() and 0 <= number <= Decimal("1e18")
                and number.as_tuple().exponent >= -18, "decimal_value_invalid")
        return number

    try:
        require(isinstance(request, dict) and isinstance(acknowledgement, dict), "journal_record_invalid")
        require(set(request).issubset({"pair", "type", "ordertype", "volume", "price", "cl_ord_id"}),
                "unsupported_order_parameters")
        require(not acknowledgement.get("error"), "acknowledgement_conflict")
        ids = acknowledgement.get("txid")
        require(isinstance(ids, list) and len(ids) == 1 and isinstance(ids[0], str)
                and bool(ids[0]), "single_acknowledged_order_required")
        order_id = ids[0]
        envelopes = [parse_private_response(raw) for raw in (order_raw, trades_raw, pairs_raw)]
        require(all(not value["error"] for value in envelopes), "provider_response_error")
        orders, trades, pairs = [value["result"] for value in envelopes]
        require(set(orders) == {order_id}, "order_identity_mismatch")
        order = orders[order_id]
        require(isinstance(order, dict), "order_record_invalid")
        description = order.get("descr")
        require(isinstance(description, dict), "order_description_missing")
        require(request.get("type") in ("buy", "sell")
                and request.get("type") == description.get("type")
                and request.get("ordertype") in ("market", "limit")
                and request.get("ordertype") == description.get("ordertype"), "order_intent_mismatch")
        require(description.get("leverage") == "none", "margin_order_not_supported")
        if "cl_ord_id" in order:
            require(order["cl_ord_id"] == request.get("cl_ord_id"), "client_order_identity_mismatch")
        matches = []
        for name, pair in pairs.items():
            require(isinstance(pair, dict), "pair_metadata_invalid")
            aliases = {value for value in (name, pair.get("altname"), pair.get("wsname"))
                       if isinstance(value, str) and value}
            if request.get("pair") in aliases:
                matches.append(aliases)
        require(len(matches) == 1 and description.get("pair") in matches[0], "pair_identity_mismatch")
        requested = amount(request.get("volume"))
        volume, executed = amount(order.get("vol")), amount(order.get("vol_exec"))
        require(requested > 0 and requested == volume and executed <= volume, "order_volume_mismatch")
        if request["ordertype"] == "limit":
            limit = amount(request.get("price"))
            require(limit > 0 and limit == amount(description.get("price")), "limit_price_mismatch")
        status = order.get("status")
        require(status in ("closed", "canceled", "expired"), "order_not_terminal")
        require(status != "closed" or executed == volume, "closed_order_incomplete")
        fill_ids = order.get("trades")
        require(isinstance(fill_ids, list) and all(isinstance(item, str) and item for item in fill_ids),
                "explicit_fill_list_required")
        require(len(set(fill_ids)) == len(fill_ids) and set(trades) == set(fill_ids), "fill_set_mismatch")
        with localcontext() as context:
            context.prec = 80
            total_volume = total_cost = total_fee = Decimal(0)
            for fill_id in fill_ids:
                fill = trades[fill_id]
                require(isinstance(fill, dict), "fill_record_invalid")
                require(fill.get("ordertxid") == order_id and fill.get("pair") in matches[0]
                        and fill.get("type") == request["type"]
                        and fill.get("ordertype") == request["ordertype"], "fill_identity_mismatch")
                require(amount(fill.get("margin")) == 0, "margin_fill_not_supported")
                quantity = amount(fill.get("vol"))
                require(quantity > 0, "fill_volume_invalid")
                price = amount(fill.get("price"))
                require(price > 0, "fill_price_invalid")
                if request["ordertype"] == "limit":
                    require(price <= limit if request["type"] == "buy" else price >= limit,
                            "fill_limit_price_violation")
                total_volume += quantity
                total_cost += amount(fill.get("cost"))
                total_fee += amount(fill.get("fee"))
            require(total_volume == executed, "fill_volume_sum_mismatch")
            require(total_cost == amount(order.get("cost")), "fill_cost_sum_mismatch")
            require(total_fee == amount(order.get("fee")), "fill_fee_sum_mismatch")
        result.update(consistent=True, terminal=True, fill_count=len(fill_ids),
                      order_outcome="filled" if executed == volume else "partial" if executed > 0 else "unfilled")
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError, UnicodeError, RecursionError) as exc:
        # Parser errors may contain provider data. Only fixed validation reasons leave this function.
        allowed = {"journal_record_invalid", "unsupported_order_parameters", "acknowledgement_conflict",
                   "single_acknowledged_order_required", "provider_response_error",
                   "order_identity_mismatch", "order_record_invalid", "order_description_missing",
                   "order_intent_mismatch", "margin_order_not_supported", "client_order_identity_mismatch",
                   "pair_metadata_invalid", "pair_identity_mismatch", "decimal_value_required",
                   "decimal_value_invalid", "order_volume_mismatch", "limit_price_mismatch",
                   "order_not_terminal", "closed_order_incomplete", "explicit_fill_list_required",
                   "fill_set_mismatch", "fill_record_invalid", "fill_identity_mismatch",
                   "margin_fill_not_supported", "fill_volume_invalid", "fill_price_invalid",
                   "fill_limit_price_violation", "fill_volume_sum_mismatch",
                   "fill_cost_sum_mismatch", "fill_fee_sum_mismatch"}
        result["reasons"] = [str(exc) if type(exc) is ValueError and str(exc) in allowed else "record_parse_invalid"]
    return result


class OrderSubmissionJournal:
    def __init__(self, path):
        self.path = Path(path)

    def reconcile_readonly(self, client_order_id, *, order_raw, trades_raw, pairs_raw):
        """Inspect an existing acknowledged attempt without creating or clearing state."""
        failed = {"consistent": False, "reasons": ["journal_evidence_unavailable_or_invalid"],
                  "execution_authorized": False, "journal_clear_authorized": False,
                  "accounting_complete": False, "provider_authenticity_verified": False}
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return failed
            uri = self.path.resolve().as_uri() + "?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=5)
            try:
                row = connection.execute(
                    "SELECT state,request_json,request_sha256,response_json,response_sha256 "
                    "FROM attempts WHERE client_order_id=?", (client_order_id,)
                ).fetchone()
            finally:
                connection.close()
            if not row or row[0] != "ACKNOWLEDGED":
                return {**failed, "reasons": ["acknowledged_journal_attempt_required"]}
            for raw, expected_hash in ((row[1], row[2]), (row[3], row[4])):
                if not isinstance(raw, str) or hashlib.sha256(raw.encode()).hexdigest() != expected_hash:
                    return failed
            # Reuse the duplicate-member rejecting parser for stored payloads as well.
            request = parse_private_response(('{"error":[],"result":' + row[1] + '}').encode())["result"]
            ack = parse_private_response(('{"error":[],"result":' + row[3] + '}').encode())["result"]
            if request.get("cl_ord_id") != client_order_id:
                return failed
            result = reconcile_order_records(request, ack, order_raw, trades_raw, pairs_raw)
            result["source_hashes"] = {"request": row[2], "acknowledgement": row[4],
                                       "query_orders": hashlib.sha256(order_raw).hexdigest(),
                                       "query_trades": hashlib.sha256(trades_raw).hexdigest(),
                                       "asset_pairs": hashlib.sha256(pairs_raw).hexdigest()}
            return result
        except (OSError, sqlite3.Error, ValueError, TypeError, UnicodeError, RecursionError):
            return failed

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("""CREATE TABLE IF NOT EXISTS attempts (
                client_order_id TEXT PRIMARY KEY, state TEXT NOT NULL,
                request_json TEXT NOT NULL, request_sha256 TEXT NOT NULL,
                response_json TEXT, response_sha256 TEXT,
                started_utc TEXT NOT NULL, updated_utc TEXT NOT NULL)""")
        except Exception:
            connection.close()
            raise
        return connection

    def _admit(self, data):
        request = dict(data)
        allowed = {"pair", "type", "ordertype", "volume", "price", "close[ordertype]", "close[price]"}
        if not set(request).issubset(allowed):
            raise ValueError("unreviewed_order_parameter")
        # Stable across the transport's nonce retry and retained across process restarts.
        request["cl_ord_id"] = str(uuid.uuid4())
        encoded = _encode(request)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            pending = connection.execute(
                "SELECT 1 FROM attempts WHERE state NOT IN ('REJECTED','NOT_SENT') LIMIT 1"
            ).fetchone()
            if pending:
                connection.rollback()
                return None
            now = _utc()
            connection.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?)", (
                request["cl_ord_id"], "IN_FLIGHT", encoded,
                hashlib.sha256(encoded.encode()).hexdigest(), None, None, now, now,
            ))
            connection.commit()
            return request
        finally:
            connection.close()

    def _finish(self, request, state, response):
        encoded = _encode(response)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE attempts SET state=?,response_json=?,response_sha256=?,updated_utc=? "
                "WHERE client_order_id=? AND state='IN_FLIGHT'", (
                    state, encoded, hashlib.sha256(encoded.encode()).hexdigest(),
                    _utc(), request["cl_ord_id"],
                ),
            ).rowcount
            if changed != 1:
                raise ValueError("order_attempt_state_conflict")
            connection.commit()
        finally:
            connection.close()

    def submit(self, data, transport):
        try:
            request = self._admit(data)
        except Exception:
            return {"error": "order_journal_unavailable_or_invalid", "submission_state": "NOT_SENT"}
        if request is None:
            return {"error": "order_reconciliation_required", "submission_state": "BLOCKED_PENDING"}
        response, state = None, "UNKNOWN"
        try:
            response = transport(dict(request))
            if isinstance(response, dict):
                error = response.get("error")
                if error in ("live_action_time_authority_required", "live_action_time_authority_changed",
                             "kraken_private_destination_rejected", "kraken_private_endpoint_not_allowed"):
                    state = "NOT_SENT"
                elif isinstance(error, list) and error and all(isinstance(item, str) and item in DEFINITE_REJECTIONS for item in error):
                    state = "REJECTED"
                elif "error" not in response:
                    ids = response.get("txid")
                    if (isinstance(ids, list) and ids and all(isinstance(item, str) and item.strip() for item in ids)
                            and len(set(ids)) == len(ids)):
                        state = "ACKNOWLEDGED"
        except Exception:
            # Timeout/connection loss can occur after broker acceptance; never retry here.
            response = {"outcome": "transport_exception_details_omitted"}
        try:
            self._finish(request, state, response)
        except Exception:
            # The committed IN_FLIGHT row still blocks subsequent attempts.
            return {"error": "order_journal_completion_unverified", "submission_state": "UNKNOWN"}
        # Legacy consumers treat any error-free response/txid as a fill. Do not return either.
        return {"error": "order_rejected" if state == "REJECTED" else "order_reconciliation_required",
                "submission_state": state, "fill_confirmed": False}


def _bundle_file(path, maximum):
    # Refuse links/junctions before opening private exported evidence.
    for component in (path, *path.parents):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("bundle_link_not_allowed")
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("bundle_regular_file_required")
    with path.open("rb") as handle:
        raw = handle.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("bundle_file_too_large")
    return raw


def reconcile_bundle(bundle_dir):
    """Replay a closed, private export with fixed filenames; never capture or trade.

    Source hashes bind this review to supplied bytes, not to an authenticated account.
    Copy a clean SQLite backup into the bundle, not the active database or WAL files.
    """
    failed = {"schema": "kraken_order_bundle_review_v1", "consistent": False,
              "reasons": ["private_bundle_unavailable_or_invalid"],
              "execution_authorized": False, "journal_clear_authorized": False,
              "accounting_complete": False, "provider_authenticity_verified": False,
              "account_freshness_verified": False, "network_calls_performed": 0}
    try:
        root = Path(bundle_dir).absolute()
        journal_path = root / "journal.sqlite"
        sidecars = [Path(str(journal_path) + suffix) for suffix in ("-wal", "-shm", "-journal")]
        if any(path.exists() or path.is_symlink() for path in sidecars):
            raise ValueError("closed_journal_export_required")
        limits = {"journal.sqlite": 64_000_000, "client_order_id.txt": 100,
                  "query_orders.json": 4_000_000, "query_trades.json": 4_000_000,
                  "asset_pairs.json": 4_000_000}
        inputs = {name: _bundle_file(root / name, limit) for name, limit in limits.items()}
        database = inputs["journal.sqlite"]
        # Read-only WAL connections can still create sidecars. Require a closed
        # rollback-mode export before SQLite sees the file (header offsets 18/19).
        if database[:16] != b"SQLite format 3\x00" or database[18:20] != b"\x01\x01":
            raise ValueError("closed_journal_export_required")
        client_id = inputs["client_order_id.txt"].decode("ascii").strip()
        if str(uuid.UUID(client_id)) != client_id:
            raise ValueError("client_order_id_invalid")
        result = OrderSubmissionJournal(journal_path).reconcile_readonly(
            client_id, order_raw=inputs["query_orders.json"],
            trades_raw=inputs["query_trades.json"], pairs_raw=inputs["asset_pairs.json"])
        # A moving source is not a reproducible snapshot, even if record sums match.
        if (any(path.exists() or path.is_symlink() for path in sidecars)
                or any(_bundle_file(root / name, limits[name]) != raw for name, raw in inputs.items())):
            raise ValueError("bundle_changed_during_review")
        return {**failed, **result, "schema": failed["schema"],
                "input_hashes": {name: hashlib.sha256(raw).hexdigest() for name, raw in inputs.items()}}
    except (OSError, sqlite3.Error, ValueError, TypeError, UnicodeError, RecursionError) as exc:
        # Never echo private paths, identifiers, response bodies or exception details.
        allowed = {"bundle_link_not_allowed", "bundle_regular_file_required", "bundle_file_too_large",
                   "closed_journal_export_required", "client_order_id_invalid", "bundle_changed_during_review"}
        if type(exc) is ValueError and str(exc) in allowed:
            failed["reasons"] = [str(exc)]
        return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline order-evidence review; no trading or network access.")
    parser.add_argument("--bundle", required=True, help="Private directory containing a closed order evidence export")
    args = parser.parse_args(argv)
    result = reconcile_bundle(args.bundle)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result.get("consistent") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
