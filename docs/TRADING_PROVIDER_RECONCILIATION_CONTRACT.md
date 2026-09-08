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

## Daily-Loss Risk Input Custody

The separate `code/execution/daily_loss_window.py` reader consumes the normalized
`provider_daily_loss_window_v1` adapter contract for the UTC-day risk decision.
It does not convert the offline FIFO diagnostic into provider accounting. The
required basis remains `cumulative_realized_pnl_net_all_fees_usd`, with complete
fills, fees, FX, opening cost basis and late-correction coverage.

The window JSON and both named normalized source JSON files are each limited to
4,000,000 bytes. Non-regular files, symlinks, Windows reparse points/junctions and
redirected ancestor paths are rejected. Reads are capped even if a file grows
after its initial size check. All three byte sequences are reread after scope,
amount and coverage validation; a changed, missing or newly redirected file
discards the numeric result. If both snapshots name one source, its captured
bytes must agree; a later read cannot replace the earlier bytes in the check.
For wall-clock calls, freshness and the UTC-day
boundary are checked again after the source reads. Explicit `now` remains a
caller-supplied evaluation clock for deterministic replay, not proof of real time.

A failed custody check returns unknown daily PnL, never zero or a caller's cached
lifetime amount. The risk kernel then includes an accounting-evidence rejection,
which prevents the executor from treating the failure as heat-only and attempting
asset recycling. No approval, daily threshold or live-order restriction is relaxed.

These are bounded checks on trusted, quiescent adapter exports. Sequential reads
cannot provide an atomic snapshot against a hostile writer or prevent changes
after the final check. Matching hashes and an `origin=provider_accounting` label
do not authenticate the provider, account, completeness assertions or adapter.
Approved real capture, economic completeness and independent review remain open.

## Explicit Read-Only Capture API

`code/execution/kraken_order_evidence_capture.py` implements the next capture component without importing the live engine or broadening its transport permissions. Nothing captures on import or through its CLI. A trusted operator integration must explicitly construct `KrakenOrderEvidenceTransport` with credentials, an action-time `approval_check` and a single-use `approval_consume` hook, then call `capture_order_bundle` on a newly prepared private export. Missing consumption hooks deny dispatch even when both checks return true. No environment/key-file discovery is implemented. The receipt-store adapter described below is implemented and tested but has NOT been connected to the deployed HumanUnlock controller; always-true hooks are acceptable only in synthetic tests, never as substitutes for real approval.

The callback receives the purpose, fixed origin, exact endpoint/parameters and credential fingerprint before signing and again before dispatch, and must return the literal `True`. Callback exceptions and revocation stop dispatch. The three permitted routes are QueryOrders, QueryTrades and AssetPairs; direct helper calls cannot use order/cancel/funding routes or broaden the parameter sets. Private transport pins `https://api.kraken.com`, requests TLS verification, disables environment proxy configuration and redirects, bounds each response to 4 MB, and does not retry or reset a nonce on errors. Prefer a dedicated query-only key with one owner of its nonce sequence. Key permissions and legal account ownership are not inferred from a successful response.

The transport snapshots the plain string-valued parameter dictionary before validation or either approval check. Both approval checks, the signed HTTP request and the saved request metadata use that same snapshot. A caller changing its original dictionary while approval is being evaluated cannot redirect the capture to a different order, fill set or pair, or insert an extra parameter. Non-string parameter keys/values and dictionary subclasses are rejected before approval/signing. This is alias-isolation for the request, not a sandbox against arbitrary trusted callback code modifying the transport internals.

The prepared export initially contains only the clean rollback-mode `journal.sqlite` backup and `client_order_id.txt`. The API validates the stored acknowledged attempt before any request. It obtains one terminal order with non-consolidated trade IDs and base-unit representation, queries exactly those fill IDs in batches of at most 20 (maximum 1,000 fills for a bounded run), obtains the requested pair metadata, and queries the order again. A changing order, an incomplete batch or a provider error stops the result from being marked consistent. Nonterminal orders are retained for inspection but are not reconciled. No journal clearing is performed.

Original response files and private endpoint/parameter/time/hash receipts are preserved. `query_trades.json` is explicitly a derived exact union of the disjoint raw batches, not a claimed original single HTTP response. For an unfilled cancellation its empty result derives from the explicit empty order fill list; the tool never issues a broad empty-ID trades query. Partial captures remain in place with a blocked manifest. Existing export files are never overwritten or silently retried; prepare a new authorized snapshot for another attempt.

The separate offline capture verifier checks raw-response hashes, exact requested order/fill sets, per-request timestamps, a consistent credential fingerprint, the unchanged initial/final order, pair scope, the derived fill union and a fresh run of the existing offline reconciliation. It rejects inconsistent status/authority assertions. Use this verifier for captured packages rather than treating the five-file check alone as verification of capture provenance:

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/kraken_order_evidence_capture.py --verify-bundle E:/LumaProofVault/PRIVATE_ORDER_REVIEW
```

All export files and manifests are PRIVATE and must remain outside public repositories, dashboards and reviewer mirrors. The capture API expects the operator to supply a directory with appropriate private filesystem permissions; it does not establish Windows ACLs. Only the source, tests and this contract are eligible for the bounded private reviewer mirror.

Validation to date uses mocked HTTP and synthetic journal records only. Local timestamps, credential hashes and TLS-request settings are custody metadata, not provider-signed attestations, independent validation or proof that the API key belongs to the account named by an operator. `provider_authenticity_verified`, `credential_permissions_verified`, `accounting_complete`, `journal_clear_authorized` and `execution_authorized` remain false. Deployment/controller integration, an approved real capture and ledger/inventory reconciliation are still required.

## Offline Ledger Window Replay

`code/execution/kraken_ledger_reconciliation.py` now checks the next accounting layer: supplied native-asset balance movements over a bounded ledger window. This is not a capture adapter, account-authenticity check, realized-PnL engine or automatic recovery path. It never imports the live engine or reads credentials, and no ledger endpoint was added to the existing transport allowlist.

The private export contains `ledger_window.json`, `opening.json`, `closing.json` and sequential `ledger_0000.json` response files. `ledger_window.json` uses schema `kraken_ledger_window_v1`, one nonempty `wallet_scope`, integer Unix `start` and `end`, and a `pages` list. Each page records its exact sequential `file`, identical `wallet_scope`, and `parameters`: `asset=all`, `aclass=currency`, `type=all`, the same integer `start/end`, integer `ofs=50*page_index`, boolean `without_count=false`, and `rebase_multiplier=base`. The window is start-exclusive and end-inclusive, matching the documented endpoint. Wallet labels/request metadata are operator-supplied, not proof of a specific authenticated account.

Each boundary snapshot uses schema `kraken_ledger_boundary_v1`, matching `wallet_scope`, integer `as_of_unix` equal to its window boundary, and `balances` mapping exact native asset names to decimal strings. Both snapshots must explicitly include the same assets, including zero balances for assets first appearing in the window. Do not synthesize an opening balance to make a replay pass. Establish it from separately reviewed historical ledger/balance evidence before using real exports. The current component does not establish historical snapshot provenance or construct snapshots automatically.

The tool checks raw response counts, exactly 50 rows per nonfinal page, complete expected offsets, stable counts, no repeated ledger IDs across pages, duplicate JSON members, exact window membership and matching asset class. Missing pages, narrowed asset/type filters, changed counts, ambiguous timestamp ties and mismatched closing balances fail. At most 10,000 rows, 4 MB per file and 32 MB per export are accepted. Response timestamps retain decimal precision; no binary-float rounding is introduced at the window boundary.

For each asset, replay uses `next_balance = previous_balance + signed_amount - fee`. It checks every intermediate provider-reported balance, not only the final sum. Equal-time entries require a unique balance-linked successor; unresolved ordering is reported, not guessed from row IDs. Deposits, withdrawals, transfers, adjustments and unknown event types are retained as balance movements, not labeled profit. Negative fees currently require separate review and are rejected. Base assets, reward/staking suffixes and fee-credit assets are not collapsed; no FX or fee-currency estimate is invented.

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/kraken_ledger_reconciliation.py --bundle E:/LumaProofVault/PRIVATE_LEDGER_REVIEW
```

The CLI writes nothing and prints only bounded status, counts, window boundaries and hashes of supplied inputs. It reuses the private-file symlink/junction and size checks and rechecks all source bytes before returning. It requires a quiescent trusted export, not an adversarial local filesystem. Exit 0 establishes internal pagination and balance-chain consistency only. Matching counts/closing balances cannot prove absence of omitted offsetting transactions or post-capture corrections, authenticate supplied bytes, establish opening cost basis, link every movement to a known order, value fees in USD, or support a daily-loss reset. Those remaining gates stay explicit: `accounting_complete`, `provider_authenticity_verified`, `account_freshness_verified`, `late_corrections_verified`, `realized_pnl_calculated`, `journal_clear_authorized` and `execution_authorized` are all false even on success.

Validation uses synthetic records only. Tests include multi-page newest-first results, empty activity, fees in a different asset, unchanged assets, suffix isolation, partial pages, duplicate IDs, inconsistent intermediate balances despite matching net totals, deposits/reversals, exact timestamp boundaries, source mutation, private-value redaction, and the actual read-only CLI. Source/test files may enter the bounded private reviewer mirror; raw ledger and boundary exports must not.

## Fill-To-Ledger Cross-Check

The ledger reviewer supports `--with-trades`. This additionally requires private `query_trades.json` and `asset_pairs.json` files in the same export. Their bytes are included in the input hashes, size bounds and end-of-review mutation check. The command still performs no capture or account action:

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/kraken_ledger_reconciliation.py --bundle E:/LumaProofVault/PRIVATE_LEDGER_REVIEW --with-trades
```

The exact set of fill keys must equal the set of `refid` values for every `trade` entry in the supplied window. This is a whole-window exchange-trade check, not a single-order filter: extra/missing fills and mixed event types under a fill reference fail. Each unleveraged market/limit fill must be in the window and resolve through exactly one supplied AssetPairs record. Both principal legs are required: buys credit base volume and debit quote cost; sells debit base volume and credit quote cost. Each native asset may appear only once per fill. Nonempty trade subtypes, duplicate principal legs, wrong-side amounts and unrecognized pair aliases fail instead of being netted away. Split-asset-leg representations require explicit future support, not a guessed tolerance.

Native ledger fees already participate in every balance step. The linkage check accepts an additional asset only when its amount is zero and its fee is positive; these are explicit fee-only movements, not inferred conversions. It deliberately does not equate the trade's quote-denominated fee estimate with the actual native debit. Other representation types, including fee credits represented as nonzero amount rather than fee, remain unsupported. Deposits and other non-trade events still undergo balance replay but are not promoted into matched exchange fills or profit.

`trade_ledger_link_consistent=true` means only that the supplied fill and ledger representations agree. Output contains counts and byte hashes, not fill, order or asset identifiers. `order_journal_link_verified=false` and `fee_quote_valuation_verified=false` remain explicit. The original order journal is not consumed by this command; a future composition must bind the exact same fill bytes to the acknowledged order records and prove account scope. Native fee valuation, opening cost basis, authenticated capture, corrections and independent replay remain necessary. Synthetic buy/sell, fee-asset, missing/extra/mismatched record, multi-fill and actual CLI tests do not establish provider-tested compatibility or accounting completion.

## Offline USD Spot FIFO Diagnostic

`code/execution/kraken_spot_cost_basis.py` adds an opt-in offline cost-basis calculation on top of the existing whole-window ledger and fill cross-check. It does not change the ledger review's authority fields or wire results into the live risk kernel. This is an explicit FIFO diagnostic convention, not tax advice, provider-accounting certification, or an election of an account's accounting policy.

The supported subset is unleveraged spot market/limit fills quoted in exact native `ZUSD`, with fees debited in `ZUSD`, nonnegative balances, and no non-trade ledger movements. Non-USD quotes (including stablecoins), non-USD fees, margin, nonempty execution flags, transfers, deposits, withdrawals, corrections and other event types stop this diagnostic rather than receiving invented cost basis or FX. They remain representable in the underlying native-balance reviewer. Multiple fills in the same asset at the same timestamp are rejected as ambiguous; chronological order is never guessed from fill IDs.

Use the same fixed-name private ledger export with `query_trades.json` and `asset_pairs.json`, plus `opening_spot_lots.json`. The opening file must use schema `kraken_spot_opening_lots_v1`, method `FIFO`, `quote_asset=ZUSD`, and exactly the ledger window's `wallet_scope` and integer `as_of_unix=start`. Its `assets` object must cover every non-USD boundary asset, including an empty list for a zero position. Each lot supplies a unique `lot_id`, acquisition time `acquired_unix` no later than the boundary, positive decimal-string `quantity`, and nonnegative decimal-string `cost_usd` INCLUDING already allocated acquisition fees. Lists must be in strictly increasing acquisition-time order; tied opening lots require separate review. Exact summed quantities must equal opening balances. Do not fabricate historical costs or use zero for unknown costs.

Minimal synthetic shape (not an account record):

```json
{
  "schema": "kraken_spot_opening_lots_v1",
  "wallet_scope": "fixture-wallet",
  "as_of_unix": 1000,
  "quote_asset": "ZUSD",
  "method": "FIFO",
  "assets": {
    "XXBT": [{"lot_id": "fixture-lot", "acquired_unix": 500,
              "quantity": "1", "cost_usd": "100"}]
  }
}
```

Buy cost is reported fill cost plus actual USD ledger fees. A sell consumes oldest lots, allocates their costs in proportion to quantity consumed, and deducts its actual USD ledger fee from proceeds. The trade response's fee estimate is not substituted for a debit receipt. Exact rational arithmetic retains partial-lot fractions and negative results, proves opening cost plus purchases minus disposed cost equals ending cost, and checks ending quantities against the reconciled closing balances. No price, unrealized value or FX is fetched. Buy fees on unsold inventory are capitalized in this diagnostic, not immediately expensed; this is NOT `cumulative_realized_pnl_net_all_fees_usd` and cannot satisfy `daily_loss_window.py`.

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/kraken_spot_cost_basis.py --bundle E:/LumaProofVault/PRIVATE_LEDGER_REVIEW
```

The default JSON contains only bounded statuses, counts, window times and input hashes. Add `--include-private-details` ONLY in a trusted private review to include individual lot/fill references, cost allocations, remaining inventory and realized diagnostic totals. Each exact value is a rational `numerator`/`denominator`; `decimal_18_half_even` is a rounded display, not the exact value. Private outputs and opening lots must never enter public dashboards, the public repo or reviewer mirrors. The command writes nothing, performs no network request and creates no missing export.

Inputs retain the existing 4 MB/file, 32 MB/export and 10,000-ledger-row bounds, with at most 10,000 total opening plus new lots and 4096-bit rational numerators/denominators. Duplicate JSON members, ambiguous/reused lot identities, missing history, broken fill links, negative spot inventory, symlinks/junctions, and source changes during a quiescent-export review fail closed and discard private/success output. The filesystem checks do not protect against a hostile local process replacing inputs between checks. All original source byte hashes, including the supplied opening-lot file, are returned on success; hashes do not authenticate their economic meaning.

`consistent=true` and `diagnostic_calculated=true` establish only this bounded calculation on supplied records. `opening_cost_basis_verified`, `provider_authenticity_verified`, `accounting_complete`, `late_corrections_verified`, `daily_loss_window_eligible`, `tax_reporting_eligible` and `execution_authorized` remain false. Source validation, real-account history/correction coverage, approved capture integration, an agreed accounting policy, daily-window adapter and independent reproduction remain open. Verification to date uses synthetic records only; no real account calculation or performance claim is established.

Official interface references checked September 8, 2026: [Kraken Get Ledgers Info](https://docs.kraken.com/api-reference/account-data/get-ledgers-info), [Kraken Query Trades Info](https://docs.kraken.com/api-reference/account-data/query-trades-info). The FIFO policy and restrictions above are this diagnostic's explicit contract, not an assertion that Kraken prescribes this accounting method.

## Composed Order And Ledger Review

The same offline reviewer now accepts repeatable `--order-bundle` arguments. This implies the trade-link check and consumes existing closed five-file order exports alongside the ledger export; it does not build another order journal, capture data, infer missing records or clear pending attempts.

```powershell
python C:/LumaTrader/INSTITUTIONAL_STACK_V2/code/execution/kraken_ledger_reconciliation.py --bundle E:/LumaProofVault/PRIVATE_LEDGER_REVIEW --order-bundle E:/LumaProofVault/PRIVATE_ORDER_REVIEW
```

Supply one order bundle for every order referenced by the ledger window's fills. Up to 16 bundles and 128 MB of combined source bytes are permitted per review, with the existing per-file and ledger-export bounds still enforced. The existing order reviewer checks each acknowledged journal entry, stored request/acknowledgement hashes, terminal status, intent, limit prices and exact fill totals. The composition then requires identical decoded AssetPairs metadata and a typed, exact match for each overlapping fill record. Object key order and whitespace may differ; JSON booleans cannot compare equal to numbers. Representation changes such as integer versus fractional timestamps require reviewed normalization outside this component and do not silently pass.

Every referenced order and every window fill must be covered, without duplicate order bundles, reused client-order UUIDs or reused fills. Client identifiers are compared after the existing canonical UUID validation, not by file hash alone; adding whitespace cannot disguise a duplicate. All fills and each supplied order's `closetm` must fall within the start-exclusive/end-inclusive window, and fills cannot occur after closure. Orders spanning the boundary need a wider, complete export; a truncated subset cannot pass. Terminal unfilled cancellations can be reviewed with an empty fill set, but their closure must still be inside the window. The supplied order list is not proof that all unfilled orders in the account were disclosed.

After joining, the tool rechecks every bound file hash and rejects new journal sidecars. The input hashes are grouped by ledger and ordered order bundles, without exposing paths or identifiers. The quiescent/trusted private-export requirement remains; this is not an adversarial filesystem sandbox or a provider attestation.

Only this composed mode can set `order_journal_link_verified=true` and `all_window_order_references_covered=true`. They mean internal record linkage, not account authentication, economic completeness or clearing permission. `authenticated_account_scope_verified`, `provider_authenticity_verified`, `accounting_complete`, `fee_quote_valuation_verified`, `late_corrections_verified`, `realized_pnl_calculated`, `journal_clear_authorized` and `execution_authorized` stay false. Original orders, fills and ledger records from different unauthenticated sources could still be made mutually consistent; approved account-bound capture and independent review remain required.

## Type-Preserving Capture Custody

Initial and final decoded order records, the captured fill-batch union versus its
derived file, and the stored versus recomputed offline review are compared using
canonical JSON, not Python's permissive boolean/numeric equality. Boolean/integer
substitutions, integer/fractional representations and signed floating zero changes
are rejected. Object key order and insignificant whitespace are not changes.
Receipt HTTP status, byte counts and captured-response counts must be integers,
not booleans or numerically equal floating-point values. Derived empty-fill flags
remain literal booleans. No provider representation conversion is inferred.

This closes an internal custody-check gap, including when an altered initial
record's byte hash is recomputed in the manifest. It does not authenticate the
source or prevent a party with control of all input files from fabricating a
self-consistent bundle. The trusted private-export and independent-review gates
remain unchanged. Regression tests use synthetic responses only.

## Required Next Integration

Approval-controller prerequisite review (September 3): the existing shared
`code/governance/external_action_gate.py` receipt store now requires literal boolean
HumanUnlock confirmation, rejects consumption before approval or at/after expiry,
and rejects timezone-naive consumption clocks. The default clock is sampled after
the database write lock so a wait cannot silently preserve an expired approval.
These checks are not authentication: the caller must authenticate the human and
protect the database and injected clock.

`code/governance/kraken_capture_approval.py` now binds this store to the capture
hooks through `CaptureRequestApproval.check` and `.consume`. Its action type is
`capture_order_evidence`, not live execution. The target fingerprint is the exact
credential hash; the artifact hash binds purpose, pinned origin, endpoint, and
exact string-valued parameters without case-folding record identifiers. Both the
adapter and transport reject mutation routes and widened query parameters.
`ExternalActionGate.check` validates but does not reserve or consume a receipt.
Final consumption repeats the full scope/time/status checks atomically and commits
before HTTP dispatch. Two callers sharing one receipt cannot both dispatch. A
timeout, storage error or uncertain response after consumption does not restore it.

One pre-issued receipt is required for EACH HTTP call, including separate receipts
for the initial and final identical order query, and for each exact fill batch.
A trusted controller must route each call to its matching receipt; these hooks do
not issue approvals or authorize as-yet-unknown fill IDs automatically. The controller
must authenticate the operator, bind a reviewed `source_sha256` context, check
account scope/ACLs and maintain revocation policy. The adapter now requires a
source-context revalidator; absent, malformed or mismatched results deny access.
It rechecks before and after both receipt checks and consumption. If source drift
is detected after consumption (including during a database lock wait), dispatch
is denied and the receipt stays spent. A trusted callback is not authentication.

`capture_source_context_sha256(bundle_dir)` derives a bounded read-only context
from the closed prepared journal, canonical client-ID file, destination path hash,
and six fixed capture/journal/governance source and initializer files. Each source
file is limited to 4 MB; the prepared journal is limited to 64 MB and client file
to 100 bytes. Existing private-file checks reject links and junctions. Two reads
must agree; WAL headers, sidecars, missing/oversized files and malformed IDs fail.
Capture outputs do not alter the prepared-input digest. Full paths and identifiers
are not emitted by the helper. It does not open the database, import source copies,
read credentials, issue receipts or contact the provider.

The controller can use `CaptureRequestApproval.for_prepared_export` to bind that
revalidator to an already-approved digest and fixed private export path. The
factory never replaces the approved digest with a newly observed value. A direct
constructor without a context callback can no longer authorize a request. Its
`check_destination` method compares the actual capture path with the factory-bound
path and revalidates that approved source context. A directly constructed adapter
without a capture directory cannot approve a destination. Checks establish current
disk-byte agreement, not loaded-code attestation, complete dependency integrity,
destination ACLs, account ownership or protection from an adversarial filesystem.
The trusted, quiescent-source requirement remains; changes after the final check
cannot be made atomic with an external HTTP dispatch.

The capture transport now accepts a required-for-bundles `destination_check`
callback. The trusted controller must bind it to the same approved context as the
request hooks, using the factory adapter's `check_destination`. Missing callbacks,
exceptions and nonliteral True values deny bundle processing, network
requests or capture writes. The actual absolute destination is checked at entry,
before request approval, after receipt consumption and before each output write.
One transport permits only one active bundle capture and binds the lease to its
owning thread. Another root or thread cannot borrow that lease. Separate transport
instances still require controller-level exclusion and private directory ownership.

Losing destination approval after consumption does not restore the receipt. Losing
it after an HTTP response prevents saving that response, including a failure
manifest at the now-unapproved destination. The result remains blocked and may
report capture_manifest_not_persisted; existing files are not removed or replaced.
Operator reconciliation of an interrupted attempt is required, not automatic retry.
Standalone read-only queries still require their exact receipt hooks but do not
create bundle files. No account or HTTP action is enabled merely by constructing
these callbacks, and private attributes/callbacks remain trusted controller code.
Receipt checks are not reservations, and a completed consumption cannot cancel an
already-dispatched request. There is no deployed issuance UI, controller route,
capture-resumption mechanism or approved real-account capture in this change.

The existing capture manifest format still establishes local custody only; its
offline verifier does not cross-check the private approval database or certify
human consent. Preserve the private receipt database for operator audit. Neither
the database nor raw captures belong in public or private reviewer-source mirrors.
Tests use temporary receipt databases and fake HTTP, including a complete four-call
synthetic capture, replay/concurrency denial, scope mismatch, expiry at dispatch,
and permanently consumed approval after network failure.

The existing operational review kit now requires the journal, capture and ledger sources,
their focused test modules, the receipt store/adapter and their tests, and this contract in its hash-bound snapshot. Its
`provider_reconciliation_review` section records the copied source hashes and explicitly
labels the evidence as source plus synthetic tests, not an authenticated account result.
The kit builder does not execute these tests or perform a capture. The existing return
verifier rejects missing required snapshots and drift in any required current source.
Raw account exports remain excluded. This packaging does not change production gates,
certify accounting completeness, clear the journal or grant execution authority.

1. Review and deploy the implemented receipt adapter, destination guard and prepared-export context factory through the trusted action-time approval controller, including same-context hook binding, exact per-call receipt routing and loaded-code/dependency verification. Confirm private destination ACLs and cross-process ownership, exact account/key scope and a dedicated nonce owner. Existing live transport allowlists are unchanged. No production controller binding or approved real capture has been performed.
2. Run an explicitly approved capture through the fixed QueryOrders/QueryTrades/AssetPairs routes and verify the original batches offline. The current implementation fixes non-consolidated order trade IDs and base-unit representation. Establish account/wallet ownership and resolve provider-specific representation mismatches without guessed tolerances.
3. Bind approved ledger/boundary capture and order capture to the implemented composed order/fill/ledger reviewer, using a complete common window and authenticated account scope. Complete capture provenance, corrections, opening cost basis and fee valuation are still required before producing a daily-loss window. A recent TradesHistory page alone is incomplete evidence.
4. Establish an operator-reviewed, durable reconciliation transition that cannot duplicate an order, discard partial exposure or erase unresolved events. No such clearing transition is implemented here.
5. Exercise the complete capture/reconcile/recovery flow against approved real evidence and independent replay before promotion. Synthetic test passes are not provider validation.

## One-Attempt Approval Sequence

`ApprovedCaptureSequence` in the existing governance adapter wires the source,
destination and per-request receipt hooks to the capture transport. It accepts
3-53 distinct already-issued receipt IDs in exact request order, one approved
source-context digest and one private bundle destination. It performs no receipt
issuance, credential discovery, portal login or live-order operation. Credentials
are explicit arguments to `run`, not retained on the sequence object.

The runner routes both checks and consumption to the current receipt and advances
only after confirmed consumption. It rejects reordered or missing approvals at
the first scope mismatch and will not discover/approve new fill IDs. Initial and
final identical order reads still require separate receipts. A complete attempt
requires every planned receipt to be used and the existing offline custody check
to pass, with source/destination checks around that verification. Connections are
closed in the terminal path; close failures are reported as blocked.

Each runner instance is one-attempt, not resumable: concurrent or repeated calls
are denied, even after initialization failure. It never restores spent receipts,
restarts the capture or overwrites partial exports. The private receipt store and
fresh-export checks remain authoritative across new instances/processes.
`completed_request_approvals` counts consumption callbacks that returned success;
it is NOT an authoritative count of consumed database rows if a callback failed
after committing. A returned BLOCKED result requires receipt-store and partial-file
review, not automatic retry. `receipt_audit_required` remains true even on local
success. File custody is not operator authentication, account ownership, complete
accounting, independent validation or permission to clear the pending journal.

The trusted authenticated controller must still collect approval for the exact
requests. Unknown fill IDs need a separately approved read-only discovery step
and subsequent human review; the runner does not solve that by granting itself
broader authority. Private ACLs, deployment verification of destination exclusion, nonce ownership,
loaded-code/dependency verification and deployment remain outstanding. Tests use
synthetic records, temporary receipts and fake HTTP only.

## Persistent Destination Attempt Claim

After validating a fresh two-file prepared export, capture now creates
`capture_attempt.json` using exclusive creation and flushes it to storage before
any request approval is consumed or HTTP is attempted. Concurrent processes that
both passed the freshness check compete on this single filesystem operation.
Only its successful owner proceeds; a loser writes no response or manifest.
The marker contains a random attempt ID and hashes of the prepared files, not
credentials, account IDs, order IDs or approval receipts.

The marker is never deleted or reset by capture, including after success, HTTP
failure, storage failure or process exit. A partial/empty marker also prevents
reuse of that prepared directory. This is deliberate one-attempt ownership, not
an expiring lock or automatic recovery. Operators must inspect partial evidence
and consumed approvals before preparing any separately approved new export.
It does not clear the original pending order journal or authorize another order.

The active transport checks the exact marker bytes at destination checks,
including after receipt consumption before HTTP and before every output write.
Revocation, marker removal or replacement blocks further dispatch/writes. Such a
change cannot undo an earlier provider response or restore spent approval.
Manifest schema v2 includes the marker hash; the offline verifier requires its
schema, canonical UUID, exact prepared hashes and unchanged bytes through final
verification. Legacy v1 manifests do not pass this upgraded custody verifier;
retain their original frozen verifier/package for historical inspection rather
than silently relabeling them as v2.

Tests cover a real two-process collision after both freshness checks, forced
process exit immediately after claim, restart denial, marker corruption,
fsync failure and marker removal after approval consumption. All HTTP is fake.
This relies on a trusted private local filesystem with atomic exclusive-create
semantics. It is not protection against a writer authorized to remove/rewrite
private files, does not make check/dispatch atomic, and has not established
network-filesystem or power-loss durability. Dedicated credential/nonce ownership
across different directories and authenticated operator/account controls remain
separate deployment prerequisites.

## Durable Capture Credential Ownership And Nonces

`ApprovedCaptureSequence` now uses `CaptureNonceCoordinator` in the existing
private approval database. A short SQLite write transaction acquires one logical
owner per credential fingerprint; that owner remains active for the entire
capture, including HTTP, output verification and connection close. No SQLite
write transaction is held across HTTP or receipt consumption. Cooperating
processes with different output directories still contend on this shared owner.

For every private request, the coordinator commits the larger of the current
nanosecond clock and the previous persisted nonce plus one before returning it
for signing. A clock rollback cannot lower an existing floor. The transport
requires this trusted provider rather than falling back to a process-local clock,
and rejects booleans, nonintegers, reused values and values outside its positive
signed-64-bit storage range. That range is an implementation-supported subset of
Kraken's unsigned-64-bit protocol, not a restriction imposed by Kraken.
Invalid clocks, exhausted floors and database failures block dispatch; nonces
already allocated and receipts already consumed are never restored for retry.
Public AssetPairs requests require their exact approval but no private nonce.

Only a verified complete capture followed by a successful transport close releases
the credential to `ready`. Failed or uncertain attempts leave it in `review`;
abrupt process death leaves it `active`. Neither state expires or automatically
resets, and this module provides no operator override or recovery endpoint.
Failure to confirm completion keeps the sequence result BLOCKED. Successful file
custody may still be recorded alongside a blocked close/completion result: it
does not mean the private approval/credential audit is complete.

All cooperating processes must use the same trusted private database. A dedicated
key must not also be used by older clients, another database, or another host
without an equivalent shared owner. This change does not retrofit older trading
clients or discover keys. Database replacement/rollback, private ACLs, initial
provider nonce history, deployment verification and authenticated operator
recovery remain explicit operational prerequisites. A new local database is not
proof that a previously used key has a new provider nonce history. Preserve the
store privately; do not copy it into a reviewer kit or public repository.

Tests exercise separate OS processes, forced process exit with a persisted owner,
clock rollback, malformed/exhausted floors, transport provider failure and
integration with exact per-call receipts. They use synthetic keys and fake HTTP,
not Kraken account evidence. These controls do not establish complete accounting,
profitability, independent validation or live-execution authority.

## Captured Orders In Composed Ledger Review

The existing order-and-ledger reviewer automatically invokes the offline capture
verifier when an order export contains a capture manifest, attempt claim, initial
order response or raw trade batch. Partial or corrupt capture evidence fails the
composed review; it is never silently treated as a historical five-file export.
Unlisted raw trade batches also fail verification. The verifier returns hashes
for the prepared journal/client identity, every original response, derived fill
file, attempt claim and manifest. The composed reviewer binds and rechecks those
bytes after its order/fill/ledger joins, and rejects a changed capture-file set.
Original capture bytes count toward the existing 128 MB composed acceptance
limit, alongside the ledger and final order exports. Child verification still
performs its own bounded reads before this aggregate acceptance check.

Use `--order-bundle <private-export>` for each window order and
`--require-order-capture-custody` when every order must have verified capture
evidence. The strict flag without an order bundle is a CLI error. Historical
record-only exports remain reviewable without that flag, with capture custody
explicitly false; mixed exports report the captured count but never claim all
orders have capture custody. Removing every capture artifact cannot be detected
as prior capture by this local verifier, so strict mode is required when the
workflow expects capture evidence. This is not signed or externally anchored
provenance and does not protect against an actor rewriting the entire bundle.

`order_capture_custody_verified` describes only the supplied order evidence.
`ledger_capture_custody_verified` and `authenticated_account_scope_verified`
remain false. Neither mode grants order authority, clears a journal, proves
provider authenticity or complete account coverage, values fees in quote
currency, calculates realized PnL, or establishes independent validation.
Trusted quiescent exports remain required; final checks do not prevent hostile
filesystem races after review. Tests cover filled, partially canceled and
unfilled orders through fake HTTP capture followed by the actual offline CLI,
raw-file mutation, partial capture, mixed exports, and byte-budget enforcement.
No real-account capture is performed by these tests or by the offline CLI.

## Private Native-Asset Movement Breakdown

The offline ledger command also accepts `--include-private-rollforward`, alone or
with `--with-trades`, `--order-bundle` and strict order-capture custody. Default
output remains redacted: it contains neither asset balances nor movement amounts.
The opt-in prints sensitive financial data to standard output; use only in a
trusted private review session, not public logs, dashboards or reviewer mirrors.
It does not write a report automatically or read an account.

For each exact asset, including unchanged and suffixed assets, the private report
shows opening/closing balances, gross credited amounts, signed gross debited
amounts, native fees, net balance change and a zero required balance residual.
It separates rows labeled `trade`, `deposit`, `withdrawal` and `other` by the
supplied event type. Every row and fee contributes once. A credit and reversal
are shown separately even when their net is zero. Unknown events retain their
amounts under `other`, without echoing untrusted event names or transaction IDs.
Decimal arithmetic is isolated from caller precision and output uses exact
decimal strings, not rounded binary floats or scientific notation.
Private breakdowns are bounded to 10,000 assets, including zero-activity assets;
larger snapshots fail this opt-in rather than silently truncating the report.

The labels are not verified economic classifications. A deposit can include
internal transfers or credits, and `other` may contain purchases, rewards,
adjustments or transfers needing review. A positive `trade` balance change is
not profit: inventory cost basis and valuation are not established. Fees remain
in their actual native ledger units; no cross-asset total or conversion from the
fill's quote-currency fee estimate is made. These interpretations follow the
official ledger references below, rechecked September 4, 2026 UTC.

`native_asset_rollforward_verified=true` means only that this movement breakdown
balances within the already-validated supplied window. `includes_private_financial_data`
marks opt-in output. Neither appears true on failure; no private breakdown is
returned when a trade/order join, capture-custody check or final source-byte check
fails. Complete accounting, source authenticity, external capital attribution,
realized PnL, independent validation and execution authority remain unverified or
false. This feature is tested with synthetic exports, not real account captures.

## Official References

Checked September 3, 2026:

- [Query Orders Info](https://docs.kraken.com/api-reference/account-data/query-orders-info): specific order records, related trade option and consolidation settings.
- [Spot REST authentication](https://docs.kraken.com/exchange/guides/rest/authentication), rechecked September 4 UTC: per-key increasing nonces, no reset to a lower nonce, and shared-key/out-of-order/clock-drift risks. No account nonce-window setting was changed.
- [Query Trades Info](https://docs.kraken.com/api-reference/account-data/query-trades-info): individual fills and associated order, volume, cost and fee fields.
- [Get Trades History](https://docs.kraken.com/api-reference/account-data/get-trades-history): latest trades by default; not automatic complete account history.
- [Get Ledgers Info](https://docs.kraken.com/api-reference/account-data/get-ledgers-info): paginated asset movements, fees and wallet scope.
- [Ledger field definitions](https://support.kraken.com/hc/articles/360001169383-how-to-interpret-ledger-history-fields) and [ledger versus trade history](https://support.kraken.com/articles/115000302707-differences-between-ledger-and-trades-history): signed movements, balances net of ledger fees, and estimated quote-currency trade fees versus actual ledger debits.
- [SQLite database file format](https://www.sqlite.org/fileformat.html) and [read-only WAL databases](https://www.sqlite.org/wal.html): header offsets 18/19 identify WAL mode; a read-only WAL connection can create sidecars, so the offline reviewer rejects this format rather than modifying an export.

Verification: `tests/test_order_record_reconciliation.py` exercises synthetic source responses and temporary journals, including unchanged database bytes, a still-blocked second submission, per-fill buy/sell limit violations, malformed/missing/oversized inputs, changing exports, and the actual offline CLI subprocess. These fixtures are not captured provider evidence or an independent reviewer receipt.

`tests/test_kraken_order_evidence_capture.py` exercises the actual capture/transport code with mocked HTTP, per-request approval/revocation, mutation-route denial, redirects/errors/oversize responses, split fill batches, unfilled cancellation, changing provider records, retained failure manifests, immutable prepared inputs, and the actual offline capture-verifier subprocess.
