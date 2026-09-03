"""Durable pending-order barrier. An acknowledgement is never a fill receipt.

No settlement or clearing API is provided: provider reconciliation is still required.
The private database contains order request/response data and must not be published.
"""
import hashlib
import json
import math
import sqlite3
import uuid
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


class OrderSubmissionJournal:
    def __init__(self, path):
        self.path = Path(path)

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
