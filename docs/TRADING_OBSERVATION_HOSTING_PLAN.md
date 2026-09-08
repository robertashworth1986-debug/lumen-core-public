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

## Observation Input Recovery

The observation supervisor captures runtime and child-status JSON with a 1 MiB read limit. Invalid encoding, duplicate members, nonfinite numbers, deep/malformed JSON, missing files and read failures produce fixed failure codes and a fresh BLOCKED heartbeat when the output remains writable. Invalid runtime input never starts the child. The normal loop can retry on its existing cadence after the input is repaired; this is not an automatic configuration repair or service restart.

After a child finishes, runtime configuration is read again and its exact bytes must match the initial capture. A change or failed recheck blocks that cycle. The status hash is computed from the same bytes that were parsed, not a later reread. These sequential captures do not eliminate adversarial path replacement, prove an atomic filesystem snapshot, or establish that the file remains unchanged afterward. The existing process-lock mechanism is not changed by this repair.

The isolated regression uses a copied supervisor, a synthetic no-orders child, temporary paths and an environment without provider credentials. It proves local failure/recovery mechanics, not live provider behavior or Linux deployment. Existing active supervisors must not be described as running updated in-memory code until an approved controlled restart is verified. Unwritable heartbeat storage remains a fatal operational issue; no successful publication is claimed when the write fails.

## SLO Source Integrity

The collector now captures each of its eight observation inputs with a 1 MiB read limit, duplicate-member and nonfinite-number rejection, and a hash of those same parsed bytes. Missing/unreadable/invalid sources produce fixed capture diagnostics and an unhealthy observation when the collector policy, epoch, history and output storage are otherwise valid. No raw exception or rejected source body enters the history. The existing policy/epoch loading and singleton mechanism are outside this change.

Source timestamps must identify an explicit timezone and a representable instant. Future ages stay negative and cannot count as fresh. Live observations are dated after capture; explicit replay times stay fixed. Exact boolean runtime authority, integer symbol/queue counts and an explicit empty ticket list replace loose coercion. A clock regression produces a blocked latest receipt without appending or changing prior rows. Same-bucket idempotence and sealed-history behavior are preserved.

The new capture diagnostics are additive to future rows; old rows are not rewritten or re-evaluated against these checks. Their source hashes do not independently identify the bytecode loaded by an older long-running process. Updated collector source on disk is not an activation receipt. A separate read-only `--inspect-sources` process can check current inputs with the new implementation, but cannot claim the persistent collector was reloaded, authorize an epoch transition, or establish production acceptance. Sequential input captures are not an atomic snapshot or provider-authentication guarantee.

## Remaining Hosting Checks

- Authenticated remote host inventory, host capacity, runtime version, clock synchronization and service ownership. Deployment environment variables were not configured in the current session. No SSH account, key or host identity was guessed.
- Linux execution of this dependency set. The only listed local WSL environment was stopped; it was not started. Passing Windows relocation tests do not establish Linux operation.
- Fresh provider access on the target, private credential provisioning, network/firewall policy and authorized endpoint scope.
- Fully host-local source generation for every SLO check. Shipping stale workstation receipts to a server cannot prove uptime or current provider reachability.
- Controlled ownership transfer, retention/backup restore, sustained monitoring and independent acceptance.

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
