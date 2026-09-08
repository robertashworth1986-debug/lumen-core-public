# FHWA HPPI RFI: LumenCore Capability Draft

Prepared September 7, 2026, America/Chicago. Local preparation only.

**Status: INTERNAL_DRAFT_ATTACHMENTS_NOT_REVIEWED.** This is not a compliant final response or a submission receipt. The current notice and contact were verified on SAM.gov. Edge blocked the public attachment download with `ERR_BLOCKED_BY_CLIENT`; the RFI, Q&A and statement of work have not been read. Final questions, page limit, format, transmission instructions and attachment requirements must come from those documents.

## Verified Notice

- Title: FHWA Transportation Data Collection, Data Method Development, Data Processing, and Information Extraction.
- Notice: `HPPI_RFI_2026`; current record published September 4, 2026, 12:42 PM EDT.
- Type: Sources Sought / Request for Information. It is not an award or an offer of payment for a response.
- Deadline: **September 15, 2026, 2:00 PM EDT / 1:00 PM CDT / 18:00 UTC**.
- Source: <https://sam.gov/workspace/contract/opp/d77fbf5cf0524849a6b1d888b51f5dec/view>.
- Primary contact shown by the notice: Carolyn Lethert, `carolyn.lethert@dot.gov`.
- NAICS: 541611. PSC: R499. Set-aside: No set aside used.
- The notice requires the RFI number on responses and communications and permits vendor contact information in the response.
- No sent Gmail match was found for this notice or this recipient in the September 7 check. This is not proof that no portal or other-account action exists. Recheck the full thread and action ledger before sending.

The July Cambridge Systematics/FHWA TSMO teaming route remains closed. This is a different notice; do not reuse its old response or imply a relationship with that team.

## Draft Capability Narrative

**Proposed role: bounded data-quality, provenance and evaluation work package within a transportation-data team.**

LumenCore develops software for source custody, data-quality review, reproducible model evaluation and human-controlled decision workflows. Our proposed contribution to FHWA's transportation data work is an auditable path from source records through transformations, quality checks and model comparisons to a reviewer-readable result. The work would be scoped around an FHWA-approved dataset, named operational question and accepted baseline.

The existing implementation records source hashes, schemas, exclusions, protocol identity and evaluation outputs. It separates development data from held-out records, compares candidates against named baselines, retains negative results and exposes conditions that prevent promotion. These are implemented research and software patterns; no FHWA deployment, government contract past performance, production certification or independently verified operational savings is claimed.

### Proposed Contributions

1. **Source intake and quality controls.** Inventory authorized inputs; record retrieval/version information and schemas; test required fields, duplicates, time coverage, unit consistency and identifier integrity; produce an exception register with explicit reasons for inclusion or exclusion.
2. **Traceable transformations.** Bind normalization and feature generation to reviewed source versions and transformation code. Preserve lineage from each reported result to its input population and transformation decisions.
3. **Evaluation and information extraction.** Freeze a relevant baseline, holdout design, metrics and subgroup checks before scoring. Compare a candidate against existing methods and report errors, uncertainty and negative results alongside any positive changes.
4. **Reviewer handoff.** Deliver reproducible instructions, bounded machine-readable results, evidence hashes, a limitations statement and an issue-disposition table. Accessibility and security requirements would be implemented and tested against the final statement of work; current compliance is not asserted.

### Existing Evidence Relevant to This Role

The public FAA Service Difficulty Report study demonstrates source auditing and constrained evaluation in a transportation-adjacent dataset. Its dated source audit records 226,124 reports across four yearly files and identifies sparse engine fields that limit engine-specific conclusions. A separate frozen 10,000-report benchmark evaluates eight strategies with no development-key overlap. The candidate did not pass its promotion gate. This demonstrates a documented evaluation workflow and preserved negative results, not highway-domain validation or FAA endorsement.

The time-series custody protocol documents prediction-before-release, source vintage, overlap and independent-time requirements. These controls may inform transportation forecasting studies, but transfer to a new domain requires its own accepted data contract and validation. No EIA result is offered as evidence of highway-model performance.

### Proposed First Deliverable

For a separately authorized and funded engagement, agree one dataset and one decision question with the data owner. Deliver a source/quality inventory, reproducible baseline, candidate-comparison plan and exception report. Acceptance should be based on agreed coverage, traceability, reproducibility and error-review criteria. Any claimed time or cost improvement would require a buyer-measured baseline and an accepted measurement method. Schedule and price remain to be negotiated after dataset size, access, security and delivery requirements are known.

LumenCore's best-supported role is the evaluation and evidence component of a qualified team. National-scale transportation operations, highway subject-matter coverage, full service-desk staffing, cloud authorization and contractual delivery history require additional verified capability or collaborators.

## Response Email Draft

To: `carolyn.lethert@dot.gov`

Subject: `HPPI_RFI_2026 - LumenCore capability response`

Dear Ms. Lethert,

Please find our response to HPPI_RFI_2026 concerning transportation data collection, processing, method development and information extraction. LumenCore's proposed contribution is a bounded data-quality, provenance and reproducible-evaluation work package, with retained exceptions and negative results.

The response describes existing software evidence, proposed deliverables and the domain, staffing and compliance capabilities that would require verification or a qualified teaming partner. It does not represent an existing FHWA deployment or independently validated operational benefit.

Thank you for considering this information for FHWA's market research.

Robert Ashworth
LumenCore
[Insert verified business contact details required by the final RFI.]

**Draft use condition:** send only after reviewing all current official attachments, tailoring to every requested item, filling verified entity/contact information, checking prior actions, confirming the final file, and obtaining the required action-time approval. No attachment is currently represented as final.

## Remaining Requirements

| Requirement | Current evidence | Next action |
|---|---|---|
| Current notice and deadline | Verified on official SAM detail page | Recheck amendments at submission time |
| Current RFI dated September 3 | Listed as public; download blocked | Obtain and read official PDF |
| Q&A dated September 4 | Listed as public; not read | Read before committing response scope |
| Draft statement of work | Listed as public; not read | Map every requirement to evidence or a gap |
| Page limit, file format and channel | Not verified from attachments | Use exact current RFI instructions |
| Legal entity, SAM state, contact fields | Not reverified in this pass | Verify privately; do not infer from prior registration notices |
| Team and past performance | Relevant internal technical work exists; delivery team unverified | Name only authorized people and supported projects |
| Highway-specific data/operating knowledge | Not established by FAA or EIA studies | Scope a narrow technical role or obtain a qualified partner |
| Duplicate prevention | No sent Gmail matches at check time | Recheck Gmail and external-action ledger immediately before action |
| Submission receipt | Absent | Do not mark submitted until authoritative delivery evidence exists |

## Local Evidence Pointers

- `docs/REVIEWER_START_HERE.md`
- `docs/FAA_SDR_SOURCE_AUDIT_2026-07-13.md`
- `docs/FAA_SDR_10K_BENCHMARK_2026-07-13.md`
- `docs/TIME_SERIES_SOURCE_NATIVE_PROSPECTIVE_CUSTODY_V3_2026-08-02.md`
- `docs/HYBRID_AGENT_OPERATING_MODEL_2026-07-13.md`

Exact file hashes are retained in the sibling review gate. The documents were inspected; underlying datasets and benchmarks were not re-executed for this draft.
