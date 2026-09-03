# ACME-RFI-001 Function 2 Response Packet

**Status:** CONDITIONAL DRAFT - NOT APPROVED OR READY FOR EXTERNAL SEND

**Notice:** Automated Classification Management Environment (ACME) Request for Information

**Notice ID:** ACME-RFI-001

**Government:** Department of the Air Force, AFLCMC/HNJ

**Response deadline:** September 4, 2026 at 5:00 PM Eastern / 4:00 PM Central

**Response type:** Voluntary market research. This is not a solicitation and will not produce an award from this response.

**Official notice:** https://sam.gov/opp/4be4c80abcdb496790ad871113880a3b/view

## Decision

LumenCore is not supportable as the Function 1 enterprise integrator. A narrowly bounded Function 2 response is potentially supportable because the RFI permits specialized modular mission applications and does not expect every respondent to address every mission-app requirement.

The response must not imply that LumenCore has:

- operated on classified, CUI, cross-domain, or air-gapped government networks;
- received an Authority to Operate, security certification, government validation, or facility clearance;
- deployed a production classification or declassification system;
- demonstrated operational zero-trust enforcement, penetration testing, or red-team performance;
- established commercial availability, federal past performance, or a contract vehicle without a separate receipt; or
- achieved independent validation, production readiness, savings, or automated release authority.

The safest action is a **conditional go only for a Function 2 evidence-governance and decision-support concept**. It remains blocked until every vendor-information field and the licensing position below are confirmed by the founder.

## Mandatory Founder Facts

The official Vendor Q&A requires the following. Do not infer or publish any answer from filenames, old forms, or memory.

| Required field | Current packet state |
|---|---|
| Company name | Founder confirmation required |
| CAGE code | Founder/official SAM record confirmation required |
| UEI | Founder/official SAM record confirmation required |
| Traditional/non-traditional defense contractor, FFRDC, or UARC | Founder/legal confirmation required |
| Business size representation | Official SAM representation required |
| Socio-economic categories | Official SAM representation required |
| Facility clearance level | Founder confirmation required; do not imply a clearance |
| Commercial availability | Founder confirmation required |
| Primary capability | Proposed: Function 2 only |
| Function 1 teaming requirement | Not applicable if responding only to Function 2 |
| Appropriate NAICS | Founder/contracting review required |
| Relevant contract vehicles and contracts | Receipt-backed entries only; use none if none are verified |

## Proposed Three-Page Narrative

### 1. Bounded Function 2 Capability

LumenCore is an implemented research and evaluation platform for evidence-governed decision workflows. The current repository supports source identification, deterministic transformation, hash-linked custody, named baseline comparison, negative-result preservation, human approval gates, and machine-readable reviewer receipts. Its repository-wide evidence maturity is Level 3: source-conditioned replay. It is not a classified production system and has not been independently validated for classification-management decisions.

For ACME Function 2, the relevant contribution is a modular evidence and decision-support layer that could be evaluated under Government-defined data, policy, security, and acceptance constraints. A bounded prototype would focus on:

- ingesting machine-readable policy or guidance records with source identity, version, effective date, and supersession metadata;
- producing candidate guidance matches and rule applications with exact source citations rather than unsupported free-form conclusions;
- abstaining and routing cases to authorized human adjudicators when guidance is conflicting, missing, low-confidence, or outside the evaluated scope;
- recording inputs, transformations, model or rule version, human decisions, overrides, and release-state changes in a tamper-evident audit trail; and
- exporting decisions and evidence through documented, replaceable interfaces to reduce application-layer lock-in.

This concept should begin with unclassified or synthetic fixtures. Progression to CUI or classified data would require Government-approved environments, controls, personnel, security engineering, and authorization that LumenCore does not currently claim.

### 2. Data and Software Rights

Government-provided data, classification guidance, rulesets, policy interpretations, annotations, and decision records should remain Government-controlled and exportable in documented formats. The application layer should expose versioned schemas and APIs so the Government or its integrator can replace individual models or tools without losing authoritative records or audit history.

LumenCore has not adopted a final ACME licensing position. Any response concerning Government Purpose Rights must distinguish pre-existing background intellectual property from software, schemas, adapters, tests, or documentation created specifically under a future agreement. No rights commitment should be made in this RFI without legal review.

### 3. Information Assurance and Algorithmic Integrity

The proposed evaluation architecture would fail closed: no model output would independently authorize classification, declassification, disclosure, releasability, redaction, or dissemination. Government-designated humans would retain decision authority. Each candidate decision would carry its source citations, applicable rule version, confidence or abstention state, transformation history, and reviewer disposition.

Before any operational use, the Government and integrator should require a threat model and test suite covering malformed inputs, poisoned or conflicting guidance, prompt injection, retrieval manipulation, unauthorized policy changes, model substitution, stale rules, cross-tenant leakage, audit-log tampering, and privilege escalation. Controls should include signed inputs and releases, least-privilege service identities, isolated execution boundaries, immutable event receipts, dependency inventories, rollback procedures, and explicit human approval gates.

The present LumenCore evidence supports local software controls and bounded replay, not operational enforcement across multiple security levels. Zero-trust, cross-domain, disconnected-deployment, and continuous red-team claims remain future evaluation requirements.

### 4. Continuous Adversarial Validation

A future ACME prototype should use preregistered tests with fixed eligible populations, baselines, falsifiers, abstention requirements, and stop conditions. Red-team fixtures should be retained alongside failures rather than removed from reported results. Promotion should require Government acceptance of both the technical metric and the operational error costs, followed by an evaluator-owned receipt. Current LumenCore artifacts demonstrate this evidence discipline in public-data and synthetic lanes; they do not demonstrate ACME domain performance.

### 5. Acquisition Recommendation

The proposed separation between an enterprise integrator and multiple Function 2 application providers can lower lock-in if the Government owns the interface, evidence, export, and conformance requirements. The Government could further lower barriers for specialized small and non-traditional businesses by:

- publishing Government-owned schemas, interface contracts, synthetic fixtures, and acceptance tests;
- awarding small, bounded prototype tasks before requiring enterprise past performance;
- measuring citation correctness, abstention safety, change traceability, reviewer burden, portability, and recovery behavior rather than accepting general AI claims;
- requiring each application to run in an integrator-controlled evaluation environment with no autonomous release authority; and
- making transition, export, rollback, and replacement evidence explicit deliverables.

## Submission Conformance Checklist

- Narrative addresses Function 2 only and is no more than three pages.
- Searchable PDF, portrait, 8.5 by 11 inches.
- Margins are at least 0.5 inches.
- Font is at least 10 point Arial, Calibri, Aptos, or equivalent.
- No cover page, brochure, appendix, or resume.
- Official Vendor Q&A workbook is completed and attached.
- No classified, CUI, personal, credential, or patent-sensitive information is included.
- Licensing and background-IP language has founder/legal approval.
- Company identity, SAM representations, clearance, commercial availability, and contract history are verified from authoritative records.
- External send has fresh HumanUnlock approval for the named recipients and exact attachments.

## Staged Email

**Subject:** ACME-RFI-001 RESPONSE

Please find attached a bounded Function 2 response and the completed Vendor Q&A for ACME-RFI-001. The narrative describes an evidence-governed decision-support concept and expressly identifies the present limits of our maturity and deployment evidence.

This email is a draft only. Do not send it until the mandatory facts, final PDF, official workbook, attachment hashes, and action-time approval are recorded.

## Evidence Boundary

The source documents were retrieved from SAM.gov on September 3, 2026. The official RFI PDF SHA-256 is `b47506c0569c00c76d0ad53e8787fc0a604791d46061676f3b623d198b9486cc`. The official Vendor Q&A workbook SHA-256 is `d0885311305baec41a1f368185aca24ecbccd7185d8177876958e7d8b77e5f21`. These hashes establish source identity only; they do not establish eligibility, submission, selection, award, or performance.
