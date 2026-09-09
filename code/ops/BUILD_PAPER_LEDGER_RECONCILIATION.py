from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
OUT_EXEC = ROOT / "out" / "execution"
PAPER_LEDGER = ROOT / "out" / "paper_trade_ledger.jsonl"
REAL_API_LEDGER = ROOT / "out" / "paper_trade_real_api_ledger.jsonl"
PAPER_CANONICAL = OUT_EXEC / "paper_trade_ledger_canonical.jsonl"
REAL_API_CANONICAL = OUT_EXEC / "paper_trade_real_api_ledger_canonical.jsonl"
RECEIPT_FILE = OUT_EXEC / "paper_ledger_reconciliation.json"
POLICY_VERSION = "strict_fill_identity_v2"
MAX_CANONICAL_REVIEW_BYTES = 128 * 1024 * 1024
MAX_CANONICAL_ROW_BYTES = 4 * 1024 * 1024


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            Path(tmp_name).unlink()
        except FileNotFoundError:
            pass


def _fill_identity(row: dict[str, Any]) -> str:
    value = row.get("fill_id")
    return value if isinstance(value, str) and value and value == value.strip() else ""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_member")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError("nonfinite_json_number")


def _exact_float(value: str) -> float:
    parsed = float(value)
    # Never collapse distinct financial values through float overflow or rounding.
    if not math.isfinite(parsed) or Decimal(value) != Decimal(str(parsed)):
        raise ValueError("unrepresentable_json_number")
    return parsed


def _paths_alias(source: Path, canonical: Path) -> bool:
    return source.resolve() == canonical.resolve() or (
        source.exists() and canonical.exists() and source.samefile(canonical)
    )


def verify_canonical_ledger(
    canonical: Path, record: dict[str, Any], *, root: Path = ROOT
) -> dict[str, Any]:
    """Read-only byte/identity verification of one published canonical view."""
    result: dict[str, Any] = {
        "schema": "paper_canonical_ledger_verification_v1",
        "gate_pass": False,
        "errors": [],
        "consumed_sha256": None,
        "consumed_bytes": 0,
        "row_count": 0,
        "fill_count": 0,
        "unique_fill_count": 0,
        "invalid_row_count": 0,
        "duplicate_fill_count": 0,
        "missing_fill_id_count": 0,
        "provider_authenticity_verified": False,
        "completed_round_trips_verified": False,
        "execution_authorized": False,
    }
    errors = result["errors"]
    if not isinstance(record, dict):
        errors.append("reconciliation_record_missing")
        return result
    try:
        expected_path = canonical.resolve().relative_to(root.resolve()).as_posix()
        if canonical.is_symlink() or not canonical.is_file():
            errors.append("canonical_not_regular_local_file")
            return result
        if record.get("canonical_path") != expected_path:
            errors.append("canonical_path_mismatch")
        if record.get("status") != "PASS" or record.get("canonical_published") is not True:
            errors.append("canonical_not_published")
        if record.get("policy_version") != POLICY_VERSION:
            errors.append("reconciliation_policy_mismatch")
        for field in ("source_invalid_rows", "source_conflicting_fill_rows", "source_missing_fill_id_rows", "canonical_duplicate_fill_rows"):
            if type(record.get(field)) is not int or record[field] != 0:
                errors.append(field + "_not_zero")
        source_hash = record.get("source_sha256")
        if (not isinstance(source_hash, str) or len(source_hash) != 64
                or any(char not in "0123456789abcdef" for char in source_hash)
                or source_hash != record.get("consumed_source_sha256")):
            errors.append("source_consumption_hash_unbound")
        before = canonical.stat()
        if before.st_size > MAX_CANONICAL_REVIEW_BYTES:
            errors.append("canonical_byte_limit")
            return result
        digest = hashlib.sha256()
        fill_ids: set[str] = set()
        with canonical.open("rb") as stream:
            while raw := stream.readline(MAX_CANONICAL_ROW_BYTES + 1):
                digest.update(raw)
                result["consumed_bytes"] += len(raw)
                if len(raw) > MAX_CANONICAL_ROW_BYTES or result["consumed_bytes"] > MAX_CANONICAL_REVIEW_BYTES:
                    errors.append("canonical_byte_limit")
                    break
                if not raw.strip():
                    continue
                result["row_count"] += 1
                try:
                    row = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                                     parse_constant=_reject_constant, parse_float=_exact_float)
                    if not isinstance(row, dict):
                        raise ValueError("non_object")
                except (ValueError, UnicodeError, RecursionError):
                    result["invalid_row_count"] += 1
                    continue
                event_type = str(row.get("event_type") or "").strip().lower()
                if "fill_id" in row or event_type.endswith("fill"):
                    result["fill_count"] += 1
                    identity = _fill_identity(row)
                    if not identity:
                        result["missing_fill_id_count"] += 1
                    elif identity in fill_ids:
                        result["duplicate_fill_count"] += 1
                    else:
                        fill_ids.add(identity)
        result["unique_fill_count"] = len(fill_ids)
        result["consumed_sha256"] = digest.hexdigest()
        for reported, measured in (
            ("canonical_bytes", "consumed_bytes"),
            ("canonical_total_rows", "row_count"),
            ("canonical_fill_rows", "fill_count"),
            ("canonical_unique_fill_ids", "unique_fill_count"),
        ):
            if type(record.get(reported)) is not int or record[reported] != result[measured]:
                errors.append(reported + "_mismatch")
        if record.get("canonical_sha256") != result["consumed_sha256"]:
            errors.append("canonical_hash_mismatch")
        for field in ("invalid_row_count", "duplicate_fill_count", "missing_fill_id_count"):
            if result[field]:
                errors.append("canonical_" + field)
        after = canonical.stat()
        if (any(getattr(before, field) != getattr(after, field) for field in ("st_size", "st_mtime_ns", "st_ino", "st_dev"))
                or after.st_size > MAX_CANONICAL_REVIEW_BYTES
                or sha256_file(canonical) != result["consumed_sha256"]):
            errors.append("canonical_changed_during_review")
    except (OSError, ValueError, RuntimeError):
        errors.append("canonical_read_or_path_failure")
    result["gate_pass"] = not errors
    return result


def reconcile_ledger(source: Path, canonical: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "FAIL",
        "policy_version": POLICY_VERSION,
        "source_path": rel(source),
        "canonical_path": rel(canonical),
        "canonical_published": False,
        "canonical_sha256": "",
        "canonical_bytes": 0,
        "canonical_total_rows": 0,
        "canonical_fill_rows": 0,
        "canonical_unique_fill_ids": 0,
        "canonical_duplicate_fill_rows": 0,
    }
    try:
        if _paths_alias(source, canonical):
            return {**result, "reason": "source_canonical_alias"}
        if not source.exists():
            return {**result, "reason": "source_missing"}
        before = source.stat()
        source_sha256 = sha256_file(source)
        canonical.parent.mkdir(parents=True, exist_ok=True)
        descriptor, tmp_name = tempfile.mkstemp(prefix=f".{canonical.name}.", suffix=".tmp", dir=canonical.parent)
    except (OSError, RuntimeError):
        return {**result, "reason": "reconciliation_io_failure"}
    seen_fill_ids: dict[str, str] = {}
    consumed_digest = hashlib.sha256()
    candidate_digest = hashlib.sha256()
    candidate_bytes = 0
    total_rows = valid_rows = invalid_rows = fill_rows = duplicate_fill_rows = 0
    missing_fill_id_rows = snapshot_rows = canonical_rows = 0
    conflicting_fill_rows = 0
    max_snapshot_trade_count = 0
    first_timestamp = ""
    latest_timestamp = ""

    try:
        with os.fdopen(descriptor, "wb") as dst, source.open("rb") as src:
            for raw_line in src:
                consumed_digest.update(raw_line)
                if not raw_line.strip():
                    continue
                total_rows += 1
                try:
                    row = json.loads(
                        raw_line.decode("utf-8"), object_pairs_hook=_unique_object,
                        parse_constant=_reject_constant, parse_float=_exact_float,
                    )
                except (ValueError, UnicodeError, RecursionError):
                    invalid_rows += 1
                    continue
                if not isinstance(row, dict):
                    invalid_rows += 1
                    continue
                valid_rows += 1
                timestamp = str(row.get("timestamp") or row.get("timestamp_utc") or "").strip()
                if timestamp:
                    first_timestamp = min(first_timestamp, timestamp) if first_timestamp else timestamp
                    latest_timestamp = max(latest_timestamp, timestamp)
                event_type = str(row.get("event_type") or "").strip().lower()
                if event_type == "account_snapshot":
                    snapshot_rows += 1
                    try:
                        max_snapshot_trade_count = max(
                            max_snapshot_trade_count, int(float(row.get("trade_count") or 0))
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass
                encoded = (json.dumps(row, ensure_ascii=True, sort_keys=True, allow_nan=False,
                                      separators=(",", ":")) + "\n").encode("utf-8")
                fill_id = _fill_identity(row)
                is_fill = "fill_id" in row or event_type.endswith("fill")
                if is_fill:
                    fill_rows += 1
                    if not fill_id:
                        missing_fill_id_rows += 1
                        continue
                    elif fill_id in seen_fill_ids:
                        if seen_fill_ids[fill_id] == hashlib.sha256(encoded).hexdigest():
                            duplicate_fill_rows += 1
                        else:
                            conflicting_fill_rows += 1
                        continue
                    else:
                        seen_fill_ids[fill_id] = hashlib.sha256(encoded).hexdigest()
                dst.write(encoded)
                candidate_digest.update(encoded)
                candidate_bytes += len(encoded)
                canonical_rows += 1
            dst.flush()
            os.fsync(dst.fileno())

        after = source.stat()
        result.update({
            "source_sha256": source_sha256,
            "consumed_source_sha256": consumed_digest.hexdigest(),
            "source_bytes": before.st_size,
            "source_total_rows": total_rows,
            "source_valid_rows": valid_rows,
            "source_invalid_rows": invalid_rows,
            "source_fill_rows": fill_rows,
            "source_unique_fill_ids": len(seen_fill_ids),
            "source_duplicate_fill_rows": duplicate_fill_rows,
            "source_conflicting_fill_rows": conflicting_fill_rows,
            "source_missing_fill_id_rows": missing_fill_id_rows,
            "snapshot_rows": snapshot_rows,
            "max_snapshot_trade_count": max_snapshot_trade_count,
            "first_timestamp": first_timestamp,
            "latest_timestamp": latest_timestamp,
            "timestamp_ordering": "lexical_source_strings_not_chronological_validation",
            "source_is_symlink": source.is_symlink(),
        })
        source_changed = any(getattr(before, key) != getattr(after, key)
                             for key in ("st_size", "st_mtime_ns", "st_ino", "st_dev"))
        if (source_changed or consumed_digest.hexdigest() != source_sha256
                or sha256_file(source) != source_sha256):
            return {**result, "reason": "source_changed_during_reconciliation"}
        if invalid_rows or missing_fill_id_rows or conflicting_fill_rows:
            return {**result, "reason": "source_integrity_failure"}
        if _paths_alias(source, canonical):
            return {**result, "reason": "source_canonical_alias"}
        os.replace(tmp_name, canonical)
        result.update({
            "status": "PASS",
            "reason": "canonical_unique_fill_view_built",
            "canonical_published": True,
            "canonical_sha256": candidate_digest.hexdigest(),
            "canonical_bytes": candidate_bytes,
            "canonical_total_rows": canonical_rows,
            "canonical_fill_rows": len(seen_fill_ids),
            "canonical_unique_fill_ids": len(seen_fill_ids),
        })
    except OSError:
        return {**result, "reason": "reconciliation_io_failure"}
    finally:
        try:
            Path(tmp_name).unlink()
        except FileNotFoundError:
            pass

    return result


def build_reconciliation() -> dict[str, Any]:
    ledgers = {
        "paper_ledger": reconcile_ledger(PAPER_LEDGER, PAPER_CANONICAL),
        "real_api_ledger": reconcile_ledger(REAL_API_LEDGER, REAL_API_CANONICAL),
    }
    status = "PASS" if all(row.get("status") == "PASS" for row in ledgers.values()) else "FAIL"
    receipt = {
        "schema": "paper_ledger_reconciliation_v1",
        "policy_version": POLICY_VERSION,
        "generated_utc": now_utc(),
        "status": status,
        "raw_evidence_preserved": True,
        "canonical_policy": "Preserve valid non-fill events; exclude only identical parsed fill payloads after JSON member ordering. Reject conflicting fill IDs, malformed input and source drift without replacing the prior canonical file. Never rewrite raw ledgers.",
        "claim_boundary": "Reconciliation proves local row identity and custody consistency only. It does not prove alpha, profitability, independent validation, or live readiness.",
        "ledgers": ledgers,
    }
    _atomic_write_json(RECEIPT_FILE, receipt)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="Build non-destructive canonical paper-ledger views")
    parser.parse_args()
    receipt = build_reconciliation()
    print(
        json.dumps(
            {
                "status": receipt["status"],
                "receipt": str(RECEIPT_FILE),
                "ledgers": {
                    key: {
                        "raw_rows": row.get("source_total_rows", 0),
                        "unique_fills": row.get("source_unique_fill_ids", 0),
                        "duplicates_excluded": row.get("source_duplicate_fill_rows", 0),
                        "conflicting_fills": row.get("source_conflicting_fill_rows", 0),
                        "invalid_rows": row.get("source_invalid_rows", 0),
                        "canonical_published": row.get("canonical_published", False),
                        "reason": row.get("reason", ""),
                        "canonical_sha256": row.get("canonical_sha256", ""),
                    }
                    for key, row in receipt["ledgers"].items()
                },
            },
            indent=2,
        )
    )
    return 0 if receipt["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
