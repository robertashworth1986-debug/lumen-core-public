# LumenCore Revenue Engine v1

**Status:** internal qualification and conversion control. It advances active outcome 2: one external validation or paid-pilot conversion.

This is not a new top-level LumenCore product. It is a deterministic commercial control plane around the existing Buyer-Owned Baseline Validation Sprint.

## Revenue path

1. Discover a non-confidential opportunity.
2. Record one buyer-owned decision.
3. Lock candidate, accepted baseline, one primary metric, source rights, decision owner, useful-by date, and commercial route.
4. Return exactly one fit state: `scope_candidate`, `needs_facts`, `needs_separate_controls`, or `no_fit`.
5. Only a `scope_candidate` may advance to the existing SOW template.
6. Robert approves any external communication or commitment.
7. Work starts only under an accepted written scope/purchase instrument and required payment state.
8. Execution produces the existing hash-verifiable Proof Capsule and bounded buyer decision.

## Commercial source of truth

Pricing is not invented here. Pricing is referenced through the existing commercial registry at `config/bounded_validation_sprint_v1.json`. Its current proposed tiers are Launch Replay, Standard Sprint, and Institutional Sprint. The registry itself records that legal review, buyer pricing validation, and first paid scope remain incomplete; those facts must remain visible.

## Fail-closed rules

Unknown facts are not inferred. Sensitive/regulated handling triggers stop qualification until separate controls exist. No automatic email, submission, signature, spend, production mutation, claim promotion, customer claim, revenue claim, savings claim, endorsement claim, or external-validation claim is permitted.

## CLI

Use the one-command review-packet builder for a non-confidential opportunity:

`python code/revenue/prepare_opportunity.py path/to/opportunity.json --output path/to/new-review-package.json`

Start from [`docs/examples/revenue_opportunity_template.json`](examples/revenue_opportunity_template.json). Replace `UNKNOWN` only with source-backed facts. Add `handling_restrictions` as an empty list only after confirming there are no special restrictions; otherwise provide the known restrictions as a list. Set `fair_comparison_possible` to `true` only after a fair comparison can be supported, `false` when it cannot, or leave it `null` while unknown. The untouched template intentionally fails closed at `needs_facts`.

It evaluates the opportunity, resolves supported evidence, and builds the existing SOW prefill only when the result is `scope_candidate`. Other outcomes produce only a decision record and its allowed next step. The output path must be new; existing files are never overwritten. Without `--output`, the JSON package is printed to stdout.

The lower-level command remains available for qualification alone:

`python code/revenue/revenue_engine.py path/to/opportunity.json --output decision.json`

The combined command is local-only. It does not send, sign, price, submit, transfer data, or create a customer/revenue claim. Do not put credentials, sensitive records, or restricted data in the intake file.

A decision record includes a SHA-256 digest of canonicalized input facts so later changes are detectable.

## Evidence mapping and input custody

The evidence mapper resolves a qualified opportunity against `config/evidence_graph_v1.json` and emits only supported claims plus explicit `does_not_support` boundaries.

Qualification requires explicit boolean comparison feasibility and an explicit handling-restrictions list. A SOW prefill must bind the exact input digest and the same opportunity ID as the decision and evidence map. Missing facts do not become an approval.
