# Repository Test Sharding - 2026-07-17

## Purpose

Run the complete repository test inventory without confusing cumulative runtime with a stuck test.

The measured July 17 audit collected 1,006 tests across 226 files. The full-universe locked-source replay accounted for about 223 seconds by itself, while several geometry groups required another three to four minutes. A single ten-minute wrapper was therefore too short for the complete suite even when its bounded groups passed.

## Commands

Inspect the deterministic plan without running tests:

```powershell
python code/ops/RUN_REPOSITORY_TEST_SHARDS.py --list
```

Run one 1-based shard and print a hash-bound receipt:

```powershell
python code/ops/RUN_REPOSITORY_TEST_SHARDS.py --shard 1 --timeout-seconds 600
```

Run all shards and preserve the receipt:

```powershell
python code/ops/RUN_REPOSITORY_TEST_SHARDS.py --all --timeout-seconds 600 --receipt out/ops/repository_test_shards_latest.json
```

## Child Environment Isolation

As of September 9, 2026, shard subprocesses use `runtime_allowlist_v1` instead
of inheriting the entire parent environment. The allowlist retains OS/runtime
paths, temporary/home directories, locale, architecture, and Python environment
paths. Windows `SystemRoot` is retained as required by the
[Python subprocess contract](https://docs.python.org/3/library/subprocess.html#subprocess.Popen).
Environment-name matching is case-insensitive and the parent mapping is not
mutated. Child stdin is closed to prevent interactive prompts.

Arbitrary API credentials, unlock tokens, proxy URLs, `LUMA_STACK_ROOT`, and
`PYTEST_ADDOPTS` are not forwarded. Tests needing credentials must construct
synthetic fixtures explicitly; there is no pass-through-secret CLI switch.
Receipts record the environment policy and variable count, never values.
The regression includes an intentional child-test failure whose traceback and
JUnit XML contain the child's environment representation but not the fake secret
canary placed in the parent environment.

This is environment isolation, not a filesystem/network sandbox or a universal
log scrubber. Tests and plugins can still read accessible files, load credentials
themselves, or print sensitive fixture data. Allowed path/locale values must be
trusted configuration. Direct `python -m pytest` commands bypass this runner's
environment boundary. Continue scanning generated reports before mirroring or
sharing them, including retained failures; do not publish raw environment dumps.

## Evidence Boundary

The runner preserves the full-universe replay unchanged and isolates it from four balanced shards. A passing receipt proves only that the listed repository tests passed for the recorded source state and runtime. It does not establish external validation, agency approval, field performance, realized savings, patent validity, production readiness, or universal model superiority.
