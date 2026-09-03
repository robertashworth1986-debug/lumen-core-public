"""Offline asset-balance replay. No provider access, PnL or execution authority."""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from itertools import groupby
from pathlib import Path

try:
    from .order_submission_journal import _bundle_file
except ImportError:
    from order_submission_journal import _bundle_file


MAX_ROWS = 10_000
PAGE_SIZE = 50
MAX_BYTES = 4_000_000
MAX_EXPORT_BYTES = 32_000_000
SCHEMA = "kraken_ledger_window_v1"
SNAPSHOT_SCHEMA = "kraken_ledger_boundary_v1"


class LedgerError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise LedgerError(reason)


def decode(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            require(key not in value, "duplicate_json_member")
            value[key] = item
        return value

    def constant(_):
        raise LedgerError("nonfinite_number")

    require(type(raw) is bytes and len(raw) <= MAX_BYTES, "input_bytes_invalid")
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                       parse_float=Decimal, parse_constant=constant)
    require(type(value) is dict, "object_required")
    return value


def number(value):
    require(type(value) is str and 0 < len(value) <= 80, "decimal_string_required")
    require(re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value) is not None,
            "decimal_format_invalid")
    result = Decimal(value)
    require(result.is_finite() and result.copy_abs() <= Decimal("1e18")
            and result.as_tuple().exponent >= -18, "decimal_range_invalid")
    return result


def identifier(value):
    return type(value) is str and 0 < len(value) <= 160 and value.isascii() and not any(
        char.isspace() or ord(char) < 32 for char in value)


def unix_time(value):
    require(type(value) in (int, Decimal), "ledger_time_invalid")
    stamp = Decimal(value)
    require(stamp.is_finite() and 0 <= stamp <= Decimal("1e11")
            and stamp.as_tuple().exponent >= -9, "ledger_time_invalid")
    return stamp


def baseline(raw, scope, at):
    data = decode(raw)
    require(data.get("schema") == SNAPSHOT_SCHEMA and data.get("wallet_scope") == scope,
            "boundary_scope_invalid")
    require(type(data.get("as_of_unix")) is int and data["as_of_unix"] == at,
            "boundary_time_invalid")
    balances = data.get("balances")
    require(type(balances) is dict and all(identifier(asset) for asset in balances),
            "boundary_balances_invalid")
    return {asset: number(value) for asset, value in balances.items()}


def empty_result():
    return {"schema": "kraken_ledger_window_review_v1", "consistent": False,
            "reasons": [], "ledger_count": 0, "asset_count": 0,
            "pagination_consistent": False, "balance_chain_consistent": False,
            "accounting_complete": False, "provider_authenticity_verified": False,
            "account_freshness_verified": False, "late_corrections_verified": False,
            "journal_clear_authorized": False, "execution_authorized": False,
            "realized_pnl_calculated": False, "network_calls_performed": 0}


def reconcile_ledger_records(window_raw, opening_raw, closing_raw, page_raws):
    """Check supplied pagination and every balance step, never claim a complete account.

    Query scope and boundary snapshots are operator-supplied evidence, not signatures.
    Native asset names (including suffixes) remain separate; no FX is invented.
    """
    result = empty_result()
    try:
        window = decode(window_raw)
        require(window.get("schema") == SCHEMA, "window_schema_invalid")
        scope = window.get("wallet_scope")
        require(identifier(scope), "wallet_scope_required")
        start, end = window.get("start"), window.get("end")
        require(type(start) is int and type(end) is int and 0 <= start < end <= 10**11,
                "window_time_invalid")
        pages = window.get("pages")
        require(type(pages) is list and 1 <= len(pages) <= MAX_ROWS // PAGE_SIZE,
                "page_count_invalid")
        require(type(page_raws) is list and len(page_raws) == len(pages), "page_set_mismatch")
        all_inputs = [window_raw, opening_raw, closing_raw, *page_raws]
        require(all(type(value) is bytes and len(value) <= MAX_BYTES for value in all_inputs),
                "input_bytes_invalid")
        require(sum(map(len, all_inputs)) <= MAX_EXPORT_BYTES, "export_size_exceeded")
        opening, closing = baseline(opening_raw, scope, start), baseline(closing_raw, scope, end)
        require(set(opening) == set(closing), "boundary_asset_set_mismatch")
        rows, total = {}, None
        hashes = {"ledger_window.json": hashlib.sha256(window_raw).hexdigest(),
                  "opening.json": hashlib.sha256(opening_raw).hexdigest(),
                  "closing.json": hashlib.sha256(closing_raw).hexdigest()}
        for index, (page, raw) in enumerate(zip(pages, page_raws)):
            name = f"ledger_{index:04d}.json"
            require(type(page) is dict and page.get("file") == name
                    and page.get("wallet_scope") == scope, "page_scope_invalid")
            expected = {"asset": "all", "aclass": "currency", "type": "all",
                        "start": start, "end": end, "ofs": index * PAGE_SIZE,
                        "without_count": False, "rebase_multiplier": "base"}
            parameters = page.get("parameters")
            # JSON boolean 0/1 must not compare equal to the required count/offset fields.
            require(type(parameters) is dict and set(parameters) == set(expected)
                    and all(type(parameters[key]) is type(value) and parameters[key] == value
                            for key, value in expected.items()), "page_query_scope_invalid")
            envelope = decode(raw)
            require(envelope.get("error") == [] and type(envelope.get("result")) is dict,
                    "ledger_response_invalid")
            payload = envelope["result"]
            count = payload.get("count")
            require(type(count) is int and 0 <= count <= MAX_ROWS, "ledger_count_invalid")
            if total is None:
                total = count
            require(count == total, "ledger_count_changed")
            require(len(pages) == max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE),
                    "ledger_pages_incomplete")
            entries = payload.get("ledger")
            require(type(entries) is dict and len(entries) == min(PAGE_SIZE, max(0, total-index*PAGE_SIZE)),
                    "ledger_page_size_invalid")
            require(not rows.keys() & entries.keys(), "duplicate_ledger_id")
            require(all(identifier(key) for key in entries), "ledger_id_invalid")
            rows.update(entries)
            hashes[name] = hashlib.sha256(raw).hexdigest()
        require(len(rows) == total, "ledger_union_incomplete")
        by_asset, types = defaultdict(list), Counter()
        for row in rows.values():
            require(type(row) is dict, "ledger_row_invalid")
            asset = row.get("asset")
            require(identifier(asset) and asset in opening and row.get("aclass") == "currency",
                    "ledger_asset_scope_invalid")
            require(identifier(row.get("refid")) and identifier(row.get("type")),
                    "ledger_identity_invalid")
            # Unknown event types still affect balances; they are never silently dropped
            # or classified as profit. Their economic interpretation requires later review.
            at = unix_time(row.get("time"))
            require(start < at <= end, "ledger_outside_window")
            amount, fee, balance = (number(row.get(key)) for key in ("amount", "fee", "balance"))
            require(fee >= 0, "negative_fee_unsupported")
            by_asset[asset].append((at, amount, fee, balance))
            types[row["type"]] += 1
        with localcontext() as context:
            context.prec = 80
            for asset, initial in opening.items():
                current = initial
                ordered = sorted(by_asset[asset], key=lambda row: row[0])
                for _, group in groupby(ordered, key=lambda row: row[0]):
                    pending = defaultdict(list)
                    remaining = 0
                    for _, amount, fee, balance in group:
                        pending[balance - amount + fee].append(balance)
                        remaining += 1
                    # Provider timestamps can tie. Infer only a unique balance-linked
                    # successor, never an arbitrary order based on JSON keys or row IDs.
                    while remaining:
                        candidates = pending.pop(current, [])
                        require(bool(candidates), "ledger_balance_chain_broken")
                        require(len(candidates) == 1, "ledger_tie_order_ambiguous")
                        current = candidates[0]
                        remaining -= 1
                require(current == closing[asset], "closing_balance_mismatch")
        result.update(consistent=True, pagination_consistent=True, balance_chain_consistent=True,
                      ledger_count=len(rows), asset_count=len(opening), input_hashes=hashes,
                      # Do not leak untrusted type strings through a public-safe summary.
                      event_type_count=len(types), start_unix=start, end_unix=end)
    except LedgerError as exc:
        result["reasons"] = [str(exc)]
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError, UnicodeError, RecursionError):
        result["reasons"] = ["ledger_input_invalid"]
    return result


def reconcile_bundle(bundle_dir):
    """Read only named files in a quiescent private export and reject changing inputs."""
    result = empty_result()
    try:
        root = Path(bundle_dir).absolute()
        inputs = {name: _bundle_file(root / name, MAX_BYTES)
                  for name in ("ledger_window.json", "opening.json", "closing.json")}
        pages = decode(inputs["ledger_window.json"]).get("pages")
        require(type(pages) is list and 1 <= len(pages) <= MAX_ROWS // PAGE_SIZE, "page_count_invalid")
        # Filenames come from indices, never from private input path strings.
        names = [f"ledger_{index:04d}.json" for index in range(len(pages))]
        size = sum(map(len, inputs.values()))
        for name in names:
            value = _bundle_file(root / name, MAX_BYTES)
            size += len(value)
            require(size <= MAX_EXPORT_BYTES, "export_size_exceeded")
            inputs[name] = value
        result = reconcile_ledger_records(inputs["ledger_window.json"], inputs["opening.json"],
                                          inputs["closing.json"], [inputs[name] for name in names])
        require(all(_bundle_file(root / name, MAX_BYTES) == raw for name, raw in inputs.items()),
                "bundle_changed_during_review")
        return result
    except LedgerError as exc:
        return {**empty_result(), "reasons": [str(exc)]}
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return {**empty_result(), "reasons": ["private_ledger_bundle_unavailable_or_invalid"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline ledger balance replay; no capture, PnL or trading.")
    parser.add_argument("--bundle", required=True)
    result = reconcile_bundle(parser.parse_args(argv).bundle)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["consistent"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
