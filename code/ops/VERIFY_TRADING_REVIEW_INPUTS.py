"""Portable custody check; a PASS is not authentication or trading approval."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path, PureWindowsPath
from typing import Any


ZERO_HASH = "0" * 64
UNBOUND_ROOT_FILES = {"input_manifest.json", "reviewer_attestation.json", "review_return_verification.json"}
REQUIRED_ROOT_FILES = {"README.md", "review_context.json", "VERIFY_INPUTS.py"}
MAX_OBJECT_BYTES = 1024 * 1024
MAX_HISTORY_BYTES = 256 * 1024 * 1024


def reject_constant(_value):
    raise ValueError("nonfinite JSON number")


def finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("nonfinite JSON number")
    return result


def parse_json(raw):
    return json.loads(raw, object_pairs_hook=unique_members,
                      parse_constant=reject_constant, parse_float=finite_float)


def unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def load_object(path: Path) -> dict[str, Any]:
    return load_object_with_sha256(path)[0]


def load_object_with_sha256(path: Path) -> tuple[dict[str, Any], str]:
    with path.open("rb") as handle:
        raw = handle.read(MAX_OBJECT_BYTES + 1)
    if len(raw) > MAX_OBJECT_BYTES:
        raise ValueError("JSON input exceeds capture limit")
    payload = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("expected JSON object")
    return payload, hashlib.sha256(raw).hexdigest()


def history_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("history timestamp must be a string")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("history timestamp requires timezone")
    return parsed.astimezone(timezone.utc)


def verify_epoch_binding(snapshot: Path, epoch: Any) -> bool:
    try:
        config, digest = load_object_with_sha256(safe_path(snapshot, "config/trading_production_slo_epoch_v1.json"))
        if not isinstance(epoch, dict) or epoch.get("config_sha256") != digest:
            return False
        if any(key not in epoch or key not in config or type(epoch[key]) is not type(config[key])
               or epoch[key] != config[key] for key in (
            "schema", "epoch_id", "started_utc", "active_history_path", "genesis_previous_terminal_sha256",
        )):
            return False
        prior = epoch.get("prior_history")
        if not isinstance(prior, dict):
            return False
        return all(key in prior and config_key in config and type(prior[key]) is type(config[config_key])
                   and prior[key] == config[config_key] for key, config_key in (
            ("path", "prior_history_path"), ("file_sha256", "prior_history_file_sha256"),
            ("sample_count", "prior_history_sample_count"), ("terminal_sha256", "prior_history_terminal_sha256"),
        ))
    except (ValueError, OSError, TypeError, RecursionError, OverflowError):
        return False


def verify_history(
    path: Path, genesis_previous_sha256: str = ZERO_HASH,
    *, epoch: dict[str, Any] | None = None, require_epoch: bool = False,
) -> tuple[bool, str, int, list[str]]:
    previous = str(genesis_previous_sha256 or "").strip().lower()
    row_count = 0
    errors: list[str] = []
    if len(previous) != 64 or any(character not in "0123456789abcdef" for character in previous):
        return False, ZERO_HASH, 0, ["genesis_previous_terminal_invalid"]
    started = None
    epoch_id = None
    if epoch is not None or require_epoch:
        try:
            if not isinstance(epoch, dict) or epoch.get("schema") != "trading_production_slo_epoch_v1":
                raise ValueError("invalid epoch")
            epoch_id = epoch.get("epoch_id")
            if (not isinstance(epoch_id, str) or not 1 <= len(epoch_id) <= 128
                    or not all(c.isascii() and (c.isalnum() or c in "-_") for c in epoch_id)
                    or epoch.get("valid") is not True
                    or epoch.get("genesis_previous_terminal_sha256") != previous):
                raise ValueError("invalid epoch fields")
            started = history_time(epoch.get("started_utc"))
        except (ValueError, TypeError, OverflowError):
            return False, previous, 0, ["history_epoch_invalid"]
    previous_observed = previous_bucket = None
    total_bytes = 0
    try:
        with path.open("rb") as handle:
            line_number = 0
            while True:
                line = handle.readline(MAX_OBJECT_BYTES + 1)
                if not line:
                    break
                line_number += 1
                total_bytes += len(line)
                if len(line) > MAX_OBJECT_BYTES or total_bytes > MAX_HISTORY_BYTES:
                    errors.append("history_capture_oversized")
                    break
                if not line.strip():
                    continue
                try:
                    row = parse_json(line.decode("utf-8"))
                    if (not isinstance(row, dict) or row.get("schema") != "trading_production_slo_sample_v1"
                            or any(type(row.get(name)) is not bool for name in (
                                "healthy", "unsafe_claim_observed", "execution_authorized_observed"))):
                        raise ValueError("invalid sample fields")
                    interval = row.get("interval_seconds")
                    if type(interval) is not int or not 1 <= interval <= 86400:
                        raise ValueError("invalid sample cadence")
                    observed = history_time(row.get("observed_utc"))
                    bucket = history_time(row.get("bucket_utc"))
                    stamp = int(observed.timestamp())
                    expected_bucket = datetime.fromtimestamp(stamp - stamp % interval, tz=timezone.utc)
                    if (bucket != expected_bucket or (previous_observed is not None
                            and (observed < previous_observed or bucket <= previous_bucket))):
                        raise ValueError("invalid sample time order")
                    if epoch_id is not None and (row.get("epoch_id") != epoch_id or observed < started):
                        raise ValueError("invalid epoch admission")
                    core = {key: value for key, value in row.items() if key not in {"sample_sha256", "terminal_sha256"}}
                    if row.get("previous_terminal_sha256") != previous:
                        raise ValueError("previous terminal mismatch")
                    encoded = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                                         allow_nan=False).encode("utf-8")
                    sample_hash = hashlib.sha256(encoded).hexdigest()
                    if sample_hash != row.get("sample_sha256"):
                        raise ValueError("sample hash mismatch")
                    terminal = hashlib.sha256(f"{previous}|{sample_hash}".encode("ascii")).hexdigest()
                    if terminal != row.get("terminal_sha256"):
                        raise ValueError("terminal hash mismatch")
                    previous = terminal
                    previous_observed, previous_bucket = observed, bucket
                    row_count += 1
                except (ValueError, TypeError, RecursionError, OverflowError, OSError):
                    if len(errors) < 20:
                        errors.append(f"line_{line_number}:invalid_history_sample")
    except FileNotFoundError:
        errors.append("history_missing")
    except OSError:
        errors.append("history_unreadable")
    return not errors and row_count > 0, previous, row_count, errors


def safe_path(root: Path, value: Any) -> Path:
    # Apply Windows rules on every platform so a portable kit has one path meaning.
    if (not isinstance(value, str) or not value or "\\" in value or ":" in value
            or PureWindowsPath(value).drive or PureWindowsPath(value).root
            or PureWindowsPath(value).is_reserved()
            or any(part in {"", ".", ".."} or part.endswith((".", " ")) for part in value.split("/"))):
        raise ValueError("unsafe package path")
    path = root / value
    if path.resolve() != root.resolve() / value:
        raise ValueError("redirected package path")
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest(
    kit_dir: Path, manifest: dict[str, Any], *, required_paths=(),
) -> tuple[bool, str, list[str]]:
    kit_dir = kit_dir.resolve()
    terminal = ZERO_HASH
    errors: list[str] = []
    entries = manifest.get("entries")
    if manifest.get("schema") != "trading_operational_review_manifest_v1":
        errors.append("manifest_schema_invalid")
    if not isinstance(entries, list) or not entries:
        return False, terminal, errors + ["manifest_entries_empty_or_invalid"]
    if type(manifest.get("entry_count")) is not int or manifest["entry_count"] != len(entries):
        errors.append("manifest_entry_count_mismatch")
    paths = set()
    folded = set()
    for entry in entries:
        if not isinstance(entry, dict):
            errors.append("manifest_entry_invalid")
            continue
        value = entry.get("path")
        try:
            path = safe_path(kit_dir, value)
        except (ValueError, OSError):
            errors.append("unsafe_manifest_path")
            continue
        if value.casefold() in folded:
            errors.append(f"duplicate_manifest_path:{value}")
        folded.add(value.casefold())
        paths.add(value)
        if value in UNBOUND_ROOT_FILES:
            errors.append(f"mutable_or_manifest_file_bound:{value}")
        expected = entry.get("sha256")
        if (not isinstance(expected, str) or len(expected) != 64
                or any(c not in "0123456789abcdef" for c in expected)
                or type(entry.get("bytes")) is not int or entry["bytes"] < 0):
            errors.append(f"manifest_entry_metadata_invalid:{value}")
        try:
            if not path.is_file():
                raise OSError("not a regular file")
            digest = sha256_file(path)
            size = path.stat().st_size
        except OSError:
            errors.append(f"missing_or_unreadable:{value}")
            continue
        if digest != expected or size != entry.get("bytes"):
            errors.append(f"hash_or_size:{value}")
        terminal = hashlib.sha256(f"{terminal}\n{value}\n{digest}\n{size}".encode("utf-8")).hexdigest()
    for value in sorted(REQUIRED_ROOT_FILES | set(required_paths)):
        if value not in paths:
            errors.append(f"required_path_not_bound:{value}")

    # Reject unlisted payloads and directory redirects without following them.
    def walk_error(_error):
        errors.append("package_inventory_unreadable")

    for directory, subdirs, files in os.walk(kit_dir, followlinks=False, onerror=walk_error):
        parent = Path(directory)
        for name in list(subdirs):
            try:
                safe_path(kit_dir, (parent / name).relative_to(kit_dir).as_posix())
            except (ValueError, OSError):
                errors.append("unsafe_package_directory")
                subdirs.remove(name)
        for name in files:
            value = (parent / name).relative_to(kit_dir).as_posix()
            try:
                safe_path(kit_dir, value)
            except (ValueError, OSError):
                errors.append("unsafe_package_file")
                continue
            if value not in paths and value not in UNBOUND_ROOT_FILES:
                errors.append(f"unbound_package_file:{value}")
    if terminal != manifest.get("terminal_chain_sha256"):
        errors.append("manifest_terminal_mismatch")
    return not errors, terminal, errors


def main() -> int:
    root = Path(__file__).resolve().parent
    entry_count = 0
    try:
        manifest = load_object(safe_path(root, "input_manifest.json"))
        entry_count = len(manifest["entries"]) if isinstance(manifest.get("entries"), list) else 0
        passed, terminal, errors = verify_manifest(root, manifest)
    except (ValueError, OSError, RecursionError, OverflowError):
        passed, terminal, errors = False, ZERO_HASH, ["manifest_unreadable_or_invalid"]
    print(json.dumps({
        "status": "PASS" if passed else "FAIL", "entry_count": entry_count,
        "terminal_chain_sha256": terminal,
        "errors": errors, "execution_authorized": False,
        "claim_boundary": "Local file custody only. Compare the terminal hash with the separately supplied trusted receipt. No independent review or production approval is implied.",
    }, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
