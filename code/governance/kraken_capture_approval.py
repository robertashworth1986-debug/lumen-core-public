"""Exact-request binding for the private order-capture approval boundary.

No issuance, credential discovery, network access or deployed controller route.
The authenticated controller supplies one already-issued receipt per HTTP call.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from functools import partial
from pathlib import Path
from typing import Any, Mapping

from execution.order_submission_journal import _bundle_file
from .external_action_gate import ExternalActionGate, ExternalActionGateError


ACTION_TYPE = "capture_order_evidence"
ORIGIN = "https://api.kraken.com"
SOURCE_ROOT = Path(__file__).absolute().parents[1]
CONTEXT_SOURCES = (
    "governance/__init__.py", "governance/external_action_gate.py",
    "governance/kraken_capture_approval.py", "execution/__init__.py",
    "execution/kraken_order_evidence_capture.py", "execution/order_submission_journal.py",
)


def capture_source_context_sha256(bundle_dir) -> str:
    """Read-only digest of a quiescent prepared export, destination and sources.

    This checks bytes on disk, not loaded-code attestation, account ownership,
    ACLs or actual transport routing. The trusted controller owns those checks.
    """
    try:
        root = Path(bundle_dir).absolute()
        inputs = {"journal.sqlite": 64_000_000, "client_order_id.txt": 100}
        paths = {"prepared/" + name: (root / name, limit) for name, limit in inputs.items()}
        paths.update({"source/" + name: (SOURCE_ROOT / name, 4_000_000) for name in CONTEXT_SOURCES})
        sidecars = [root / ("journal.sqlite" + suffix) for suffix in ("-wal", "-shm", "-journal")]
        def read():
            if any(path.exists() or path.is_symlink() for path in sidecars):
                raise ValueError("closed_export_required")
            raw = {name: _bundle_file(path, limit) for name, (path, limit) in paths.items()}
            journal = raw["prepared/journal.sqlite"]
            if journal[:16] != b"SQLite format 3\0" or journal[18:20] != b"\1\1":
                raise ValueError("closed_export_required")
            client_id = raw["prepared/client_order_id.txt"].decode("ascii").strip()
            if str(uuid.UUID(client_id)) != client_id:
                raise ValueError("client_identity_invalid")
            return {name: hashlib.sha256(value).hexdigest() for name, value in raw.items()}
        hashes = read()
        if read() != hashes or any(path.exists() or path.is_symlink() for path in sidecars):
            raise ValueError("moving_export")
        context = {"schema": "kraken_capture_source_context_v1", "file_hashes": hashes,
                   "destination_sha256": hashlib.sha256(str(root).encode()).hexdigest()}
        return hashlib.sha256(json.dumps(context, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    except Exception:
        raise ExternalActionGateError("Capture source context unavailable or changed") from None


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

    def __init__(self, gate: ExternalActionGate, receipt_id: str, *, source_sha256: str,
                 source_context_check=None, capture_directory=None):
        self._gate = gate
        self._receipt_id = receipt_id
        self._source_sha256 = source_sha256
        self._source_context_check = source_context_check
        self._capture_directory = Path(capture_directory).absolute() if capture_directory is not None else None

    @classmethod
    def for_prepared_export(cls, gate, receipt_id, *, source_sha256, bundle_dir):
        """Bind an already-approved digest; never approve the current files here."""
        root = Path(bundle_dir).absolute()
        return cls(gate, receipt_id, source_sha256=source_sha256,
                   source_context_check=partial(capture_source_context_sha256, root), capture_directory=root)

    def check_destination(self, destination) -> bool:
        """Validate the actual bundle argument against this approved context."""
        try:
            if (self._capture_directory is None
                    or str(Path(destination).absolute()) != str(self._capture_directory)):
                raise ValueError("destination_mismatch")
            self._check_source()
        except Exception:
            raise ExternalActionGateError("Capture destination unavailable or not approved") from None
        return True

    def _check_source(self):
        try:
            current = self._source_context_check() if callable(self._source_context_check) else None
            if (type(current) is not str or not re.fullmatch(r"[0-9a-f]{64}", current)
                    or current != self._source_sha256):
                raise ValueError("source_mismatch")
        except Exception:
            raise ExternalActionGateError("Capture source context unavailable or changed") from None

    def check(self, scope: Mapping[str, Any]) -> bool:
        self._check_source()
        self._gate.check(self._receipt_id, **capture_request_bindings(scope, self._source_sha256))
        self._check_source()
        return True

    def consume(self, scope: Mapping[str, Any]) -> bool:
        self._check_source()
        self._gate.consume(self._receipt_id, **capture_request_bindings(scope, self._source_sha256))
        # A DB lock wait can outlast source stability. Fail after commit without
        # restoring a spent receipt if the source changed while waiting.
        self._check_source()
        return True
