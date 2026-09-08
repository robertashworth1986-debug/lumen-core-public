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
    from .order_submission_journal import _bundle_file, reconcile_bundle as reconcile_order_bundle
except ImportError:
    from order_submission_journal import _bundle_file, reconcile_bundle as reconcile_order_bundle


MAX_ROWS = 10_000
MAX_ROLLFORWARD_ASSETS = 10_000
PAGE_SIZE = 50
MAX_BYTES = 4_000_000
MAX_EXPORT_BYTES = 32_000_000
MAX_ORDER_BUNDLES = 16
MAX_COMPOSED_BYTES = 128_000_000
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
            "trade_ledger_link_consistent": False, "order_journal_link_verified": False,
            "fee_quote_valuation_verified": False,
            "native_asset_rollforward_verified": False, "includes_private_financial_data": False,
            "realized_pnl_calculated": False, "network_calls_performed": 0}


def native_asset_rollforward(rows, opening, closing):
    """Summarize validated movements privately, without cost basis, FX or PnL.

    Buckets reflect only the supplied event type. In particular, deposits are not
    assumed to be external capital, and every other event needs economic review.
    """
    require(len(opening) <= MAX_ROLLFORWARD_ASSETS, "private_rollforward_asset_limit")
    assets = {}
    with localcontext() as context:
        context.prec = 80
        for asset in sorted(opening):
            assets[asset] = {name: {"row_count": 0, "credited_amount": Decimal(0),
                                  "debited_amount": Decimal(0), "fee": Decimal(0)}
                             for name in ("trade", "deposit", "withdrawal", "other")}
        for row in rows.values():
            category = row["type"] if row["type"] in ("trade", "deposit", "withdrawal") else "other"
            bucket = assets[row["asset"]][category]
            amount = number(row["amount"])
            bucket["row_count"] += 1
            bucket["credited_amount" if amount > 0 else "debited_amount"] += amount
            bucket["fee"] += number(row["fee"])

        def decimal_text(value):
            if value == 0:
                return "0"
            text = format(value, "f")
            return text.rstrip("0").rstrip(".") if "." in text else text

        summary = []
        for asset, buckets in assets.items():
            credit = debit = fees = Decimal(0)
            count = 0
            for bucket in buckets.values():
                credit += bucket["credited_amount"]
                debit += bucket["debited_amount"]
                fees += bucket["fee"]
                count += bucket["row_count"]
                bucket["net_change"] = bucket["credited_amount"] + bucket["debited_amount"] - bucket["fee"]
            net = credit + debit - fees
            residual = closing[asset] - (opening[asset] + net)
            require(residual == 0, "native_rollforward_mismatch")
            summary.append({"asset": asset, "row_count": count,
                **{key: decimal_text(value) for key, value in {
                    "opening_balance": opening[asset], "closing_balance": closing[asset],
                    "credited_amount": credit, "debited_amount": debit, "fee": fees,
                    "net_change": net, "balance_residual": residual}.items()},
                "event_buckets": {name: {key: value if key == "row_count" else decimal_text(value)
                    for key, value in bucket.items()} for name, bucket in buckets.items()}})
        require(sum(asset["row_count"] for asset in summary) == len(rows), "native_rollforward_coverage_mismatch")
        return {"schema": "kraken_native_asset_rollforward_v1", "assets": summary,
                "classification_basis": "supplied_event_type_only",
                "economic_classification_verified": False, "cross_asset_valuation_performed": False}


def reconcile_trade_links(rows, trades_raw, pairs_raw, start, end):
    """Join all supplied trade movements to fills; retain native fees without FX."""
    envelopes = [decode(raw) for raw in (trades_raw, pairs_raw)]
    require(all(item.get("error") == [] and type(item.get("result")) is dict
                for item in envelopes), "trade_link_response_invalid")
    trades, pairs = [item["result"] for item in envelopes]
    require(len(trades) <= MAX_ROWS and all(identifier(key) for key in trades),
            "trade_link_fill_set_invalid")
    aliases = defaultdict(list)
    for name, pair in pairs.items():
        require(identifier(name) and type(pair) is dict, "trade_pair_metadata_invalid")
        base, quote = pair.get("base"), pair.get("quote")
        require(identifier(base) and identifier(quote) and base != quote,
                "trade_pair_assets_invalid")
        for alias in {name, *[pair[key] for key in ("altname", "wsname") if key in pair
                             and type(pair[key]) is str and pair[key]]}:
            aliases[alias].append((base, quote))
    grouped = defaultdict(list)
    for row in rows.values():
        if row["type"] == "trade":
            grouped[row["refid"]].append(row)
        elif row["refid"] in trades:
            raise LedgerError("trade_reference_mixed_event_types")
    require(set(grouped) == set(trades), "trade_ledger_reference_set_mismatch")
    fee_assets, orders = set(), set()
    movement_count = 0
    with localcontext() as context:
        context.prec = 80
        for ref, fill in trades.items():
            require(type(fill) is dict and identifier(fill.get("ordertxid")), "trade_fill_invalid")
            require(fill.get("type") in ("buy", "sell")
                    and fill.get("ordertype") in ("market", "limit"), "trade_fill_scope_unsupported")
            require(number(fill.get("margin")) == 0, "trade_margin_unsupported")
            require(start < unix_time(fill.get("time")) <= end, "trade_fill_outside_window")
            pair = fill.get("pair")
            require(type(pair) is str and len(aliases.get(pair, [])) == 1,
                    "trade_pair_identity_ambiguous_or_missing")
            base, quote = aliases[pair][0]
            volume, cost = number(fill.get("vol")), number(fill.get("cost"))
            require(volume > 0 and cost > 0 and number(fill.get("price")) > 0
                    and number(fill.get("fee")) >= 0, "trade_fill_amount_invalid")
            expected = {base: volume, quote: -cost} if fill["type"] == "buy" else {
                base: -volume, quote: cost}
            legs = {}
            for row in grouped[ref]:
                require(row.get("subtype", "") == "", "trade_ledger_subtype_unsupported")
                asset = row["asset"]
                require(asset not in legs, "trade_duplicate_asset_leg")
                amount, fee = number(row["amount"]), number(row["fee"])
                # Extra assets are accepted only as explicit fee-only movements. The
                # trade's quote-currency fee estimate is not an actual debit receipt.
                require(amount == expected[asset] if asset in expected else amount == 0 and fee > 0,
                        "trade_ledger_amount_mismatch")
                legs[asset] = amount
                if fee > 0:
                    fee_assets.add(asset)
            require(set(expected).issubset(legs), "trade_ledger_principal_leg_missing")
            movement_count += len(legs)
            orders.add(fill["ordertxid"])
    return {"trade_ledger_link_consistent": True, "linked_fill_count": len(trades),
            "linked_order_reference_count": len(orders), "linked_movement_count": movement_count,
            "native_fee_asset_count": len(fee_assets), "fee_quote_valuation_verified": False,
            "order_journal_link_verified": False}


def reconcile_ledger_records(window_raw, opening_raw, closing_raw, page_raws, *,
                             trades_raw=None, pairs_raw=None, include_private_rollforward=False):
    """Check supplied pagination and every balance step, never claim a complete account.

    Query scope and boundary snapshots are operator-supplied evidence, not signatures.
    Native asset names (including suffixes) remain separate; no FX is invented.
    """
    result = empty_result()
    try:
        require(type(include_private_rollforward) is bool, "private_rollforward_option_invalid")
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
        with_trades = trades_raw is not None or pairs_raw is not None
        require(not with_trades or trades_raw is not None and pairs_raw is not None,
                "trade_link_inputs_incomplete")
        all_inputs = [window_raw, opening_raw, closing_raw, *page_raws]
        if with_trades:
            all_inputs.extend((trades_raw, pairs_raw))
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
        if with_trades:
            result.update(reconcile_trade_links(rows, trades_raw, pairs_raw, start, end))
            hashes.update({"query_trades.json": hashlib.sha256(trades_raw).hexdigest(),
                           "asset_pairs.json": hashlib.sha256(pairs_raw).hexdigest()})
        result.update(consistent=True, pagination_consistent=True, balance_chain_consistent=True,
                      ledger_count=len(rows), asset_count=len(opening), input_hashes=hashes,
                      # Do not leak untrusted type strings through a public-safe summary.
                      event_type_count=len(types), start_unix=start, end_unix=end)
        if include_private_rollforward:
            summary = native_asset_rollforward(rows, opening, closing)
            result.update(native_asset_rollforward=summary, native_asset_rollforward_verified=True,
                          includes_private_financial_data=True)
    except LedgerError as exc:
        result = {**empty_result(), "reasons": [str(exc)]}
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError, UnicodeError, RecursionError):
        result = {**empty_result(), "reasons": ["ledger_input_invalid"]}
    return result


def reconcile_bundle(bundle_dir, *, with_trades=False, include_private_rollforward=False):
    """Read only named files in a quiescent private export and reject changing inputs."""
    result = empty_result()
    try:
        root = Path(bundle_dir).absolute()
        require(type(include_private_rollforward) is bool, "private_rollforward_option_invalid")
        inputs = {name: _bundle_file(root / name, MAX_BYTES)
                  for name in ("ledger_window.json", "opening.json", "closing.json")}
        pages = decode(inputs["ledger_window.json"]).get("pages")
        require(type(pages) is list and 1 <= len(pages) <= MAX_ROWS // PAGE_SIZE, "page_count_invalid")
        # Filenames come from indices, never from private input path strings.
        names = [f"ledger_{index:04d}.json" for index in range(len(pages))]
        extra_names = ["query_trades.json", "asset_pairs.json"] if with_trades else []
        size = sum(map(len, inputs.values()))
        for name in names + extra_names:
            value = _bundle_file(root / name, MAX_BYTES)
            size += len(value)
            require(size <= MAX_EXPORT_BYTES, "export_size_exceeded")
            inputs[name] = value
        result = reconcile_ledger_records(inputs["ledger_window.json"], inputs["opening.json"],
                                          inputs["closing.json"], [inputs[name] for name in names],
                                          trades_raw=inputs.get("query_trades.json"),
                                          pairs_raw=inputs.get("asset_pairs.json"),
                                          include_private_rollforward=include_private_rollforward)
        require(all(_bundle_file(root / name, MAX_BYTES) == raw for name, raw in inputs.items()),
                "bundle_changed_during_review")
        return result
    except LedgerError as exc:
        return {**empty_result(), "reasons": [str(exc)]}
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return {**empty_result(), "reasons": ["private_ledger_bundle_unavailable_or_invalid"]}


def same_json(left, right):
    """Typed comparison: a boolean must never match an integer in private evidence."""
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(same_json(left[key], right[key]) for key in left)
    if type(left) is list:
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    return left == right


def _capture_artifacts(root):
    names = ("capture_manifest.json", "capture_attempt.json", "query_orders_initial.json")
    return frozenset(name for name in names if (root / name).exists() or (root / name).is_symlink()) | frozenset(
        path.name for path in root.glob("query_trades_batch_*.json"))


def reconcile_order_ledger_bundles(ledger_dir, order_dirs, *, require_order_capture_custody=False,
                                  include_private_rollforward=False):
    """Compose existing offline reviewers; no capture, clearing or account authority.

    Every referenced order must be covered. A quiescent trusted export is required;
    final hash checks detect changes but are not protection from hostile OS races.
    """
    result = {**empty_result(), "schema": "kraken_order_ledger_review_v1",
              "all_window_order_references_covered": False,
              "authenticated_account_scope_verified": False,
              "order_capture_custody_verified": False, "capture_verified_order_count": 0,
              "ledger_capture_custody_verified": False}
    failed_result = result.copy()
    try:
        require(type(require_order_capture_custody) is bool, "capture_custody_requirement_invalid")
        require(type(include_private_rollforward) is bool, "private_rollforward_option_invalid")
        require(type(order_dirs) is list and 1 <= len(order_dirs) <= MAX_ORDER_BUNDLES,
                "order_bundle_count_invalid")
        order_dirs = list(order_dirs)
        ledger_root = Path(ledger_dir).absolute()
        ledger_review = reconcile_bundle(ledger_root, with_trades=True,
                                         include_private_rollforward=include_private_rollforward)
        require(ledger_review["consistent"] is True, "ledger_review_failed")
        bound_sources = []
        total_bytes = 0

        def bind_sources(root, hashes, *, order=False):
            nonlocal total_bytes
            captured = {}
            for name, expected_hash in hashes.items():
                maximum = 64_000_000 if order and name == "journal.sqlite" else MAX_BYTES
                value = _bundle_file(root / name, maximum)
                total_bytes += len(value)
                require(total_bytes <= MAX_COMPOSED_BYTES, "composed_export_size_exceeded")
                require(hashlib.sha256(value).hexdigest() == expected_hash, "composed_source_changed")
                bound_sources.append((root / name, maximum, expected_hash))
                if name in ("query_trades.json", "asset_pairs.json", "query_orders.json"):
                    captured[name] = decode(value)["result"]
                elif name == "client_order_id.txt":
                    captured[name] = value.decode("ascii").strip()
            return captured

        ledger_inputs = bind_sources(ledger_root, ledger_review["input_hashes"])
        window_fills = ledger_inputs["query_trades.json"]
        expected_orders = {fill["ordertxid"] for fill in window_fills.values()}
        covered_orders, covered_fills, covered_clients = set(), set(), set()
        order_hashes, outcomes = [], Counter()
        capture_hashes, capture_states = [], []
        for directory in order_dirs:
            root = Path(directory).absolute()
            artifacts = _capture_artifacts(root)
            has_capture = bool(artifacts)
            capture_states.append((root, artifacts))
            require(has_capture or not require_order_capture_custody, "order_capture_required")
            if has_capture:
                # Reuse the offline verifier; this path never constructs a transport.
                if __package__:
                    from .kraken_order_evidence_capture import verify_captured_bundle
                else:
                    from kraken_order_evidence_capture import verify_captured_bundle
                reviewed = verify_captured_bundle(root)
                require(reviewed.get("capture_custody_verified") is True
                        and reviewed.get("consistent") is True, "order_capture_custody_failed")
                capture_hashes.append(reviewed["capture_input_hashes"])
            else:
                reviewed = reconcile_order_bundle(root)
            require(reviewed.get("consistent") is True, "order_review_failed")
            captured = bind_sources(root, reviewed.get("capture_input_hashes", reviewed["input_hashes"]), order=True)
            client_id = captured["client_order_id.txt"]
            require(client_id not in covered_clients, "duplicate_client_order_identity")
            require(same_json(captured["asset_pairs.json"], ledger_inputs["asset_pairs.json"]),
                    "order_ledger_pair_metadata_mismatch")
            orders, fills = captured["query_orders.json"], captured["query_trades.json"]
            require(len(orders) == 1, "single_order_bundle_required")
            order_id = next(iter(orders))
            require(order_id not in covered_orders, "duplicate_order_bundle")
            order = orders[order_id]
            # All fills and terminal closure must fit this window; a window cannot
            # silently omit early fills or borrow a cancellation from another period.
            closed = unix_time(order.get("closetm"))
            require(ledger_review["start_unix"] < closed <= ledger_review["end_unix"],
                    "terminal_order_outside_window")
            require(not covered_fills.intersection(fills), "duplicate_order_fill")
            require(set(fills).issubset(window_fills), "order_fill_missing_from_window")
            require(all(same_json(fill, window_fills[key]) for key, fill in fills.items()),
                    "order_ledger_fill_mismatch")
            require(all(unix_time(fill.get("time")) <= closed for fill in fills.values()),
                    "fill_after_order_close")
            covered_orders.add(order_id)
            covered_clients.add(client_id)
            covered_fills.update(fills)
            order_hashes.append(reviewed["input_hashes"])
            outcomes[reviewed["order_outcome"]] += 1
        require(covered_fills == set(window_fills) and expected_orders.issubset(covered_orders),
                "window_order_coverage_incomplete")
        # Repeat byte checks across both review layers after every join has finished.
        require(all(hashlib.sha256(_bundle_file(path, maximum)).hexdigest() == expected
                    for path, maximum, expected in bound_sources), "composed_source_changed")
        require(all(_capture_artifacts(root) == present for root, present in capture_states),
                "order_capture_presence_changed")
        for directory in order_dirs:
            journal = Path(directory).absolute() / "journal.sqlite"
            require(not any(Path(str(journal) + suffix).exists() or Path(str(journal) + suffix).is_symlink()
                            for suffix in ("-wal", "-shm", "-journal")), "composed_journal_sidecar")
        result.update(consistent=True, pagination_consistent=True, balance_chain_consistent=True,
                      trade_ledger_link_consistent=True, order_journal_link_verified=True,
                      all_window_order_references_covered=True,
                      ledger_count=ledger_review["ledger_count"], asset_count=ledger_review["asset_count"],
                      linked_fill_count=len(covered_fills), checked_order_count=len(covered_orders),
                      order_capture_custody_verified=len(capture_hashes) == len(order_dirs),
                      capture_verified_order_count=len(capture_hashes),
                      order_outcome_counts=dict(outcomes),
                      start_unix=ledger_review["start_unix"], end_unix=ledger_review["end_unix"],
                      input_hashes={"ledger": ledger_review["input_hashes"], "orders": order_hashes},
                      order_capture_input_hashes=capture_hashes)
        if include_private_rollforward:
            result.update(native_asset_rollforward=ledger_review["native_asset_rollforward"],
                          native_asset_rollforward_verified=True, includes_private_financial_data=True)
    except LedgerError as exc:
        result = {**failed_result, "reasons": [str(exc)]}
    except (OSError, ValueError, TypeError, KeyError, InvalidOperation, OverflowError, UnicodeError, RecursionError):
        result = {**failed_result, "reasons": ["composed_evidence_unavailable_or_invalid"]}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline ledger balance replay; no capture, PnL or trading.")
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--with-trades", action="store_true",
                        help="Also require exact fill-to-ledger linkage for all trade entries.")
    parser.add_argument("--order-bundle", action="append",
                        help="Compose with an acknowledged order export; repeat for all window orders.")
    parser.add_argument("--require-order-capture-custody", action="store_true",
                        help="Reject order exports without verified original capture evidence.")
    parser.add_argument("--include-private-rollforward", action="store_true",
                        help="Print private asset balances, movement buckets and fees; never publish this output.")
    args = parser.parse_args(argv)
    if args.require_order_capture_custody and not args.order_bundle:
        parser.error("--require-order-capture-custody requires --order-bundle")
    result = (reconcile_order_ledger_bundles(args.bundle, args.order_bundle,
                require_order_capture_custody=args.require_order_capture_custody,
                include_private_rollforward=args.include_private_rollforward) if args.order_bundle
              else reconcile_bundle(args.bundle, with_trades=args.with_trades,
                                    include_private_rollforward=args.include_private_rollforward))
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["consistent"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
