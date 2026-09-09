from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "BUILD_PAPER_LEDGER_RECONCILIATION.py"


def load_module():
    spec = importlib.util.spec_from_file_location("paper_ledger_reconciliation", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def seed_canonical_review(module, root):
    module.ROOT = root
    source, canonical = root / "raw.jsonl", root / "canonical.jsonl"
    write_jsonl(source, [{"event_type": "alpaca_fill", "fill_id": "private-fill", "qty": "1"},
                        {"event_type": "account_snapshot"}])
    record = module.reconcile_ledger(source, canonical)
    assert record["status"] == "PASS"
    return source, canonical, record


def test_canonical_review_is_read_only_and_redacted(tmp_path):
    module = load_module()
    source, canonical, record = seed_canonical_review(module, tmp_path)
    original = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)

    assert result["gate_pass"] is True
    assert result["row_count"] == 2
    assert result["fill_count"] == result["unique_fill_count"] == 1
    assert result["consumed_sha256"] == record["canonical_sha256"]
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == original
    assert "private-fill" not in json.dumps(result)
    assert result["execution_authorized"] is False
    assert result["provider_authenticity_verified"] is False
    assert result["completed_round_trips_verified"] is False


@pytest.mark.parametrize("line", [
    b'{bad}\n', b'[]\n', b'{"price":NaN}\n', b'{"price":1e999}\n',
    b'{"price":1e-999}\n', b'{"price":1.00000000000000001}\n',
    b'{"fill_id":"private-a","fill_id":"private-b"}\n',
    b'{"fill_id":true}\n', b'{"event_type":"fill"}\n',
    b'{"note":"\xff"}\n',
])
def test_invalid_canonical_cannot_be_accepted_by_rehashing_it(tmp_path, line):
    module = load_module()
    _, canonical, record = seed_canonical_review(module, tmp_path)
    canonical.write_bytes(line)
    record["canonical_sha256"] = module.sha256_file(canonical)
    record["canonical_bytes"] = len(line)
    record["canonical_total_rows"] = 1

    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)

    assert result["gate_pass"] is False
    assert result["invalid_row_count"] or result["missing_fill_id_count"]
    assert canonical.read_bytes() == line
    assert "private-a" not in json.dumps(result)


def test_duplicate_canonical_fill_is_rejected_even_with_matching_hash_and_counts(tmp_path):
    module = load_module()
    _, canonical, record = seed_canonical_review(module, tmp_path)
    fill = {"event_type": "alpaca_fill", "fill_id": "private-fill"}
    write_jsonl(canonical, [fill, fill])
    record.update(canonical_sha256=module.sha256_file(canonical), canonical_bytes=canonical.stat().st_size,
                  canonical_total_rows=2, canonical_fill_rows=2, canonical_unique_fill_ids=1)

    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)

    assert result["gate_pass"] is False
    assert result["duplicate_fill_count"] == 1
    assert "private-fill" not in json.dumps(result)


@pytest.mark.parametrize("field", ["canonical_bytes", "canonical_total_rows", "canonical_fill_rows", "canonical_unique_fill_ids"])
def test_canonical_count_types_are_not_coerced(tmp_path, field):
    module = load_module()
    _, canonical, record = seed_canonical_review(module, tmp_path)
    record[field] = str(record[field])

    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)

    assert result["gate_pass"] is False
    assert field + "_mismatch" in result["errors"]


def test_canonical_review_rejects_missing_input_without_creating_it(tmp_path):
    module = load_module()
    result = module.verify_canonical_ledger(tmp_path / "missing.jsonl", {}, root=tmp_path)
    assert result["gate_pass"] is False
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("limit", ["MAX_CANONICAL_REVIEW_BYTES", "MAX_CANONICAL_ROW_BYTES"])
def test_canonical_review_is_byte_bounded(monkeypatch, tmp_path, limit):
    module = load_module()
    _, canonical, record = seed_canonical_review(module, tmp_path)
    monkeypatch.setattr(module, limit, 1)
    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)
    assert result["gate_pass"] is False
    assert "canonical_byte_limit" in result["errors"]


def test_canonical_final_hash_must_match_consumed_bytes(monkeypatch, tmp_path):
    module = load_module()
    _, canonical, record = seed_canonical_review(module, tmp_path)
    monkeypatch.setattr(module, "sha256_file", lambda _: "0" * 64)
    result = module.verify_canonical_ledger(canonical, record, root=tmp_path)
    assert result["gate_pass"] is False
    assert "canonical_changed_during_review" in result["errors"]


def test_reconciliation_keeps_raw_and_builds_unique_canonical_views(monkeypatch, tmp_path):
    module = load_module()
    raw_a = tmp_path / "raw_a.jsonl"
    raw_b = tmp_path / "raw_b.jsonl"
    canonical_a = tmp_path / "canonical_a.jsonl"
    canonical_b = tmp_path / "canonical_b.jsonl"
    receipt = tmp_path / "receipt.json"
    fill = {
        "timestamp": "2026-08-19T10:00:00+00:00",
        "event_type": "alpaca_fill",
        "fill_id": "private-fill-id",
    }
    snapshot = {
        "timestamp": "2026-08-19T10:01:00+00:00",
        "event_type": "account_snapshot",
        "trade_count": 1,
    }
    write_jsonl(raw_a, [fill, fill])
    write_jsonl(raw_b, [fill, fill, snapshot])
    raw_a_before = raw_a.read_bytes()
    raw_b_before = raw_b.read_bytes()

    monkeypatch.setattr(module, "PAPER_LEDGER", raw_a)
    monkeypatch.setattr(module, "REAL_API_LEDGER", raw_b)
    monkeypatch.setattr(module, "PAPER_CANONICAL", canonical_a)
    monkeypatch.setattr(module, "REAL_API_CANONICAL", canonical_b)
    monkeypatch.setattr(module, "RECEIPT_FILE", receipt)

    result = module.build_reconciliation()

    assert result["status"] == "PASS"
    assert raw_a.read_bytes() == raw_a_before
    assert raw_b.read_bytes() == raw_b_before
    assert len(canonical_a.read_text(encoding="utf-8").splitlines()) == 1
    assert len(canonical_b.read_text(encoding="utf-8").splitlines()) == 2
    assert result["ledgers"]["paper_ledger"]["source_duplicate_fill_rows"] == 1
    assert result["ledgers"]["real_api_ledger"]["canonical_duplicate_fill_rows"] == 0
    assert "private-fill-id" not in receipt.read_text(encoding="utf-8")


def test_reconciliation_fails_closed_on_missing_fill_id(monkeypatch, tmp_path):
    module = load_module()
    raw_a = tmp_path / "raw_a.jsonl"
    raw_b = tmp_path / "raw_b.jsonl"
    write_jsonl(raw_a, [{"event_type": "alpaca_fill"}])
    write_jsonl(raw_b, [{"event_type": "alpaca_fill"}])
    monkeypatch.setattr(module, "PAPER_LEDGER", raw_a)
    monkeypatch.setattr(module, "REAL_API_LEDGER", raw_b)
    monkeypatch.setattr(module, "PAPER_CANONICAL", tmp_path / "canonical_a.jsonl")
    monkeypatch.setattr(module, "REAL_API_CANONICAL", tmp_path / "canonical_b.jsonl")
    monkeypatch.setattr(module, "RECEIPT_FILE", tmp_path / "receipt.json")

    result = module.build_reconciliation()

    assert result["status"] == "FAIL"
    assert result["ledgers"]["paper_ledger"]["source_missing_fill_id_rows"] == 1


@pytest.mark.parametrize("change", [
    {"qty": "2"}, {"price": "101"}, {"fee": "0.02"}, {"side": "sell"},
    {"timestamp": "2026-09-03T12:01:00Z"}, {"account_scope": "different"},
])
def test_conflicting_fill_repetition_is_not_silently_discarded(tmp_path, change):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    fill = {"event_type": "alpaca_fill", "fill_id": "private-id", "qty": "1",
            "price": "100", "fee": "0.01", "side": "buy", "timestamp": "2026-09-03T12:00:00Z"}
    write_jsonl(source, [fill, {**fill, **change}])
    target.write_bytes(b'previous complete canonical\n')
    original = source.read_bytes()
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "FAIL"
    assert result["source_conflicting_fill_rows"] == 1
    assert result["canonical_published"] is False
    assert target.read_bytes() == b'previous complete canonical\n'
    assert source.read_bytes() == original
    assert "private-id" not in json.dumps(result)
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize("line", [
    b'{broken}\n', b'{"event_type":"alpaca_fill"}\n',
    b'{"fill_id":"a","fill_id":"b"}\n', b'{"price":NaN}\n',
    b'{"price":Infinity}\n', b'{"event_type":"snapshot","note":"\xff"}\n',
    b'{"fill_id":42}\n', b'{"fill_id":true}\n', b'{"fill_id":[]}\n',
    b'{"fill_id":null}\n', b'{"fill_id":" a "}\n',
    b'{"price":1e999}\n', b'{"price":1e-999}\n',
    b'{"price":1.00000000000000001}\n', b'{"nested":{"qty":1,"qty":2}}\n',
])
def test_invalid_source_never_replaces_previous_canonical(tmp_path, line):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    source.write_bytes(line)
    target.write_bytes(b'last complete receipt\n')
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "FAIL"
    assert result["canonical_published"] is False
    assert not result["canonical_sha256"]
    assert target.read_bytes() == b'last complete receipt\n'
    assert source.read_bytes() == line


def test_exact_duplicate_ignores_only_json_member_order(tmp_path):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    source.write_text('{"fill_id":"a","qty":"1"}\n{"qty":"1","fill_id":"a"}\n', encoding="utf-8")
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "PASS"
    assert result["source_duplicate_fill_rows"] == 1
    assert result["source_conflicting_fill_rows"] == 0
    assert result["canonical_published"] is True
    assert len(target.read_text(encoding="utf-8").splitlines()) == 1


def test_raw_source_cannot_be_its_own_canonical_destination(tmp_path):
    module = load_module()
    source = tmp_path / "raw.jsonl"
    write_jsonl(source, [{"fill_id": "a"}, {"fill_id": "a"}])
    before = source.read_bytes()
    result = module.reconcile_ledger(source, source)
    assert result["status"] == "FAIL"
    assert result["reason"] == "source_canonical_alias"
    assert source.read_bytes() == before


def test_bytes_consumed_must_match_reported_source_digest(monkeypatch, tmp_path):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    write_jsonl(source, [{"fill_id": "a"}])
    target.write_bytes(b'previous\n')
    real_hash = module.sha256_file
    monkeypatch.setattr(module, "sha256_file", lambda path: "a" * 64 if path == source else real_hash(path))
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "FAIL"
    assert result["reason"] == "source_changed_during_reconciliation"
    assert target.read_bytes() == b'previous\n'


def test_hardlink_alias_preserves_raw_source(tmp_path):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    write_jsonl(source, [{"fill_id": "a"}, {"fill_id": "a"}])
    target.hardlink_to(source)
    original = source.read_bytes()
    result = module.reconcile_ledger(source, target)
    assert result["reason"] == "source_canonical_alias"
    assert source.read_bytes() == target.read_bytes() == original


def test_failed_replace_preserves_previous_view(monkeypatch, tmp_path):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    write_jsonl(source, [{"fill_id": "a"}])
    target.write_bytes(b"previous\n")
    def refuse(*args):
        raise PermissionError("private path must not leak")
    monkeypatch.setattr(module.os, "replace", refuse)
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "FAIL"
    assert result["reason"] == "reconciliation_io_failure"
    assert result["canonical_published"] is False
    assert target.read_bytes() == b"previous\n"
    assert "private path" not in json.dumps(result)
    assert not list(tmp_path.glob(".*.tmp"))


def test_source_open_error_returns_fail_closed_receipt(monkeypatch, tmp_path):
    module = load_module()
    source, target = tmp_path / "raw.jsonl", tmp_path / "canonical.jsonl"
    write_jsonl(source, [{"fill_id": "a"}])
    def refuse(path):
        raise PermissionError("private source")
    monkeypatch.setattr(module, "sha256_file", refuse)
    result = module.reconcile_ledger(source, target)
    assert result["status"] == "FAIL"
    assert result["reason"] == "reconciliation_io_failure"
    assert not target.exists()


def test_failed_rebuild_invalidates_old_pass_receipt(monkeypatch, tmp_path):
    module = load_module()
    monkeypatch.setattr(module, "PAPER_LEDGER", tmp_path / "paper.jsonl")
    monkeypatch.setattr(module, "REAL_API_LEDGER", tmp_path / "real.jsonl")
    monkeypatch.setattr(module, "PAPER_CANONICAL", tmp_path / "paper-canonical.jsonl")
    monkeypatch.setattr(module, "REAL_API_CANONICAL", tmp_path / "real-canonical.jsonl")
    monkeypatch.setattr(module, "RECEIPT_FILE", tmp_path / "receipt.json")
    write_jsonl(module.PAPER_LEDGER, [{"fill_id": "a", "qty": 1}])
    write_jsonl(module.REAL_API_LEDGER, [{"fill_id": "b"}])
    assert module.build_reconciliation()["status"] == "PASS"
    canonical = module.PAPER_CANONICAL.read_bytes()
    write_jsonl(module.PAPER_LEDGER, [{"fill_id": "a", "qty": 1}, {"fill_id": "a", "qty": 2}])
    result = module.build_reconciliation()
    assert result["status"] == "FAIL"
    assert json.loads(module.RECEIPT_FILE.read_text())["status"] == "FAIL"
    assert result["ledgers"]["paper_ledger"]["canonical_published"] is False
    assert module.PAPER_CANONICAL.read_bytes() == canonical
