# Trading Observation Hosting Handoff

Status: LOCAL_PREPARATION_ONLY_NOT_DEPLOYED

Observed: 2026-09-08. This plan is not production approval or a claim of uninterrupted operation.

## Decision

Do not use `deploy/PUSH_TO_VPS.ps1 -Apply` or the broad `code/deploy/deploy_vps.sh` to migrate this lane. The broad installer also manages gateway, dashboard, paper ticker, awareness and other services. An observation migration must have a separate exact file/service scope and action-time approval.

The existing Windows monitor processes remain the active owners. Do not restart them from this document. The current failed SLO epoch and its predecessor must be preserved, not reset or relabeled as passing.

## Verified Locally

- The observation wrapper invokes the paper executor with `--no-orders` and rejects unsafe runtime flags before starting it.
- The wrapper now passes its resolved `LUMA_STACK_ROOT` to the child. The executor resolves its configured root or its own installation instead of hard-coding the Windows checkout. Empty configuration uses the installation root, not an unrelated working directory.
- Both `--no-orders` and `--status-only` now report `can_submit_orders: false` in state and status, in addition to existing submission suppression.
- The relocation regression runs copied source and dependency files from temporary folders, with fake account/position/asset data, blocked network calls, and no credentials. It covers absent, empty and explicit root settings, paths containing spaces, closure candidates, open orders, over-cap positions and a synthetic entry candidate. Its outputs are fixtures, not provider evidence.
- Windows Kernel-Power observations from the September 8 availability audit show standby and hibernation during the latest gap. That supports investigating host availability, not attributing every prior incident to sleep.

## Snapshot Consistency

Reviewer packaging now checks that the decision-driving policy, SLO and recovery bytes match their copied snapshots, and that policy/runtime configuration did not change during capture. It verifies the copied active history chain, terminal and sample count before creating a ZIP. A consistency failure replaces the latest success receipt with a blocked result; partial staging remains for diagnosis and is not a completed kit. Source hashes describe copied files, while runtime output remains a limited public projection bound to the captured raw-file hash. This does not make separately generated SLO/recovery receipts current or coherent automatically, and it does not repair a failed epoch.

## Reviewer History Admission

The reviewer-kit builder and returned-review intake now reject hash-correct SLO
histories with invalid schemas, non-boolean health or authority fields, invalid
cadence, nonfinite JSON values, unqualified or unrepresentable timestamps,
misaligned or repeated buckets, reversed time, or failed declared-epoch admission.
History capture is bounded to 1 MiB per line and 256 MiB total; JSON objects are
bounded to 1 MiB. A configured epoch must match the copied configuration's hash,
identity, start, active history, genesis and predecessor description. A summary
cannot substitute an earlier start or a different predecessor.

These checks run locally without executing returned reviewer code. The standalone
`VERIFY_INPUTS.py` command remains a file-custody check only; its PASS must not be
confused with the stricter returned-review intake or production acceptance. Legacy
predecessor histories are checked for valid sample fields and chain continuity;
they are not assigned invented epoch metadata. The current production-review
policy requires explicit epoch configuration. Even `--allow-preliminary` does not
permit a new kit with invalid history admission. Earlier diagnostic packages and
original history files remain intact for investigation.

The historical `fb38a526628a1f89d3b6b307f7a8492fa063e951` implementation validated
epoch identity but did not compare an observation to the declared start. Its
checked-in configuration specified `2026-08-22T23:45:00Z`, while the retained first
row records `2026-08-22T23:44:55.514988Z`. This establishes a missing historical
admission guard consistent with the 4.485012-second discrepancy; it does not prove
which exact bytecode was running or the true wall-clock acquisition time. Do not
rewrite either value or erase the row to obtain a passing result.

## Completed After-Cost Settlement Review

The prospective after-cost checker now distinguishes an evaluator's **pre-freeze
acceptance** from that evaluator's **completed result review**. The former promises
future work; it does not verify trade counts, costs, statistics or replay results.
In a retained synthetic reproduction, a one-buy-fill ledger and a summary claiming
100 round trips previously produced `PROSPECTIVE_AFTER_COST_GATE_PASS`. This was a
local fixture defect demonstration, not a result in the actual paper account.

`code/ops/VERIFY_TRADING_SETTLEMENT_REVIEW.py` requires a separate completed report.
The settlement supplies `independent_review` with a root-relative `path` and exact
file `sha256`. Its report uses schema `trading_completed_settlement_review_v1` and
contains:

- `status: COMPLETED`, a timezone-aware `completed_utc` at or after settlement
  generation and window end, and `operator_filled_evaluator_fields: false`.
- The exact `protocol_sha256`, the accepted evaluator receipt's
  `evaluator_acceptance_sha256`, and `evaluator_identity_sha256` over that accepted
  receipt's complete evaluator object. Identity details remain private.
- `settlement_payload_sha256`, computed by the validator's same-named function
  over the entire settlement except `independent_review`, avoiding circular hashes.
- `attestations`: the seven explicit booleans in the validator's `ATTESTATIONS`
  constant. The evaluator must actually perform and document those checks.
- `observed_results`: all six typed fields in `RESULT_FIELDS`, exactly matching
  the reviewed settlement. Independent replay must be complete even for a
  negative result. A negative return or failed statistical/capacity gate remains
  negative; a completed review does not turn it into a pass.
- `artifacts`: the four named roles in `ARTIFACT_ROLES`, each with an exact
  root-relative `path` and `sha256`: round-trip accounting, daily candidate and
  baseline returns, statistical analysis, and an independent replay log.
- `signature`: an evaluator-controlled method, `artifact_path`, `artifact_sha256`,
  and `signed_payload_sha256`. Use the validator's `signing_payload_sha256`
  function; it nulls only the two circular signature hash fields. The acceptance
  signature cannot be reused as a signature of later results.

The report JSON is strictly parsed and limited to 1 MiB; each supporting artifact
is nonempty and limited to 32 MiB. Roles require distinct paths and hashes. Missing,
changed, redirected, malformed, duplicate-member, nonfinite or oversized inputs
block completion. Every supporting artifact and the report are reread; settlement
bytes are also compared with the original capture before a final result. The
settlement must bind the frozen candidate, parameters, universe, provider snapshot,
baseline, costs and canonical ledger, not just a subset convenient to reproduce.
The verifier never executes returned code or prints source bodies or evaluator
identity. Its source is included in the operational-review allowlist.

The stack-safety consumer separately requires successful input processing, the
completed-review schema/status/pass fields, canonical ledger verification, and
false execution/capital/public-performance permissions. Its required source
bindings include both the completed-review verifier and shared strict reader;
changing either invalidates an older source-bound receipt.

Transport the committed source separately from the exact protocol-bound evidence
bytes. Git export or checkout line-ending conversion can change file hashes even
when normalized source text is identical. The current draft FBLH commitment has
six such source/config dependencies. A source archive alone is not a portable
validated protocol capsule. Preserve and verify the original bound bytes in the
private review package; do not silently normalize, rehash, or freeze the protocol
to make a relocated test pass. Linux deployment and runtime remain unverified.

These are **artifact-binding and reported-attestation checks**, not cryptographic
signer authentication or a new statistical engine. A forged report can be
self-consistent; the named evaluator and receiving institution must authenticate
the signature and substantively inspect/recompute the accounting and statistics.
The checker does not derive 100 round trips from the existence of 200 fills,
prove candidate attribution, or calculate alpha from supplied summary numbers.
It requires evidence of completed review instead of accepting a promise or a
summary alone. The fixture documents in tests are explicitly synthetic.

Actual preparation remains blocked: the FBLH protocol is not frozen, no evaluator
has accepted, and no eligible forward window or completed result exists. Do not
fill reviewer fields on the evaluator's behalf, reset the SLO epoch, weaken the
26-week/100-round-trip requirements, or infer production/execution authority.

The after-cost report now replaces prior passing output with a fresh
`BLOCKED_INPUT_VALIDATION_FAILED` receipt if post-import input processing raises
a handled read, parsing, type, recursion or timestamp-range error. It clears all
completion, promotion and authority flags, uses unknown counts rather than invented
zeros, and discards partial source hashes and private exception text. Object reads
reuse the portable 1 MiB bounded reader, rejecting duplicate members and nonfinite
numbers. Missing files retain the existing missing-gate behavior. A successful
report invocation can exit zero with a blocked result; consumers must inspect its
gate and freshness, not just the process exit code.

This is a read-only failure/recovery boundary, not automatic input repair,
statistical recomputation, an atomic cross-file snapshot, or a guarantee against
all process failures. Import failures and process termination are not recovered.
An unwritable output remains fatal and is not printed as a successful publication.
The regression first obtains a synthetic pass, injects a fault, verifies a fresh
blocked report without source mutation, repairs only the fixture, and verifies
recovery with execution authority still false.

## Observation Input Recovery

The observation supervisor captures runtime and child-status JSON with a 1 MiB read limit. Invalid encoding, duplicate members, nonfinite numbers, deep/malformed JSON, missing files and read failures produce fixed failure codes and a fresh BLOCKED heartbeat when the output remains writable. Invalid runtime input never starts the child. The normal loop can retry on its existing cadence after the input is repaired; this is not an automatic configuration repair or service restart.

After a child finishes, runtime configuration is read again and its exact bytes must match the initial capture. A change or failed recheck blocks that cycle. The status hash is computed from the same bytes that were parsed, not a later reread. These sequential captures do not eliminate adversarial path replacement, prove an atomic filesystem snapshot, or establish that the file remains unchanged afterward. The existing process-lock mechanism is not changed by this repair.

The isolated regression uses a copied supervisor, a synthetic no-orders child, temporary paths and an environment without provider credentials. It proves local failure/recovery mechanics, not live provider behavior or Linux deployment. Existing active supervisors must not be described as running updated in-memory code until an approved controlled restart is verified. Unwritable heartbeat storage remains a fatal operational issue; no successful publication is claimed when the write fails.

## SLO Source Integrity

The collector now captures each of its eight observation inputs with a 1 MiB read limit, duplicate-member and nonfinite-number rejection, and a hash of those same parsed bytes. Missing/unreadable/invalid sources produce fixed capture diagnostics and an unhealthy observation when the collector policy, epoch, history and output storage are otherwise valid. No raw exception or rejected source body enters the history. The existing epoch loading and singleton mechanism are outside this change; SLO policy handling is addressed below.

Source timestamps must identify an explicit timezone and a representable instant. Future ages stay negative and cannot count as fresh. Live observations are dated after capture; explicit replay times stay fixed. Exact boolean runtime authority, integer symbol/queue counts and an explicit empty ticket list replace loose coercion. A clock regression produces a blocked latest receipt without appending or changing prior rows. Same-bucket idempotence and sealed-history behavior are preserved.

The new capture diagnostics are additive to future rows; old rows are not rewritten or re-evaluated against these checks. Their source hashes do not independently identify the bytecode loaded by an older long-running process. Updated collector source on disk is not an activation receipt. A separate read-only `--inspect-sources` process can check current inputs with the new implementation, but cannot claim the persistent collector was reloaded, authorize an epoch transition, or establish production acceptance. Sequential input captures are not an atomic snapshot or provider-authentication guarantee.

## SLO Policy Failure And Recovery

The collector and recovery-readout entrypoints capture the SLO policy with the same
bounded parser. They require the v1 schema, both complete threshold objects,
explicit booleans, positive integer minimum sample counts, nonnegative integer
incident limits, finite nonnegative durations/gaps, availability within 0-100,
all four positive source-freshness limits and a nonempty claim boundary. Policy
sample cadence must be an integer from 1 through 86,400 seconds; the optional CLI
sleep interval must be finite and within (0, 86,400]. These are parser/operability
constraints, not changes to the actual 300-second cadence or 24-hour/30-day gates.
Zero durations/availability remain valid for explicitly configured diagnostics;
the actual policy values have not been weakened.

Missing, unreadable, oversized, duplicate-member, nonfinite, malformed or
structurally invalid policy input produces a fresh `BLOCKED_POLICY_INVALID`
receipt when output storage is writable. No history row is appended, no invalid
policy body or raw exception is published, and every gate remains false. The
loop waits on its safe retry cadence and can resume after an operator repairs
the input; it does not substitute default evaluation thresholds. Read-only
`--inspect-sources` emits a blocked diagnostic without a lock or file mutation.

The parsed policy is passed through epoch evaluation instead of being reloaded
there. Exact policy bytes are rechecked before append and before final success;
new rows and successful receipts bind the capture hash. A detected change returns
`BLOCKED_POLICY_CHANGED_DURING_CAPTURE`. If a row was already appended before a
late change, that evidence is retained and the blocked receipt says so, with all
gates false. Recovery output also rechecks and binds its decision-driving policy.
Old rows are neither rewritten nor retroactively given new policy hashes.

Initial regression reproduced 27 failures among 106 tests. The expanded
collector/recovery regression passed 151 tests, followed by two additional sealed
history/read-only race cases. The final 15-suite regression passed 600 tests with
no failures, errors or skips. Coverage includes invalid-input recovery, read-only
inspection, before/after-append policy changes, fixed diagnostics and exact-byte
binding. Receipts are in `out/ops/trading_slo_policy_*_20260908.junit.xml`.
These are local software tests, not provider, operating-history or independent
validation. Existing loaded processes remain unverified until separately approved
activation. Sequential checks do not prevent hostile replacement after the last
check; unwritable output and the singleton mechanism remain separate operational
failure paths. Epoch/history handling was subsequently strengthened below.

### Explicit Epoch And History Capture

The collector and read-only recovery builder require a valid explicit epoch
registry. A missing registry no longer falls back to the predecessor history.
Epoch capture uses the same 1 MiB bounded, duplicate-rejecting, finite JSON reader
as source/policy capture. The published epoch is an allowlisted projection, not
the raw configuration. Its ID, timezone-aware start, relative paths, exact integer
predecessor count and SHA-256 anchors are validated. Unknown configuration fields
are not propagated into receipts. Linked/reparse paths and multiply linked history
files are rejected; a predecessor must never alias an append target.

History is read as bounded JSONL (1 MiB per line, 256 MiB per file). The file hash
is calculated over the same bytes parsed for chain and sample validation. Schema,
boolean health/authority flags, cadence, aware timestamps, bucket alignment and
monotonic order are checked in addition to hashes. Active rows must identify the
declared epoch and occur no earlier than its start. Old rows are not rewritten or
retroactively assigned the new `epoch_config_sha256` field.

A missing active history is blocked, not recreated by collection. Initialization
belongs to a separately approved epoch preparation procedure, which must create
the intended empty file explicitly and preserve the predecessor's bytes/hash/count.
Do not use this change to initialize or reset the existing failed period. The
collector rechecks epoch/predecessor and active history before append and before
final success. Append rechecks the already-open file's bytes and link count, and
preserves valid JSONL that lacks a terminal newline. A failed append reports an
unconfirmed append rather than assuming either success or no change. A row already
written before a late change remains retained, with all final gates false.

Recovery output applies the same epoch/history checks without appending. Invalid
input replaces an older success receipt with an explicit blocked result when output
storage is writable. A healthy trailing streak still cannot override failed
all-history gates. Source repair on disk does not reload an older persistent
process, provide a trusted clock, authenticate an operator-controlled hash chain,
or protect against a hostile writer replacing paths after the final sequential
check. Activation, ownership transfer, new epochs and production acceptance remain
separate governed decisions. Validation receipts use the
`out/ops/trading_slo_epoch_*_20260908.junit.xml` prefix.

The first broad run also retained three failures caused by a stale product-lane
bundle manifest, not a weakened trading threshold. Existing generated files were
hash-verified into a private pre-refresh E-drive copy, then the current product
builder regenerated its own outputs and manifest. The final regression above
includes the mirror and product-lane suites. Local metadata refresh does not
refresh opportunity terms, establish a sale, or authorize a release.

## Remaining Hosting Checks

### Execution History Integrity

The shared `code/execution/audit_chain.py` writer now verifies every existing
event's content hash and previous-hash link under the existing cooperative append
lock before appending. A per-instance cached head is not append authority. Two
instances constructed before either writes, and independent cooperating processes,
must produce one chain. Valid old JSON/CRLF formatting remains readable and is not
rewritten. Invalid encoding, duplicate members, nonfinite values, unsupported
event shapes, naive timestamps, hardlink/symlink aliases, partial final lines and
history drift block an append. Bounds are 1 MiB per event, 128 MiB per chain and
64 JSON nesting levels. Full-history verification is linear in chain size; this
is not a throughput or latency qualification for a production workload.

Writes handle short returns and call fsync before returning success. A write or
sync failure raises `AuditAppendUncertainError`: a partial or even complete row
may already exist, so never automatically retry a business action. The writer
does not roll back, truncate, restart at GENESIS, deduplicate business events or
provide exactly-once transaction semantics. Interrupted append-lock residue is
not automatically reclaimed. An operator must establish that all writers are
stopped and review the history before separately approving lock recovery.

`verify_chain(path)` is a separate read-only check, returning redacted status,
counts and hashes only for a completed scan; a failed scan reports its first
failure line when known. Missing/empty histories are not passing evidence. This
checks supplied local bytes, not historical completeness, producer identity,
provider authenticity or external notarization. A fully rehashed replacement
can pass locally without being authentic. Existing/noncooperating workers must
not be presumed to have loaded this source or to honor the new lock.

The stack-safety audit now requires valid, nonempty histories for the three
declared execution paths before limited-live eligibility. It does not relax the
other economic, accounting, independent-review or production requirements. A
read-only September 9 check found link failures in `execution_audit_chain.jsonl`,
`live_execution_audit_chain.jsonl` and `alpaca_orchestrator_audit_chain.jsonl`
under `out/execution/`; `out/audit_chain.jsonl` passed 108 event checks. Historical
files are preserved. Do not reset them to obtain a pass. Before any service
cutover, reconcile the retained history and agree on an explicit, independently
reviewable continuation plan. No service activation or migration is authorized
by this source repair.

### Windows Monitor Identity

`VERIFY_TRADING_CONTROL_PLANE_MONITORS.py` now parses Windows command lines with
the native `CommandLineToArgvW` API and compares complete ordered arguments,
normalized absolute script paths and the observed executable path against the
registered task action. The declared legacy process arguments and the current
task arguments with `--exit-if-active` are the only accepted forms. A similar
interval, extra argument, backup filename or inline command is not an exact
monitor invocation. Another process naming the same script as a separate argument
is a conflict if it does not match, including an interpreter-flag variant.

The read-only query includes both `python.exe` and `pythonw.exe`, retaining
unreadable records as unresolved rather than dropping them. Process IDs must be
positive integers, creation times must be valid and not future-dated, executable
paths must be absolute, and duplicate IDs block inventory completeness. Failed
task/process queries produce a fresh blocked verification with sanitized failure
codes, replacing an older passing receipt. The output does not include raw
command lines, arbitrary arguments or exception text.

At 2026-09-08T12:45:46Z, the local inventory observed 11 Python processes, of
which 6 had unresolved identity. Each of the three declared daemon monitors had
one exact match and no known same-script conflict. The periodic assurance task
had no active instance; its latest receipt was current and safe under the
existing policy. All four scheduled-task configuration checks passed. The
overall verifier was BLOCKED because complete process identity was not available,
not because the three monitors were absent. This is a point observation, not
continuing liveness or an authorization to stop any process.

Before an approved ownership transfer, resolve those unknown identities through
an authorized read-only administrative observation, refresh PID plus creation
time at action time, and stop only the exact approved owner. This bounded direct-
invocation check does not prove absence of arbitrary imported, renamed or copied
writers; it is not a loaded-bytecode attestation. Source-on-disk hashes, matching
arguments and heartbeat freshness cannot prove that a pre-existing process loaded
the latest repair. No task, process, epoch or permission was changed by this check.

Official API references: [CommandLineToArgvW](https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-commandlinetoargvw)
and [Win32_Process](https://learn.microsoft.com/en-us/windows/win32/cimwin32prov/win32-process).

### Target Host

- Authenticated remote host inventory, host capacity, runtime version, clock synchronization and service ownership. Deployment environment variables were not configured in the current session. No SSH account, key or host identity was guessed.
- Linux execution of this dependency set. The only listed local WSL environment was stopped; it was not started. Passing Windows relocation tests do not establish Linux operation.
- Fresh provider access on the target, private credential provisioning, network/firewall policy and authorized endpoint scope.
- Fully host-local source generation for every SLO check. Shipping stale workstation receipts to a server cannot prove uptime or current provider reachability.
- Controlled ownership transfer, retention/backup restore, sustained monitoring and independent acceptance.

### Scheduled Task Definition Checks

The Windows monitor verifier requires each named task to be unique in the queried
inventory, in the root task folder, with exactly one `MSFT_TaskExecAction`. An
approved first action cannot excuse additional actions. Missing or malformed
action metadata blocks verification. The native query retains task cardinality
without copying extra command arguments into the verification receipt.

Exactly two enabled trigger types are permitted: one logon trigger and one time
trigger. The recovery interval and duration must match on that same time trigger;
values split across triggers, extra triggers and disabled triggers are rejected.
The installer uses the root task path explicitly and validates action cardinality
and the trigger set before any requested start. These code changes do not modify
an installed task or restart a monitor. Process identity, receipt freshness,
independent review and economic gates remain separate and mandatory.

Primary API references: [scheduled task actions](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskaction)
and [task definitions and paths](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/get-scheduledtask).

### Monitor Input Failure Handling

The monitor verifier now uses the existing `VERIFY_TRADING_REVIEW_INPUTS.py`
reader. Policy and heartbeat objects are bounded to 1 MiB and must be UTF-8 JSON
objects with unique members at every nesting level and finite numbers. Invalid
encoding, truncation, oversized data, missing or denied files and malformed
structures cannot reuse a prior passing result. Native-query JSON uses the same
strict parser and size bound.

The policy must declare exactly the four known monitor roles, with unique task
names, scripts and receipt paths, supported task modes, bounded argument lists,
positive integer timing fields and the existing least-privilege task checks.
Boolean or fractional task timing metadata is not silently converted to an
integer. Receipt paths remain inside `out/`, and scripts inside `code/`, under
the existing safe-path contract. This validates configuration shape, not external
authorization to modify that configuration or execute its scripts.

Every run first writes an explicit incomplete BLOCKED receipt. A later input or
evaluation failure writes a fresh sanitized failure with no prior passing rows,
source hashes or complete process-inventory flags. An interrupted run, or a
failure to publish its final result after the initial write succeeds, leaves the
incomplete receipt in place. If output storage is unwritable even at startup,
the invocation fails; no successful receipt replacement is claimed. Independent
consumers must still check command completion, timestamp and source bindings.

Each successfully parsed heartbeat is bound to the SHA-256 of those exact input
bytes. The policy hash is rechecked before returning a completed result, and all
declared source files must be readable. The safety audit also requires the
strict-reader source hash. These are sequential custody checks, not an atomic
machine snapshot, hostile-writer protection, loaded-code attestation or approval
to change a running monitor. No SLO epoch, failed history, process, task or order
permission is reset by this repair.

## Bounded Migration Sequence

1. Restore or select the legitimate configured deployment connection privately. Verify the existing host identity without disabling SSH verification. Use a read-only inventory before proposing changes: operating system, Python/dependency versions, free capacity, time service, current service names/states and the intended stack root. Do not print environment values or credential contents.
2. Build an exact source/configuration allowlist from the existing monitor policy and reviewer source manifest. Use a separate private observation installation with one consistent root. Never copy the entire `code` tree, runtime key files, private account state or public-site deployment bundle by default. Required provider credentials must be provisioned outside repository artifacts through an approved mechanism.
3. Replay the relocation and authority tests on the target runtime before starting a persistent service. Verify that provider reads, state/heartbeat writes, watchdog outputs, security/incident receipts and collector inputs all refer to this installation. A public website HTTP success is not this test.
4. Present exact proposed files, hashes, service identity, endpoint access, resource limits, writable paths, start/stop actions, retention and rollback to the founder for action-time approval. No live executor, order endpoint, payout path, DNS, public publication, or broad installer is included. Any such scope expansion requires a separate decision.
5. After approval, qualify an observation-only canary in an explicitly separate non-authoritative test location. Prove negative authority behavior, failure receipts, recovery after loss of network/process, fresh source timing and lack of duplicate writers. Do not interleave canary rows into the current epoch or silently replace its collector.
6. Reconcile current writer state immediately before an approved ownership transfer. Record the old terminal hash and final source time, stop only the approved prior owner, verify it actually stopped, and start one intended new owner. Any new formal epoch requires a documented remediation rationale, explicit governed approval and predecessor linkage. Preserve failed history and downtime.
7. Continue the unchanged monitoring gates and obtain a named independent review. The after-cost forward study is separate: evaluator acceptance, founder freeze, untouched future window, at least 26 weeks and 100 round trips are still required under the current protocol. Monitoring samples cannot replace trading/economic evidence.

## Current Boundaries

No deployment, scheduler change, power-setting change, credential transfer, provider capture, external contact, order submission, production acceptance or payment is established by this preparation. Do not infer live profitability or an institutional certification from passing tests or a portable manifest.

Local test/observation receipt: `out/ops/alpaca_observation_portability_validation_20260908.json`.
