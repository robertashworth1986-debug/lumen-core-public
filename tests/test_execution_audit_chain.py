from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
from execution import audit_chain as module


def read_rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def assert_chain(path, count):
    rows = read_rows(path)
    assert len(rows) == count
    previous = "GENESIS"
    for row in rows:
        assert row["prev_hash"] == previous
        body = {key: value for key, value in row.items() if key != "event_hash"}
        assert row["event_hash"] == hashlib.sha256(module.AuditChain._canonical(body).encode()).hexdigest()
        previous = row["event_hash"]
    return rows


def test_two_preexisting_instances_cannot_fork(tmp_path):
    path = tmp_path / "chain.jsonl"
    left = module.AuditChain(path)
    right = module.AuditChain(path)
    left.append("first", {"n": 1})
    right.append("second", {"n": 2})
    left.append("third", {"n": 3})
    assert_chain(path, 3)


def test_prefix_tamper_with_intact_tail_blocks_append(tmp_path):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("first", {"value": 1})
    writer.append("second", {"value": 2})
    rows = read_rows(path)
    rows[0]["payload"]["value"] = 100
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        writer.append("third", {})
    assert path.read_bytes() == before


@pytest.mark.parametrize("raw", [b'{broken}\n', b'\xff\n', b'{}\n', b'\n', b'[]\n'],
                         ids=["truncated", "encoding", "empty_object", "blank", "array"])
def test_unreadable_history_never_resets_to_genesis(tmp_path, raw):
    path = tmp_path / "chain.jsonl"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        module.AuditChain(path)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("payload", [{"x": float("nan")}, {"x": float("inf")},
                                      {"nested": [float("-inf")]}, [1], {1: "key"}],
                         ids=["nan", "infinity", "nested_infinity", "array", "integer_key"])
def test_invalid_new_payload_never_appends(tmp_path, payload):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("valid", {})
    before = path.read_bytes()
    with pytest.raises((ValueError, TypeError)):
        writer.append("invalid", payload)
    assert path.read_bytes() == before


@pytest.mark.parametrize("timestamp", ["", "not-a-date", "2026-09-09T12:00:00", 12],
                         ids=["empty", "invalid", "naive", "integer"])
def test_new_event_requires_explicit_qualified_time(tmp_path, timestamp):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    with pytest.raises(ValueError):
        writer.append("event", {}, timestamp)
    assert not path.exists()


def test_partial_last_line_is_not_extended(tmp_path):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("first", {})
    path.write_bytes(path.read_bytes().rstrip(b"\r\n"))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        writer.append("second", {})
    assert path.read_bytes() == before


def test_legacy_crlf_format_is_preserved(tmp_path):
    path = tmp_path / "chain.jsonl"
    row = {"event_type": "old", "event_time_utc": "2026-09-09T12:00:00+00:00",
           "payload": {"a": 1}, "prev_hash": "GENESIS"}
    digest = hashlib.sha256(module.AuditChain._canonical(row).encode()).hexdigest()
    old = (json.dumps({**row, "event_hash": digest}, sort_keys=True) + "\r\n").encode()
    path.write_bytes(old)
    module.AuditChain(path).append("new", {})
    assert path.read_bytes().startswith(old)
    assert_chain(path, 2)


def test_number_rounding_cannot_hide_payload_change(tmp_path):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("event", {"x": 1.0})
    path.write_bytes(path.read_bytes().replace(b'"x":1.0', b'"x":1.0000000000000001'))
    before = path.read_bytes()
    result = module.verify_chain(path)
    assert result["gate_pass"] is False
    assert result["first_failure_line"] == 1
    with pytest.raises(module.AuditChainError):
        writer.append("next", {})
    assert path.read_bytes() == before


def test_legacy_finite_float_representation_remains_compatible(tmp_path):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("event", {"small": 1e-20, "third": 1 / 3, "large": 1e100})
    assert module.verify_chain(path)["gate_pass"] is True


def test_payload_is_not_mutated(tmp_path):
    payload = {"nested": {"value": 1}}
    row = module.AuditChain(tmp_path / "chain.jsonl").append("event", payload)
    payload["nested"]["value"] = 2
    assert row["payload"]["nested"]["value"] == 1


def test_active_lock_is_not_bypassed(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    lock = Path(str(path) + ".append.lock")
    lock.write_text("occupied", encoding="ascii")
    monkeypatch.setattr(module, "LOCK_TIMEOUT_SECONDS", 0.02, raising=False)
    with pytest.raises((ValueError, RuntimeError)):
        writer.append("event", {})
    assert not path.exists()
    assert lock.read_text() == "occupied"


def test_read_only_verification_missing_does_not_create_directories(tmp_path):
    path = tmp_path / "absent" / "chain.jsonl"
    result = module.verify_chain(path)
    assert result["status"] == "MISSING"
    assert result["gate_pass"] is False
    assert not path.parent.exists()


def test_verification_is_redacted_and_byte_bound(tmp_path):
    path = tmp_path / "chain.jsonl"
    module.AuditChain(path).append("private_event", {"private_name": "DO_NOT_EMIT"})
    before = path.read_bytes()
    result = module.verify_chain(path)
    assert result["gate_pass"] is True
    assert result["event_count"] == 1
    assert result["source_sha256"] == hashlib.sha256(before).hexdigest()
    assert "DO_NOT_EMIT" not in json.dumps(result)
    assert "private_event" not in json.dumps(result)
    assert result["execution_authorized"] is False
    assert path.read_bytes() == before
    assert not Path(str(path) + ".append.lock").exists()


@pytest.mark.parametrize("change", ["duplicate", "nested_duplicate", "hash", "link", "shape", "nonfinite"],
                         ids=str)
def test_damaged_history_is_rejected_even_with_valid_tail(tmp_path, change):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("one", {"x": 1})
    writer.append("two", {})
    lines = path.read_bytes().splitlines(keepends=True)
    if change == "duplicate":
        lines[0] = lines[0].replace(b'"event_type":', b'"event_type":"one","event_type":')
    elif change == "nested_duplicate":
        lines[0] = lines[0].replace(b'"x":1', b'"x":1,"x":1')
    elif change == "nonfinite":
        lines[0] = lines[0].replace(b'"x":1', b'"x":1e999')
    else:
        row = json.loads(lines[0])
        if change == "hash":
            row["event_hash"] = "0" * 64
        elif change == "link":
            row["prev_hash"] = "0" * 64
        else:
            row["extra"] = "DO_NOT_EMIT"
        lines[0] = (json.dumps(row) + "\n").encode()
    path.write_bytes(b"".join(lines))
    before = path.read_bytes()
    result = module.verify_chain(path)
    assert result["gate_pass"] is False
    assert result["status"] == "BLOCKED"
    assert result["source_sha256"] is None
    assert "DO_NOT_EMIT" not in json.dumps(result)
    with pytest.raises(module.AuditChainError):
        writer.append("three", {})
    assert path.read_bytes() == before


@pytest.mark.parametrize("limit", ["MAX_CHAIN_BYTES", "MAX_EVENT_BYTES"])
def test_history_limits_are_enforced_before_appending(tmp_path, monkeypatch, limit):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("one", {})
    before = path.read_bytes()
    monkeypatch.setattr(module, limit, 100)
    assert module.verify_chain(path)["gate_pass"] is False
    with pytest.raises(module.AuditChainError):
        writer.append("two", {})
    assert path.read_bytes() == before


def test_oversized_new_event_does_not_create_chain(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    monkeypatch.setattr(module, "MAX_EVENT_BYTES", 256)
    with pytest.raises(module.AuditChainError):
        writer.append("event", {"x": "a" * 300})
    assert not path.exists()


def test_empty_history_is_not_evidence_but_accepts_first_event(tmp_path):
    path = tmp_path / "chain.jsonl"
    path.touch()
    assert module.verify_chain(path)["status"] == "EMPTY"
    assert module.verify_chain(path)["gate_pass"] is False
    module.AuditChain(path).append("event", {})
    assert_chain(path, 1)


def test_read_denial_never_becomes_genesis(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("event", {})
    before = path.read_bytes()
    original = Path.open
    def denied(self, *args, **kwargs):
        if self == path:
            raise PermissionError("DO_NOT_EMIT")
        return original(self, *args, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "open", denied)
        result = module.verify_chain(path)
        assert result["errors"] == ["chain_read_failed"]
        assert "DO_NOT_EMIT" not in json.dumps(result)
        with pytest.raises(module.AuditChainError, match="chain_append_failed"):
            writer.append("second", {})
    assert path.read_bytes() == before


def test_short_writes_are_completed(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    original = os.write
    target = []
    def short_write(fd, data):
        if data.startswith(b'{"event_hash":'):
            target.append(fd)
        return original(fd, data[:17] if fd in target else data)
    monkeypatch.setattr(module.os, "write", short_write)
    writer.append("event", {"x": 1})
    assert target
    assert_chain(path, 1)


def test_partial_write_is_preserved_and_blocks_next_append(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    writer.append("before", {})
    original_bytes = path.read_bytes()
    original = os.write
    def interrupted(fd, data):
        if data.startswith(b'{"event_hash":'):
            original(fd, data[:30])
            raise OSError("DO_NOT_EMIT")
        return original(fd, data)
    with monkeypatch.context() as scoped:
        scoped.setattr(module.os, "write", interrupted)
        with pytest.raises(module.AuditAppendUncertainError, match="chain_append_outcome_uncertain"):
            writer.append("interrupted", {})
    after = path.read_bytes()
    assert after.startswith(original_bytes)
    assert len(after) > len(original_bytes)
    assert module.verify_chain(path)["errors"] == ["chain_incomplete_last_line"]
    with pytest.raises(module.AuditChainError):
        writer.append("must_not_follow", {})
    assert path.read_bytes() == after


def test_sync_failure_is_an_uncertain_result_not_success(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    original = os.fsync
    def failed(fd):
        if path.exists() and os.fstat(fd).st_ino == path.stat().st_ino:
            raise OSError("DO_NOT_EMIT")
        return original(fd)
    with monkeypatch.context() as scoped:
        scoped.setattr(module.os, "fsync", failed)
        with pytest.raises(module.AuditAppendUncertainError):
            writer.append("uncertain", {})
    # A complete row may exist despite fsync failure: do not automatically retry.
    assert_chain(path, 1)


def test_stale_lock_requires_review_and_is_not_reclaimed(tmp_path, monkeypatch):
    path = tmp_path / "chain.jsonl"
    writer = module.AuditChain(path)
    lock = Path(str(path) + ".append.lock")
    raw = '{"pid":99999999,"hostname":"old-owner","created_unix_ns":1}'
    lock.write_text(raw, encoding="ascii")
    monkeypatch.setattr(module, "LOCK_TIMEOUT_SECONDS", 0.02)
    with pytest.raises(module.AuditChainError, match="chain_lock_unavailable"):
        writer.append("event", {})
    assert lock.read_text() == raw
    assert not path.exists()


def test_hardlink_alias_is_rejected(tmp_path):
    path = tmp_path / "chain.jsonl"
    module.AuditChain(path).append("event", {})
    alias = tmp_path / "alias.jsonl"
    try:
        os.link(path, alias)
    except OSError:
        pytest.skip("hard links unavailable on fixture filesystem")
    with pytest.raises(module.AuditChainError, match="chain_regular_unaliased_file_required"):
        module.AuditChain(alias)
    assert module.verify_chain(path)["gate_pass"] is False


def test_three_processes_append_without_forks(tmp_path):
    path = tmp_path / "chain.jsonl"
    worker = (
        "import sys; from pathlib import Path; "
        "sys.path.insert(0,sys.argv[1]); from execution.audit_chain import AuditChain; "
        "a=AuditChain(Path(sys.argv[2])); "
        "[a.append('fixture',{'worker':sys.argv[3],'n':n}) for n in range(12)]"
    )
    env = {key: value for key, value in os.environ.items() if key.upper() in {
        "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "COMSPEC", "SYSTEMDRIVE"
    }}
    workers = []
    try:
        for number in range(3):
            workers.append(subprocess.Popen(
                [sys.executable, "-c", worker, str(ROOT / "code"), str(path), str(number)],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ))
        for process in workers:
            stdout, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, stderr.decode(errors="replace")
            assert not stdout
    finally:
        for process in workers:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
    rows = assert_chain(path, 36)
    assert len({(row["payload"]["worker"], row["payload"]["n"]) for row in rows}) == 36
    assert not Path(str(path) + ".append.lock").exists()
