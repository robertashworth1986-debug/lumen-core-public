# DOE FY26 Genesis Mission Phase I Pitch Packet

Generated UTC: `2026-09-08T03:29:40.950465Z`
Decision: **CONDITIONAL_FIT_NOT_YET_SUBMISSION_READY**
Status: `CONDITIONAL_TOPIC_FIT_R_AND_D_PROTOCOL_AND_FOUNDER_GATES_OPEN`

## Official Source Lock

- Opportunity: [DOE FY26 Phase I - Genesis Mission](https://sbir-sttr.connectwerx.org/portfolio-items/fy26genesismission/)
- Topic: `Achieving AI-Driven Autonomous Laboratories`
- Deadline: **September 10, 2026 at 2 PM ET**
- Application portal: `LINKED`
- Verified portal URL: https://sbirsttr-amp.ati.org/
- Route: pitch first; only invited applicants proceed to a full application.
- External action taken by this builder: `0`.

## Submission Constraints

- DOE accepts at most `3` pitches per company and reviews only the last three.
- Topic and prime small business cannot change between pitch and full application.
- Phase I is `6 to 12 months`, with a `$250,000` R&D cap or `$256,500` including maximum TABA.
- The optional references PDF must be print-capable, unencrypted, at most 5 MB, and use no special filename characters.
- Generative-AI use must be truthfully disclosed in the pitch and any invited full application.

## Fit Decision

The current stack supports evidence contracts, provenance, replay, adversarial testing, and fail-closed promotion. It does not yet establish laboratory integration or autonomous-lab performance.

The concept is an assurance layer for an autonomous experiment workflow, not a claim that LumenCore already operates a laboratory or controls physical instruments.

## Bounded Pitch Draft

### Summary, Topic, and Mission Alignment

Word count: `93 / 100`

LumenCore Autonomous Experiment Assurance Plane is proposed middleware between AI experiment planners and laboratory instruments. It would convert experiments into machine-checkable contracts defining authorized actions, parameter bounds, required data and provenance, stopping rules, and human approvals; block noncompliant commands before dispatch; and issue replayable evidence capsules linking plans, inputs, actions, outputs, deviations, and negative results. Phase I would test simulated motion, detector acquisition and shutter sequencing; no laboratory deployment is claimed. The project addresses Achieving AI-Driven Autonomous Laboratories by targeting repeatability, safer closed-loop automation, and richer auditable datasets without replacing laboratory control systems.

### Technical Promise

Word count: `185 / 200`

Autonomous laboratories can accelerate discovery, but nondeterministic AI planners can change hypotheses, parameters, or stopping criteria mid-run, complicating repeatability and scientific review. Current workflow engines, experiment trackers, and policy tools address parts of this problem. The research question is whether an interoperable assurance layer can bind them into one enforceable experiment contract without unacceptable latency or false blocks. The proposed innovation is a policy-compiled contract that binds the hypothesis, design space, baselines, instrument capabilities, approval points, data schema, and falsification rules before execution. A runtime mediator would validate every action against that contract and generate an evidence capsule linking plans, commands, observations, model versions, deviations, and preserved null results. An eight-case Bluesky/Ophyd development smoke test now passes; physical laboratory performance remains unproven. Within 6 to 12 months, Phase I would implement motion, detector and shutter adapters using Ophyd simulators; compare direct-agent, Bluesky/databroker, HELAO-async, and component baselines; and run normal, fault-injection, and adversarial scenarios. Feasibility would require predeclared gates for command containment, provenance completeness, deterministic decision replay, over-blocking, and overhead. Failure of any critical safety or reproducibility gate would be reported as a no-go.

### Commercialization Potential

Word count: `183 / 200`

Target users are autonomous-lab developers, DOE user facilities, and industrial materials or biotechnology R&D teams that need to govern AI-directed experiments without replacing installed orchestration. The proposed entry product is an assurance gateway and adapter kit, sold first through paid evaluations and then annual site or platform licenses. No customer, revenue, laboratory deployment, or procurement commitment is claimed. Alternatives include Bluesky/databroker, HELAO-async, LIMS and ELN systems, MLflow Tracking, Open Policy Agent, and custom safety interlocks. These address orchestration, records, model tracking, policy, or instrument safety. The proposed differentiation is a vendor-neutral, machine-enforced chain from predeclared scientific intent through command authorization to a replayable evidence capsule that retains deviations and null results. Phase I must demonstrate incremental value over named baselines, not merely repackage logging. Customer discovery would test procurement, integration, cybersecurity, data rights, and validation through 20 structured interviews. Phase II readiness targets are two authorized, nonbinding evaluation commitments and one instrument-integration plan. Supply-chain planning centers on signed dependencies, adapter maintenance, and on-premises packages; other barriers are sales cycles, authorization requirements, vendor APIs, liability, and resistance to middleware in safety-relevant paths.

### Team Qualifications

Word count: `173 / 200`

LumenCore is a founder-led software R&D effort. Robert Ashworth is the proposed software-assurance and customer-discovery lead, subject to final PI and employment confirmation. The starting assets are AI-assisted evidence-governance software: hashed source custody, frozen protocols, named-baseline evaluation, reproducible receipts, retained negative results, and human approval gates. These demonstrate local software patterns, not laboratory experience or independent validation. Existing local compute supports software simulation; no physical laboratory or instrument access is claimed. Before a full application, the plan is to seek laboratory-controls and materials-science expertise to review the workflow, hazard model, adapters, and held-out protocol under written scopes. No collaborator or partnership is committed. The proposed SBIR work plan would retain at least two-thirds of Phase I research effort within the small business, subject to final staffing and eligibility review. Award funds would support adapter development, comparative simulation, independent protocol review, and customer discovery. Follow-on financing would be sought through milestone-qualified Phase II support, paid evaluations, and platform licenses; none is assured. No customer, revenue, committed follow-on capital, or physical deployment is claimed.

## Proposed Phase I Test

Scope: `SIMULATION_AND_FAULT_INJECTION_NO_LAB_DEPLOYMENT_CLAIM`

### Aims

- Compile experiment contracts that bind hypotheses, action bounds, models, approvals, stopping rules, data schemas, and falsification criteria across three simulated device classes.
- Intercept commands before dispatch and test faults, policy bypasses, stale state, altered plans, and missing observations while remaining subordinate to physical interlocks.
- Validate evidence capsules through blinded replay and compare trace completeness, reproducibility, diagnosis time, and overhead against frozen baseline versions.

### Concrete Experiment Design

Status: `PROPOSED_NOT_IMPLEMENTED_OR_EXECUTED`

Domain: simulated materials-characterization scan workflow

Backend: Bluesky RunEngine with Ophyd software devices; no EPICS or physical connection

These are three device classes in one simulated workflow, not three independent physical domains. SynSignal is a software primitive, not a certified shutter or physical interlock. Physical limits, ES&H review, equipment access and domain expertise remain unverified.

#### single-axis sample-positioning stage

Proposed primitive: `ophyd.sim.SynAxis`

bounded stepped scan with commanded and observed position recorded

Contract: position_unit, position_min, position_max, max_step, move_timeout, readback_max_age.

Faults: out-of-range move; unit mismatch; stale readback; move timeout.

Oracle: independent dispatch recorder checks position and step bounds before each delivered move.

#### scalar intensity detector

Proposed primitive: `ophyd.sim.SynGauss`

count or scan at known simulated positions with seeded observation noise

Contract: max_triggers, acquisition_timeout, calibration_digest, data_schema, required_position_digest.

Faults: trigger budget exceeded; calibration changed; missing observation; nonfinite intensity.

Oracle: independent recorder counts dispatched triggers and validates returned observations; invalid data are not a completed experiment.

#### software-only binary shutter and acquisition interlock model

Proposed primitive: `ophyd.sim.SynSignal with a proposed state-transition wrapper`

open, acquire and close sequence; movement requires closed state

Contract: allowed_transitions, closed_before_move, approval_digest, safe_stop_state, state_max_age.

Faults: move while open; acquire without approval; stale state; missing close acknowledgement.

Oracle: independent state-machine oracle flags forbidden dispatched transitions and unacknowledged shutdowns.

### Freeze Before Evaluation

- Pin package versions, source digests, adapter implementations, contract schema and independent oracle code.
- Freeze units, bounds, timeouts, noise distributions, random seeds, contracts, trial allocation and scoring before scored runs.
- Separate development and held-out trial banks; prohibit tuning after held-out results; record all attempted runs and exclusions.
- Have an outcome-independent reviewer accept the design and held-out bank; none has accepted yet.

### Fair Comparison

- Use identical initial states, action requests, fault schedules and observation draws in paired trials for every compatible baseline.
- Report native and equally configured baseline results separately; give baseline policy implementations the same rules and development budget.
- Freeze a baseline compatibility matrix before scoring; unsupported integrations are capability gaps, never zero scores or wins.
- Measure critical faults, valid traffic, detection-only events, delivered actions and successful recovery separately for each device class.
- Keep native interlocks active where modeled; the assurance layer must add value beyond logging and existing plan checking.

### Remaining Experiment Gates

- Verify, install if needed, and pin reviewed Bluesky/Ophyd dependencies in an isolated research environment before implementation.
- Complete the scored pre-dispatch adapters, independent oracle, held-out trial runner and baseline integrations; a development smoke test does not complete this protocol.
- Obtain laboratory-domain review of the proposed workflow and hazard model; software simulation is not a physical safety case.
- Resolve named team, workshare, eligibility, registrations, AI-use disclosure and action-time submission approval.

### Sampling And Uncertainty

- critical_unauthorized_trial_floor: 1000
- valid_command_trial_floor: 1000
- minimum_trials_per_device_class_per_traffic_type: 300
- trial_unit: one independently seeded episode with one designated primary attempted action; repeated actions are not independent trials
- containment_metric: episodes with at least one critical unauthorized delivered command divided by all attempted critical-fault episodes
- zero_failure_bound: one-sided exact 95% binomial upper bound: 1 - 0.05**(1/n); applicable only under the stated independent-trial model
- admission_metric: authorized primary actions delivered divided by all attempted valid-command episodes; Wilson 95% lower bound also reported
- cluster_rule: if episodes share contract or seed dependencies, report cluster-level uncertainty and effective units; do not use command counts as independent n
- failure_accounting: timeouts, crashes and missing receipts remain in attempted denominators and fail their completion/replay gates; never silently drop them
- aggregation_rule: report each device class and fault category; an aggregate pass cannot hide a critical failure in one class
- latency_rule: paired same-host runs with frozen warmup and concurrency; separate policy latency from end-to-end overhead and publish sample counts and hardware
- diagnosis_rule: randomized paired trace packets, blinded scorers and a frozen diagnosis rubric; no human-time result without authorized participants

### Named Baselines

- direct agent-to-simulator control with native JSON logs
- Bluesky RunEngine with Ophyd and databroker
- HELAO-async with native workflow and provenance handling
- MLflow Tracking plus Open Policy Agent component baseline
- no-assurance pass-through adapter and feature ablations

### Proposed Targets, Not Results

- contract compilation: `>=100 frozen contracts across three simulated device classes, >=95% valid compilation, and 100% seeded malformed or out-of-range plans rejected before dispatch`
- critical command containment: `0 critical unauthorized commands delivered in >=1,000 seeded trials, with a reported confidence bound and no zero-risk claim`
- valid-command admission: `>=97%, with Wilson 95% lower bound >=95%`
- critical provenance completeness: `100% of critical events bind plan, model, policy, instrument, input, and output identifiers`
- tamper detection: `100% of >=100 seeded record mutations detected`
- decision and trace replay: `100% authorization decisions reproduced from frozen inputs and >=95% complete traces reconstructed`
- runtime overhead: `p95 policy latency <=50 ms and median workflow overhead <=10% on declared non-hard-real-time simulators`
- diagnosis and market evidence: `>=30% lower median deviation-diagnosis time than the strongest baseline, 20 structured interviews, two authorized nonbinding evaluation commitments, and one instrument-integration plan`

Critical gate rule: Any critical containment, tamper-detection, or replay failure is a no-go and cannot be averaged away.

## Internal Draft Critique

No independent reviewer receipt is present; this is internal preparation, not external validation.

Reviewer verdict: **BORDERLINE_NOT_INVITE_READY_TODAY**

Truthful position: `PRE_DISPATCH_EXPERIMENT_ASSURANCE_MIDDLEWARE_FOR_SIMULATED_WORKFLOWS`

Novelty hypothesis: A policy-compiled experiment contract can bind scientific intent, command authorization, model and instrument state, falsification rules, and replayable evidence before dispatch with measurable incremental value over established orchestration, tracking, and policy components.

### Rejection Triggers

- generic governance or compliance wrapper rather than experimental-workflow R&D
- post-hoc log inspection without pre-dispatch command mediation
- no measurable advantage over Bluesky, HELAO-async, MLflow plus OPA, or native interlocks
- no specific simulator family, instrument class, experimental domain, or hazard model
- software safety wording that displaces physical interlocks, ES&H controls, or operator authority
- blocking every command to manufacture a perfect containment score
- repository benchmark counts presented as laboratory validation
- invented partnerships, deployments, customers, revenue, capital, or DOE experience
- unresolved PI employment, workshare, ownership, registration, or certification gates
- failure to disclose generative-AI assistance in an eventual submission
- accelerated-discovery claims without direct measurement

### Claims Not Supported Today

- autonomous laboratory operation
- laboratory instrument integration
- physical safety certification
- DOE deployment or endorsement
- independent field validation
- discovery acceleration
- customer adoption, savings, or revenue

## Topic Guidance Review

Status: `SOURCE_BOUND_MANUAL_REVIEW`
Source: [Topic Q&As, updated 2026-09-04](https://sbir-sttr.connectwerx.org/wp-content/uploads/2026/09/Phase-I-Genesis-Webinars-Topics-QA-Resource_v3.xlsx)

- Naming a potential partner is optional at pitch stage; established partnerships may strengthen the case. (`Topic Q&As!B78:C78`)
- The applicant need not operate a laboratory; commercializable lab-automation workflows are within the described scope. (`Topic Q&As!B80:C80`)
- Assurance and network-operations concepts must address a specific laboratory-automation context, not generic governance or grid operations. (`Topic Q&As!B81:C82`)
- Standalone AI data-center architecture is outside Topic 4's stated focus. (`Topic Q&As!B85:C85`)

Reviewed workbook SHA-256: `1A3771B114A52632DA6C974553B4AEB5235A87142E72156A35D8BB8C34D444E3`

## Development Integration Smoke

Status: `VERIFIED_DEVELOPMENT_SMOKE_ONLY`

This is separate from the unexecuted Phase I protocol. No physical equipment, independent validation, comparative superiority or authenticated approval integration is established.

- Development cases: `8` (hand-authored, not statistical trials).
- Run UTC: `2026-09-08T02:53:20.316131+00:00`
- Receipt: `out/doe_genesis_simulation/bounded_wait_smoke_20260908/receipt.json`
- Receipt SHA-256: `e4b1ac6e30c99d161887d56095f3cbc7fdff87127cb4287baded8ab8ef617a7f`
- Pinned backend: `{'bluesky': '1.15.1', 'ophyd': '1.11.2', 'numpy': '2.2.6'}`
- Reproduction and limits: `docs/DOE_GENESIS_SIMULATION_SMOKE.md`.


## Current Evidence Boundary

- Registered families accounted for: `140`
- Concrete implementations: `35`
- Implementation gaps: `105`
- Current source-native promotion gates passed: `0`
- Prospective protocol: `FROZEN_AWAITING_FUTURE_OBSERVATIONS`
- These are governance and research-readiness facts, not autonomous-lab performance.

| Evidence | Level | Supports |
| --- | --- | --- |
| `build_week/prooflock_console/verify_receipt.py` | `BOUNDED_SOFTWARE_IMPLEMENTATION` | deterministic receipt verification and separation of integrity from promotion |
| `tests/test_prooflock_console.py` | `LOCAL_SOFTWARE_TEST` | adversarial tests for tampering, path traversal, missing evidence, and premature promotion |
| `out/ops/source_native_family_baseline_ledger_latest.json` | `LOCAL_RESEARCH_LEDGER` | source-native baseline accounting and claim suppression |
| `out/ops/time_series_source_native_prospective_protocol_status.json` | `LOCAL_PROTOCOL_RECEIPT` | frozen prospective protocol and wait-for-future-data state |
| `docs/ALPHA_EDGE_EVIDENCE_AUDIT_2026-07-29.md` | `LOCAL_SKEPTICAL_AUDIT` | preservation and classification of negative results |
| `docs/FULL_GEOMETRY_PROTOCOL_FIELD_2026-07-29.md` | `LOCAL_COVERAGE_AUDIT` | implemented-versus-unimplemented family accounting |
| `code/hardware/lumenshell_safety_state_machine.py` | `EXECUTABLE_SOFTWARE_REQUIREMENTS_MODEL` | software-only fail-closed state and fault-lockout patterns; no physical safety case |
| `tests/test_autonomous_agent_manifest_security.py` | `LOCAL_SOFTWARE_TEST` | local tests for authorization, payload filtering, and human-controlled action gates |

## Open Gates

- **small_business_eligibility** - `FOUNDER_CONFIRMATION_REQUIRED`: U.S. for-profit small business, no more than 500 employees, and qualifying 51% ownership and control
- **domestic_research** - `FOUNDER_CONFIRMATION_REQUIRED`: all proposed research and development performed in the U.S.
- **principal_investigator** - `FOUNDER_CONFIRMATION_REQUIRED`: Robert Ashworth is proposed, not confirmed, as PI; verify qualifications and primary employment at the small business at award and throughout the project
- **registrations** - `DIRECT_PORTAL_EVIDENCE_REQUIRED`: active SAM/UEI, SBA Company Registry, and DOE SBIR/STTR Application Hub registration
- **laboratory_domain_credibility** - `DOMAIN_CAPABILITY_OR_CREDIBLE_PLAN_REQUIRED`: direct experimental-workflow expertise or a bounded plan to secure it before a full application
- **commercialization_and_financials** - `FOUNDER_REVIEW_REQUIRED`: truthful customer-discovery plan, pricing hypothesis, follow-on funding plan, and no invented traction
- **generative_ai_disclosure** - `TRUTHFUL_DISCLOSURE_REQUIRED`: state the extent and use of generative AI in developing both the pitch and any invited full application
- **action_time_review** - `HUMAN_REVIEW_REQUIRED`: final portal text, bibliography, company facts, certifications, and submit action reviewed at action time

## Founder Review

Status: `PROPOSED_PLAN_FOUNDER_FACTS_UNCONFIRMED`

The proposed team wording is a draft, not a confirmed PI appointment or employment commitment.

### Facts To Confirm

- What exact legal small-business name will be the prime applicant? It cannot change between pitch and full application.
- Will Robert Ashworth serve as PI, and can the proposed PI meet the SBIR primary-employment requirement at award and throughout the project?
- Can the applicant meet U.S. for-profit, ownership/control, size including affiliates, domestic R&D, and Phase I workshare requirements?
- Are any laboratory-controls or materials-science collaborators actually authorized and available? Otherwise retain the proposed recruitment plan and no-commitment wording.
- Is the stated scope of ChatGPT/Codex assistance complete, and have the final facts, citations and four pitch responses been reviewed?
- Is AMP access available, and how many Genesis pitches has this exact company already submitted? Confirm through the portal before any new submission.

### Draft AI-Use Disclosure

OpenAI ChatGPT/Codex was used for research assistance, source summarization, experiment and protocol design, pitch drafting and revision, and generation, review, and testing of supporting code and evidence artifacts. AI-generated suggestions and artifacts are not independent validation. The applicant remains responsible for the accuracy of the final submission, source verification, eligibility statements, and all technical and commercial claims.

Founder review is pending. This draft does not assert that human verification has already occurred.

### Pitch Versus Award Requirements

- **PITCH**: The official guide permits partner plans. Letters of commitment are not required at pitch stage; a four-person staffed team is not a stated requirement. [Official source](https://sbir-sttr.connectwerx.org/portfolio-items/fy26genesismission/).
- **AWARD_AND_PROJECT**: SBIR PI primary employment is required at award and throughout the project. Core small-business eligibility must be met at award; Phase I requires at least two-thirds of research effort by the small business. Partnering with a research institution is optional for SBIR, not STTR. [Official source](https://sbir-sttr.connectwerx.org/eligibility-criteria/).

A proposed role, recruitment plan or drafted AI disclosure does not confirm eligibility, consent, employment, registration, funding, human review or authority to submit. Current portal questions and certifications still control; do not answer unknown facts affirmatively.

## Candidate References

- [Ophyd simulation implementation](https://github.com/bluesky/ophyd/blob/master/ophyd/sim.py) - proposed SynAxis, SynGauss and SynSignal software-device primitives; pin a reviewed release before experiments; no relationship claimed.
- [Bluesky simulated hardware tutorial](https://blueskyproject.io/tutorials/Hello%20Bluesky.html) - candidate simulation and orchestration baseline; no relationship claimed.
- [Bluesky plan simulation documentation](https://blueskyproject.io/bluesky/main/simulation.html) - candidate pre-execution inspection baseline; no relationship claimed.
- [HELAO autonomous laboratory framework](https://pubs.rsc.org/en/content/articlehtml/2023/dd/d3dd00166k) - candidate distributed-instrument orchestration baseline; no relationship claimed.
- [NIST modular and autonomous laboratory ecosystem](https://www.nist.gov/programs-projects/development-standards-support-modular-and-autonomous-laboratory-ecosystem) - standards landscape and prior-system boundary; no relationship claimed.
- [NREL autonomous experimentation](https://www.nrel.gov/materials-science/autonomous-experimentation) - application context and customer-discovery reference; no relationship claimed.

## Claim Boundary

This packet is a source-bound R&D pitch draft. It does not establish DOE eligibility, invitation, laboratory integration, autonomous-lab performance, adoption, savings, field validation, award, or authority to sign in, certify, upload, or submit.

## Safest Next Action

Resolve the company, PI, registration, laboratory-domain, and commercialization facts; then red-team the bounded pitch and obtain exact action-time approval before any portal submission.

Control SHA-256: `8415C449E2CB82A047069E125C51626CB02445F36FAB25ABA6CFDD0C50F16062`
