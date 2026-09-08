"""Offline FIFO diagnostic on a reconciled USD spot export, never live accounting.

Opening costs are supplied assertions, not independently verified history. Buy
fees enter inventory cost; sell fees reduce proceeds. This is not the cumulative
provider-accounting basis consumed by daily_loss_window or a tax calculation.
"""
import argparse
import hashlib
import json
from collections import defaultdict, deque
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from pathlib import Path

try:
    from . import kraken_ledger_reconciliation as ledger
except ImportError:
    import kraken_ledger_reconciliation as ledger


SCHEMA = "kraken_spot_fifo_diagnostic_v1"
OPENING_SCHEMA = "kraken_spot_opening_lots_v1"
USD_ASSET = "ZUSD"
MAX_LOTS = 10_000
MAX_RATIONAL_BITS = 4096
OPENING_FILE = "opening_spot_lots.json"


def empty_result():
    return {"schema": SCHEMA, "consistent": False, "reasons": [],
            "method": "FIFO", "basis": "spot_realized_after_allocated_fees_usd",
            "diagnostic_calculated": False, "includes_private_financial_data": False,
            "opening_cost_basis_verified": False, "provider_authenticity_verified": False,
            "accounting_complete": False, "late_corrections_verified": False,
            "daily_loss_window_eligible": False, "execution_authorized": False,
            "tax_reporting_eligible": False, "network_calls_performed": 0}


def bounded(value):
    ledger.require(max(value.numerator.bit_length(), value.denominator.bit_length())
                   <= MAX_RATIONAL_BITS, "cost_basis_arithmetic_limit")
    return value


def amount(value):
    return Fraction(ledger.number(value))


def total(values):
    result = Fraction(0)
    for value in values:
        result = bounded(result + value)
    return result


def quantity_receipt(value):
    """Exact rational is authoritative; the decimal is only a rounded display."""
    bounded(value)
    with localcontext() as context:
        context.prec = 1300
        displayed = (Decimal(value.numerator) / Decimal(value.denominator)).quantize(
            Decimal("0.000000000000000001"), rounding=ROUND_HALF_EVEN)
    return {"numerator": str(value.numerator), "denominator": str(value.denominator),
            "decimal_18_half_even": format(displayed, "f")}


def opening_inventory(raw, window, balances):
    data = ledger.decode(raw)
    ledger.require(data.get("schema") == OPENING_SCHEMA and data.get("method") == "FIFO"
                   and data.get("quote_asset") == USD_ASSET, "opening_lot_contract_invalid")
    ledger.require(data.get("wallet_scope") == window["wallet_scope"]
                   and type(data.get("as_of_unix")) is int
                   and data["as_of_unix"] == window["start"], "opening_lot_scope_invalid")
    source = data.get("assets")
    assets = set(balances) - {USD_ASSET}
    ledger.require(type(source) is dict and set(source) == assets,
                   "opening_lot_asset_set_mismatch")
    count = 0
    inventory, identities = {}, set()
    for asset in sorted(assets):
        rows = source[asset]
        ledger.require(type(rows) is list, "opening_lot_list_required")
        count += len(rows)
        ledger.require(count <= MAX_LOTS, "opening_lot_limit")
        lots, previous = deque(), None
        for row in rows:
            ledger.require(type(row) is dict and ledger.identifier(row.get("lot_id")),
                           "opening_lot_identity_invalid")
            identity = row["lot_id"]
            ledger.require(identity not in identities, "opening_lot_duplicate_identity")
            identities.add(identity)
            acquired = ledger.unix_time(row.get("acquired_unix"))
            ledger.require(acquired <= window["start"]
                           and (previous is None or previous < acquired),
                           "opening_lot_order_ambiguous_or_invalid")
            previous = acquired
            size, cost = amount(row.get("quantity")), amount(row.get("cost_usd"))
            ledger.require(size > 0 and cost >= 0, "opening_lot_amount_invalid")
            lots.append({"lot_id": identity, "quantity": size, "cost": cost})
        ledger.require(total(lot["quantity"] for lot in lots) == Fraction(balances[asset]),
                       "opening_lot_quantity_mismatch")
        inventory[asset] = lots
    return inventory, count


def _calculate(window, opening, closing, pages, trades, pairs, opening_raw):
    ledger.require(USD_ASSET in opening, "usd_cash_boundary_missing")
    ledger.require(all(value >= 0 for value in (*opening.values(), *closing.values())),
                   "negative_spot_balance_unsupported")
    inventory, opening_count = opening_inventory(opening_raw, window, opening)
    lot_identities = {lot["lot_id"] for lots in inventory.values() for lot in lots}
    initial_cost = total(lot["cost"] for lots in inventory.values() for lot in lots)
    aliases = defaultdict(set)
    for name, pair in pairs.items():
        for alias in (name, pair.get("altname"), pair.get("wsname")):
            if type(alias) is str and alias:
                aliases[alias].add((pair["base"], pair["quote"]))
    fees = defaultdict(Fraction)
    for page in pages:
        for row in page["result"]["ledger"].values():
            ledger.require(row["type"] == "trade", "nontrade_movement_unsupported")
            ledger.require(ledger.number(row["balance"]) >= 0, "negative_spot_balance_unsupported")
            fee = amount(row["fee"])
            ledger.require(fee == 0 or row["asset"] == USD_ASSET, "nonusd_fee_unsupported")
            fees[row["refid"]] = bounded(fees[row["refid"]] + fee)
    ordered, seen_times = [], set()
    for fill_id, fill in trades.items():
        ledger.require(len(aliases[fill["pair"]]) == 1, "spot_pair_identity_ambiguous")
        base, quote = next(iter(aliases[fill["pair"]]))
        ledger.require(quote == USD_ASSET and base != USD_ASSET, "nonusd_pair_unsupported")
        ledger.require(fill.get("misc", "") == ""
                       and fill.get("leverage", "0") in ("0", ""), "spot_fill_flags_unsupported")
        stamp = ledger.unix_time(fill["time"])
        ledger.require((base, stamp) not in seen_times, "spot_fill_order_ambiguous")
        seen_times.add((base, stamp))
        ordered.append((stamp, base, fill_id, fill))
    sales, buy_count = [], 0
    purchase_cost = disposed_cost = net_proceeds = Fraction(0)
    for _, base, fill_id, fill in sorted(ordered):
        size, cost, fee = amount(fill["vol"]), amount(fill["cost"]), fees[fill_id]
        lots = inventory[base]
        if fill["type"] == "buy":
            buy_count += 1
            ledger.require(opening_count + buy_count <= MAX_LOTS, "spot_lot_limit")
            lot_id = "fill:" + fill_id
            ledger.require(lot_id not in lot_identities, "spot_lot_identity_reused")
            lot_identities.add(lot_id)
            acquired_cost = bounded(cost + fee)
            lots.append({"lot_id": lot_id, "quantity": size, "cost": acquired_cost})
            purchase_cost = bounded(purchase_cost + acquired_cost)
            continue
        remaining, allocated, matches = size, Fraction(0), []
        while remaining:
            ledger.require(bool(lots), "spot_inventory_exhausted")
            lot = lots[0]
            used = min(remaining, lot["quantity"])
            # Fractions preserve the last share of a partial lot without rounding loss.
            basis = bounded(lot["cost"] * used / lot["quantity"])
            allocated = bounded(allocated + basis)
            matches.append({"lot_id": lot["lot_id"], "quantity": quantity_receipt(used),
                            "allocated_cost_usd": quantity_receipt(basis)})
            lot["quantity"] -= used
            lot["cost"] = bounded(lot["cost"] - basis)
            remaining -= used
            if lot["quantity"] == 0:
                ledger.require(lot["cost"] == 0, "exhausted_lot_cost_residual")
                lots.popleft()
        proceeds = bounded(cost - fee)
        disposed_cost = bounded(disposed_cost + allocated)
        net_proceeds = bounded(net_proceeds + proceeds)
        sales.append({"fill_id": fill_id, "asset": base, "matches": matches,
                      "net_proceeds_usd": quantity_receipt(proceeds),
                      "allocated_cost_usd": quantity_receipt(allocated),
                      "realized_pnl_usd": quantity_receipt(bounded(proceeds - allocated))})
    for asset, lots in inventory.items():
        ledger.require(total(lot["quantity"] for lot in lots) == Fraction(closing[asset]),
                       "closing_inventory_mismatch")
    ending_cost = total(lot["cost"] for lots in inventory.values() for lot in lots)
    ledger.require(initial_cost + purchase_cost - disposed_cost == ending_cost,
                   "spot_cost_conservation_failed")
    closing_lots = {asset: [{"lot_id": lot["lot_id"], "quantity": quantity_receipt(lot["quantity"]),
                             "cost_usd": quantity_receipt(lot["cost"])} for lot in lots]
                    for asset, lots in sorted(inventory.items())}
    return {"fill_count": len(trades), "buy_count": buy_count, "sell_count": len(sales),
            "opening_lot_count": opening_count,
            "closing_lot_count": sum(map(len, inventory.values())),
            "cost_conservation_consistent": True, "inventory_quantity_consistent": True,
            "private_details": {"sales": sales, "closing_lots": closing_lots,
                **{key: quantity_receipt(value) for key, value in {
                    "opening_inventory_cost_usd": initial_cost,
                    "purchases_including_fees_usd": purchase_cost,
                    "disposed_cost_usd": disposed_cost,
                    "closing_inventory_cost_usd": ending_cost,
                    "sell_proceeds_after_fees_usd": net_proceeds,
                    "realized_pnl_usd": bounded(net_proceeds - disposed_cost),
                    "ledger_trade_fees_usd": total(fees.values())}.items()}}}


def review_records(window_raw, opening_raw, closing_raw, page_raws, *,
                   trades_raw, pairs_raw, opening_lots_raw, include_private_details=False):
    result = empty_result()
    try:
        ledger.require(type(include_private_details) is bool, "private_details_option_invalid")
        ledger.require(type(opening_lots_raw) is bytes and len(opening_lots_raw) <= ledger.MAX_BYTES,
                       "opening_lot_bytes_invalid")
        reviewed = ledger.reconcile_ledger_records(window_raw, opening_raw, closing_raw, page_raws,
                                                    trades_raw=trades_raw, pairs_raw=pairs_raw)
        ledger.require(reviewed["consistent"] is True, "ledger_or_fill_review_failed")
        ledger.require(sum(map(len, [window_raw, opening_raw, closing_raw, *page_raws,
                                      trades_raw, pairs_raw, opening_lots_raw])) <= ledger.MAX_EXPORT_BYTES,
                       "cost_basis_export_size_exceeded")
        window = ledger.decode(window_raw)
        opening = ledger.baseline(opening_raw, window["wallet_scope"], window["start"])
        closing = ledger.baseline(closing_raw, window["wallet_scope"], window["end"])
        calculated = _calculate(window, opening, closing, [ledger.decode(raw) for raw in page_raws],
                                ledger.decode(trades_raw)["result"], ledger.decode(pairs_raw)["result"],
                                opening_lots_raw)
        if not include_private_details:
            calculated.pop("private_details")
        result.update(calculated, consistent=True, diagnostic_calculated=True,
                      includes_private_financial_data=include_private_details,
                      start_unix=window["start"], end_unix=window["end"],
                      input_hashes={**reviewed["input_hashes"],
                                    OPENING_FILE: hashlib.sha256(opening_lots_raw).hexdigest()})
    except ledger.LedgerError as exc:
        result = {**empty_result(), "reasons": [str(exc)]}
    except (ValueError, TypeError, KeyError, ArithmeticError, UnicodeError, RecursionError):
        result = {**empty_result(), "reasons": ["cost_basis_inputs_invalid"]}
    return result


def review_bundle(bundle_dir, *, include_private_details=False):
    """Fixed-name, bounded reads with final byte rechecks; no account access."""
    try:
        ledger.require(type(include_private_details) is bool, "private_details_option_invalid")
        root = Path(bundle_dir).absolute()
        inputs = {}

        def capture(name):
            inputs[name] = ledger._bundle_file(root / name, ledger.MAX_BYTES)
            ledger.require(sum(map(len, inputs.values())) <= ledger.MAX_EXPORT_BYTES,
                           "cost_basis_export_size_exceeded")

        for name in ("ledger_window.json", "opening.json", "closing.json", OPENING_FILE):
            capture(name)
        pages = ledger.decode(inputs["ledger_window.json"]).get("pages")
        ledger.require(type(pages) is list and 1 <= len(pages) <= ledger.MAX_ROWS // ledger.PAGE_SIZE,
                       "page_count_invalid")
        names = [f"ledger_{index:04d}.json" for index in range(len(pages))]
        for name in [*names, "query_trades.json", "asset_pairs.json"]:
            capture(name)
        result = review_records(inputs["ledger_window.json"], inputs["opening.json"],
                                inputs["closing.json"], [inputs[name] for name in names],
                                trades_raw=inputs["query_trades.json"], pairs_raw=inputs["asset_pairs.json"],
                                opening_lots_raw=inputs[OPENING_FILE],
                                include_private_details=include_private_details)
        ledger.require(all(ledger._bundle_file(root / name, ledger.MAX_BYTES) == raw
                           for name, raw in inputs.items()), "cost_basis_bundle_changed")
        return result
    except ledger.LedgerError as exc:
        return {**empty_result(), "reasons": [str(exc)]}
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return {**empty_result(), "reasons": ["private_cost_basis_bundle_unavailable_or_invalid"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline USD spot FIFO diagnostic; no live or tax authority.")
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--include-private-details", action="store_true",
                        help="Print private costs, positions and fill references; never publish this output.")
    args = parser.parse_args(argv)
    result = review_bundle(args.bundle, include_private_details=args.include_private_details)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["consistent"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
