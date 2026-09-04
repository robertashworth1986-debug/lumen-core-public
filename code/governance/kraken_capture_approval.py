"""Exact-request binding for the private order-capture approval boundary.

No issuance, credential discovery, network access or deployed controller route.
The authenticated controller supplies one already-issued receipt per HTTP call.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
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


class CaptureNonceCoordinator:
    """Private-store ownership and nonce floors, never account authorization.

    All cooperating capture processes must share the same trusted private store.
    Crashed/uncertain owners are not expired, reset or retried automatically.
    """

    def __init__(self, database_path):
        self._path = Path(database_path)

    def _connect(self):
        connection = sqlite3.connect(self._path, timeout=5, isolation_level=None)
        try:
            connection.execute("PRAGMA synchronous=FULL")
        except Exception:
            connection.close()
            raise
        return connection

    @staticmethod
    def _identity(fingerprint):
        if type(fingerprint) is not str or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
            raise ExternalActionGateError("Invalid capture credential identity")

    @staticmethod
    def _owner_identity(owner):
        if type(owner) is not str or str(uuid.UUID(owner)) != owner:
            raise ExternalActionGateError("Invalid capture credential owner")

    def acquire(self, fingerprint):
        try:
            self._identity(fingerprint)
            owner = str(uuid.uuid4())
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("""CREATE TABLE IF NOT EXISTS capture_credential_nonces (
                    credential_sha256 TEXT PRIMARY KEY, last_nonce INTEGER NOT NULL,
                    owner TEXT, state TEXT NOT NULL CHECK(state IN ('ready','active','review'))
                )""")
                row = connection.execute("SELECT last_nonce,owner,state FROM capture_credential_nonces WHERE credential_sha256=?",
                                         (fingerprint,)).fetchone()
                if row is None:
                    connection.execute("INSERT INTO capture_credential_nonces VALUES (?,0,?,'active')", (fingerprint, owner))
                else:
                    if (type(row[0]) is not int or not 0 <= row[0] < 2**63
                            or row[1] is not None or row[2] != "ready"):
                        raise ExternalActionGateError("Capture credential busy or requires review")
                    connection.execute("UPDATE capture_credential_nonces SET owner=?,state='active' WHERE credential_sha256=?",
                                       (owner, fingerprint))
                connection.commit()
            return owner
        except Exception:
            raise ExternalActionGateError("Capture credential unavailable or requires review") from None

    def next_nonce(self, fingerprint, owner):
        try:
            self._identity(fingerprint)
            self._owner_identity(owner)
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute("SELECT last_nonce,owner,state FROM capture_credential_nonces WHERE credential_sha256=?",
                                         (fingerprint,)).fetchone()
                if (row is None or row[1] != owner or row[2] != "active"
                        or type(row[0]) is not int or not 0 <= row[0] < 2**63):
                    raise ExternalActionGateError("Capture credential ownership lost")
                now = time.time_ns()
                if type(now) is not int or not 0 < now < 2**63:
                    raise ExternalActionGateError("Capture clock out of range")
                nonce = max(now, row[0] + 1)
                if nonce >= 2**63:
                    raise ExternalActionGateError("Capture nonce exhausted")
                connection.execute("UPDATE capture_credential_nonces SET last_nonce=? WHERE credential_sha256=?",
                                   (nonce, fingerprint))
                connection.commit()
            return nonce
        except Exception:
            raise ExternalActionGateError("Capture nonce unavailable") from None

    def finish(self, fingerprint, owner, *, success):
        try:
            self._identity(fingerprint)
            self._owner_identity(owner)
            if type(success) is not bool:
                raise ExternalActionGateError("Invalid capture completion")
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                changed = connection.execute("""UPDATE capture_credential_nonces SET owner=?,state=?
                    WHERE credential_sha256=? AND owner=? AND state='active'""",
                    (None if success else owner, "ready" if success else "review", fingerprint, owner)).rowcount
                if changed != 1:
                    raise ExternalActionGateError("Capture credential ownership lost")
                connection.commit()
        except Exception:
            raise ExternalActionGateError("Capture credential completion unconfirmed") from None


class ApprovedCaptureSequence:
    """One non-resumable bundle attempt using distinct, already-issued receipts.

    The caller authenticates the human and owns credentials, ACLs and the store.
    This is local controller wiring, not a deployed approval or discovery service.
    """

    def __init__(self, gate, receipt_ids, *, source_sha256, bundle_dir):
        if (type(receipt_ids) not in (list, tuple) or not 3 <= len(receipt_ids) <= 53
                or any(type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value)
                       for value in receipt_ids)
                or len(set(receipt_ids)) != len(receipt_ids)
                or type(source_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", source_sha256)):
            raise ExternalActionGateError("Invalid capture approval sequence")
        self._root = Path(bundle_dir).absolute()
        self._approvals = tuple(CaptureRequestApproval.for_prepared_export(
            gate, value, source_sha256=source_sha256, bundle_dir=self._root) for value in receipt_ids)
        self._position = 0
        self._started = False
        self._owner = None
        self._start_lock = threading.Lock()
        self._nonce_coordinator = CaptureNonceCoordinator(gate.database_path)

    def _active(self):
        if self._owner != threading.get_ident():
            raise ExternalActionGateError("Capture sequence is not active on this thread")

    def _current(self):
        self._active()
        if self._position >= len(self._approvals):
            raise ExternalActionGateError("No remaining capture request approval")
        return self._approvals[self._position]

    def _check(self, scope):
        return self._current().check(scope)

    def _consume(self, scope):
        result = self._current().consume(scope)
        if result is not True:
            raise ExternalActionGateError("Capture approval consumption not confirmed")
        self._position += 1
        return result

    def _destination(self, root):
        self._active()
        # All receipts share this context. Final writes still need its guard
        # after the final request has exhausted the ordered receipt list.
        return self._approvals[0].check_destination(root)

    def run(self, *, api_key, api_secret):
        """Never retain credentials on this object or reuse a started attempt."""
        result = {"schema": "kraken_approved_capture_sequence_v1", "status": "BLOCKED",
                  "consistent": False, "capture_custody_verified": False, "reasons": [],
                  "planned_request_count": len(self._approvals), "completed_request_approvals": 0,
                  "receipt_audit_required": True, "execution_authorized": False,
                  "journal_clear_authorized": False, "accounting_complete": False,
                  "provider_authenticity_verified": False}
        with self._start_lock:
            if self._started:
                return {**result, "reasons": ["capture_sequence_already_started"]}
            self._started = True
            self._owner = threading.get_ident()
        transport = None
        credential_owner = None
        fingerprint = None
        try:
            from execution.kraken_order_evidence_capture import (
                KrakenOrderEvidenceTransport, capture_order_bundle, verify_captured_bundle)
            self._destination(self._root)
            transport = KrakenOrderEvidenceTransport(
                api_key=api_key, api_secret=api_secret, approval_check=self._check,
                approval_consume=self._consume, destination_check=self._destination,
                nonce_provider=lambda key: self._nonce_coordinator.next_nonce(key, credential_owner))
            fingerprint = hashlib.sha256(api_key.encode()).hexdigest()
            credential_owner = self._nonce_coordinator.acquire(fingerprint)
            capture = capture_order_bundle(self._root, transport)
            result["capture_status"] = capture["status"]
            if capture["consistent"] is not True:
                result["reasons"] = list(capture["reasons"])
            elif self._position != len(self._approvals):
                result["reasons"] = ["capture_approval_sequence_not_exhausted"]
            else:
                self._destination(self._root)
                review = verify_captured_bundle(self._root)
                self._destination(self._root)
                if review.get("capture_custody_verified") is True and review.get("consistent") is True:
                    result.update(status="CAPTURED_CONSISTENT", consistent=True,
                                  capture_custody_verified=True,
                                  capture_manifest_sha256=review["capture_manifest_sha256"])
                else:
                    result["reasons"] = ["capture_custody_unverified"]
        except Exception:
            result["reasons"] = ["capture_sequence_failed"]
        finally:
            result["completed_request_approvals"] = self._position
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    result.update(status="BLOCKED", consistent=False, receipt_audit_required=True,
                                  reasons=["capture_transport_close_failed"])
            if credential_owner is not None:
                try:
                    self._nonce_coordinator.finish(fingerprint, credential_owner, success=result["consistent"] is True)
                except Exception:
                    result.update(status="BLOCKED", consistent=False,
                                  reasons=["capture_credential_completion_unconfirmed"])
            self._owner = None
        return result
