import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "execution" / "operator_queue_lifecycle.py"


def load_module():
    spec = importlib.util.spec_from_file_location("operator_queue_lifecycle_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_disabled_queue_archives_stale_snapshot_once_and_empties_active_queue(tmp_path):
    module = load_module()
    queue = tmp_path / "live_operator_approval_queue.json"
    archive = tmp_path / "live_operator_approval_queue_archive.jsonl"
    write_json(
        queue,
        {
            "generated_utc": "2026-06-05T16:03:36Z",
            "schema": "luma_live_operator_queue_v1",
            "queue_count": 2,
            "tickets": [
                {
                    "ticket_id": "ticket-1",
                    "timestamp_utc": "2026-06-05T16:03:36Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                },
                {
                    "ticket_id": "ticket-2",
                    "timestamp_utc": "2026-06-05T16:03:36Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                },
            ],
        },
    )
    observed = datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc)

    first = module.reconcile_existing_queue(
        queue,
        archive,
        queue_enabled=False,
        ttl_seconds=900,
        observed_utc=observed,
    )
    current = json.loads(queue.read_text(encoding="utf-8"))
    events = read_jsonl(archive)

    assert first["classification"] == "DISABLED"
    assert first["expired_ticket_count"] == 2
    assert first["execution_authorized"] is False
    assert current["schema"] == "luma_live_operator_queue_v2"
    assert current["queue_enabled"] is False
    assert current["queue_status"] == "DISABLED"
    assert current["queue_count"] == 0
    assert current["tickets"] == []
    assert current["last_reconciliation"]["execution_authorized"] is False
    assert len(events) == 1
    assert events[0]["snapshot"]["queue_count"] == 2
    assert module.verify_archive(archive)["chain_valid"] is True

    second = module.reconcile_existing_queue(
        queue,
        archive,
        queue_enabled=False,
        ttl_seconds=900,
        observed_utc=observed,
    )
    assert second["archive"]["archive_appended"] is False
    assert second["changed"] is False
    assert len(read_jsonl(archive)) == 1
    repeated = json.loads(queue.read_text(encoding="utf-8"))
    assert repeated["last_reconciliation"]["archive_event_id"] == events[0]["event_id"]


def test_enabled_queue_retains_only_unexpired_well_formed_pending_tickets(tmp_path):
    module = load_module()
    queue = tmp_path / "queue.json"
    archive = tmp_path / "archive.jsonl"
    write_json(
        queue,
        {
            "generated_utc": "2026-08-19T17:50:00Z",
            "queue_count": 4,
            "tickets": [
                {
                    "ticket_id": "fresh",
                    "timestamp_utc": "2026-08-19T17:50:00Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                },
                {
                    "ticket_id": "stale",
                    "timestamp_utc": "2026-08-19T16:00:00Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                },
                {"ticket_id": "malformed", "decision_state": "PENDING_OPERATOR_REVIEW"},
                {"ticket_id": "resolved", "decision_state": "REJECTED"},
            ],
        },
    )

    receipt = module.reconcile_existing_queue(
        queue,
        archive,
        queue_enabled=True,
        ttl_seconds=900,
        observed_utc=datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc),
    )
    current = json.loads(queue.read_text(encoding="utf-8"))

    assert receipt["classification"] == "ACTIVE"
    assert receipt["expired_ticket_count"] == 1
    assert receipt["malformed_ticket_count"] == 1
    assert receipt["resolved_ticket_count"] == 1
    assert current["queue_count"] == 1
    assert current["tickets"][0]["ticket_id"] == "fresh"
    assert current["tickets"][0]["expires_utc"] == "2026-08-19T18:05:00Z"
    assert module.verify_archive(archive)["chain_valid"] is True


def test_archive_verifier_detects_tampering(tmp_path):
    module = load_module()
    queue = tmp_path / "queue.json"
    archive = tmp_path / "archive.jsonl"
    write_json(
        queue,
        {
            "generated_utc": "2026-06-05T16:03:36Z",
            "queue_count": 1,
            "tickets": [
                {
                    "ticket_id": "ticket-1",
                    "timestamp_utc": "2026-06-05T16:03:36Z",
                    "decision_state": "PENDING_OPERATOR_REVIEW",
                }
            ],
        },
    )
    module.reconcile_existing_queue(
        queue,
        archive,
        queue_enabled=False,
        observed_utc=datetime(2026, 8, 19, 18, 0, tzinfo=timezone.utc),
    )
    rows = read_jsonl(archive)
    rows[0]["snapshot"]["queue_count"] = 999
    archive.write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")

    verification = module.verify_archive(archive)

    assert verification["chain_valid"] is False
    assert verification["invalid_rows"] == 1
    assert "snapshot hash mismatch" in verification["errors"][0]
