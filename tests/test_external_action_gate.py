from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "code"
if str(CODE) not in sys.path:
    sys.path.insert(0, str(CODE))

from governance.external_action_gate import (  # noqa: E402
    ExternalActionGate,
    ExternalActionGateError,
    build_receipt_claims,
    fingerprint_target,
)


HASH_A = "a" * 64
HASH_B = "b" * 64


def _claims(now: datetime) -> dict[str, object]:
    return build_receipt_claims(
        action_type="publish_social",
        target_fingerprint=fingerprint_target("platform-account-ref"),
        artifact_sha256=HASH_A,
        source_sha256=HASH_B,
        approved_utc=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        expires_utc=(now + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        nonce="nonce-1234567890abcdef",
    )


def test_receipt_is_exactly_bound_and_single_use(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    consumed = gate.consume(
        receipt_id,
        expected_action_type="publish_social",
        expected_target_fingerprint=str(claims["target_fingerprint"]),
        expected_artifact_sha256=HASH_A,
        expected_source_sha256=HASH_B,
        now=now + timedelta(minutes=1),
    )
    assert consumed.receipt_id == receipt_id

    with pytest.raises(ExternalActionGateError, match="already been consumed"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=2),
        )


def test_scope_mismatch_and_expiry_fail_closed(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    with pytest.raises(ExternalActionGateError, match="artifact_sha256"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256="c" * 64,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=1),
        )
    with pytest.raises(ExternalActionGateError, match="expired"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=11),
        )


def test_scope_mismatch_rolls_back_without_burning_receipt(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    with pytest.raises(ExternalActionGateError, match="source_sha256"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256="c" * 64,
            now=now + timedelta(minutes=1),
        )

    consumed = gate.consume(
        receipt_id,
        expected_action_type="publish_social",
        expected_target_fingerprint=str(claims["target_fingerprint"]),
        expected_artifact_sha256=HASH_A,
        expected_source_sha256=HASH_B,
        now=now + timedelta(minutes=2),
    )
    assert consumed.receipt_id == receipt_id


def test_exact_expiry_boundary_fails_closed(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    with pytest.raises(ExternalActionGateError, match="expired"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=10),
        )


def test_unlock_and_secret_boundaries_are_enforced(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    with pytest.raises(ExternalActionGateError, match="HumanUnlock"):
        gate.issue(claims, human_unlock_verified=False)

    claims["api_key"] = "must-never-persist"
    with pytest.raises(ExternalActionGateError, match="Sensitive field"):
        gate.issue(claims, human_unlock_verified=True)
    assert "must-never-persist" not in (tmp_path / "gate.sqlite3").read_bytes().decode(
        "latin-1", errors="ignore"
    )

    nested_claims = _claims(now)
    nested_claims["context"] = {"delivery": [{"recipient_email": "must-never-persist"}]}
    with pytest.raises(ExternalActionGateError, match=r"context\.delivery\[0\]\.recipient_email"):
        gate.issue(nested_claims, human_unlock_verified=True)


def test_persisted_claim_tampering_is_detected_before_consumption(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    database_path = tmp_path / "gate.sqlite3"
    gate = ExternalActionGate(database_path)
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    tampered = dict(claims)
    tampered["expires_utc"] = (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE external_action_receipts SET claims_json = ? WHERE receipt_id = ?",
            (json.dumps(tampered, sort_keys=True, separators=(",", ":")), receipt_id),
        )

    with pytest.raises(ExternalActionGateError, match="Receipt hash"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=11),
        )


def test_malformed_persisted_claim_shape_fails_with_gate_error(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    database_path = tmp_path / "gate.sqlite3"
    gate = ExternalActionGate(database_path)
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE external_action_receipts SET claims_json = ? WHERE receipt_id = ?",
            ('["not-a-key-value-pair"]', receipt_id),
        )

    with pytest.raises(ExternalActionGateError, match="Stored receipt claims are invalid"):
        gate.consume(
            receipt_id,
            expected_action_type="publish_social",
            expected_target_fingerprint=str(claims["target_fingerprint"]),
            expected_artifact_sha256=HASH_A,
            expected_source_sha256=HASH_B,
            now=now + timedelta(minutes=1),
        )


def test_concurrent_consumption_allows_one_winner(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)

    def consume_once() -> str:
        try:
            gate.consume(
                receipt_id,
                expected_action_type="publish_social",
                expected_target_fingerprint=str(claims["target_fingerprint"]),
                expected_artifact_sha256=HASH_A,
                expected_source_sha256=HASH_B,
                now=now + timedelta(minutes=1),
            )
            return "consumed"
        except ExternalActionGateError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: consume_once(), range(2)))
    assert sorted(outcomes) == ["consumed", "rejected"]


def test_result_receipt_is_hash_only_and_one_time(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(now)
    receipt_id = gate.issue(claims, human_unlock_verified=True)
    gate.consume(
        receipt_id,
        expected_action_type="publish_social",
        expected_target_fingerprint=str(claims["target_fingerprint"]),
        expected_artifact_sha256=HASH_A,
        expected_source_sha256=HASH_B,
        now=now + timedelta(minutes=1),
    )
    result_hash = hashlib.sha256(b"bounded-result-receipt").hexdigest()
    gate.record_result(receipt_id, status="succeeded", result_sha256=result_hash)
    with pytest.raises(ExternalActionGateError, match="exactly once"):
        gate.record_result(receipt_id, status="failed", result_sha256=result_hash)

    with sqlite3.connect(tmp_path / "gate.sqlite3") as connection:
        row = connection.execute(
            "SELECT status, result_status, result_sha256 FROM external_action_receipts"
        ).fetchone()
    assert row == ("consumed", "succeeded", result_hash)


def test_result_cannot_be_recorded_before_consumption(tmp_path: Path) -> None:
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    receipt_id = gate.issue(_claims(now), human_unlock_verified=True)

    with pytest.raises(ExternalActionGateError, match="after consumption"):
        gate.record_result(receipt_id, status="succeeded", result_sha256=HASH_A)


@pytest.mark.parametrize("approval", [False, None, 0, 1, "true", "false", [True], {"approved": True}])
def test_only_literal_human_unlock_can_issue(tmp_path, approval):
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    with pytest.raises(ExternalActionGateError, match="HumanUnlock"):
        gate.issue(_claims(datetime(2026, 9, 3, tzinfo=timezone.utc)), human_unlock_verified=approval)
    with sqlite3.connect(gate.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM external_action_receipts").fetchone()[0] == 0


def consume_at(gate, claims, now):
    return gate.consume(
        str(claims["receipt_id"]), expected_action_type="publish_social",
        expected_target_fingerprint=str(claims["target_fingerprint"]),
        expected_artifact_sha256=HASH_A, expected_source_sha256=HASH_B, now=now,
    )


def test_future_approval_rejected_without_burning_receipt(tmp_path):
    approved = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(approved)
    gate.issue(claims, human_unlock_verified=True)
    with pytest.raises(ExternalActionGateError, match="approval time has not arrived"):
        consume_at(gate, claims, approved - timedelta(microseconds=1))
    with sqlite3.connect(gate.database_path) as connection:
        assert connection.execute("SELECT status, consumed_utc FROM external_action_receipts").fetchone() == ("approved", None)
    assert consume_at(gate, claims, approved).receipt_id == claims["receipt_id"]


@pytest.mark.parametrize("invalid_time", [datetime(2026, 9, 3, 12), False, 0, "2026-09-03T12:00:00Z"])
def test_ambiguous_consumption_clock_is_rejected(tmp_path, invalid_time):
    approved = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(approved)
    gate.issue(claims, human_unlock_verified=True)
    with pytest.raises(ExternalActionGateError, match="timezone-aware"):
        consume_at(gate, claims, invalid_time)
    assert consume_at(gate, claims, approved).receipt_id == claims["receipt_id"]


def test_consumption_clock_compares_offsets_as_instants(tmp_path):
    approved = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(approved)
    gate.issue(claims, human_unlock_verified=True)
    local_time = approved.astimezone(timezone(timedelta(hours=-5)))
    consumed = consume_at(gate, claims, local_time)
    assert consumed.consumed_utc == "2026-09-03T12:00:00Z"


def test_real_clock_is_sampled_after_transaction_wait(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import governance.external_action_gate as module

    approved = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)
    gate = ExternalActionGate(tmp_path / "gate.sqlite3")
    claims = _claims(approved)
    gate.issue(claims, human_unlock_verified=True)
    clock = [approved]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    original_connect = gate._connect

    class DelayedTransaction:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, *args):
            result = self.connection.execute(sql, *args)
            if sql == "BEGIN IMMEDIATE":
                clock[0] = approved + timedelta(minutes=11)
            return result

        def __getattr__(self, key):
            return getattr(self.connection, key)

    @contextmanager
    def delayed_connect():
        with original_connect() as connection:
            yield DelayedTransaction(connection)

    monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(gate, "_connect", delayed_connect)
    with pytest.raises(ExternalActionGateError, match="expired"):
        consume_at(gate, claims, None)
    with sqlite3.connect(gate.database_path) as connection:
        assert connection.execute("SELECT status, consumed_utc FROM external_action_receipts").fetchone() == ("approved", None)
