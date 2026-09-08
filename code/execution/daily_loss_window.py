"""Validate a provider-accounting window; never derive PnL from local quote closes.

Input completeness is an adapter contract, not independent provider authentication.
No adapter, network access, order placement or accounting reset is implemented here.
"""

import hashlib
import json
import stat
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path


SCHEMA = "provider_daily_loss_window_v1"
BASIS = "cumulative_realized_pnl_net_all_fees_usd"
MAX_AGE_SECONDS = 60
MAX_FILE_BYTES = 4_000_000
COMPLETENESS_FIELDS = ("fills", "fees", "fx", "opening_cost_basis", "late_corrections")


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_json_member")
        value[key] = item
    return value


def _reject_constant(value):
    raise ValueError("nonfinite_json_number")


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp_required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp_timezone_required")
    return parsed.astimezone(timezone.utc)


def _money(value):
    # Decimal strings avoid introducing binary float rounding into the loss boundary.
    if not isinstance(value, str) or not value or len(value) > 80:
        raise ValueError("decimal_money_required")
    number = Decimal(value)
    if not number.is_finite() or number.copy_abs() > Decimal("1e18"):
        raise ValueError("invalid_money")
    if number.as_tuple().exponent < -18:
        raise ValueError("money_precision_unsupported")
    return number


def _sha256(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def evaluate_daily_loss_window(payload, *, account_scope, now=None):
    """Return a bounded UTC-day net realized amount only for comparable snapshots."""
    result = {"valid": False, "reasons": [], "day_pnl_usd": None,
              "execution_authorized": False, "basis": BASIS}
    reasons = result["reasons"]
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return {**result, "reasons": ["invalid_clock"]}
    now = now.astimezone(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if not isinstance(account_scope, str) or not account_scope.strip():
        return {**result, "reasons": ["account_scope_required"]}
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return {**result, "reasons": ["daily_loss_window_schema_required"]}
    if payload.get("account_scope") != account_scope:
        reasons.append("account_scope_mismatch")
    if payload.get("currency") != "USD" or payload.get("basis") != BASIS:
        reasons.append("accounting_basis_or_currency_mismatch")
    completeness = payload.get("completeness")
    if not isinstance(completeness, dict) or any(
        completeness.get(key) is not True for key in COMPLETENESS_FIELDS
    ):
        reasons.append("accounting_coverage_incomplete")
    if type(payload.get("unresolved_event_count")) is not int or payload["unresolved_event_count"] != 0:
        reasons.append("unresolved_accounting_events")
    snapshots = []
    for label in ("opening", "current"):
        snapshot = payload.get(label)
        if not isinstance(snapshot, dict):
            reasons.append(label + "_snapshot_missing")
            continue
        if (snapshot.get("account_scope") != account_scope or snapshot.get("currency") != "USD"
                or snapshot.get("basis") != BASIS
                or snapshot.get("origin") != "provider_accounting"):
            reasons.append(label + "_accounting_scope_invalid")
        if not _sha256(snapshot.get("source_sha256")):
            reasons.append(label + "_source_binding_missing")
        try:
            at = _timestamp(snapshot.get("as_of_utc"))
            amount = _money(snapshot.get("cumulative_net_realized_pnl_usd"))
            snapshots.append((snapshot, at, amount))
            if label == "opening" and at != day_start:
                reasons.append("opening_not_current_utc_day_boundary")
            if label == "current" and not 0 <= (now - at).total_seconds() <= MAX_AGE_SECONDS:
                reasons.append("current_snapshot_stale_or_future")
        except (ValueError, TypeError, InvalidOperation, OverflowError):
            reasons.append(label + "_snapshot_values_invalid")
    if len(snapshots) == 2:
        opening, current = snapshots
        epoch = opening[0].get("accounting_epoch")
        if (not isinstance(epoch, str) or not epoch.strip()
                or current[0].get("accounting_epoch") != epoch):
            reasons.append("accounting_epoch_changed_or_missing")
        if opening[1] > current[1]:
            reasons.append("accounting_window_reversed")
        try:
            if (_timestamp(payload.get("coverage_start_utc")) != opening[1]
                    or _timestamp(payload.get("coverage_end_utc")) != current[1]):
                reasons.append("accounting_coverage_window_mismatch")
        except (ValueError, TypeError, OverflowError):
            reasons.append("accounting_coverage_window_invalid")
        if not reasons:
            with localcontext() as context:
                context.prec = 80
                result["day_pnl_usd"] = str(current[2] - opening[2])
            result["valid"] = True
            result["window_start_utc"] = opening[1].isoformat()
            result["window_end_utc"] = current[1].isoformat()
    return result


def _read_bound_file(path):
    # Match the private order-export reader: no links/junctions or unbounded reads.
    for component in (path, *path.parents):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("redirected_source")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
        raise ValueError("source_not_regular_or_too_large")
    with path.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("source_grew_beyond_limit")
    return raw


def read_daily_loss_window(path, *, account_scope, now=None):
    try:
        path = Path(path).absolute()
        raw = _read_bound_file(path)
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                             parse_constant=_reject_constant)
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return {"valid": False, "reasons": ["daily_loss_window_unavailable_or_invalid"],
                "day_pnl_usd": None, "execution_authorized": False}
    result = evaluate_daily_loss_window(payload, account_scope=account_scope, now=now)
    result["window_sha256"] = hashlib.sha256(raw).hexdigest()
    if not result["valid"]:
        return result
    # Bind amounts and completeness to the exact normalized adapter source bytes.
    source_root = path.parent / "provider_accounting"
    bound_files = {path: raw}
    try:
        for label in ("opening", "current"):
            snapshot = payload[label]
            name = snapshot.get("source_name")
            if (not isinstance(name, str) or not name.endswith(".json")
                    or not name or "/" in name or "\\" in name or ":" in name):
                raise ValueError("invalid_source_name")
            source_path = source_root / name
            if source_path.resolve().parent != source_root.resolve():
                raise ValueError("source_outside_root")
            source_bytes = _read_bound_file(source_path)
            if source_path in bound_files and bound_files[source_path] != source_bytes:
                raise ValueError("shared_source_changed_during_review")
            if hashlib.sha256(source_bytes).hexdigest() != snapshot["source_sha256"]:
                raise ValueError("source_hash_mismatch")
            source = json.loads(source_bytes.decode("utf-8"), object_pairs_hook=_unique_object,
                                parse_constant=_reject_constant)
            for key in ("account_scope", "currency", "basis", "origin", "as_of_utc",
                        "cumulative_net_realized_pnl_usd", "accounting_epoch"):
                if source.get(key) != snapshot.get(key):
                    raise ValueError("source_values_mismatch")
            if label == "current":
                for key in ("coverage_start_utc", "coverage_end_utc", "completeness", "unresolved_event_count"):
                    if json.dumps(source.get(key), sort_keys=True) != json.dumps(payload.get(key), sort_keys=True):
                        raise ValueError("source_coverage_mismatch")
            bound_files[source_path] = source_bytes
        # Return a decision only for one stable, quiescent three-file snapshot.
        if any(_read_bound_file(source_path) != original
               for source_path, original in bound_files.items()):
            raise ValueError("source_changed_during_review")
        # A slow read or UTC-day rollover must not retain an earlier freshness pass.
        result = evaluate_daily_loss_window(payload, account_scope=account_scope, now=now)
        result["window_sha256"] = hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, UnicodeError, RecursionError, AttributeError):
        result = {"valid": False, "day_pnl_usd": None, "execution_authorized": False,
                  "basis": BASIS, "window_sha256": hashlib.sha256(raw).hexdigest(),
                  "reasons": ["daily_loss_source_binding_failed"]}
    return result
