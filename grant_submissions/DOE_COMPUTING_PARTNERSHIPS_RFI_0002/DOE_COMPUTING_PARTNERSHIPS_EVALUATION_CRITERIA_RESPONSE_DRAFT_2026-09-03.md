# DOE Computing Partnerships Evaluation-Criteria Response

**Status:** PUBLIC-SAFE DRAFT - NOT APPROVED FOR EXTERNAL SEND

**RFI:** A New Era of Partnership: Advancing America's Computing Capabilities

**RFI number:** 892431-26-RFI-0002

**Agency:** U.S. Department of Energy, Office of Science

**Deadline:** September 8, 2026 at 4:30 PM Eastern / 3:30 PM Central

**Response type:** Voluntary market research for strategic planning, program design, and possible future funding mechanisms. It is not a solicitation or promise of funding.

**Official notice:** https://sam.gov/opp/1e1df63075d543bfab7ee770f5ed53e6/view

## Recommended Scope

The RFI permits respondents to address any or all requested areas. LumenCore should answer the **Evaluation Criteria** section and avoid presenting an unsupported capital-intensive computing partnership, financing plan, national-laboratory relationship, or production deployment.

The response below proposes measurable criteria for public-private computing partnerships. It relies on the evidence discipline implemented in LumenCore but does not claim DOE adoption, independent validation, commercial scale, scientific productivity gains, or government savings.

## Draft Response

DOE's proposed criteria - deployment speed, resource scale, innovation acceleration, coupling to existing DOE resources, flexibility, mission alignment, and national competitiveness - are necessary but should be supplemented with decision gates that distinguish capacity acquisition from durable scientific capability.

### 1. Scientific Productivity and Reproducibility

Evaluate the partnership against predeclared scientific workflows and baselines, not peak hardware specifications alone. Each proposed capability should identify the eligible workloads, input lineage, comparison baseline, metric, uncertainty treatment, failure conditions, and minimum useful improvement. Results should include non-wins and negative findings. Reproducibility should be tested on a clean, independently controlled environment with pinned dependencies, source hashes, logs, and machine-readable assertions.

Suggested evidence:

- time-to-result and researcher-hours per accepted result;
- percent of workflows reproduced within a predeclared tolerance;
- percent of reported comparisons retaining complete source and configuration lineage;
- baseline-relative improvement with uncertainty and multiplicity controls where applicable; and
- failed, abstained, excluded, and non-reproducible workflows reported alongside successes.

### 2. Portability and Exit Readiness

Measure whether DOE can move workloads, data, metadata, and audit history across facilities, clouds, accelerators, vendors, and future architectures without rebuilding the scientific record. Require documented schemas, export formats, interface contracts, dependency inventories, model and configuration identity, and tested recovery procedures.

Suggested evidence:

- time and cost to migrate a representative workload to a second approved environment;
- percent of data, metadata, provenance, and policy objects exported without proprietary loss;
- successful rollback and disaster-recovery exercises; and
- documented treatment of background intellectual property, Government data, and partnership-created software.

### 3. Security, Data Governance, and Human Authority

Evaluate security and governance as measured operating controls rather than policy statements. The partnership should define data classes, allowed uses, identity and access boundaries, dependency and supply-chain controls, incident response, retention, and human approval points. AI-assisted systems should identify when they are outside their evaluated scope and fail closed on consequential actions.

Suggested evidence:

- current threat model and control-to-test traceability;
- signed source, model, configuration, and release provenance;
- adversarial tests for prompt injection, data poisoning, model substitution, privilege escalation, and audit tampering;
- time to detect, contain, recover from, and document a bounded incident; and
- zero unauthorized external actions during evaluation.

### 4. Total Public Value and Financial Transparency

Compare full lifecycle value, including integration, energy, cooling, networking, staffing, software, security, migration, downtime, and exit costs. In-kind contributions should be valued with documented assumptions and independent auditability. DOE should separate modeled value from measured value and require sensitivity ranges before treating economic projections as benefits.

Suggested evidence:

- total cost per accepted scientific workload and per reproducible result;
- marginal cost and energy per additional workload class;
- DOE and partner contributions under consistent valuation rules;
- sensitivity to utilization, power price, refresh cycle, and migration assumptions; and
- no realized-savings claim until the technical result and counterfactual are accepted by a DOE-designated owner.

### 5. Small-Business and Researcher Access

Measure whether the partnership expands access beyond incumbent vendors and the largest institutions. Publish bounded onboarding paths, synthetic or public test fixtures, interface contracts, and conformance tests that allow smaller application, networking, security, and evaluation providers to contribute without operating the entire platform.

Suggested evidence:

- time and cost for a new research team or small provider to onboard;
- percentage of interfaces covered by public or Government-controlled conformance tests;
- number and diversity of independently replaceable components; and
- allocation of compute access across national laboratories, universities, small businesses, and other eligible users.

### 6. Staged Evaluation and Independent Acceptance

Use progressive gates: architecture review, isolated prototype, representative-workload replay, prospective operation, and independent acceptance. A partnership should not advance merely because an internal benchmark is positive. Each gate should name the decision owner, evidence class, acceptance threshold, stop condition, and disposition of negative results.

This approach would let DOE compare partnerships on durable scientific value, security, portability, and public benefit while preserving flexibility as computing architectures evolve.

## Submission Checklist

- Keep the entire response, including cover letter and attachments, to five pages or fewer.
- Include the organization name and point of contact only after founder confirmation.
- Use the email subject `Computing Partnerships`.
- Submit only a public-safe copy unless legal review determines confidential material is necessary.
- Do not include private repository paths, credentials, patent-sensitive material, personal identifiers, or unsupported performance figures.
- Record hashes of the final attachment and exact sent-message receipt.
- Obtain fresh HumanUnlock approval for the named recipient, exact attachment, and final text.

## Staged Email

**Subject:** Computing Partnerships

Please find attached a public-safe response to RFI 892431-26-RFI-0002. The response addresses evaluation criteria for public-private computing partnerships, with emphasis on reproducibility, portability, security, lifecycle value, small-business access, and independent acceptance gates.

This email is a draft only. Do not send it until the organization and point-of-contact facts, final attachment hash, and action-time approval are recorded.

## Evidence Boundary

The official RFI PDF was retrieved from SAM.gov on September 3, 2026. Its SHA-256 is `81b27fe90b37efa8338c3def40e65ad73f53e19e529d47e0c38b7db0a454bd66`. The hash establishes source identity only; it does not establish eligibility, submission, partnership, funding, endorsement, or performance.
