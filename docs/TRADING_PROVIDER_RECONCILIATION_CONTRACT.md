# Provider Order Reconciliation

Status: offline record-consistency check implemented; provider-authenticated account reconciliation and production readiness NOT established.

## Implemented Boundary

`OrderSubmissionJournal.reconcile_readonly` opens an existing journal in SQLite read-only mode. It requires an ACKNOWLEDGED row and matching hashes for its stored request and acknowledgement. It compares that exact order with supplied raw JSON responses from Kraken QueryOrders, QueryTrades and AssetPairs. It does not fetch credentials, make network calls, create a missing database, change journal state, clear pending orders, submit/cancel an order, or calculate realized profit.

The check requires one acknowledged order, matching side/type/volume and limit price, unleveraged spot market/limit scope, terminal provider status, an explicit unique fill-ID list, exactly that fill set, and exact Decimal agreement between summed fill volume/cost/fee and the order totals. Pair aliases must resolve uniquely through supplied AssetPairs metadata. A canceled/expired order with partial execution remains partial; an unfilled cancellation is not a fill. Conditional-close parameters are rejected rather than treating parent-order evidence as proof of the child order.

Every reported fill must include a positive price. For limit orders, each buy fill must be at or below the requested positive limit and each sell fill at or above it. Matching aggregate totals cannot excuse an out-of-limit fill. The checker does not invent a price-times-volume rounding tolerance: agreement between provider-reported costs and the account's actual asset debits still requires ledger reconciliation.

Input records are private. Results contain bounded validation reasons, counts, outcome classification and source hashes, not order IDs, account IDs or provider exception text. Do not publish raw inputs or the journal.

## Offline Reviewer Entry Point

The existing journal module now has a standalone review command. It does not import the live executor, load credentials, capture provider data, change an account, or write a report automatically. Run it against a private, closed export containing exactly these required files:

- `journal.sqlite`: a clean, standalone SQLite backup in rollback-journal mode, not a copied active database with uncaptured WAL content. WAL-format exports are rejected before opening SQLite; preparing a compatible export must not change the active database's mode.
- `client_order_id.txt`: the journal's existing UUID for the acknowledged attempt. Keep this out of command-line arguments and public files.
- `query_orders.json`, `query_trades.json`, `asset_pairs.json`: the original response bytes for the exact order/fill set and matching pair metadata. Do not recreate responses from a dashboard or infer missing fields.

Example command (replace the example private export directory with the actual reviewed export):

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/order_submission_journal.py --bundle E:/LumaProofVault/PRIVATE_ORDER_REVIEW
```

The command prints a bounded JSON result. Exit 0 means only that the supplied records are consistent; exit 1 means the review is blocked or inconsistent. Neither exit code authorizes execution, clearing, accounting promotion or publication. Missing files are not created. The tool rejects symlinks/junctions, non-regular inputs, oversized inputs and journal sidecar files. It re-reads the five inputs after reconciliation and fails if they changed. Use a quiescent trusted private export; these checks are not a sandbox against a hostile local process performing file-replacement races.

The output binds all five input byte sequences with SHA-256 hashes. It retains `provider_authenticity_verified=false` and `account_freshness_verified=false`: there is no authenticated capture timestamp, account-scope attestation or provider signature in this export format. It does not scan other attempts or claim complete account reconciliation. Store any retained output privately and compare the reported hashes during independent replay.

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
- [SQLite database file format](https://www.sqlite.org/fileformat.html) and [read-only WAL databases](https://www.sqlite.org/wal.html): header offsets 18/19 identify WAL mode; a read-only WAL connection can create sidecars, so the offline reviewer rejects this format rather than modifying an export.

Verification: `tests/test_order_record_reconciliation.py` exercises synthetic source responses and temporary journals, including unchanged database bytes, a still-blocked second submission, per-fill buy/sell limit violations, malformed/missing/oversized inputs, changing exports, and the actual offline CLI subprocess. These fixtures are not captured provider evidence or an independent reviewer receipt.
