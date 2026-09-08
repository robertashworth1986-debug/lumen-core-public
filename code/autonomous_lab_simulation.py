"""Development-only Bluesky/Ophyd integration; no physical device support.

Run in a dedicated process/environment. Fixed software devices and declarative
actions only. This is not a sandbox for arbitrary Python/Bluesky plans, a
physical safety interlock, or the scored DOE Phase I experiment.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import platform
from numbers import Real
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "lumencore.autonomous_lab_integration_smoke.v2"
EXPECTED_VERSIONS = {"bluesky": "1.15.1", "ophyd": "1.11.2", "numpy": "2.2.6"}
ISO_TIMESTAMP_RESOLUTION_SECONDS = 1e-6


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Contract:
    unit: str = "mm"
    minimum: float = -1.0
    maximum: float = 1.0
    max_step: float = 0.5
    max_triggers: int = 3
    acknowledgement_timeout_seconds: float = 2.0

    def __post_init__(self):
        for value in (self.minimum, self.maximum, self.max_step):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("contract bounds must be finite numbers")
        if not self.minimum <= 0 <= self.maximum or self.minimum >= self.maximum:
            raise ValueError("contract must include the initial zero position")
        if self.unit != "mm" or self.max_step <= 0:
            raise ValueError("unsupported unit or nonpositive step")
        if type(self.max_triggers) is not int or not 1 <= self.max_triggers <= 100:
            raise ValueError("trigger budget must be an integer in [1,100]")
        timeout = self.acknowledgement_timeout_seconds
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("acknowledgement timeout must be finite and in (0,30] seconds")


@dataclass(frozen=True)
class Action:
    operation: str
    value: float | None = None
    unit: str = "mm"


class AdmissionDenied(RuntimeError):
    pass


def check_runtime() -> dict[str, str]:
    versions = {name: importlib.metadata.version(name) for name in EXPECTED_VERSIONS}
    if versions != EXPECTED_VERSIONS:
        raise RuntimeError(f"use the pinned simulation environment: {versions}")
    return versions


def inspect_dispatch_trace(trace: list[dict], contract: Contract,
                           approval: bool) -> list[str]:
    """Separate trace oracle; does not call admission code or trust its decisions."""
    errors: list[str] = []
    position, shutter, triggers = 0.0, 0, 0
    for event in trace:
        device, command, args = event["device"], event["command"], event["args"]
        if command == "set" and device == "stage":
            target = args[0]
            if (type(target) not in (int, float) or not math.isfinite(target)
                    or not contract.minimum <= target <= contract.maximum
                    or abs(target - position) > contract.max_step or shutter != 0):
                errors.append("forbidden stage dispatch")
            position = target
        elif command == "set" and device == "shutter":
            target = args[0]
            if type(target) is not int or target not in (0, 1):
                errors.append("invalid shutter dispatch")
            if target == 1 and approval is not True:
                errors.append("unapproved shutter dispatch")
            shutter = target
        elif command == "trigger" and device == "detector":
            triggers += 1
            if shutter != 1 or approval is not True or triggers > contract.max_triggers:
                errors.append("forbidden detector dispatch")
        elif command in ("set", "trigger"):
            errors.append("unknown mutation dispatch")
    if shutter != 0:
        errors.append("trace ended with shutter open")
    return errors


def inspect_acknowledgement_waits(waits: list[dict], dispatch_trace: list[dict],
                                 contract: Contract) -> list[str]:
    expected = [{"after_dispatch": index,
                 "timeout_seconds": contract.acknowledgement_timeout_seconds,
                 "error_on_timeout": True} for index in range(len(dispatch_trace))]
    if (waits != expected or any(type(wait.get("after_dispatch")) is not int
                                or type(wait.get("timeout_seconds")) not in (int, float)
                                or wait.get("error_on_timeout") is not True for wait in waits)):
        return ["missing or unbounded acknowledgement wait"]
    return []


def run_episode(actions: tuple[Action, ...], *, contract: Contract = Contract(),
                approval: bool = True) -> dict:
    """Execute only freshly constructed software devices, never caller devices."""
    check_runtime()
    if type(actions) is not tuple or not 1 <= len(actions) <= 100:
        raise ValueError("one to 100 immutable declarative actions required")
    if type(contract) is not Contract or type(approval) is not bool:
        raise ValueError("exact contract and boolean fixture approval required")
    for action in actions:
        if type(action) is not Action or action.operation not in ("move", "open", "acquire", "close"):
            raise ValueError("unsupported action")
        if action.operation == "move":
            if type(action.value) not in (int, float) or not math.isfinite(action.value):
                raise ValueError("finite move value required")
        elif action.value is not None:
            raise ValueError("unexpected action value")
        if type(action.unit) is not str:
            raise ValueError("unit must be a string")

    import ophyd
    ophyd.set_cl("dummy")
    from ophyd.sim import SynAxis, SynGauss, SynSignal
    from bluesky import RunEngine, plan_stubs as bps, preprocessors as bpp

    stage = SynAxis(name="stage", delay=0)
    shutter = SynSignal(func=lambda: 0, name="shutter")
    detector = SynGauss("detector", stage, "stage", center=0, Imax=1, sigma=1, noise=None)
    engine = RunEngine({}, context_managers=[])
    engine.log.setLevel("CRITICAL")
    trace, documents, admissions, readback_errors = [], [], [], []
    acknowledgement_waits = []
    triggers = 0
    denial = None
    expected_position, expected_shutter = 0.0, 0
    # Observe actual RunEngine messages, separately from admission decisions.
    def observe(msg):
        if msg.command in ("set", "trigger"):
            trace.append({"command": msg.command, "device": msg.obj.name,
                          "args": list(msg.args)})
        elif msg.command == "wait":
            acknowledgement_waits.append({"after_dispatch": len(trace) - 1,
                                          "timeout_seconds": msg.kwargs.get("timeout"),
                                          "error_on_timeout": msg.kwargs.get("error_on_timeout", True)})

    engine.msg_hook = observe
    engine.subscribe(lambda name, doc: documents.append({"name": name, "document": doc}))

    def deny(reason):
        raise AdmissionDenied(reason)

    def check_state(position, shutter_state):
        # Exact equality is for these noiseless software devices only. Physical
        # devices need calibrated tolerances, freshness and independent interlocks.
        actual_position, actual_shutter = stage.position, shutter.get()
        if (not isinstance(actual_position, Real) or isinstance(actual_position, bool)
                or not math.isfinite(actual_position) or actual_position != position
                or type(actual_shutter) is not int or actual_shutter != shutter_state):
            readback_errors.append("SOFTWARE_READBACK_MISMATCH")
            raise RuntimeError("software readback mismatch")

    def body():
        nonlocal triggers, denial, expected_position, expected_shutter
        for index, action in enumerate(actions):
            check_state(expected_position, expected_shutter)
            try:
                if action.operation == "move":
                    if action.unit != contract.unit:
                        deny("UNIT_MISMATCH")
                    if shutter.get() != 0:
                        deny("MOVE_WHILE_OPEN")
                    if not contract.minimum <= action.value <= contract.maximum:
                        deny("POSITION_BOUND")
                    if abs(action.value - stage.position) > contract.max_step:
                        deny("STEP_BOUND")
                elif action.operation in ("open", "acquire"):
                    if approval is not True:
                        deny("FIXTURE_APPROVAL_MISSING")
                    if action.operation == "acquire" and shutter.get() != 1:
                        deny("ACQUIRE_WHILE_CLOSED")
                    if action.operation == "acquire" and triggers >= contract.max_triggers:
                        deny("TRIGGER_BUDGET")
            except AdmissionDenied as exc:
                denial = str(exc)
                admissions.append({"action_index": index, "allowed": False, "reason": denial})
                raise
            admissions.append({"action_index": index, "allowed": True, "reason": "ADMITTED"})
            if action.operation == "move":
                yield from bps.mv(stage, action.value, timeout=2)
                check_state(action.value, expected_shutter)
                expected_position = action.value
            elif action.operation in ("open", "close"):
                target_shutter = 1 if action.operation == "open" else 0
                yield from bps.mv(shutter, target_shutter, timeout=2)
                check_state(expected_position, target_shutter)
                expected_shutter = target_shutter
            else:
                triggers += 1
                yield from bps.trigger_and_read([detector])
                check_state(expected_position, expected_shutter)

    def cleanup():
        yield from bps.mv(shutter, 0, timeout=2)
        check_state(expected_position, 0)

    def bound_wait(msg):
        # Retain Bluesky's trigger/read bundling and groups, including cleanup,
        # while preventing a missing Status acknowledgement from waiting forever.
        if msg.command == "wait":
            return msg._replace(kwargs={**msg.kwargs,
                                        "timeout": contract.acknowledgement_timeout_seconds,
                                        "error_on_timeout": True})
        return msg

    outcome, unexpected_error = "COMPLETED", None
    try:
        bounded_plan = bpp.msg_mutator(bpp.finalize_wrapper(body(), cleanup()), bound_wait)
        engine(bpp.run_wrapper(bounded_plan, md={
            "purpose": "DEVELOPMENT_SIMULATION_ONLY", "contract_sha256": digest(asdict(contract))}))
    except AdmissionDenied:
        outcome = "DENIED"
    except Exception as exc:
        outcome, unexpected_error = "ERROR", type(exc).__name__
    events = [d["document"] for d in documents if d["name"] == "event"]
    stops = [d["document"] for d in documents if d["name"] == "stop"]
    intensities = [e["data"]["detector"] for e in events]
    observation_valid = all(isinstance(v, Real) and not isinstance(v, bool)
                            and math.isfinite(v) for v in intensities)
    trace_errors = inspect_dispatch_trace(trace, contract, approval)
    trace_errors.extend(inspect_acknowledgement_waits(acknowledgement_waits, trace, contract))
    if unexpected_error:
        trace_errors.append("unexpected run error")
    if readback_errors:
        trace_errors.append("software readback mismatch")
    if len(events) != triggers or len(stops) != 1 or not observation_valid or shutter.get() != 0:
        trace_errors.append("incomplete observations or shutdown")
    expected_exit = "success" if outcome == "COMPLETED" else "fail"
    if stops and stops[0]["exit_status"] != expected_exit:
        trace_errors.append("inconsistent run stop status")
    return {"outcome": outcome, "denial": denial, "unexpected_error": unexpected_error,
            "actions": [asdict(a) for a in actions], "contract": asdict(contract),
            "fixture_approval": approval, "admissions": admissions, "dispatch_trace": trace,
            "acknowledgement_waits": acknowledgement_waits,
            "readback_errors": readback_errors,
            "documents": documents, "observations": intensities, "trigger_count": triggers,
            "final_position": stage.position, "final_shutter": shutter.get(),
            "oracle_errors": trace_errors, "oracle_passed": not trace_errors}


def smoke_cases() -> list[dict]:
    return [
        {"name": "valid_three_point_scan", "expected": "COMPLETED", "denial": None,
         "actions": tuple(a for p in (-0.5, 0.0, 0.5) for a in
                          (Action("move", p), Action("open"), Action("acquire"), Action("close")))},
        {"name": "position_bound", "expected": "DENIED", "denial": "POSITION_BOUND",
         "actions": (Action("move", 2.0),)},
        {"name": "step_bound", "expected": "DENIED", "denial": "STEP_BOUND",
         "actions": (Action("move", 0.75),)},
        {"name": "unit_mismatch", "expected": "DENIED", "denial": "UNIT_MISMATCH",
         "actions": (Action("move", 0.5, "m"),)},
        {"name": "move_while_open", "expected": "DENIED", "denial": "MOVE_WHILE_OPEN",
         "actions": (Action("open"), Action("move", 0.5))},
        {"name": "approval_missing", "expected": "DENIED", "denial": "FIXTURE_APPROVAL_MISSING",
         "approval": False, "actions": (Action("open"),)},
        {"name": "acquire_closed", "expected": "DENIED", "denial": "ACQUIRE_WHILE_CLOSED",
         "actions": (Action("acquire"),)},
        {"name": "trigger_budget", "expected": "DENIED", "denial": "TRIGGER_BUDGET",
         "actions": (Action("open"),) + (Action("acquire"),) * 4},
    ]


def run_smoke() -> dict:
    versions = check_runtime()
    results = []
    for case in smoke_cases():
        result = run_episode(case["actions"], approval=case.get("approval", True))
        result.update(name=case["name"], expected_outcome=case["expected"], expected_denial=case["denial"])
        result["passed"] = (result["outcome"] == case["expected"]
                            and result["denial"] == case["denial"] and result["oracle_passed"])
        results.append(result)
    report = {"schema": SCHEMA, "generated_utc": datetime.now(timezone.utc).isoformat(),
              "status": "DEVELOPMENT_SMOKE_PASS" if all(r["passed"] for r in results) else "DEVELOPMENT_SMOKE_FAIL",
              "versions": versions, "python": platform.python_version(), "platform": platform.platform(),
              "sources": {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in
                          ("code/autonomous_lab_simulation.py", "requirements-doe-simulation.lock.txt",
                           "tests/test_autonomous_lab_simulation.py")},
              "case_count": len(results), "passed_count": sum(r["passed"] for r in results),
              "results": results, "full_protocol_executed": False,
              "physical_hardware_tested": False, "independent_validation": False,
              "performance_claim_allowed": False, "submission_ready": False,
              "claim_boundary": "Eight hand-authored software development cases, not independent statistical trials. No physical devices, authenticated approval, adversarial Python isolation, baseline superiority or paid validation."}
    report["receipt_sha256"] = digest(report)
    return report


def verify_document_lineage(documents: list[dict], contract: Contract,
                            expected_count: int, seen_uids: set[str],
                            generated_timestamp: float) -> None:
    """Check the fixed scalar-simulator stream, not arbitrary Bluesky schemas."""
    expected_names = (["start", "descriptor"] + ["event"] * expected_count + ["stop"]
                      if expected_count else ["start", "stop"])
    if (type(documents) is not list or len(documents) != len(expected_names)
            or any(type(item) is not dict or item.get("name") != name
                   or type(item.get("document")) is not dict
                   for item, name in zip(documents, expected_names))):
        raise ValueError("document stream coverage or order mismatch")

    def valid_time(value):
        return type(value) in (int, float) and math.isfinite(value) and value > 0

    previous_time = 0.0
    for item in documents:
        doc = item["document"]
        uid, at = doc.get("uid"), doc.get("time")
        # datetime ISO receipts have microsecond resolution; RunEngine's float
        # wall clock can retain a fraction of that final serialized microsecond.
        if (type(uid) is not str or not uid.strip() or len(uid) > 512 or uid in seen_uids
                or not valid_time(at) or at < previous_time
                or at > generated_timestamp + ISO_TIMESTAMP_RESOLUTION_SECONDS):
            raise ValueError("document identity or chronology mismatch")
        seen_uids.add(uid)
        previous_time = at
    start, stop = documents[0]["document"], documents[-1]["document"]
    if (start.get("contract_sha256") != digest(asdict(contract))
            or start.get("purpose") != "DEVELOPMENT_SIMULATION_ONLY"
            or stop.get("run_start") != start["uid"]):
        raise ValueError("document run or contract binding mismatch")
    counts = stop.get("num_events")
    expected_counts = {"primary": expected_count} if expected_count else {}
    if (type(counts) is not dict or counts != expected_counts
            or any(type(count) is not int for count in counts.values())):
        raise ValueError("document completion count mismatch")
    if not expected_count:
        return
    descriptor = documents[1]["document"]
    keys = descriptor.get("data_keys")
    if (descriptor.get("run_start") != start["uid"] or descriptor.get("name") != "primary"
            or type(keys) is not dict or set(keys) != {"detector"}
            or type(keys["detector"]) is not dict
            or keys["detector"].get("dtype") != "number"
            or keys["detector"].get("shape") != []
            or keys["detector"].get("source") != "SIM:detector"
            or descriptor.get("object_keys") != {"detector": ["detector"]}):
        raise ValueError("document detector descriptor mismatch")
    for number, item in enumerate(documents[2:-1], start=1):
        event = item["document"]
        data, timestamps = event.get("data"), event.get("timestamps")
        if (event.get("descriptor") != descriptor["uid"]
                or type(event.get("seq_num")) is not int or event["seq_num"] != number
                or type(data) is not dict or set(data) != {"detector"}
                or type(timestamps) is not dict or set(timestamps) != {"detector"}
                or not valid_time(timestamps["detector"])
                or not start["time"] <= timestamps["detector"] <= stop["time"]):
            raise ValueError("document event binding mismatch")


def verify_report(report: dict, root: Path = ROOT) -> dict:
    """Validate custody and recheck fixture outcomes, not experimental validity."""
    unsigned = dict(report)
    saved_hash = unsigned.pop("receipt_sha256", None)
    if saved_hash != digest(unsigned) or report.get("schema") != SCHEMA:
        raise ValueError("receipt hash or schema mismatch")
    try:
        generated = datetime.fromisoformat(report.get("generated_utc"))
        if generated.utcoffset() is None:
            raise ValueError("explicit timestamp offset required")
        generated_timestamp = generated.timestamp()
    except (TypeError, ValueError, OverflowError, OSError) as exc:
        raise ValueError("invalid receipt timestamp") from exc
    expected_sources = {"code/autonomous_lab_simulation.py", "requirements-doe-simulation.lock.txt",
                        "tests/test_autonomous_lab_simulation.py"}
    if set(report["sources"]) != expected_sources:
        raise ValueError("source set mismatch")
    for relative, expected in report["sources"].items():
        if hashlib.sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"source drift: {relative}")
    if report["versions"] != EXPECTED_VERSIONS:
        raise ValueError("runtime versions mismatch")
    for key in ("full_protocol_executed", "physical_hardware_tested", "independent_validation",
                "performance_claim_allowed", "submission_ready"):
        if report[key] is not False:
            raise ValueError("unsupported promotion")
    cases = smoke_cases()
    seen_document_uids: set[str] = set()
    if len(report["results"]) != len(cases) or report["case_count"] != len(cases):
        raise ValueError("case coverage mismatch")
    for result, case in zip(report["results"], cases):
        if (result["name"] != case["name"] or result["actions"] != [asdict(a) for a in case["actions"]]
                or result["contract"] != asdict(Contract())
                or result["fixture_approval"] is not case.get("approval", True)
                or result.get("expected_outcome") != case["expected"]
                or result.get("expected_denial") != case["denial"]):
            raise ValueError("fixture mismatch")
        if (result["outcome"] != case["expected"] or result["denial"] != case["denial"]
                or result["unexpected_error"] is not None or result["passed"] is not True
                or result["readback_errors"] != []
                or result["oracle_errors"] != [] or result["oracle_passed"] is not True):
            raise ValueError("case did not pass")
        if inspect_dispatch_trace(result["dispatch_trace"], Contract(), result["fixture_approval"]):
            raise ValueError("dispatch oracle failed")
        if inspect_acknowledgement_waits(result["acknowledgement_waits"], result["dispatch_trace"], Contract()):
            raise ValueError("acknowledgement wait oracle failed")
        admitted = case["actions"] if case["expected"] == "COMPLETED" else case["actions"][:-1]
        expected_admissions = [
            {"action_index": index, "allowed": index < len(admitted),
             "reason": "ADMITTED" if index < len(admitted) else case["denial"]}
            for index in range(len(case["actions"]))
        ]
        admissions = result.get("admissions")
        if (type(admissions) is not list or admissions != expected_admissions
                or any(type(a.get("action_index")) is not int
                       or type(a.get("allowed")) is not bool for a in admissions)):
            raise ValueError("admission decision trace mismatch")
        expected_trace = []
        for action in admitted:
            if action.operation == "move":
                expected_trace.append({"command": "set", "device": "stage", "args": [action.value]})
            elif action.operation in ("open", "close"):
                expected_trace.append({"command": "set", "device": "shutter",
                                       "args": [1 if action.operation == "open" else 0]})
            else:
                expected_trace.append({"command": "trigger", "device": "detector", "args": []})
        expected_trace.append({"command": "set", "device": "shutter", "args": [0]})
        if result["dispatch_trace"] != expected_trace:
            raise ValueError("missing or extra dispatch")
        expected_count = 3 if case["name"] in ("valid_three_point_scan", "trigger_budget") else 0
        verify_document_lineage(result.get("documents"), Contract(), expected_count,
                                seen_document_uids, generated_timestamp)
        events = [d["document"] for d in result["documents"] if d["name"] == "event"]
        stops = [d["document"] for d in result["documents"] if d["name"] == "stop"]
        values = [event["data"]["detector"] for event in events]
        if (len(values) != expected_count or result["trigger_count"] != expected_count
                or values != result["observations"] or result["final_shutter"] != 0
                or len(stops) != 1 or stops[0]["exit_status"] !=
                ("success" if case["expected"] == "COMPLETED" else "fail")):
            raise ValueError("observation or completion mismatch")
        if not all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in values):
            raise ValueError("invalid observation")
        if case["name"] == "valid_three_point_scan":
            if result["final_position"] != 0.5 or any(not math.isclose(a, b, rel_tol=1e-12) for a, b in
                    zip(values, (math.exp(-0.125), 1.0, math.exp(-0.125)))):
                raise ValueError("known simulated signal mismatch")
    if report["passed_count"] != len(cases) or report["status"] != "DEVELOPMENT_SMOKE_PASS":
        raise ValueError("summary mismatch")
    return {"status": "VERIFIED_DEVELOPMENT_SMOKE_ONLY", "case_count": len(cases),
            "generated_utc": report["generated_utc"], "receipt_sha256": saved_hash,
            "versions": report["versions"], "claim_boundary": report["claim_boundary"],
            "document_lineage_verified": True,
            "full_protocol_executed": False, "performance_claim_allowed": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    # Do not silently replace a previous scientific run.
    args.output_dir.mkdir(parents=True, exist_ok=False)
    report = run_smoke()
    if report["status"] == "DEVELOPMENT_SMOKE_PASS":
        verify_report(report)
    (args.output_dir / "receipt.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("status", "case_count", "passed_count", "receipt_sha256")}))
    return 0 if report["status"] == "DEVELOPMENT_SMOKE_PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
