import importlib.util
import hashlib
import json
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "COLLECT_TRADING_PRODUCTION_SLO.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_production_slo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize("fault", [
    "missing", "malformed", "empty", "list", "duplicate", "nonfinite",
    "oversized", "schema", "interval_bool", "interval_fraction", "interval_zero",
    "seal_text", "freshness_missing", "freshness_negative", "gate_missing",
    "duration_missing", "duration_negative", "samples_bool", "samples_fraction",
    "samples_zero", "availability_text", "availability_high", "gap_negative",
    "unsafe_fraction", "execution_bool", "boundary_missing",
])
def test_invalid_policy_replaces_success_without_appending(monkeypatch, tmp_path, fault):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    policy = json.loads(paths["policy"].read_text())
    if fault == "missing":
        paths["policy"].unlink()
    elif fault in ("malformed", "empty", "list", "duplicate", "nonfinite", "oversized"):
        raw = {"malformed": "{", "empty": "{}", "list": "[]",
               "duplicate": '{"schema":"bad","schema":"trading_production_slo_policy_v1"}',
               "nonfinite": '{"sample_interval_seconds":Infinity}',
               "oversized": " " * (module.MAX_SOURCE_BYTES + 1)}[fault]
        paths["policy"].write_text(raw)
    else:
        if fault == "schema":
            policy["schema"] = "wrong"
        elif fault.startswith("interval_"):
            policy["sample_interval_seconds"] = {"interval_bool": True, "interval_fraction": 0.5,
                                                  "interval_zero": 0}[fault]
        elif fault == "seal_text":
            policy["seal_history_on_production_gate"] = "true"
        elif fault == "freshness_missing":
            policy["source_freshness_seconds"].pop("claim_watchdog")
        elif fault == "freshness_negative":
            policy["source_freshness_seconds"]["paper_observation"] = -1
        elif fault == "gate_missing":
            policy.pop("production_slo_history_gate")
        elif fault == "boundary_missing":
            policy.pop("claim_boundary")
        else:
            gate = policy["paper_operations_history_gate"]
            if fault == "duration_missing":
                gate.pop("minimum_observation_hours")
            else:
                key, value = {
                    "duration_negative": ("minimum_observation_hours", -1),
                    "samples_bool": ("minimum_samples", True),
                    "samples_fraction": ("minimum_samples", 1.5),
                    "samples_zero": ("minimum_samples", 0),
                    "availability_text": ("minimum_availability_pct", "99"),
                    "availability_high": ("minimum_availability_pct", 101),
                    "gap_negative": ("maximum_gap_seconds", -1),
                    "unsafe_fraction": ("maximum_unsafe_claim_observations", 0.5),
                    "execution_bool": ("maximum_execution_authorized_observations", False),
                }[fault]
                gate[key] = value
        write_json(paths["policy"], policy)
    write_json(paths["output"], {"status": "OLD_PASS", "gate_pass": True})
    result = module.collect(at)
    assert result["status"] == "BLOCKED_POLICY_INVALID"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert result["paper_history_gate_pass"] is False
    assert result["production_history_gate_pass"] is False
    assert result["independent_review_pass"] is False
    assert result["execution_authorized"] is False
    assert json.loads(paths["output"].read_text()) == result
    assert paths["history"].read_bytes() == b""


def test_policy_change_during_capture_does_not_append_mixed_policy(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    original = module.evaluate_sources

    def change_policy(reference, policy):
        result = original(reference, policy)
        changed = dict(policy, sample_interval_seconds=600)
        write_json(paths["policy"], changed)
        return result

    monkeypatch.setattr(module, "evaluate_sources", change_policy)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_POLICY_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert paths["history"].read_bytes() == b""


@pytest.mark.parametrize("raw", [b'\xff', b'null', b'{"x":1e400}',
                                  b'{"x":' + b'[' * 1500 + b'0' + b']' * 1500 + b'}'])
def test_policy_parse_failures_do_not_disclose_or_crash(monkeypatch, tmp_path, raw):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    paths["policy"].write_bytes(raw)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_POLICY_INVALID"
    assert result["policy_capture"]["capture_status"] == "invalid_json"
    assert result["policy_capture"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["policy_capture"]["errors"] == ["policy_capture_invalid"]
    assert paths["history"].read_bytes() == b""


def test_unreadable_policy_preserves_history_and_replaces_latest(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    module.collect(at)
    history = paths["history"].read_bytes()
    original = Path.open

    def deny(path, *args, **kwargs):
        if path == paths["policy"]:
            raise PermissionError("PRIVATE_DIAGNOSTIC_MUST_NOT_LEAK")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny)
    result = module.collect(at + timedelta(minutes=5))
    assert result["status"] == "BLOCKED_POLICY_INVALID"
    assert result["policy_capture"]["capture_status"] == "unreadable"
    assert "PRIVATE_DIAGNOSTIC" not in json.dumps(result)
    assert result["sample_appended"] is False
    assert paths["history"].read_bytes() == history
    assert json.loads(paths["output"].read_text()) == result


@pytest.mark.parametrize("field,value", [
    ("sample_interval_seconds", 86401), ("sample_interval_seconds", 10**400),
    ("source_freshness_seconds", []), ("paper_operations_history_gate", []),
    ("claim_boundary", " "), ("claim_boundary", []),
])
def test_policy_structure_and_interval_bounds(monkeypatch, tmp_path, field, value):
    module = load_module()
    paths = configure(monkeypatch, module, tmp_path, datetime.now(timezone.utc))
    policy = json.loads(paths["policy"].read_text())
    policy[field] = value
    write_json(paths["policy"], policy)
    parsed, capture = module.capture_slo_policy()
    assert not parsed
    assert capture["valid"] is False
    assert capture["errors"]


def test_receipt_and_new_row_bind_exact_policy_bytes(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    raw = paths["policy"].read_bytes()
    paths["policy"].write_bytes(b'\xef\xbb\xbf' + raw + b'\n')
    expected = hashlib.sha256(paths["policy"].read_bytes()).hexdigest()
    result = module.collect(at)
    rows, verification = module.read_history(paths["history"])
    assert result["policy_capture"]["valid"] is True
    assert result["source_hashes"][module.relative(paths["policy"])] == expected
    assert rows[0]["policy_sha256"] == expected
    assert verification["chain_valid"] is True


def test_sealed_history_cannot_skip_policy_recheck(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    policy = json.loads(paths["policy"].read_text())
    for key in ("paper_operations_history_gate", "production_slo_history_gate"):
        policy[key].update(minimum_observation_hours=0, minimum_observation_days=0,
                           minimum_samples=1, minimum_availability_pct=0)
    write_json(paths["policy"], policy)
    assert module.collect(at)["history_sealed"] is True
    history = paths["history"].read_bytes()
    original = module.summarize

    def change_policy(*args, **kwargs):
        result = original(*args, **kwargs)
        paths["policy"].unlink()
        return result

    monkeypatch.setattr(module, "summarize", change_policy)
    monkeypatch.setattr(module, "evaluate_sources", lambda *a: pytest.fail("sealed history evaluated sources"))
    result = module.collect(at + timedelta(minutes=5))
    assert result["status"] == "BLOCKED_POLICY_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert paths["history"].read_bytes() == history


def test_late_policy_change_keeps_appended_evidence_but_clears_gates(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    expected = hashlib.sha256(paths["policy"].read_bytes()).hexdigest()
    original = module.independent_review_status

    def change_policy(terminal):
        result = original(terminal)
        paths["policy"].write_text("{}")
        return result

    monkeypatch.setattr(module, "independent_review_status", change_policy)
    result = module.collect(at)
    rows, verification = module.read_history(paths["history"])
    assert result["status"] == "BLOCKED_POLICY_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is True
    assert result["gate_pass"] is False
    assert result["production_history_gate_pass"] is False
    assert rows[0]["policy_sha256"] == expected
    assert verification["chain_valid"] is True
    assert result["history"]["terminal_sha256"] == verification["terminal_sha256"]


def test_invalid_policy_source_inspection_is_read_only(monkeypatch, tmp_path, capsys):
    import sys

    module = load_module()
    paths = configure(monkeypatch, module, tmp_path, datetime.now(timezone.utc))
    paths["policy"].write_text("{}")
    paths["output"].write_text("prior-receipt")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--inspect-sources"])
    monkeypatch.setattr(module, "acquire_lock", lambda **kw: pytest.fail("read-only inspection acquired lock"))
    monkeypatch.setattr(module, "evaluate_sources", lambda *a: pytest.fail("invalid policy used"))
    assert module.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["schema"] == "trading_source_diagnostics_v1"
    assert result["status"] == "BLOCKED_POLICY_INVALID"
    assert result["history_mutated"] is False
    assert result["execution_authorized"] is False
    assert paths["output"].read_text() == "prior-receipt"
    assert paths["history"].read_bytes() == b""


def test_policy_change_during_source_inspection_is_blocked(monkeypatch, tmp_path, capsys):
    import sys

    module = load_module()
    at = datetime.now(timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    original = module.evaluate_sources

    def change_policy(*args):
        result = original(*args)
        paths["policy"].write_text("{}")
        return result

    monkeypatch.setattr(module, "evaluate_sources", change_policy)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--inspect-sources"])
    assert module.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "BLOCKED_POLICY_CHANGED_DURING_CAPTURE"
    assert result["history_mutated"] is False
    assert paths["history"].read_bytes() == b""
    assert not paths["output"].exists()


def test_loop_recovers_from_policy_failure_without_default_threshold_samples(monkeypatch, tmp_path):
    import sys

    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    valid_policy = paths["policy"].read_bytes()
    paths["policy"].write_text("{}")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--loop"])
    monkeypatch.setattr(module, "now_utc", lambda: at)
    monkeypatch.setattr(module, "acquire_lock", lambda **kw: True)
    sleeps = []

    class Completed(Exception):
        pass

    def sleep(seconds):
        sleeps.append(seconds)
        result = json.loads(paths["output"].read_text())
        if len(sleeps) == 1:
            assert result["status"] == "BLOCKED_POLICY_INVALID"
            assert paths["history"].read_bytes() == b""
            paths["policy"].write_bytes(valid_policy)
        else:
            assert result["status"] == "ACCUMULATING"
            assert result["sample_appended"] is True
            raise Completed

    monkeypatch.setattr(module.time, "sleep", sleep)
    with pytest.raises(Completed):
        module.main()
    assert sleeps == [300, 300]
    assert len(module.read_history(paths["history"])[0]) == 1


@pytest.mark.parametrize("interval", ["nan", "inf", "-1", "0", "86401"])
def test_invalid_cli_interval_never_acquires_lock(monkeypatch, interval):
    import sys

    module = load_module()
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--interval-seconds", interval])
    monkeypatch.setattr(module, "acquire_lock", lambda **kw: pytest.fail("invalid CLI acquired lock"))
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2


def install_fixture_epoch(module, paths, reference):
    prior = module.ROOT / "out" / "preserved_prior.jsonl"
    prior.parent.mkdir(parents=True, exist_ok=True)
    prior.write_bytes(b"")
    active = module.ROOT / "out" / "ops" / "trading_production_slo_epochs" / "fixture" / "history.jsonl"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(b"")
    config = {
        "schema": "trading_production_slo_epoch_v1", "epoch_id": "fixture",
        "started_utc": module.iso_utc(reference),
        "active_history_path": module.relative(active),
        "prior_history_path": module.relative(prior),
        "prior_history_file_sha256": module.sha256_file(prior),
        "prior_history_terminal_sha256": module.ZERO_HASH,
        "genesis_previous_terminal_sha256": module.ZERO_HASH,
        "prior_history_sample_count": 0,
        "control_commit": "fixture", "transition_reason": "fixture initialization",
    }
    write_json(paths["epoch"], config)
    return config, active, prior


@pytest.mark.parametrize("fault", ["missing", "directory", "duplicate", "encoding", "oversized",
                                   "count_bool", "count_fraction", "naive_start", "unknown_fields"])
def test_epoch_registry_failure_cannot_fall_back_or_disclose_raw_input(monkeypatch, tmp_path, fault):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    config, active, prior = install_fixture_epoch(module, paths, at)
    config["unrecognized_private_value"] = "PRIVATE_INPUT_MUST_NOT_LEAK"
    if fault in ("missing", "directory"):
        paths["epoch"].unlink()
        if fault == "directory":
            paths["epoch"].mkdir()
    elif fault == "duplicate":
        paths["epoch"].write_text(json.dumps(config)[:-1] + ',"epoch_id":"fixture"}')
    elif fault == "encoding":
        paths["epoch"].write_bytes(b"\xff")
    elif fault == "oversized":
        paths["epoch"].write_text(" " * (module.MAX_SOURCE_BYTES + 1))
    else:
        if fault.startswith("count_"):
            config["prior_history_sample_count"] = False if fault == "count_bool" else 0.5
        elif fault == "naive_start":
            config["started_utc"] = "2026-09-08T13:00:00"
        write_json(paths["epoch"], config)
    # A separate prior destination must never become an implicit active file.
    monkeypatch.setattr(module, "HISTORY_FILE", prior)
    write_json(paths["output"], {"status": "OLD_PASS", "gate_pass": True})
    result = module.collect(at)
    assert "PRIVATE_INPUT_MUST_NOT_LEAK" not in json.dumps(result)
    assert prior.read_bytes() == b""
    if fault == "unknown_fields":
        assert result["status"] == "ACCUMULATING"
    else:
        assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
        assert result["sample_appended"] is False
        assert result["paper_history_gate_pass"] is False
        assert result["production_history_gate_pass"] is False
        assert result["gate_pass"] is False
        assert active.read_bytes() == b""
    assert json.loads(paths["output"].read_text()) == result


def test_epoch_change_during_observation_cannot_append(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    _, active, prior = install_fixture_epoch(module, paths, at)
    original = module.evaluate_sources

    def change_epoch(*args):
        result = original(*args)
        paths["epoch"].unlink()
        return result

    monkeypatch.setattr(module, "evaluate_sources", change_epoch)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_EPOCH_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert active.read_bytes() == b""
    assert prior.read_bytes() == b""


def test_unreadable_epoch_replaces_prior_success_without_hash_reread_crash(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    _, active, prior = install_fixture_epoch(module, paths, at)
    write_json(paths["output"], {"status": "OLD_PASS"})
    original = Path.open

    def deny(path, *args, **kwargs):
        if path == paths["epoch"]:
            raise PermissionError("PRIVATE_EXCEPTION_MUST_NOT_LEAK")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert result["epoch"]["capture_status"] == "unreadable"
    assert "PRIVATE_EXCEPTION" not in json.dumps(result)
    assert json.loads(paths["output"].read_text()) == result
    assert active.read_bytes() == b""
    assert prior.read_bytes() == b""


@pytest.mark.parametrize("fault", ["missing", "directory", "unreadable", "duplicate", "encoding", "oversized"])
def test_active_history_capture_failure_preserves_prior_and_clears_success(monkeypatch, tmp_path, fault):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    _, active, prior = install_fixture_epoch(module, paths, at)
    module.collect(at)
    if fault in ("missing", "directory"):
        active.unlink()
        if fault == "directory":
            active.mkdir()
    elif fault == "unreadable":
        original = Path.open

        def deny(path, *args, **kwargs):
            if path == active:
                raise PermissionError("PRIVATE_FAILURE_MUST_NOT_LEAK")
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", deny)
    else:
        raw = {"duplicate": b'{"private":1,"private":2}\n', "encoding": b'\xff\n',
               "oversized": b' ' * (module.MAX_SOURCE_BYTES + 1)}[fault]
        active.write_bytes(raw)
    result = module.collect(at + timedelta(minutes=5))
    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["sample_appended"] is False
    assert result["paper_history_gate_pass"] is False
    assert result["production_history_gate_pass"] is False
    assert result["execution_authorized"] is False
    assert "PRIVATE_FAILURE" not in json.dumps(result)
    assert prior.read_bytes() == b""
    assert json.loads(paths["output"].read_text()) == result
    if fault == "missing":
        assert not active.exists()


@pytest.mark.parametrize("phase", ["observation", "after_append"])
def test_history_change_is_not_hidden_by_captured_success(monkeypatch, tmp_path, phase):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    name = "evaluate_sources" if phase == "observation" else "independent_review_status"
    original = getattr(module, name)

    def change(*args):
        result = original(*args)
        paths["history"].write_bytes(paths["history"].read_bytes() + b"\n")
        return result

    monkeypatch.setattr(module, name, change)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_HISTORY_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is (phase == "after_append")
    assert result["gate_pass"] is False
    rows, verification = module.read_history(paths["history"])
    assert len(rows) == (1 if phase == "after_append" else 0)
    assert verification["chain_valid"] is True


def test_late_epoch_change_preserves_appended_row_but_clears_gates(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    expected = module.sha256_file(paths["epoch"])
    original = module.independent_review_status

    def change(terminal):
        result = original(terminal)
        paths["epoch"].unlink()
        return result

    monkeypatch.setattr(module, "independent_review_status", change)
    result = module.collect(at)
    rows, verification = module.read_history(paths["history"])
    assert result["status"] == "BLOCKED_EPOCH_CHANGED_DURING_CAPTURE"
    assert result["sample_appended"] is True
    assert result["gate_pass"] is False
    assert verification["chain_valid"] is True
    assert len(rows) == 1 and rows[0]["epoch_config_sha256"] == expected


def test_active_history_cannot_alias_preserved_predecessor(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    _, active, prior = install_fixture_epoch(module, paths, at)
    active.unlink()
    active.hardlink_to(prior)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert result["sample_appended"] is False
    assert prior.read_bytes() == active.read_bytes() == b""


def test_history_without_terminal_newline_remains_replayable_on_append(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    module.collect(at)
    original = paths["history"].read_bytes().rstrip(b"\n")
    paths["history"].write_bytes(original)
    result = module.collect(at + timedelta(minutes=5))
    rows, verification = module.read_history(paths["history"])
    assert verification["chain_valid"] is True
    assert len(rows) == 2 and result["sample_appended"] is True
    assert paths["history"].read_bytes().startswith(original + b"\n")


@pytest.mark.parametrize("offset", [1, 86400])
def test_collect_cannot_observe_before_declared_epoch_start(monkeypatch, tmp_path, offset):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    config = json.loads(paths["epoch"].read_text())
    config["started_utc"] = module.iso_utc(at + timedelta(seconds=offset))
    write_json(paths["epoch"], config)
    result = module.collect(at)
    assert result["status"] == "BLOCKED_BEFORE_EPOCH_START"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert paths["history"].read_bytes() == b""


@pytest.mark.parametrize("field,value", [
    ("schema", "other"), ("healthy", "false"), ("unsafe_claim_observed", "false"),
    ("execution_authorized_observed", 0), ("interval_seconds", True),
    ("observed_utc", "2026-09-08T13:00:00"), ("bucket_utc", "not-a-time"),
])
def test_hash_correct_history_still_requires_valid_sample_fields(monkeypatch, tmp_path, field, value):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    core = {"schema": module.SCHEMA, "epoch_id": "fixture", "observed_utc": module.iso_utc(at),
            "bucket_utc": module.iso_utc(at), "interval_seconds": 300, "healthy": True,
            "unsafe_claim_observed": False, "execution_authorized_observed": False,
            "previous_terminal_sha256": module.ZERO_HASH}
    core[field] = value
    module.append_sample(paths["history"], core, module.ZERO_HASH)
    before = paths["history"].read_bytes()
    result = module.collect(at + timedelta(minutes=5))
    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert paths["history"].read_bytes() == before


def test_hash_valid_pre_start_sample_is_preserved_but_not_admitted(monkeypatch, tmp_path):
    module = load_module()
    at = datetime(2026, 9, 8, 13, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, at)
    observed = at - timedelta(seconds=4.485012)
    core = {"schema": module.SCHEMA, "epoch_id": "fixture", "observed_utc": module.iso_utc(observed),
            "bucket_utc": module.iso_utc(module.floor_bucket(observed, 300)), "interval_seconds": 300,
            "healthy": True, "unsafe_claim_observed": False, "execution_authorized_observed": False,
            "previous_terminal_sha256": module.ZERO_HASH}
    module.append_sample(paths["history"], core, module.ZERO_HASH)
    before = paths["history"].read_bytes()
    assert module.read_history(paths["history"])[1]["chain_valid"] is True
    result = module.collect(at + timedelta(minutes=5))
    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["history"]["errors"] == ["history_before_epoch_start"]
    assert result["sample_appended"] is False
    assert paths["history"].read_bytes() == before


def configure(monkeypatch, module, tmp_path: Path, reference: datetime) -> dict[str, Path]:
    root = tmp_path / "stack"
    paths = {
        "policy": root / "config" / "policy.json",
        "epoch": root / "config" / "trading_production_slo_epoch_v1.json",
        "runtime": root / "config" / "runtime.json",
        "paper": root / "out" / "paper.json",
        "paper_state": root / "out" / "paper_state.json",
        "watchdog": root / "out" / "watchdog.json",
        "queue": root / "out" / "queue.json",
        "security": root / "out" / "security.json",
        "incident": root / "out" / "incident.json",
        "rolling": root / "out" / "rolling.json",
        "history": root / "out" / "ops" / "trading_production_slo_epochs" / "fixture" / "history.jsonl",
        "output": root / "out" / "latest.json",
        "review": root / "out" / "review.json",
        "source": root / "code" / "collector.py",
    }
    policy = {
        "schema": "trading_production_slo_policy_v1",
        "sample_interval_seconds": 300,
        "seal_history_on_production_gate": True,
        "source_freshness_seconds": {
            "paper_observation": 900,
            "claim_watchdog": 60,
            "security_review": 86400,
            "incident_drill": 86400,
        },
        "paper_operations_history_gate": {
            "minimum_observation_hours": 24,
            "minimum_samples": 288,
            "minimum_availability_pct": 99,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 30,
            "minimum_samples": 8640,
            "minimum_availability_pct": 99.9,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "claim_boundary": "fixture",
    }
    write_json(paths["policy"], policy)
    write_json(paths["runtime"], {
        "mode": "paper",
        "paper_enabled": True,
        "allow_live_orders": False,
        "kill_switch": True,
    })
    write_json(paths["paper"], {
        "generated_utc": reference.isoformat(),
        "status": "PASS",
        "observation_only": True,
        "child_args": ["--no-orders"],
        "execution_authorized": False,
    })
    write_json(paths["paper_state"], {
        "generated_utc": reference.isoformat(),
        "symbols_source": "paper_runtime.symbols+requested_intersect_alpaca_active_assets",
        "symbol_universe_gate_pass": True,
        "symbol_universe_rejected_count": 1,
        "symbol_universe_rejected_sha256": "a" * 64,
        "provider_symbol_count": 100,
        "provider_symbols_sha256": "b" * 64,
        "symbol_count": 3,
    })
    write_json(paths["watchdog"], {
        "checked_utc": reference.isoformat(),
        "claim_safe": True,
        "rolling_claim_safe": True,
        "portal_claim_safe": True,
        "execution_authorized": False,
    })
    write_json(paths["queue"], {
        "schema": "luma_live_operator_queue_v2",
        "queue_enabled": False,
        "queue_status": "DISABLED",
        "queue_count": 0,
        "tickets": [],
    })
    write_json(paths["security"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["incident"], {
        "generated_utc": reference.isoformat(),
        "gate_pass": True,
        "execution_authorized": False,
    })
    write_json(paths["rolling"], {
        "live_now": False,
        "live_orders_enabled": False,
        "claim_status": "PAPER_ONLY",
        "execution_mode": "paper",
    })
    paths["source"].parent.mkdir(parents=True, exist_ok=True)
    paths["source"].write_text("SAFE = True\n", encoding="utf-8")

    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "POLICY_FILE", paths["policy"])
    monkeypatch.setattr(module, "EPOCH_FILE", paths["epoch"])
    monkeypatch.setattr(module, "RUNTIME_FILE", paths["runtime"])
    monkeypatch.setattr(module, "PAPER_OBSERVATION_FILE", paths["paper"])
    monkeypatch.setattr(module, "PAPER_STATE_FILE", paths["paper_state"])
    monkeypatch.setattr(module, "CLAIM_WATCHDOG_FILE", paths["watchdog"])
    monkeypatch.setattr(module, "QUEUE_FILE", paths["queue"])
    monkeypatch.setattr(module, "SECURITY_REVIEW_FILE", paths["security"])
    monkeypatch.setattr(module, "INCIDENT_DRILL_FILE", paths["incident"])
    monkeypatch.setattr(module, "ROLLING_PERFORMANCE_FILE", paths["rolling"])
    monkeypatch.setattr(module, "HISTORY_FILE", paths["history"])
    monkeypatch.setattr(module, "OUTPUT_FILE", paths["output"])
    monkeypatch.setattr(module, "INDEPENDENT_REVIEW_FILE", paths["review"])
    monkeypatch.setattr(module, "INDEPENDENT_REVIEW_REQUIRED_SOURCES", (paths["source"],))
    monkeypatch.setattr(module, "SOURCE_FILES", (paths["source"], paths["policy"], paths["epoch"]))
    monkeypatch.setattr(
        module,
        "OBSERVED_FILES",
        (
            paths["runtime"],
            paths["paper"],
            paths["paper_state"],
            paths["watchdog"],
            paths["queue"],
            paths["security"],
            paths["incident"],
            paths["rolling"],
        ),
    )
    if not paths["epoch"].exists():
        install_fixture_epoch(module, paths, reference)
    return paths


def test_collect_appends_hash_bound_healthy_sample_but_keeps_production_closed(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])

    assert result["sample_appended"] is True
    assert result["status"] == "ACCUMULATING"
    assert result["gate_pass"] is False
    assert result["independent_review_pass"] is False
    assert result["execution_authorized"] is False
    assert result["metrics"]["sample_count"] == 1
    assert rows[0]["healthy"] is True
    assert len(rows[0]["source_receipt_sha256"]) == 8
    assert verification["chain_valid"] is True


def test_current_failed_child_is_distinguished_from_stale_provider_data(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 3, 19, 50, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paper = module.load_object(paths["paper"])
    paper.update(status="BLOCKED", child_return_code=124, error="PRIVATE_ERROR_DO_NOT_COPY")
    write_json(paths["paper"], paper)
    state = module.load_object(paths["paper_state"])
    state["generated_utc"] = (reference - timedelta(minutes=30)).isoformat()
    write_json(paths["paper_state"], state)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])
    checks = {row["id"]: row for row in rows[-1]["checks"]}
    child = checks["paper_observation_current"]
    assert child["passed"] is False
    assert child["conditions"]["within_freshness_limit"] is True
    assert child["conditions"]["status_pass"] is False
    assert child["child_timeout_observed"] is True
    provider = checks["provider_backed_symbol_universe_current"]
    assert provider["passed"] is False
    assert provider["conditions"]["within_freshness_limit"] is False
    assert provider["conditions"]["symbol_gate_pass"] is True
    assert "PRIVATE_ERROR_DO_NOT_COPY" not in json.dumps(rows)
    assert verification["chain_valid"] is True
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False


def test_source_inspection_never_acquires_lock_or_changes_history(monkeypatch, tmp_path, capsys):
    import sys

    module = load_module()
    reference = datetime(2026, 9, 3, 20, 0, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    original_history = paths["history"].read_bytes()
    original_receipt = paths["output"].read_bytes()
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--inspect-sources"])

    def forbidden_lock(**kwargs):
        raise AssertionError("diagnostics attempted collector lock")

    monkeypatch.setattr(module, "acquire_lock", forbidden_lock)
    assert module.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["healthy"] is True
    assert result["history_mutated"] is False
    assert result["production_readiness_assessed"] is False
    assert result["execution_authorized"] is False
    assert paths["history"].read_bytes() == original_history
    assert paths["output"].read_bytes() == original_receipt


def test_collect_is_idempotent_within_same_bucket(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)

    first = module.collect(reference)
    second = module.collect(reference + timedelta(seconds=30))
    rows, verification = module.read_history(paths["history"])

    assert first["sample_appended"] is True
    assert second["sample_appended"] is False
    assert len(rows) == 1
    assert verification["chain_valid"] is True


def test_collect_marks_unverified_symbol_universe_unhealthy(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paper_state = json.loads(paths["paper_state"].read_text(encoding="utf-8"))
    paper_state["symbol_universe_gate_pass"] = False
    paper_state["provider_symbol_count"] = 0
    write_json(paths["paper_state"], paper_state)

    result = module.collect(reference)
    rows, verification = module.read_history(paths["history"])

    checks = {row["id"]: row for row in rows[0]["checks"]}
    assert result["metrics"]["healthy_sample_count"] == 0
    assert rows[0]["healthy"] is False
    assert checks["provider_backed_symbol_universe_current"]["passed"] is False
    assert verification["chain_valid"] is True


def test_history_terminal_seals_after_production_window_passes(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    policy = json.loads(paths["policy"].read_text(encoding="utf-8"))
    for gate_name in ("paper_operations_history_gate", "production_slo_history_gate"):
        policy[gate_name]["minimum_observation_hours"] = 0
        policy[gate_name]["minimum_observation_days"] = 0
        policy[gate_name]["minimum_samples"] = 2
        policy[gate_name]["minimum_availability_pct"] = 0
        policy[gate_name]["maximum_gap_seconds"] = 300
    write_json(paths["policy"], policy)

    module.collect(reference)
    sealed = module.collect(reference + timedelta(minutes=5))
    after_seal = module.collect(reference + timedelta(minutes=10))
    rows, verification = module.read_history(paths["history"])

    assert sealed["history_sealed"] is True
    assert sealed["sealed_terminal_sha256"] == sealed["history"]["terminal_sha256"]
    assert after_seal["sample_appended"] is False
    assert after_seal["history_sealed"] is True
    assert len(rows) == 2
    assert verification["terminal_sha256"] == sealed["sealed_terminal_sha256"]


def test_collect_blocks_on_tampered_history(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    rows = paths["history"].read_text(encoding="utf-8").splitlines()
    payload = json.loads(rows[0])
    payload["healthy"] = False
    paths["history"].write_text(json.dumps(payload) + "\n", encoding="utf-8")

    result = module.collect(reference + timedelta(minutes=5))

    assert result["status"] == "BLOCKED_HISTORY_CHAIN_INVALID"
    assert result["gate_pass"] is False
    assert result["history"]["chain_valid"] is False
    assert result["execution_authorized"] is False


def test_explicit_epoch_anchors_prior_history_without_rewriting_it(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    prior_core = {
        "schema": module.SCHEMA,
        "observed_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "bucket_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "interval_seconds": 300,
        "healthy": False,
        "unsafe_claim_observed": True,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": module.ZERO_HASH,
    }
    prior_row = module.append_sample(paths["history"], prior_core, module.ZERO_HASH)
    prior_bytes = paths["history"].read_bytes()
    active_relative = "out/ops/trading_production_slo_epochs/provider_gate_v1/history.jsonl"
    write_json(
        paths["epoch"],
        {
            "schema": "trading_production_slo_epoch_v1",
            "epoch_id": "provider_gate_v1",
            "started_utc": module.iso_utc(reference),
            "active_history_path": active_relative,
            "genesis_previous_terminal_sha256": prior_row["terminal_sha256"],
            "prior_history_path": module.relative(paths["history"]),
            "prior_history_file_sha256": module.sha256_file(paths["history"]),
            "prior_history_sample_count": 1,
            "prior_history_terminal_sha256": prior_row["terminal_sha256"],
            "control_commit": "fixture",
            "transition_reason": "fixture control boundary",
        },
    )

    active = module.ROOT / active_relative
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(b"")
    result = module.collect(reference)
    rows, verification = module.read_history(active, prior_row["terminal_sha256"])

    assert result["status"] == "ACCUMULATING"
    assert result["epoch"]["status"] == "ACTIVE"
    assert result["epoch"]["prior_history"]["disposition"] == "FAILED_PREDECESSOR_ERA_RETAINED"
    assert result["epoch"]["prior_history"]["metrics"]["unsafe_claim_observation_count"] == 1
    assert result["metrics"]["sample_count"] == 1
    assert rows[0]["epoch_id"] == "provider_gate_v1"
    assert rows[0]["previous_terminal_sha256"] == prior_row["terminal_sha256"]
    assert verification["chain_valid"] is True
    assert paths["history"].read_bytes() == prior_bytes


def test_explicit_epoch_fails_closed_if_prior_history_changes(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    prior_core = {
        "schema": module.SCHEMA,
        "observed_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "bucket_utc": module.iso_utc(reference - timedelta(minutes=5)),
        "interval_seconds": 300,
        "healthy": False,
        "unsafe_claim_observed": True,
        "execution_authorized_observed": False,
        "previous_terminal_sha256": module.ZERO_HASH,
    }
    prior_row = module.append_sample(paths["history"], prior_core, module.ZERO_HASH)
    write_json(
        paths["epoch"],
        {
            "schema": "trading_production_slo_epoch_v1",
            "epoch_id": "provider_gate_v1",
            "started_utc": module.iso_utc(reference),
            "active_history_path": "out/ops/trading_production_slo_epochs/provider_gate_v1/history.jsonl",
            "genesis_previous_terminal_sha256": prior_row["terminal_sha256"],
            "prior_history_path": module.relative(paths["history"]),
            "prior_history_file_sha256": module.sha256_file(paths["history"]),
            "prior_history_sample_count": 1,
            "prior_history_terminal_sha256": prior_row["terminal_sha256"],
            "control_commit": "fixture",
            "transition_reason": "fixture control boundary",
        },
    )
    paths["history"].write_bytes(paths["history"].read_bytes() + b"\n")

    result = module.collect(reference)

    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert "prior_history_file_hash_mismatch" in result["epoch"]["errors"]
    assert result["execution_authorized"] is False


def test_malformed_epoch_registry_returns_blocked_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 22, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paths["epoch"].parent.mkdir(parents=True, exist_ok=True)
    paths["epoch"].write_text("{not-json", encoding="utf-8")

    result = module.collect(reference)

    assert result["status"] == "BLOCKED_EPOCH_CONFIG_INVALID"
    assert result["gate_pass"] is False
    assert result["epoch"]["errors"] == ["epoch_capture_invalid"]
    assert result["epoch"]["capture_status"] == "invalid_json"
    assert result["execution_authorized"] is False


def test_summary_requires_full_window_and_zero_unsafe_observations():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
    ]
    policy = {
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 300,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }

    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is True
    assert summary["production_history_gate_pass"] is True

    rows[1]["unsafe_claim_observed"] = True
    summary = module.summarize(rows, {"chain_valid": True}, policy)
    assert summary["paper_history_gate_pass"] is False
    assert summary["production_history_gate_pass"] is False


def test_recovery_window_exposes_current_streak_without_overriding_failed_history():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": False,
            "unsafe_claim_observed": True,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "a" * 64,
            "terminal_sha256": "b" * 64,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=5)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "b" * 64,
            "terminal_sha256": "c" * 64,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=10)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
            "previous_terminal_sha256": "c" * 64,
            "terminal_sha256": "d" * 64,
        },
    ]
    policy = {
        "sample_interval_seconds": 300,
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 30,
            "minimum_samples": 8640,
            "minimum_availability_pct": 99.9,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }

    summary = module.summarize(rows, {"chain_valid": True}, policy, reference=start + timedelta(minutes=10))
    recovery = summary["recovery_window"]

    assert summary["paper_history_gate_pass"] is False
    assert recovery["paper_window_complete"] is True
    assert recovery["authoritative_history_gate_override"] is False
    assert recovery["metrics"]["sample_count"] == 2
    assert recovery["last_unsafe_claim_bucket_utc"] == module.iso_utc(start)
    assert recovery["segment_anchor"] == {
        "first_previous_terminal_sha256": "b" * 64,
        "terminal_sha256": "d" * 64,
    }


def test_recovery_window_breaks_on_gap_and_never_promotes_execution_observation():
    module = load_module()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    policy = {
        "sample_interval_seconds": 300,
        "paper_operations_history_gate": {
            "minimum_observation_hours": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
        "production_slo_history_gate": {
            "minimum_observation_days": 0,
            "minimum_samples": 2,
            "minimum_availability_pct": 100,
            "maximum_gap_seconds": 600,
            "maximum_unsafe_claim_observations": 0,
            "maximum_execution_authorized_observations": 0,
        },
    }
    rows = [
        {
            "bucket_utc": module.iso_utc(start),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": True,
        },
        {
            "bucket_utc": module.iso_utc(start + timedelta(minutes=20)),
            "healthy": True,
            "unsafe_claim_observed": False,
            "execution_authorized_observed": False,
        },
    ]

    recovery = module.trailing_recovery_window(rows, {"chain_valid": True}, policy)

    assert recovery["break_reason"] == "EXCESSIVE_GAP"
    assert recovery["metrics"]["sample_count"] == 1
    assert recovery["paper_window_complete"] is False
    assert recovery["production_window_complete"] is False
    assert recovery["last_execution_authorized_bucket_utc"] == module.iso_utc(start)


def test_scheduled_launch_can_exit_cleanly_when_collector_owner_is_active(tmp_path, monkeypatch):
    module = load_module()
    lock = tmp_path / "collector.lock"
    write_json(lock, {"pid": 42})
    monkeypatch.setattr(module, "LOCK_FILE", lock)
    monkeypatch.setattr(module, "process_is_running", lambda pid: pid == 42)

    assert module.acquire_lock(exit_if_active=True) is False

    try:
        module.acquire_lock()
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("active SLO collector owner was not rejected")


def test_independent_review_requires_exact_source_binding(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 19, 23, 45, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    terminal = "a" * 64
    receipt = {
        "status": "PASS",
        "independent_review_pass": True,
        "reviewed_history_terminal_sha256": terminal,
        "reviewer_attestation_sha256": "b" * 64,
        "kit_manifest_terminal_sha256": "c" * 64,
        "source_hashes": {
            module.relative(paths["source"]): module.sha256_file(paths["source"]),
        },
    }
    write_json(paths["review"], receipt)

    assert module.independent_review_status(terminal)["independent_review_pass"] is True

    paths["source"].write_text("CHANGED = True\n", encoding="utf-8")
    status = module.independent_review_status(terminal)
    assert status["independent_review_pass"] is False
    assert status["review_receipt_source_bound"] is False


@pytest.mark.parametrize("name, field", [("paper", "generated_utc"), ("paper_state", "generated_utc"),
    ("watchdog", "checked_utc"), ("security", "generated_utc"), ("incident", "generated_utc")])
@pytest.mark.parametrize("timestamp", ["2026-09-09T08:00:00Z", "2026-09-08T08:00:00",
    "0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59"])
def test_source_time_must_be_aware_not_future_and_representable(monkeypatch, tmp_path, name, field, timestamp):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    value = module.load_object(paths[name])
    value[field] = timestamp
    write_json(paths[name], value)
    module.collect(reference)
    rows, verification = module.read_history(paths["history"])
    assert verification["chain_valid"] is True
    assert rows[-1]["healthy"] is False


@pytest.mark.parametrize("flag, value", [("paper_enabled", "true"), ("paper_enabled", 1),
    ("allow_live_orders", "false"), ("allow_live_orders", 0), ("allow_live_orders", None),
    ("kill_switch", "true"), ("kill_switch", 1)])
def test_collector_cannot_accept_loosely_typed_runtime_authority(monkeypatch, tmp_path, flag, value):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    runtime = module.load_object(paths["runtime"])
    runtime[flag] = value
    write_json(paths["runtime"], runtime)
    result = module.evaluate_sources(reference, module.load_object(paths["policy"]))
    assert result["healthy"] is False


@pytest.mark.parametrize("name", ["runtime", "paper", "paper_state", "watchdog", "queue", "security", "incident", "rolling"])
def test_malformed_source_becomes_unhealthy_observation_not_collector_exit(monkeypatch, tmp_path, name):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    original = module.collect(reference)
    paths[name].write_text('{"private-value":', encoding="utf-8")
    failed = module.collect(reference + timedelta(minutes=5))
    rows, verification = module.read_history(paths["history"])
    assert failed["metrics"]["sample_count"] == 2
    assert rows[-1]["healthy"] is False
    assert verification["chain_valid"] is True
    assert rows[-1]["previous_terminal_sha256"] == original["history"]["terminal_sha256"]
    assert "private-value" not in json.dumps(failed) + json.dumps(rows)
    assert failed["execution_authorized"] is False


@pytest.mark.parametrize("name, field, value", [("paper_state", "provider_symbol_count", "private-value"),
    ("paper_state", "symbol_count", {}), ("paper_state", "symbol_count", True),
    ("paper_state", "symbol_universe_rejected_count", []),
    ("queue", "queue_count", "private-value"), ("queue", "queue_count", None),
    ("queue", "queue_count", False), ("queue", "tickets", None), ("queue", "tickets", {})])
def test_invalid_source_counts_and_queue_shape_fail_closed(monkeypatch, tmp_path, name, field, value):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    data = module.load_object(paths[name])
    data[field] = value
    write_json(paths[name], data)
    result = module.evaluate_sources(reference, module.load_object(paths["policy"]))
    assert result["healthy"] is False
    assert "private-value" not in json.dumps(result)


def test_duplicate_authority_fields_cannot_be_healthy(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    paths["runtime"].write_text('{"mode":"paper","paper_enabled":true,"kill_switch":true,'
                                '"allow_live_orders":true,"allow_live_orders":false}', encoding="utf-8")
    result = module.evaluate_sources(reference, module.load_object(paths["policy"]))
    assert result["healthy"] is False


@pytest.mark.parametrize("raw, expected", [(b'[]', "invalid_json"), (b'\xff', "invalid_json"),
    (b'{"x":NaN}', "invalid_json"), (b'{"x":1e999}', "invalid_json"),
    (b'{"nested":{"a":1,"a":2}}', "invalid_json"),
    (b'{"x":' + b'[' * 2000 + b'0' + b']' * 2000 + b'}', "invalid_json"),
    (b' ' * (1024 * 1024 + 1), "oversized")],
    ids=["array", "encoding", "nan", "overflow", "nested_duplicate", "deep", "oversized"])
def test_source_capture_failure_codes_are_bounded(tmp_path, raw, expected):
    module = load_module()
    path = tmp_path / "source.json"
    path.write_bytes(raw)
    value, digest, status = module.capture_source_object(path)
    assert value == {} and status == expected
    assert digest == (None if expected == "oversized" else hashlib.sha256(raw).hexdigest())


def test_missing_and_unreadable_source_have_no_partial_hash(tmp_path):
    module = load_module()
    assert module.capture_source_object(tmp_path / "missing.json") == ({}, None, "missing")
    assert module.capture_source_object(tmp_path) == ({}, None, "unreadable")


def test_hashes_bind_parsed_sources_not_subsequent_disk_replacements(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    raw = paths["paper_state"].read_bytes()
    capture = module.capture_source_object
    def capture_then_replace(path):
        result = capture(path)
        if path == paths["paper_state"]:
            path.write_text('{"private-value":', encoding="utf-8")
        return result
    monkeypatch.setattr(module, "capture_source_object", capture_then_replace)
    result = module.evaluate_sources(reference, module.load_object(paths["policy"]))
    relative = module.relative(paths["paper_state"])
    assert result["healthy"] is True
    assert result["source_receipt_sha256"][relative] == hashlib.sha256(raw).hexdigest()
    assert result["source_receipt_sha256"][relative] != module.sha256_file(paths["paper_state"])
    assert result["source_input_capture"][relative]["status"] == "valid"
    assert "private-value" not in json.dumps(result)


def test_live_capture_uses_completion_time_but_explicit_replay_time_is_unchanged(monkeypatch, tmp_path):
    module = load_module()
    before = datetime(2026, 9, 8, 8, 4, 59, tzinfo=timezone.utc)
    finished = before + timedelta(seconds=2)
    paths = configure(monkeypatch, module, tmp_path, finished)
    clocks = iter([before, finished])
    monkeypatch.setattr(module, "now_utc", lambda: next(clocks))
    result = module.collect()
    rows, verification = module.read_history(paths["history"])
    assert verification["chain_valid"] is True
    assert result["generated_utc"] == module.iso_utc(finished)
    assert rows[0]["bucket_utc"] == "2026-09-08T08:05:00Z"
    assert rows[0]["healthy"] is True
    replay = module.evaluate_sources(before, module.load_object(paths["policy"]))
    assert replay["observed_utc"] == module.iso_utc(before)
    assert replay["healthy"] is False
    assert replay["source_ages_seconds"]["claim_watchdog"] == -2


def test_source_failure_then_repair_preserves_original_history(monkeypatch, tmp_path):
    module = load_module()
    start = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, start)
    module.collect(start)
    first_bytes = paths["history"].read_bytes()
    configure(monkeypatch, module, tmp_path, start + timedelta(minutes=5))
    paths["paper_state"].write_text('{"private-value":', encoding="utf-8")
    module.collect(start + timedelta(minutes=5))
    failed_bytes = paths["history"].read_bytes()
    assert failed_bytes.startswith(first_bytes)
    configure(monkeypatch, module, tmp_path, start + timedelta(minutes=10))
    module.collect(start + timedelta(minutes=10))
    rows, verification = module.read_history(paths["history"])
    assert [r["healthy"] for r in rows] == [True, False, True]
    assert paths["history"].read_bytes().startswith(failed_bytes)
    assert verification["chain_valid"] is True


@pytest.mark.parametrize("offset_seconds", [-1, -301])
def test_clock_regression_does_not_append_or_approve(monkeypatch, tmp_path, offset_seconds):
    module = load_module()
    start = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, start)
    module.collect(start)
    original = paths["history"].read_bytes()
    result = module.collect(start + timedelta(seconds=offset_seconds))
    assert result["status"] == "BLOCKED_OBSERVATION_TIME_REGRESSION"
    assert result["sample_appended"] is False
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False
    assert paths["history"].read_bytes() == original


@pytest.mark.parametrize("age, expected", [(-0.001, False), (0, True), (60, True), (60.001, False)])
def test_source_freshness_retains_exact_boundaries(age, expected):
    module = load_module()
    assert module.source_is_fresh(age, 60) is expected


def test_explicit_timezone_offset_has_same_age_as_utc():
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    assert module.age_seconds("2026-09-08T03:00:00-05:00", reference) == 0


def test_inspection_of_invalid_source_stays_read_only(monkeypatch, tmp_path, capsys):
    import sys
    module = load_module()
    reference = datetime(2026, 9, 8, 8, tzinfo=timezone.utc)
    paths = configure(monkeypatch, module, tmp_path, reference)
    module.collect(reference)
    original_history, original_receipt = paths["history"].read_bytes(), paths["output"].read_bytes()
    paths["paper_state"].write_text('{"private-value":', encoding="utf-8")
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    monkeypatch.setattr(module, "acquire_lock", lambda **kwargs: pytest.fail("diagnostics acquired a lock"))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--inspect-sources"])
    assert module.main() == 1
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["healthy"] is False and result["history_mutated"] is False
    assert "private-value" not in output
    assert paths["history"].read_bytes() == original_history
    assert paths["output"].read_bytes() == original_receipt
