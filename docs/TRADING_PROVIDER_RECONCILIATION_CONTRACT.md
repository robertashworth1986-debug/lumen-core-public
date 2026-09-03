# Provider Order Reconciliation

Status: offline record-consistency check implemented; provider-authenticated account reconciliation and production readiness NOT established.

## Implemented Boundary

`OrderSubmissionJournal.reconcile_readonly` opens an existing journal in SQLite read-only mode. It requires an ACKNOWLEDGED row and matching hashes for its stored request and acknowledgement. It compares that exact order with supplied raw JSON responses from Kraken QueryOrders, QueryTrades and AssetPairs. It does not fetch credentials, make network calls, create a missing database, change journal state, clear pending orders, submit/cancel an order, or calculate realized profit.

The check requires one acknowledged order, matching side/type/volume and limit price, unleveraged spot market/limit scope, terminal provider status, an explicit unique fill-ID list, exactly that fill set, and exact Decimal agreement between summed fill volume/cost/fee and the order totals. Pair aliases must resolve uniquely through supplied AssetPairs metadata. A canceled/expired order with partial execution remains partial; an unfilled cancellation is not a fill. Conditional-close parameters are rejected rather than treating parent-order evidence as proof of the child order.

Input records are private. Results contain bounded validation reasons, counts, outcome classification and source hashes, not order IDs, account IDs or provider exception text. Do not publish raw inputs or the journal.

## What a Consistent Result Does Not Prove

- Supplied JSON authenticity, authorized capture origin, account ownership or freshness. Hashes bind bytes; they do not authenticate Kraken.
- Fee debit currency or complete account-level fees. This check compares reported order/fill fee fields only; ledger evidence is still required.
- Opening inventory/cost basis, transfers, deposits, withdrawals, reversals, FX, margin financing, late corrections or all account activity.
- Daily realized PnL, tax accounting, profit, independent validation or permission to resume trading.
- Automatic recovery. Even consistent records leave the pending-order barrier in place, with `journal_clear_authorized=false` and `execution_authorized=false`.

## Required Next Integration

1. Build a separately reviewed read-only provider capture path with exact account/wallet scope, capture timestamps, request parameters and raw-response custody. Existing transport allowlists are unchanged by this work.
2. Capture QueryOrders with the related trades included, QueryTrades for exactly those IDs, and AssetPairs alias metadata. Use compatible taker-consolidation and rebase settings; mismatched representations must not be papered over with guessed tolerances.
3. Reconcile fee debits and asset movements against the ledger and inventory. Complete pagination, corrections and opening cost basis are required before producing a daily-loss window. A recent TradesHistory page alone is incomplete evidence.
4. Establish an operator-reviewed, durable reconciliation transition that cannot duplicate an order, discard partial exposure or erase unresolved events. No such clearing transition is implemented here.
5. Exercise the complete capture/reconcile/recovery flow against approved real evidence and independent replay before promotion. Synthetic test passes are not provider validation.

## Official References

Checked September 3, 2026:

- [Query Orders Info](https://docs.kraken.com/api-reference/account-data/query-orders-info): specific order records, related trade option and consolidation settings.
- [Query Trades Info](https://docs.kraken.com/api-reference/account-data/query-trades-info): individual fills and associated order, volume, cost and fee fields.
- [Get Trades History](https://docs.kraken.com/api-reference/account-data/get-trades-history): latest trades by default; not automatic complete account history.
- [Get Ledgers Info](https://docs.kraken.com/api-reference/account-data/get-ledgers-info): paginated asset movements, fees and wallet scope.

Verification: `tests/test_order_record_reconciliation.py` exercises synthetic source responses and temporary journals, including unchanged database bytes and a still-blocked second submission after consistent reconciliation.
