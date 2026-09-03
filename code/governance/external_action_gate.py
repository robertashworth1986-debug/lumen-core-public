from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


SCHEMA_VERSION = "lumencore.external_action_receipt.v1"
ALLOWED_ACTION_TYPES = {
    "publish_social",
    "send_email",
    "send_message",
    "submit_application",
    "rsvp_event",
    "spend_money",
    "accept_terms",
    "file_legal_record",
    "capture_order_evidence",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PROHIBITED_FIELDS = {
    "api_key",
    "access_token",
    "refresh_token",
    "client_secret",
    "password",
    "private_key",
    "recipient_email",
    "account_email",
}


class ExternalActionGateError(RuntimeError):
    """Fail-closed external-action authorization error."""


@dataclass(frozen=True)
class ConsumedReceipt:
    receipt_id: str
    action_type: str
    target_fingerprint: str
    artifact_sha256: str
    source_sha256: str
    consumed_utc: str


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _parse_utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExternalActionGateError(f"Invalid UTC timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ExternalActionGateError("UTC timestamps must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _format_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ExternalActionGateError("UTC timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_sha256(name: str, value: str) -> None:
    if not SHA256_RE.fullmatch(value):
        raise ExternalActionGateError(f"{name} must be a lowercase SHA-256 digest")


def fingerprint_target(target: str) -> str:
    """Return a stable target fingerprint; raw account or recipient data is never stored."""
    normalized = target.strip().casefold()
    if not normalized:
        raise ExternalActionGateError("A non-empty target is required")
    return _sha256_text(normalized)


def build_receipt_claims(
    *,
    action_type: str,
    target_fingerprint: str,
    artifact_sha256: str,
    source_sha256: str,
    approved_utc: str,
    expires_utc: str,
    nonce: str,
    approved_by_ref: str = "human_unlock",
) -> dict[str, Any]:
    if action_type not in ALLOWED_ACTION_TYPES:
        raise ExternalActionGateError(f"Unsupported action type: {action_type!r}")
    for name, value in (
        ("target_fingerprint", target_fingerprint),
        ("artifact_sha256", artifact_sha256),
        ("source_sha256", source_sha256),
    ):
        _require_sha256(name, value)
    if len(nonce.strip()) < 16:
        raise ExternalActionGateError("Nonce must contain at least 16 characters")
    if not approved_by_ref.strip():
        raise ExternalActionGateError("approved_by_ref is required")

    approved_at = _parse_utc(approved_utc)
    expires_at = _parse_utc(expires_utc)
    if expires_at <= approved_at:
        raise ExternalActionGateError("Receipt expiry must be after approval")

    claims: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "action_type": action_type,
        "target_fingerprint": target_fingerprint,
        "artifact_sha256": artifact_sha256,
        "source_sha256": source_sha256,
        "approved_utc": _format_utc(approved_at),
        "expires_utc": _format_utc(expires_at),
        "nonce": nonce,
        "approved_by_ref": approved_by_ref.strip(),
        "max_executions": 1,
    }
    claims["receipt_id"] = _sha256_text(_canonical_json(claims))
    return claims


def _assert_no_sensitive_fields(value: Any, prefix: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            location = f"{prefix}.{key}" if prefix else str(key)
            if str(key).casefold() in PROHIBITED_FIELDS:
                raise ExternalActionGateError(f"Sensitive field prohibited in receipt: {location}")
            _assert_no_sensitive_fields(item, location)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _assert_no_sensitive_fields(item, f"{prefix}[{index}]")


def _validate_receipt_claims(claims: Mapping[str, Any]) -> dict[str, Any]:
    supplied = dict(claims)
    _assert_no_sensitive_fields(supplied)
    required = {
        "schema",
        "action_type",
        "target_fingerprint",
        "artifact_sha256",
        "source_sha256",
        "approved_utc",
        "expires_utc",
        "nonce",
        "approved_by_ref",
        "max_executions",
        "receipt_id",
    }
    missing = sorted(required.difference(supplied))
    if missing:
        raise ExternalActionGateError(f"Receipt is missing required claims: {', '.join(missing)}")

    receipt_id = str(supplied["receipt_id"])
    body = {key: value for key, value in supplied.items() if key != "receipt_id"}
    if receipt_id != _sha256_text(_canonical_json(body)):
        raise ExternalActionGateError("Receipt hash does not match its claims")
    if supplied["schema"] != SCHEMA_VERSION or supplied["max_executions"] != 1:
        raise ExternalActionGateError("Unsupported receipt schema or execution count")

    canonical = build_receipt_claims(
        action_type=str(supplied["action_type"]),
        target_fingerprint=str(supplied["target_fingerprint"]),
        artifact_sha256=str(supplied["artifact_sha256"]),
        source_sha256=str(supplied["source_sha256"]),
        approved_utc=str(supplied["approved_utc"]),
        expires_utc=str(supplied["expires_utc"]),
        nonce=str(supplied["nonce"]),
        approved_by_ref=str(supplied["approved_by_ref"]),
    )
    if supplied != canonical:
        raise ExternalActionGateError("Receipt claims are not canonical")
    return supplied


class ExternalActionGate:
    """Atomic single-use receipt store for consequential external actions.

    The caller must authenticate HumanUnlock; a boolean is not authentication.
    The database and optional injected clock are trusted controller inputs.
    """

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS external_action_receipts (
                    receipt_id TEXT PRIMARY KEY,
                    claims_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('approved', 'consumed')),
                    issued_utc TEXT NOT NULL,
                    consumed_utc TEXT,
                    result_status TEXT,
                    result_sha256 TEXT
                )
                """
            )

    def issue(self, claims: Mapping[str, Any], *, human_unlock_verified: bool) -> str:
        if human_unlock_verified is not True:
            raise ExternalActionGateError("Fresh HumanUnlock approval is required")
        supplied = _validate_receipt_claims(claims)
        receipt_id = str(supplied["receipt_id"])
        claims_json = _canonical_json(supplied)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    INSERT INTO external_action_receipts
                    (receipt_id, claims_json, status, issued_utc)
                    VALUES (?, ?, 'approved', ?)
                    """,
                    (receipt_id, claims_json, str(supplied["approved_utc"])),
                )
                connection.commit()
            except sqlite3.IntegrityError as exc:
                connection.rollback()
                raise ExternalActionGateError("Receipt already exists") from exc
        return receipt_id

    def consume(
        self,
        receipt_id: str,
        *,
        expected_action_type: str,
        expected_target_fingerprint: str,
        expected_artifact_sha256: str,
        expected_source_sha256: str,
        now: datetime | None = None,
    ) -> ConsumedReceipt:
        return self._access_receipt(
            receipt_id, expected_action_type=expected_action_type,
            expected_target_fingerprint=expected_target_fingerprint,
            expected_artifact_sha256=expected_artifact_sha256,
            expected_source_sha256=expected_source_sha256, now=now, consume=True,
        )

    def check(
        self, receipt_id: str, *, expected_action_type: str,
        expected_target_fingerprint: str, expected_artifact_sha256: str,
        expected_source_sha256: str, now: datetime | None = None,
    ) -> None:
        """Validate an unused receipt without reserving it; consume before dispatch."""
        self._access_receipt(
            receipt_id, expected_action_type=expected_action_type,
            expected_target_fingerprint=expected_target_fingerprint,
            expected_artifact_sha256=expected_artifact_sha256,
            expected_source_sha256=expected_source_sha256, now=now, consume=False,
        )

    def _access_receipt(
        self, receipt_id: str, *, expected_action_type: str,
        expected_target_fingerprint: str, expected_artifact_sha256: str,
        expected_source_sha256: str, now: datetime | None, consume: bool,
    ) -> ConsumedReceipt | None:
        if now is not None and (
            not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None
        ):
            raise ExternalActionGateError("Consumption time must be timezone-aware")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A busy database can outlast approval. Sample the real clock only
            # after acquiring the write transaction, not before waiting for it.
            current = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
            consumed_utc = _format_utc(current)
            row = connection.execute(
                "SELECT * FROM external_action_receipts WHERE receipt_id = ?",
                (receipt_id,),
            ).fetchone()
            if row is None:
                connection.rollback()
                raise ExternalActionGateError("Receipt not found")
            try:
                claims = _validate_receipt_claims(json.loads(str(row["claims_json"])))
                if claims["receipt_id"] != receipt_id:
                    raise ExternalActionGateError("Stored receipt identifier does not match its claims")
            except (ExternalActionGateError, json.JSONDecodeError, TypeError, ValueError) as exc:
                connection.rollback()
                if isinstance(exc, ExternalActionGateError):
                    raise
                raise ExternalActionGateError("Stored receipt claims are invalid") from exc
            expected = {
                "action_type": expected_action_type,
                "target_fingerprint": expected_target_fingerprint,
                "artifact_sha256": expected_artifact_sha256,
                "source_sha256": expected_source_sha256,
            }
            mismatches = [key for key, value in expected.items() if claims.get(key) != value]
            if mismatches:
                connection.rollback()
                raise ExternalActionGateError(f"Receipt scope mismatch: {', '.join(mismatches)}")
            if row["status"] != "approved":
                connection.rollback()
                raise ExternalActionGateError("Receipt has already been consumed")
            if current < _parse_utc(str(claims["approved_utc"])):
                connection.rollback()
                raise ExternalActionGateError("Receipt approval time has not arrived")
            if current >= _parse_utc(str(claims["expires_utc"])):
                connection.rollback()
                raise ExternalActionGateError("Receipt has expired")
            if not consume:
                connection.rollback()
                return None
            updated = connection.execute(
                """
                UPDATE external_action_receipts
                SET status = 'consumed', consumed_utc = ?
                WHERE receipt_id = ? AND status = 'approved'
                """,
                (consumed_utc, receipt_id),
            ).rowcount
            if updated != 1:
                connection.rollback()
                raise ExternalActionGateError("Receipt consumption race detected")
            connection.commit()
        return ConsumedReceipt(
            receipt_id=receipt_id,
            action_type=expected_action_type,
            target_fingerprint=expected_target_fingerprint,
            artifact_sha256=expected_artifact_sha256,
            source_sha256=expected_source_sha256,
            consumed_utc=consumed_utc,
        )

    def record_result(self, receipt_id: str, *, status: str, result_sha256: str) -> None:
        if status not in {"succeeded", "failed", "unknown"}:
            raise ExternalActionGateError("Unsupported external result status")
        _require_sha256("result_sha256", result_sha256)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                """
                UPDATE external_action_receipts
                SET result_status = ?, result_sha256 = ?
                WHERE receipt_id = ? AND status = 'consumed' AND result_status IS NULL
                """,
                (status, result_sha256, receipt_id),
            ).rowcount
            if updated != 1:
                connection.rollback()
                raise ExternalActionGateError("Result can be recorded exactly once after consumption")
            connection.commit()
