# Trading Stack Safety Audit

Generated UTC: 2026-08-23T00:14:06.621303+00:00

Posture: PAPER_OK

Safety posture: PAPER_SAFE

Operational posture: READY_FOR_GATED_REVIEW

Execution authorized: False

Claim status: NOT_VALIDATED_FOR_ALPHA_OR_LIVE_EXECUTION

## Claim Boundary

Ledger presence and local consistency are necessary controls, not proof of alpha, independent validation, or live readiness.

## Institutional Readiness

Highest verified stage: PAPER_OPERATIONS

A passed review or paper-operations stage does not authorize capital. Limited-live and production stages are eligibility gates only; this audit always leaves execution_authorized=false.

- CONTROL_REVIEW: PASS; blockers: none
- PAPER_OPERATIONS: PASS; blockers: none
- INDEPENDENT_REPRODUCTION: FAIL; blockers: independent_attestation_complete, external_validation_complete
- ECONOMIC_PROMOTION: FAIL; blockers: independent_reproduction_pass, robust_edge_gate_pass, prospective_after_cost_gate_pass
- LIMITED_LIVE_ELIGIBILITY: FAIL; blockers: economic_promotion_pass, public_release_current
- INSTITUTIONAL_PRODUCTION: FAIL; blockers: limited_live_eligibility_pass, production_slo_history_pass, independent_operational_review_pass

## Secret Handling

The audit reads control booleans, file metadata, and non-secret ledger fields only. It never emits credentials, order identifiers, fill identifiers, or live-arm contents.

## Runtime Gates

- mode: paper
- allow_live_orders: False
- paper_enabled: True
- kill_switch: True
- max_notional_per_trade_usd: 70.0
- max_daily_loss_usd: 65.0
- max_open_positions: 5

## Evidence Readout

- executor heartbeat age min: 105722.284
- executor status/reason: running / scan_cycle_start
- symbol intel stale: True
- autofire heartbeat age min: 105721.984
- autofire eligible/approved buy: 0 / 0
- growth mode: SAFE_DRY_RUN
- growth guard reasons: ['executor_heartbeat_stale', 'engine_heartbeat_stale']
- actionable/emitted/auto-fired: 0 / 0 / 0
- portfolio estimate USD: 101.527534
- operator pending tickets: 0

## Authority Reconciliation

- canonical runtime: config/runtime_control.json mode=paper allow_live_orders=False paper_enabled=True
- legacy runtime: code/execution/runtime_control.json present=True mode=paper allow_live_orders=False
- account runtimes: 2
- nonempty live-arm markers: 0
- paper state writer count: 1
- paper state writers: code/execution/alpaca_paper_executor.py

## Paper Evidence Integrity

- local paper ledger rows/fills/unique/duplicates: 2998 / 2998 / 100 / 2898
- real-API ledger rows/fills/unique/duplicates: 128193 / 91817 / 422 / 91395
- real-API snapshot rows/max trade_count: 36376 / 422
- real-API ledger external target: True
- real-API ledger changed during scan: False
- reconciliation current: True
- reconciliation receipt: out/execution/paper_ledger_reconciliation.json

## Safety Blockers

- none

## Operational Readiness Blockers

- none

## Live Promotion Blockers

- none

## Warnings

- legacy live service remains offline under paper authority: executor heartbeat stale or missing: 105722.284
- legacy live service remains offline under paper authority: autofire heartbeat stale or missing: 105721.984
- legacy live service remains offline under paper authority: growth controller heartbeat check is not ok
- no actionable candidates in latest growth controller run; this is a research result, not a safety failure
- configured symbols rejected by the current Alpaca inventory gate: 30
- real-API paper ledger is an external symlink; custody depends on the external target
- external paper ledger target has a legacy paused basename but recent writes are covered by the current hash-bound reconciliation
- raw paper_ledger retains 2898 duplicate historical rows; a current canonical reconciliation excludes them without rewriting evidence
- raw real_api_ledger retains 91395 duplicate historical rows; a current canonical reconciliation excludes them without rewriting evidence
- claim surfaces are protected by a temporary compatibility watchdog; restart the stale SYSTEM dashboard worker before production review
- the compatibility watchdog has repaired one or more stale rolling-performance writes

## Promotion Rule

Live execution remains blocked until authority conflicts are removed, raw duplicate history has a current hash-bound canonical reconciliation, one canonical state writer remains, paper/live heartbeats are fresh, full order/fill reconciliation passes, and a human operator grants a separate short-lived action-time approval. This audit never authorizes execution.
