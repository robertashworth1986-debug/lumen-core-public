# DOE Genesis: Software Integration Development Evidence

This work supports the existing proposed **Autonomous Experiment Assurance Plane**.
It is not a laboratory deployment, physical safety case, grant award, customer
validation, independent review, or execution of the Phase I study.

## What Runs

The local Python process constructs Ophyd `SynAxis`, `SynGauss` and `SynSignal`
software devices and executes a declarative workflow through Bluesky `RunEngine`.
Ophyd's control layer is explicitly `dummy`; no EPICS driver is installed or used.
No caller-supplied devices, external laboratory connections, or arbitrary plans
are accepted by the public episode function.

A contract checks position limits, maximum step, units, shutter sequencing,
a fixture approval flag, and a trigger budget before yielding corresponding
Bluesky instructions. A separate message observer records RunEngine dispatch
attempts. A separately written trace oracle checks the sequence; the saved
receipt verifier also checks expected commands, observations, source hashes,
fixture coverage and completion status. Hashes detect drift and alteration;
they do not establish authenticity against an author fabricating a whole run.

The development set has eight hand-authored cases: a three-point valid scan,
out-of-range motion, excessive step, wrong units, movement with an open shutter,
missing fixture approval, acquisition with a closed shutter, and excess triggers.
Each denied plan must close its software shutter and emit a failed run-stop
document. A denial is not represented as a successful experiment.

The known noiseless signal is Gaussian: at positions -0.5, 0 and 0.5, expected
intensities are approximately 0.8824969026, 1.0 and 0.8824969026. This checks
integration against a known simulation, not discovery of a new physical result.
SynGauss computes an initial simulated reading in its constructor; that
initialization is outside the planned acquisition count. No real acquisition
occurs. Tests separately seed acquisition and cleanup failures; missing readings
and an unclosed shutter cannot produce a passing completion receipt.

The workflow also checks simulated stage and shutter readbacks before each action
and after each acknowledged command/acquisition. A successful acknowledgement with
the wrong state stops the episode as an error, rather than treating it as an
ordinary denied proposal or continuing acquisition. Software-shutter cleanup is
still attempted. Seeded tests cover a stage that acknowledges without moving, a
shutter that acknowledges without opening, and a stage changing during acquisition.
The last case cannot undo the first simulated acquisition; it prevents the next
one and retains the failure. Exact equality applies only to these noiseless
software devices. This does not establish timestamp freshness, calibration,
physical tolerances, atomic read/act isolation or real-instrument safety.

RunEngine acknowledgement waits now share a validated finite timeout, including
detector acquisition and attempted shutter cleanup. Four additional fault tests
inject acknowledgements that never complete for motion, shutter opening,
acquisition and cleanup. Each must stop with an error and a failed completion
receipt; cleanup is attempted, not guaranteed. The v2 receipt records each wait
and independently rejects missing waits, unbounded timeouts or suppressed timeout
errors. It does not cancel an underlying operation that completes later. A
synchronous device call that blocks before returning a status or reading is also
outside this wait-level protection; process supervision and real interlocks remain
necessary before any equipment integration.

The receipt verifier also binds the fixed simulator's complete document stream:
one start, the scalar detector descriptor when readings exist, ordered events,
and one stop. It checks unique document IDs across all eight cases, run and
descriptor references, the declared contract and development-only purpose,
detector data keys/type/shape/source, integer event sequence and completion counts,
reading timestamps, and the exact admission/denial decisions for each fixture.
Missing or contradictory records cannot be repaired merely by recomputing the
outer hash. This is a fixed single-stream simulator check, not a general Bluesky
schema validator or independent verification of the host clock or document author.

Document order must remain chronological. Run times cannot extend past the
receipt's generation time, except for one microsecond of ISO timestamp
serialization resolution. A bounded local diagnostic found sub-microsecond
differences between RunEngine float timestamps and Python's ISO representation;
tests distinguish this from a 100-microsecond discrepancy and a future run.
No clock accuracy, physical timing, or real-instrument synchronization is claimed.

## Reproduce Locally

Use a dedicated Python 3.11 process/environment; do not import this simulator into
a process controlling real instruments. The complete resolved package versions
are pinned in `requirements-doe-simulation.lock.txt`. The original installation
report (wheel origins/hashes) is retained privately under
`out/doe_genesis_simulation_env/installation_report.json`.

```powershell
python -m venv out/doe_genesis_simulation_env
out/doe_genesis_simulation_env/Scripts/python.exe -m pip install -r requirements-doe-simulation.lock.txt
out/doe_genesis_simulation_env/Scripts/python.exe -m pytest tests/test_autonomous_lab_simulation.py -q
out/doe_genesis_simulation_env/Scripts/python.exe code/autonomous_lab_simulation.py --output-dir out/doe_genesis_simulation/new_run
```

Choose an unused output directory. Existing run directories are never overwritten.
The runner returns a nonzero status if any development case fails. Tests skip the
integration cases when the optional backend is absent; skipped cases are not
evidence of successful integration. All integration cases must run in the pinned
environment. Root environment packages are unchanged.

The pitch builder checks the dated source-bound receipt at
`out/doe_genesis_simulation/document_lineage_smoke_20260908/receipt.json`. Missing,
altered, stale or future-dated evidence cannot add the smoke-test claim to a
pitch. Full submission readiness stays false.

## Remaining Work

- Implement timestamp freshness, calibration, concurrent-change isolation,
  late-completion handling, process-level timeouts and trusted human approval.
  Seeded acknowledgement-loss tests cover this simulator only, not instruments.
- Freeze a complete contract/schema, baseline compatibility matrix and held-out
  bank before scoring. The existing >=1,000 valid and >=1,000 critical-fault
  episode requirements remain unexecuted. Eight cases are not that sample.
- Compare fairly against configured orchestration/policy baselines. No latency,
  diagnosis-time, over-blocking rate, robustness bound or superiority is claimed.
- Obtain a laboratory-domain reviewer, real hazard analysis, named team,
  authorized equipment access and independent evaluation. Arbitrary Python can
  bypass this in-process prototype; this is not an adversarial isolation boundary.
- Resolve founder, PI, registration, workshare and disclosure requirements for
  the DOE pitch, and obtain exact action-time submission approval.

## Primary References

The existing pitch builder can also prepare the optional public bibliography:

```powershell
python code/ops/BUILD_DOE_GENESIS_PHASE1_PITCH_PACKET.py --references-pdf
python code/ops/BUILD_DOE_GENESIS_PHASE1_PITCH_PACKET.py --check --references-pdf
```

This writes `output/pdf/doe_genesis/LumenCoreGenesisReferences.pdf` using
ReportLab, without uploading or emailing it. The ordinary builder and checker
do not require ReportLab unless the PDF option is selected. The option includes
only the five reviewed public bibliography entries in the existing reference
registry, rejects review dates after the packet time, and checks exact PDF bytes.
Exact-byte reproduction requires the same ReportLab version and font setup.
Candidate-only links are not silently promoted to reviewed references. Source
review dates and retrieval limitations are retained in the packet's reference
metadata; all of that metadata is bound by the existing packet control hash.

The bibliography describes proposed comparison systems and research context, not
comparative results, partnerships or independent validation. It contains no
private file paths, contact identifiers or internal evidence receipts. PDF
generation leaves every eligibility, founder, portal and submission gate intact.
The current optional-reference rules permit a printable, unencrypted PDF no
larger than 5 MB; images, video and a PowerPoint are not the four text answers.

- [Bluesky tutorial](https://blueskyproject.io/bluesky/main/tutorial.html)
- [Bluesky document model](https://blueskyproject.io/bluesky/main/documents.html)
- [Ophyd simulation source](https://github.com/bluesky/ophyd/blob/master/ophyd/sim.py)
- [DOE Genesis official pitch opportunity](https://sbir-sttr.connectwerx.org/portfolio-items/fy26genesismission/)
