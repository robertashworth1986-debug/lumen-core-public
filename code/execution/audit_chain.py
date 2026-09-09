import hashlib
import json
import math
import os
import stat
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, Any, Optional

try:
    from .append_lock import exclusive_append_lock
except ImportError:
    from append_lock import exclusive_append_lock


MAX_CHAIN_BYTES = 128 * 1024 * 1024
MAX_EVENT_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64
LOCK_TIMEOUT_SECONDS = 5.0


class AuditChainError(ValueError):
    """Fixed, payload-free failure reason; existing history is never repaired here."""

    def __init__(self, reason: str, line: int | None = None):
        super().__init__(reason)
        self.line = line


class AuditAppendUncertainError(AuditChainError):
    """A write or sync failed: inspect history before considering any retry."""


def _json_value(value: Any, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise AuditChainError("json_depth_limit")
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise AuditChainError("json_string_keys_required")
            _json_value(child, depth + 1)
    elif type(value) is list:
        for child in value:
            _json_value(child, depth + 1)
    elif type(value) is float:
        if not math.isfinite(value):
            raise AuditChainError("json_nonfinite_number")
    elif value is not None and type(value) not in (str, int, bool):
        raise AuditChainError("json_value_type_invalid")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AuditChainError("json_duplicate_member")
        result[key] = value
    return result


def _reject_constant(value):
    raise AuditChainError("json_nonfinite_number")


def _exact_float(value):
    parsed = float(value)
    if not math.isfinite(parsed) or Decimal(value) != Decimal(str(parsed)):
        raise AuditChainError("json_unrepresentable_number")
    return parsed


def _canonical(value: Any) -> str:
    _json_value(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _event_fields(event_type: Any, timestamp: Any, payload: Any) -> None:
    if not isinstance(event_type, str) or not event_type.strip() or len(event_type) > 256:
        raise AuditChainError("event_type_invalid")
    if not isinstance(timestamp, str) or not timestamp or len(timestamp) > 64:
        raise AuditChainError("event_timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AuditChainError("event_timestamp_invalid") from None
    if type(payload) is not dict:
        raise AuditChainError("event_payload_object_required")
    _json_value(payload)


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _regular(info) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise AuditChainError("chain_regular_unaliased_file_required")


def _scan(path: Path, *, allow_missing: bool = False) -> dict:
    try:
        before = path.lstat()
    except FileNotFoundError:
        if not allow_missing:
            raise AuditChainError("chain_missing") from None
        return {"event_count": 0, "source_bytes": 0, "source_sha256": None,
                "last_event_hash": "GENESIS", "signature": None}
    _regular(before)
    if before.st_size > MAX_CHAIN_BYTES:
        raise AuditChainError("chain_byte_limit")
    digest = hashlib.sha256()
    previous, count, consumed = "GENESIS", 0, 0
    with path.open("rb") as stream:
        if _signature(os.fstat(stream.fileno())) != _signature(before):
            raise AuditChainError("chain_changed_during_read")
        while raw := stream.readline(MAX_EVENT_BYTES + 1):
            consumed += len(raw)
            if len(raw) > MAX_EVENT_BYTES or consumed > MAX_CHAIN_BYTES:
                raise AuditChainError("chain_byte_limit", count + 1)
            if not raw.endswith(b"\n"):
                raise AuditChainError("chain_incomplete_last_line", count + 1)
            try:
                row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                 parse_constant=_reject_constant, parse_float=_exact_float)
                if type(row) is not dict or set(row) != {
                    "event_type", "event_time_utc", "payload", "prev_hash", "event_hash"
                }:
                    raise AuditChainError("chain_event_shape_invalid")
                _event_fields(row["event_type"], row["event_time_utc"], row["payload"])
                if row["prev_hash"] != previous:
                    raise AuditChainError("chain_link_mismatch")
                body = {key: value for key, value in row.items() if key != "event_hash"}
                expected = hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()
                if row["event_hash"] != expected:
                    raise AuditChainError("chain_event_hash_mismatch")
            except AuditChainError as exc:
                raise AuditChainError(str(exc), count + 1) from None
            except (ValueError, TypeError, RecursionError, OverflowError):
                raise AuditChainError("chain_json_invalid", count + 1) from None
            previous = expected
            count += 1
            digest.update(raw)
        after = os.fstat(stream.fileno())
    if (_signature(before) != _signature(after) or consumed != before.st_size
            or _signature(path.lstat()) != _signature(before)):
        raise AuditChainError("chain_changed_during_read")
    return {"event_count": count, "source_bytes": consumed, "source_sha256": digest.hexdigest(),
            "last_event_hash": previous, "signature": _signature(after)}


def verify_chain(path: Path) -> dict:
    """Read-only, redacted chain check. No lock, repair, reset or payload output."""
    result = {"schema": "execution_audit_chain_verification_v1",
              "generated_utc": datetime.now(timezone.utc).isoformat(), "status": "BLOCKED",
              "gate_pass": False, "event_count": None, "source_bytes": None,
              "source_sha256": None, "last_event_hash": None, "errors": [],
              "first_failure_line": None,
              "execution_authorized": False, "provider_authenticity_verified": False}
    try:
        checked = _scan(Path(path))
        checked.pop("signature")
        result.update(checked)
        result.update(status="PASS" if checked["event_count"] else "EMPTY",
                      gate_pass=checked["event_count"] > 0)
    except AuditChainError as exc:
        result["errors"] = [str(exc)]
        result["first_failure_line"] = exc.line
        if str(exc) == "chain_missing":
            result["status"] = "MISSING"
    except OSError:
        result["errors"] = ["chain_read_failed"]
    return result


class AuditChain:
    """Bounded hash chain with serialized, verified cooperative appends.

    Hashes do not authenticate a producer. Old/noncooperating writers must be
    stopped under a separately approved cutover before this protects a runtime.
    """

    def __init__(self, chain_file: Path):
        path = Path(chain_file).absolute()
        self.chain_file = path.parent.resolve() / path.name
        self._last_hash = self._bootstrap_last_hash()

    def _lock(self):
        # No automatic stale-lock unlink: ambiguous interrupted writers need review.
        return exclusive_append_lock(
            Path(str(self.chain_file) + ".append.lock"), timeout_seconds=LOCK_TIMEOUT_SECONDS,
            stale_after_seconds=float("inf"), error_type=AuditChainError,
            error_message="chain_lock_unavailable",
        )

    def _bootstrap_last_hash(self) -> str:
        try:
            with self._lock():
                return _scan(self.chain_file, allow_missing=True)["last_event_hash"]
        except OSError:
            raise AuditChainError("chain_read_failed") from None

    @staticmethod
    def _canonical(obj: Dict[str, Any]) -> str:
        return _canonical(obj)

    def append(self, event_type: str, payload: Dict[str, Any], event_time_utc: Optional[str] = None) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat() if event_time_utc is None else event_time_utc
        _event_fields(event_type, ts, payload)
        try:
            # Own an immutable JSON snapshot before waiting on another writer.
            payload_json = self._canonical(payload)
            if len(payload_json.encode("utf-8")) > MAX_EVENT_BYTES:
                raise AuditChainError("event_byte_limit")
            captured = json.loads(payload_json)
            with self._lock():
                checked = _scan(self.chain_file, allow_missing=True)
                body = {"event_type": event_type, "event_time_utc": ts,
                        "payload": captured, "prev_hash": checked["last_event_hash"]}
                digest = hashlib.sha256(self._canonical(body).encode("utf-8")).hexdigest()
                row = {**body, "event_hash": digest}
                raw = (self._canonical(row) + "\n").encode("utf-8")
                if len(raw) > MAX_EVENT_BYTES or checked["source_bytes"] + len(raw) > MAX_CHAIN_BYTES:
                    raise AuditChainError("event_or_chain_byte_limit")
                flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
                if checked["signature"] is None:
                    flags |= os.O_CREAT | os.O_EXCL
                descriptor = os.open(self.chain_file, flags, 0o600)
                try:
                    info = os.fstat(descriptor)
                    _regular(info)
                    if checked["signature"] is not None and _signature(info) != checked["signature"]:
                        raise AuditChainError("chain_changed_before_append")
                    if _signature(self.chain_file.lstat()) != _signature(info):
                        raise AuditChainError("chain_changed_before_append")
                    try:
                        offset = 0
                        while offset < len(raw):
                            written = os.write(descriptor, raw[offset:])
                            if written <= 0:
                                raise OSError
                            offset += written
                        os.fsync(descriptor)
                    except OSError:
                        raise AuditAppendUncertainError("chain_append_outcome_uncertain") from None
                finally:
                    os.close(descriptor)
                self._last_hash = digest
                return row
        except AuditChainError:
            raise
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            raise AuditChainError("chain_append_failed") from None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
