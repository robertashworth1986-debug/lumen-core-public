from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


SCHEMA = "luma_live_operator_queue_v2"
ARCHIVE_SCHEMA = "luma_live_operator_queue_archive_event_v1"
DEFAULT_TTL_SECONDS = 900.0


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_utc(value: Any) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"queue payload must be a JSON object: {path}")
    return payload


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _last_archive_terminal(path: Path) -> str:
    if not path.exists():
        return "0" * 64
    terminal = "0" * 64
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict) and str(row.get("terminal_sha256") or ""):
                terminal = str(row["terminal_sha256"])
    return terminal


def _archive_event_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    event_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict) and str(row.get("event_id") or ""):
                event_ids.add(str(row["event_id"]))
    return event_ids


def verify_archive(path: Path) -> dict[str, Any]:
    expected_previous = "0" * 64
    row_count = 0
    invalid_rows = 0
    errors: list[str] = []
    if not path.exists():
        return {
            "path": str(path),
            "present": False,
            "row_count": 0,
            "invalid_rows": 0,
            "chain_valid": True,
            "terminal_sha256": expected_previous,
            "errors": [],
        }

    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            row_count += 1
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("archive row is not an object")
                event_core = {
                    key: value
                    for key, value in row.items()
                    if key not in {"event_sha256", "terminal_sha256"}
                }
                snapshot = row.get("snapshot")
                snapshot_sha256 = sha256_value(snapshot)
                if snapshot_sha256 != str(row.get("snapshot_sha256") or ""):
                    raise ValueError("snapshot hash mismatch")
                expected_event_id = hashlib.sha256(
                    f"{snapshot_sha256}|{row.get('reason')}".encode("ascii")
                ).hexdigest()
                if expected_event_id != str(row.get("event_id") or ""):
                    raise ValueError("event id mismatch")
                if str(row.get("previous_terminal_sha256") or "") != expected_previous:
                    raise ValueError("previous terminal mismatch")
                event_sha256 = sha256_value(event_core)
                if event_sha256 != str(row.get("event_sha256") or ""):
                    raise ValueError("event hash mismatch")
                terminal = hashlib.sha256(
                    f"{expected_previous}|{event_sha256}".encode("ascii")
                ).hexdigest()
                if terminal != str(row.get("terminal_sha256") or ""):
                    raise ValueError("terminal hash mismatch")
                expected_previous = terminal
            except Exception as exc:
                invalid_rows += 1
                errors.append(f"line {line_number}: {exc}")

    return {
        "path": str(path),
        "present": True,
        "row_count": row_count,
        "invalid_rows": invalid_rows,
        "chain_valid": invalid_rows == 0,
        "terminal_sha256": expected_previous,
        "errors": errors,
    }


def archive_snapshot(
    archive_path: Path,
    snapshot: dict[str, Any],
    *,
    reason: str,
    observed_utc: datetime,
    removed_ticket_count: int,
) -> dict[str, Any]:
    snapshot_sha256 = sha256_value(snapshot)
    event_id = hashlib.sha256(f"{snapshot_sha256}|{reason}".encode("ascii")).hexdigest()
    if event_id in _archive_event_ids(archive_path):
        return {
            "event_id": event_id,
            "snapshot_sha256": snapshot_sha256,
            "archive_appended": False,
            "terminal_sha256": _last_archive_terminal(archive_path),
        }

    previous_terminal = _last_archive_terminal(archive_path)
    event_core = {
        "schema": ARCHIVE_SCHEMA,
        "event_id": event_id,
        "observed_utc": iso_utc(observed_utc),
        "reason": reason,
        "removed_ticket_count": int(removed_ticket_count),
        "snapshot_sha256": snapshot_sha256,
        "previous_terminal_sha256": previous_terminal,
        "snapshot": snapshot,
    }
    event_sha256 = sha256_value(event_core)
    terminal_sha256 = hashlib.sha256(
        f"{previous_terminal}|{event_sha256}".encode("ascii")
    ).hexdigest()
    event = {
        **event_core,
        "event_sha256": event_sha256,
        "terminal_sha256": terminal_sha256,
    }
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with archive_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, sort_keys=True, ensure_ascii=True))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return {
        "event_id": event_id,
        "snapshot_sha256": snapshot_sha256,
        "archive_appended": True,
        "terminal_sha256": terminal_sha256,
    }


def ticket_expiry(
    ticket: dict[str, Any],
    *,
    fallback_timestamp: Any,
    ttl_seconds: float,
) -> datetime | None:
    del fallback_timestamp
    explicit = parse_utc(ticket.get("expires_utc"))
    if explicit is not None:
        return explicit
    created = parse_utc(ticket.get("timestamp_utc") or ticket.get("timestamp"))
    if created is None:
        return None
    return created + timedelta(seconds=ttl_seconds)


def prepare_active_ticket(
    ticket: dict[str, Any],
    *,
    fallback_timestamp: Any,
    ttl_seconds: float,
) -> dict[str, Any]:
    prepared = dict(ticket)
    expiry = ticket_expiry(
        ticket,
        fallback_timestamp=fallback_timestamp,
        ttl_seconds=ttl_seconds,
    )
    if expiry is not None:
        prepared["expires_utc"] = iso_utc(expiry)
    return prepared


def write_queue_snapshot(
    queue_path: Path,
    archive_path: Path,
    payload: dict[str, Any],
    *,
    reason: str,
    observed_utc: datetime | None = None,
) -> dict[str, Any]:
    observed = observed_utc or now_utc()
    previous = load_object(queue_path)
    previous_tickets = previous.get("tickets") if isinstance(previous.get("tickets"), list) else []
    new_tickets = payload.get("tickets") if isinstance(payload.get("tickets"), list) else []
    if int(payload.get("queue_count", -1)) != len(new_tickets):
        raise ValueError("queue_count must equal len(tickets)")
    if payload.get("queue_enabled") is False and new_tickets:
        raise ValueError("disabled operator queue cannot contain active tickets")

    previous_reconciliation = (
        previous.get("last_reconciliation")
        if isinstance(previous.get("last_reconciliation"), dict)
        else {}
    )
    archive_receipt: dict[str, Any] = {
        "event_id": previous_reconciliation.get("archive_event_id"),
        "snapshot_sha256": None,
        "archive_appended": False,
        "terminal_sha256": _last_archive_terminal(archive_path),
    }
    if previous_tickets and sha256_value(previous) != sha256_value(payload):
        archive_receipt = archive_snapshot(
            archive_path,
            previous,
            reason=reason,
            observed_utc=observed,
            removed_ticket_count=len(previous_tickets),
        )

    reconciliation = payload.get("last_reconciliation")
    if isinstance(reconciliation, dict):
        reconciliation["archive_event_id"] = archive_receipt["event_id"]
        reconciliation["archive_terminal_sha256"] = archive_receipt["terminal_sha256"]
    changed = sha256_value(previous) != sha256_value(payload)
    atomic_write_json(queue_path, payload)
    return {
        "changed": changed,
        "queue_path": str(queue_path),
        "archive_path": str(archive_path),
        "prior_queue_sha256": sha256_value(previous) if previous else None,
        "current_queue_sha256": sha256_value(payload),
        "prior_ticket_count": len(previous_tickets),
        "current_ticket_count": len(new_tickets),
        "archive": archive_receipt,
        "execution_authorized": False,
    }


def reconcile_existing_queue(
    queue_path: Path,
    archive_path: Path,
    *,
    queue_enabled: bool,
    ttl_seconds: float = DEFAULT_TTL_SECONDS,
    observed_utc: datetime | None = None,
    source: str = "operator_queue_lifecycle",
) -> dict[str, Any]:
    observed = observed_utc or now_utc()
    ttl_seconds = max(float(ttl_seconds), 1.0)
    previous = load_object(queue_path)
    tickets = previous.get("tickets") if isinstance(previous.get("tickets"), list) else []
    expected_empty_status = "EMPTY" if queue_enabled else "DISABLED"
    previous_reconciliation = (
        previous.get("last_reconciliation")
        if isinstance(previous.get("last_reconciliation"), dict)
        else {}
    )
    if (
        previous.get("schema") == SCHEMA
        and previous.get("queue_enabled") is bool(queue_enabled)
        and str(previous.get("queue_status") or "").upper() == expected_empty_status
        and int(previous.get("queue_count") or 0) == 0
        and not tickets
        and previous_reconciliation.get("execution_authorized") is False
    ):
        archive_verification = verify_archive(archive_path)
        return {
            "changed": False,
            "queue_path": str(queue_path),
            "archive_path": str(archive_path),
            "prior_queue_sha256": sha256_value(previous),
            "current_queue_sha256": sha256_value(previous),
            "prior_ticket_count": 0,
            "current_ticket_count": 0,
            "archive": {
                "event_id": previous_reconciliation.get("archive_event_id"),
                "snapshot_sha256": None,
                "archive_appended": False,
                "terminal_sha256": archive_verification["terminal_sha256"],
            },
            "execution_authorized": False,
            "classification": expected_empty_status,
            "expired_ticket_count": 0,
            "malformed_ticket_count": 0,
            "resolved_ticket_count": 0,
        }
    fallback_timestamp = previous.get("generated_utc")
    active: list[dict[str, Any]] = []
    expired_count = 0
    malformed_count = 0
    resolved_count = 0

    for ticket in tickets:
        if not isinstance(ticket, dict):
            malformed_count += 1
            continue
        state = str(ticket.get("decision_state") or ticket.get("approval_state") or "").upper()
        if not state.startswith("PENDING"):
            resolved_count += 1
            continue
        expiry = ticket_expiry(
            ticket,
            fallback_timestamp=fallback_timestamp,
            ttl_seconds=ttl_seconds,
        )
        if not queue_enabled:
            expired_count += 1
            continue
        if expiry is None:
            malformed_count += 1
            continue
        if expiry <= observed:
            expired_count += 1
            continue
        active.append(
            prepare_active_ticket(
                ticket,
                fallback_timestamp=fallback_timestamp,
                ttl_seconds=ttl_seconds,
            )
        )

    removal_count = len(tickets) - len(active)
    status = "ACTIVE" if active else ("EMPTY" if queue_enabled else "DISABLED")
    reason = (
        "QUEUE_DISABLED_FAIL_CLOSED"
        if not queue_enabled
        else "TTL_OR_STATE_RECONCILIATION"
    )
    payload = {
        "generated_utc": iso_utc(observed),
        "schema": SCHEMA,
        "source": source,
        "scope": str(previous.get("scope") or "execution_cycle"),
        "queue_enabled": bool(queue_enabled),
        "queue_status": status,
        "queue_ttl_seconds": ttl_seconds,
        "selected_symbol": str(previous.get("selected_symbol") or "") if active else "",
        "symbol_source": str(previous.get("symbol_source") or "none") if active else "none",
        "queue_count": len(active),
        "evidence_paths": {
            "queue_file": str(queue_path),
            "archive_file": str(archive_path),
        },
        "last_reconciliation": {
            "reason": reason,
            "observed_utc": iso_utc(observed),
            "prior_ticket_count": len(tickets),
            "active_ticket_count": len(active),
            "expired_ticket_count": expired_count,
            "resolved_ticket_count": resolved_count,
            "malformed_ticket_count": malformed_count,
            "execution_authorized": False,
        },
        "tickets": active,
    }
    receipt = write_queue_snapshot(
        queue_path,
        archive_path,
        payload,
        reason=reason,
        observed_utc=observed,
    )
    receipt["current_queue_sha256"] = sha256_value(payload)
    receipt["current_ticket_count"] = len(active)
    receipt["classification"] = status
    receipt["expired_ticket_count"] = expired_count
    receipt["malformed_ticket_count"] = malformed_count
    receipt["resolved_ticket_count"] = resolved_count
    return receipt


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Reconcile the fail-closed live operator queue.")
    root = Path(__file__).resolve().parents[2]
    parser.add_argument(
        "--queue",
        type=Path,
        default=root / "out" / "execution" / "live_operator_approval_queue.json",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=root / "out" / "execution" / "live_operator_approval_queue_archive.jsonl",
    )
    parser.add_argument(
        "--runtime",
        type=Path,
        default=root / "config" / "runtime_control.json",
    )
    parser.add_argument("--ttl-seconds", type=float)
    parser.add_argument("--now-utc")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime = load_object(args.runtime)
    queue_enabled = runtime.get("live_operator_queue_enabled") is True
    ttl_seconds = (
        float(args.ttl_seconds)
        if args.ttl_seconds is not None
        else float(runtime.get("live_operator_queue_ttl_sec", DEFAULT_TTL_SECONDS))
    )
    observed = parse_utc(args.now_utc) if args.now_utc else now_utc()
    if observed is None:
        raise SystemExit("--now-utc must be an ISO-8601 timestamp")
    receipt = reconcile_existing_queue(
        args.queue,
        args.archive,
        queue_enabled=queue_enabled,
        ttl_seconds=ttl_seconds,
        observed_utc=observed,
    )
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
