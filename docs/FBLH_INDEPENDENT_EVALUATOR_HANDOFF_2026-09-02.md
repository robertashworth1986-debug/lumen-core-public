# FBLH Independent Evaluator Handoff

## Purpose

This handoff allows an outcome-independent evaluator to accept custody of the exact paper-only FBLH protocol before a forward window is selected or scored. It does not ask the evaluator to endorse LumenCore, predict a result, or authorize trading.

## Current Boundary

- Candidate: `fblh_lagged_daily_forward_net_alpha_v1`
- Protocol: `fblh_alpaca_daily_forward_net_alpha_v1`
- Venue: `ALPACA_PAPER`
- Current status: `DRAFT_AWAITING_HUMAN_FREEZE`
- Current alpha status: not proven
- Live orders and capital movement: prohibited
- Forward dates: not selected
- Evaluator: not assigned and not accepted

The August 22 provider and cost receipts are historical qualification evidence. They must be refreshed at action time before founder freeze.

## Files

- Protocol: `config/trading_prospective_after_cost_protocol_v1.json`
- Blank evaluator-owned receipt: `config/trading_independent_evaluator_acceptance_template_v1.json`
- Fail-closed validator: `code/ops/VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py`
- Candidate parameters: `config/trading_fblh_candidate_v1.json`
- Universe contract: `config/trading_fblh_universe_v1.json`
- Passive baseline: `config/trading_fblh_passive_baseline_v1.json`
- Cost and capacity contract: `config/trading_fblh_cost_capacity_v1.json`

## Evaluator Procedure

1. Copy the blank receipt outside the tracked/public tree before adding identity or contact information. An ignored path under `out/private/` may be used for local validation, but it must never be committed or published.
2. Independently rehash every source artifact listed in `protocol_commitment.source_artifacts`.
3. Confirm that no forward outcome was available before acceptance.
4. Complete the evaluator, acceptance, conflict, compensation, and authority fields without operator substitution.
5. Set every acceptance attestation only after reviewing the corresponding responsibility.
6. Hash the evaluator authority artifact and place its SHA-256 in `authority_evidence_sha256`.
7. Select an allowed signature method. Calculate `signed_payload_sha256` over canonical JSON with both signature-hash fields set to `null`.
8. Preserve the signed acceptance outside the tracked/public tree and enter its SHA-256 as `detached_signature_artifact_sha256`.
9. Place the private receipt, authority evidence, and signature artifact at neutral, ignored, repository-relative paths under `out/private/`; bind each path and SHA-256 in `independent_evaluator` without publishing identity or contact details.
10. Run the completed-receipt validator with the private receipt and both supporting artifacts. The prospective builder repeats this full validation before it can recognize the evaluator gate.

```powershell
python code/ops/VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py `
  --receipt C:\path\to\private_completed_trading_evaluator_receipt.json `
  --authority-artifact C:\path\to\evaluator_authority_evidence.pdf `
  --signature-artifact C:\path\to\signed_acceptance.pdf
```

The repository's unsigned template is checked with:

```powershell
python code/ops/VERIFY_TRADING_INDEPENDENT_EVALUATOR_ACCEPTANCE.py --expect-template
```

## After Acceptance

1. Record only the private receipt's repository-relative path, SHA-256, status, and accepted UTC timestamp in the protocol.
2. Refresh provider eligibility, universe, cost, capacity, and all source hashes.
3. Select the first eligible complete market session at least 48 hours after evaluator acceptance and founder-approved freeze.
4. Select an end boundary at least 26 full weeks later and retain the 100-completed-round-trip minimum.
5. Obtain the founder's exact action-time freeze approval.
6. Start the paper-only collector after the frozen boundary. Never import legacy rows as prospective evidence.

## Decision Boundary

A passing completed-receipt validation proves structural completeness, agreement with the committed source bytes, and agreement with supplied authority and signature artifact hashes. It does not authenticate the evaluator by itself, establish legal authority or independence, prove alpha or profitability, complete the forward experiment, establish production readiness, or authorize live trading.
