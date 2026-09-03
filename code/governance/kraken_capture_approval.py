"""Exact-request binding for the private order-capture approval boundary.

No issuance, credential discovery, network access or deployed controller route.
The authenticated controller supplies one already-issued receipt per HTTP call.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

from .external_action_gate import ExternalActionGate, ExternalActionGateError


ACTION_TYPE = "capture_order_evidence"
ORIGIN = "https://api.kraken.com"


def capture_request_bindings(scope: Mapping[str, Any], source_sha256: str) -> dict[str, str]:
    """Hash the exact approved request without normalizing case-sensitive IDs.

    source_sha256 binds the controller's reviewed context, including private
    destination/prepared-export and implementation hashes. It is not authority.
    """
    if type(scope) is not dict or set(scope) != {
        "purpose", "origin", "endpoint", "parameters", "credential_sha256"
    }:
        raise ExternalActionGateError("Invalid capture approval scope")
    if (scope["purpose"] != "single_order_readonly_evidence" or scope["origin"] != ORIGIN
            or type(scope["endpoint"]) is not str
            or type(scope["credential_sha256"]) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", scope["credential_sha256"])
            or type(source_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", source_sha256)):
        raise ExternalActionGateError("Invalid capture approval scope")
    parameters = scope["parameters"]
    if type(parameters) is not dict or any(type(k) is not str or type(v) is not str
                                           for k, v in parameters.items()):
        raise ExternalActionGateError("Invalid capture approval parameters")
    endpoint = scope["endpoint"]
    if endpoint == "/0/private/QueryOrders":
        fixed = {"trades": "true", "consolidate_taker": "false", "rebase_multiplier": "base"}
        maximum = 1
    elif endpoint == "/0/private/QueryTrades":
        fixed = {"trades": "false", "rebase_multiplier": "base"}
        maximum = 20
    elif endpoint == "/0/public/AssetPairs":
        if set(parameters) != {"pair"} or not re.fullmatch(r"[A-Za-z0-9./-]{1,50}", parameters["pair"]):
            raise ExternalActionGateError("Invalid capture approval parameters")
        fixed = None
    else:
        raise ExternalActionGateError("Capture approval endpoint is not allowed")
    if fixed is not None:
        ids = parameters.get("txid", "").split(",")
        if (set(parameters) != set(fixed) | {"txid"}
                or any(parameters[k] != v for k, v in fixed.items())
                or not 1 <= len(ids) <= maximum or len(set(ids)) != len(ids)
                or any(not re.fullmatch(r"[A-Za-z0-9-]{1,100}", value) for value in ids)):
            raise ExternalActionGateError("Invalid capture approval parameters")
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":"),
                                       ensure_ascii=True, allow_nan=False).encode()).hexdigest()
    return {"expected_action_type": ACTION_TYPE,
            "expected_target_fingerprint": scope["credential_sha256"],
            "expected_artifact_sha256": digest, "expected_source_sha256": source_sha256}


class CaptureRequestApproval:
    """One exact HTTP request, backed by an existing private receipt store.

    Bind check/consume to the transport for a single request, or have a trusted
    controller route each request to a distinct instance. Repeated initial/final
    order reads need distinct receipts. Never issue a receipt from these hooks.
    """

    def __init__(self, gate: ExternalActionGate, receipt_id: str, *, source_sha256: str):
        self._gate = gate
        self._receipt_id = receipt_id
        self._source_sha256 = source_sha256

    def check(self, scope: Mapping[str, Any]) -> bool:
        self._gate.check(self._receipt_id, **capture_request_bindings(scope, self._source_sha256))
        return True

    def consume(self, scope: Mapping[str, Any]) -> bool:
        self._gate.consume(self._receipt_id, **capture_request_bindings(scope, self._source_sha256))
        return True
