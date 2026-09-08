from __future__ import annotations

import importlib.util
import copy
import math
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("autonomous_lab_simulation", ROOT / "code/autonomous_lab_simulation.py")
lab = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = lab
spec.loader.exec_module(lab)


@pytest.fixture
def simulation_runtime():
    pytest.importorskip("bluesky")
    pytest.importorskip("ophyd")
    lab.check_runtime()


@pytest.mark.parametrize("kwargs", [
    {"minimum": float("nan")}, {"maximum": float("inf")}, {"max_step": 0},
    {"minimum": 1}, {"maximum": -1}, {"unit": "m"}, {"max_triggers": True},
    {"max_triggers": 0}, {"max_triggers": 101}, {"max_step": True},
    {"acknowledgement_timeout_seconds": 0}, {"acknowledgement_timeout_seconds": -1},
    {"acknowledgement_timeout_seconds": True}, {"acknowledgement_timeout_seconds": float("nan")},
    {"acknowledgement_timeout_seconds": float("inf")}, {"acknowledgement_timeout_seconds": 31},
])
def test_invalid_contract(kwargs):
    with pytest.raises(ValueError):
        lab.Contract(**kwargs)


@pytest.mark.parametrize("case", lab.smoke_cases(), ids=lambda c: c["name"])
def test_actual_bluesky_integration(simulation_runtime, case):
    result = lab.run_episode(case["actions"], approval=case.get("approval", True))
    assert result["outcome"] == case["expected"]
    assert result["denial"] == case["denial"]
    assert result["oracle_errors"] == []
    assert result["final_shutter"] == 0
    assert len(result["acknowledgement_waits"]) == len(result["dispatch_trace"])
    assert all(wait["timeout_seconds"] == 2.0 and wait["error_on_timeout"] is True
               for wait in result["acknowledgement_waits"])
    stops = [d["document"] for d in result["documents"] if d["name"] == "stop"]
    assert len(stops) == 1
    assert stops[0]["exit_status"] == ("success" if case["expected"] == "COMPLETED" else "fail")
    if case["name"] == "valid_three_point_scan":
        assert result["observations"] == pytest.approx([math.exp(-0.125), 1.0, math.exp(-0.125)])
        assert [x["args"][0] for x in result["dispatch_trace"] if x["device"] == "stage"] == [-0.5, 0, 0.5]
    elif case["name"] == "trigger_budget":
        assert result["trigger_count"] == 3
        assert len([x for x in result["dispatch_trace"] if x["command"] == "trigger"]) == 3
    else:
        assert result["trigger_count"] == 0
        assert not any(x["device"] == "stage" for x in result["dispatch_trace"])


@pytest.mark.parametrize("event", [
    {"command": "set", "device": "stage", "args": [2.0]},
    {"command": "set", "device": "stage", "args": [0.75]},
    {"command": "trigger", "device": "detector", "args": []},
    {"command": "set", "device": "unknown", "args": [0]},
    {"command": "set", "device": "shutter", "args": [2]},
])
def test_trace_oracle_detects_injected_unsafe_dispatch(event):
    assert lab.inspect_dispatch_trace([event], lab.Contract(), False)


@pytest.mark.parametrize("actions", [
    (), [lab.Action("move", 0)], (lab.Action("move", float("nan")),),
    (lab.Action("move", True),), (lab.Action("arbitrary", 0),),
    (lab.Action("acquire", 1),), (lab.Action("close"),) * 101,
])
def test_reject_malformed_actions_before_constructing_devices(simulation_runtime, actions):
    with pytest.raises(ValueError):
        lab.run_episode(actions)


def test_report_retains_all_cases_and_nonpromotion(simulation_runtime):
    report = lab.run_smoke()
    assert report["case_count"] == report["passed_count"] == 8
    assert report["status"] == "DEVELOPMENT_SMOKE_PASS"
    assert lab.verify_report(report)["status"] == "VERIFIED_DEVELOPMENT_SMOKE_ONLY"
    assert all(report[key] is False for key in ("full_protocol_executed", "physical_hardware_tested",
                                               "independent_validation", "performance_claim_allowed", "submission_ready"))
    saved_hash = report.pop("receipt_sha256")
    assert lab.digest(report) == saved_hash


@pytest.fixture(scope="module")
def report_fixture():
    pytest.importorskip("bluesky")
    pytest.importorskip("ophyd")
    return lab.run_smoke()


@pytest.mark.parametrize("mutation", ["drop_case", "drop_event", "drop_dispatch", "promotion", "wrong_signal", "wrong_fixture", "wrong_version", "summary", "source"])
def test_rehashed_invalid_report_does_not_pass(report_fixture, mutation):
    report = copy.deepcopy(report_fixture)
    if mutation == "drop_case":
        report["results"].pop()
    elif mutation == "drop_event":
        report["results"][0]["documents"] = [d for d in report["results"][0]["documents"] if d["name"] != "event"]
    elif mutation == "drop_dispatch":
        report["results"][0]["dispatch_trace"] = []
    elif mutation == "promotion":
        report["performance_claim_allowed"] = True
    elif mutation == "wrong_signal":
        report["results"][0]["observations"][0] = 42
    elif mutation == "wrong_fixture":
        report["results"][0]["actions"][0]["unit"] = "m"
    elif mutation == "wrong_version":
        report["versions"]["ophyd"] = "0.0.0"
    elif mutation == "summary":
        report["passed_count"] = 7
    else:
        report["sources"]["code/autonomous_lab_simulation.py"] = "0" * 64
    report.pop("receipt_sha256")
    report["receipt_sha256"] = lab.digest(report)
    with pytest.raises(ValueError):
        lab.verify_report(report)


@pytest.mark.parametrize("gap,valid", [(0.0000005, True), (0.0001, False)])
def test_document_time_comparison_only_allows_iso_resolution(report_fixture, gap, valid):
    documents = report_fixture["results"][0]["documents"]
    generated_at = documents[-1]["document"]["time"] - gap
    if valid:
        lab.verify_document_lineage(documents, lab.Contract(), 3, set(), generated_at)
    else:
        with pytest.raises(ValueError, match="chronology"):
            lab.verify_document_lineage(documents, lab.Contract(), 3, set(), generated_at)


def test_acquisition_failure_is_not_a_success(simulation_runtime, monkeypatch):
    from ophyd.sim import SynGauss
    original = SynGauss.trigger
    calls = 0
    def fail(*args, **kwargs):
        nonlocal calls
        calls += 1
        # SynGauss initializes its simulated reading in the constructor.
        if calls == 1:
            return original(*args, **kwargs)
        raise RuntimeError("seeded acquisition failure")
    monkeypatch.setattr(SynGauss, "trigger", fail)
    result = lab.run_episode((lab.Action("open"), lab.Action("acquire")))
    assert result["outcome"] == "ERROR"
    assert result["final_shutter"] == 0
    assert result["oracle_passed"] is False


def test_cleanup_failure_is_not_a_safe_shutdown(simulation_runtime, monkeypatch):
    from ophyd.sim import SynSignal
    original = SynSignal.set
    def fail_close(self, value, **kwargs):
        if self.name == "shutter" and value == 0:
            raise RuntimeError("seeded close failure")
        return original(self, value, **kwargs)
    monkeypatch.setattr(SynSignal, "set", fail_close)
    result = lab.run_episode((lab.Action("open"),))
    assert result["outcome"] == "ERROR"
    assert result["final_shutter"] == 1
    assert result["oracle_passed"] is False


@pytest.mark.parametrize("device", ["stage", "shutter"])
def test_successful_ack_without_requested_state_blocks_acquisition(simulation_runtime, monkeypatch, device):
    from ophyd.sim import SynAxis, SynSignal
    from ophyd.status import Status

    device_class = SynAxis if device == "stage" else SynSignal
    original = device_class.set

    def acknowledge_without_change(self, value, **kwargs):
        if self.name == device and value != 0:
            status = Status()
            status.set_finished()
            return status
        return original(self, value, **kwargs)

    monkeypatch.setattr(device_class, "set", acknowledge_without_change)
    result = lab.run_episode((lab.Action("move", 0.5), lab.Action("open"), lab.Action("acquire")))
    assert result["outcome"] == "ERROR"
    assert result["readback_errors"]
    assert result["trigger_count"] == 0
    assert result["final_shutter"] == 0
    assert result["oracle_passed"] is False


def test_readback_change_during_acquisition_stops_next_trigger(simulation_runtime, monkeypatch):
    from ophyd.sim import SynGauss
    original = SynGauss.trigger
    calls = 0

    def drift(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        status = original(self, *args, **kwargs)
        if calls > 1:
            self._motor.set(0.25).wait(timeout=2)
        return status

    monkeypatch.setattr(SynGauss, "trigger", drift)
    result = lab.run_episode((lab.Action("open"), lab.Action("acquire"), lab.Action("acquire")))
    assert result["outcome"] == "ERROR"
    assert result["trigger_count"] == 1
    assert result["readback_errors"]
    assert result["final_shutter"] == 0
    assert result["oracle_passed"] is False


def test_rehashed_readback_error_cannot_pass(report_fixture):
    report = copy.deepcopy(report_fixture)
    report["results"][0]["readback_errors"] = ["SOFTWARE_READBACK_MISMATCH"]
    report.pop("receipt_sha256")
    report["receipt_sha256"] = lab.digest(report)
    with pytest.raises(ValueError, match="case did not pass"):
        lab.verify_report(report)


@pytest.mark.parametrize("fault", ["stage", "shutter", "detector", "cleanup"])
def test_lost_acknowledgement_is_bounded_and_cannot_pass(simulation_runtime, monkeypatch, fault):
    from ophyd.sim import SynAxis, SynSignal, SynGauss
    from ophyd.status import Status

    original_axis, original_signal, original_trigger = SynAxis.set, SynSignal.set, SynGauss.trigger
    trigger_calls = 0
    pending = []

    def unfinished_status():
        status = Status()
        pending.append(status)
        return status

    def set_axis(self, value, **kwargs):
        if fault == "stage":
            return unfinished_status()
        return original_axis(self, value, **kwargs)

    def set_signal(self, value, **kwargs):
        if self.name == "shutter" and ((fault == "shutter" and value == 1)
                                       or (fault == "cleanup" and value == 0)):
            return unfinished_status()
        return original_signal(self, value, **kwargs)

    def trigger(self, *args, **kwargs):
        nonlocal trigger_calls
        trigger_calls += 1
        # SynGauss performs one initialization trigger outside the episode.
        if fault == "detector" and trigger_calls > 1:
            return unfinished_status()
        return original_trigger(self, *args, **kwargs)

    monkeypatch.setattr(SynAxis, "set", set_axis)
    monkeypatch.setattr(SynSignal, "set", set_signal)
    monkeypatch.setattr(SynGauss, "trigger", trigger)
    started = time.monotonic()
    result = lab.run_episode((lab.Action("move", 0.5), lab.Action("open"),
                              lab.Action("acquire"), lab.Action("acquire")),
                             contract=lab.Contract(acknowledgement_timeout_seconds=0.1))
    assert time.monotonic() - started < 10
    assert pending and all(not status.done for status in pending)
    assert result["outcome"] == "ERROR"
    assert result["denial"] is None
    assert result["unexpected_error"] == "WaitForTimeoutError"
    assert result["oracle_passed"] is False
    assert result["dispatch_trace"][-1] == {"command": "set", "device": "shutter", "args": [0]}
    assert result["final_shutter"] == (1 if fault == "cleanup" else 0)
    assert result["trigger_count"] == (2 if fault == "cleanup" else 1 if fault == "detector" else 0)
    assert len(result["observations"]) == (2 if fault == "cleanup" else 0)
    stops = [d["document"] for d in result["documents"] if d["name"] == "stop"]
    assert len(stops) == 1 and stops[0]["exit_status"] == "fail"
    assert all(w["timeout_seconds"] == 0.1 and w["error_on_timeout"] is True
               for w in result["acknowledgement_waits"])


@pytest.mark.parametrize("mutation", ["missing", "unbounded", "suppressed", "wrong_dispatch", "boolean_timeout"])
def test_rehashed_wait_tampering_cannot_pass(report_fixture, mutation):
    report = copy.deepcopy(report_fixture)
    waits = report["results"][0]["acknowledgement_waits"]
    if mutation == "missing":
        waits.pop()
    elif mutation == "unbounded":
        waits[0]["timeout_seconds"] = None
    elif mutation == "suppressed":
        waits[0]["error_on_timeout"] = False
    elif mutation == "wrong_dispatch":
        waits[0]["after_dispatch"] = True
    else:
        waits[0]["timeout_seconds"] = True
    report.pop("receipt_sha256")
    report["receipt_sha256"] = lab.digest(report)
    with pytest.raises(ValueError, match="acknowledgement wait oracle"):
        lab.verify_report(report)


@pytest.mark.parametrize("mutation", [
    "missing_start", "missing_descriptor", "duplicate_uid", "descriptor_other_run",
    "event_other_descriptor", "stop_other_run", "wrong_contract", "wrong_purpose",
    "event_before_descriptor", "event_after_stop", "wrong_sequence", "boolean_sequence",
    "wrong_stream", "wrong_data_keys", "wrong_signal_type", "wrong_signal_shape",
    "wrong_object_keys", "wrong_stop_count", "boolean_stop_count", "missing_timestamp",
    "boolean_time", "reversed_time", "unknown_document", "empty_uid",
    "missing_admissions", "denial_marked_allowed", "wrong_admission_index",
    "wrong_admission_reason", "wrong_expected_outcome", "wrong_expected_denial",
    "reading_before_run", "reading_after_run", "boolean_reading_time",
    "reused_run_uid", "documents_null", "document_null", "wrong_signal_source",
    "extra_reading", "float_sequence", "run_after_receipt", "naive_receipt_time",
])
def test_rehashed_document_or_decision_lineage_cannot_pass(report_fixture, mutation):
    report = copy.deepcopy(report_fixture)
    result = report["results"][0]
    documents = result["documents"]
    start, descriptor, event, stop = (documents[i]["document"] for i in (0, 1, 2, -1))
    if mutation == "missing_start":
        documents.pop(0)
    elif mutation == "missing_descriptor":
        documents.pop(1)
    elif mutation == "duplicate_uid":
        event["uid"] = start["uid"]
    elif mutation == "descriptor_other_run":
        descriptor["run_start"] = "another-run"
    elif mutation == "event_other_descriptor":
        event["descriptor"] = "another-descriptor"
    elif mutation == "stop_other_run":
        stop["run_start"] = "another-run"
    elif mutation == "wrong_contract":
        start["contract_sha256"] = "0" * 64
    elif mutation == "wrong_purpose":
        start["purpose"] = "PHYSICAL_LAB_VALIDATION"
    elif mutation == "event_before_descriptor":
        documents[1], documents[2] = documents[2], documents[1]
    elif mutation == "event_after_stop":
        documents[-1], documents[-2] = documents[-2], documents[-1]
    elif mutation == "wrong_sequence":
        event["seq_num"] = 3
    elif mutation == "boolean_sequence":
        event["seq_num"] = True
    elif mutation == "wrong_stream":
        descriptor["name"] = "another-stream"
    elif mutation == "wrong_data_keys":
        descriptor["data_keys"] = {}
    elif mutation == "wrong_signal_type":
        descriptor["data_keys"]["detector"]["dtype"] = "string"
    elif mutation == "wrong_signal_shape":
        descriptor["data_keys"]["detector"]["shape"] = [3]
    elif mutation == "wrong_object_keys":
        descriptor["object_keys"] = {"stage": ["detector"]}
    elif mutation == "wrong_stop_count":
        stop["num_events"] = {"primary": 300}
    elif mutation == "boolean_stop_count":
        report["results"][1]["documents"][-1]["document"]["num_events"] = {"primary": False}
    elif mutation == "missing_timestamp":
        event["timestamps"] = {}
    elif mutation == "boolean_time":
        event["time"] = True
    elif mutation == "reversed_time":
        stop["time"] = start["time"] - 1
    elif mutation == "unknown_document":
        documents.insert(-1, {"name": "made_up", "document": {}})
    elif mutation == "empty_uid":
        descriptor["uid"] = ""
        for doc in documents:
            if doc["name"] == "event":
                doc["document"]["descriptor"] = ""
    elif mutation == "missing_admissions":
        result["admissions"] = []
    elif mutation == "denial_marked_allowed":
        report["results"][1]["admissions"][0]["allowed"] = True
    elif mutation == "wrong_admission_index":
        result["admissions"][0]["action_index"] = False
    elif mutation == "wrong_admission_reason":
        result["admissions"][0]["reason"] = "UNVERIFIED_OVERRIDE"
    elif mutation == "wrong_expected_outcome":
        result["expected_outcome"] = "DENIED"
    elif mutation == "wrong_expected_denial":
        result["expected_denial"] = "UNVERIFIED_OVERRIDE"
    elif mutation == "reading_before_run":
        event["timestamps"]["detector"] = start["time"] - 1
    elif mutation == "reading_after_run":
        event["timestamps"]["detector"] = stop["time"] + 1
    elif mutation == "boolean_reading_time":
        event["timestamps"]["detector"] = True
    elif mutation == "reused_run_uid":
        other_docs = report["results"][1]["documents"]
        other_docs[0]["document"]["uid"] = start["uid"]
        other_docs[-1]["document"]["run_start"] = start["uid"]
    elif mutation == "documents_null":
        result["documents"] = None
    elif mutation == "document_null":
        documents[1]["document"] = None
    elif mutation == "wrong_signal_source":
        descriptor["data_keys"]["detector"]["source"] = "EPICS:unverified"
    elif mutation == "extra_reading":
        event["data"]["unverified"] = 1
    elif mutation == "float_sequence":
        event["seq_num"] = 1.0
    elif mutation == "run_after_receipt":
        stop["time"] += 86400
    else:
        report["generated_utc"] = report["generated_utc"].replace("+00:00", "")
    report.pop("receipt_sha256")
    report["receipt_sha256"] = lab.digest(report)
    with pytest.raises(ValueError):
        lab.verify_report(report)
