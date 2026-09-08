from __future__ import annotations

import json
import subprocess
import sys
from email.message import EmailMessage
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "code"))
import email_resume_dispatcher as dispatcher  # noqa: E402


def forbidden(*args, **kwargs):
    raise AssertionError("external or private-credential path was reached")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatcher, "ROOT", tmp_path)
    for name in ("OUT_EMAIL", "OUT_OPS"):
        monkeypatch.setattr(dispatcher, name, tmp_path / name)
    for name in (
        "EMAIL_QUEUE_PATH", "PUBLIC_TRUTH_PATH", "RESUME_MD_PATH", "RESUME_PDF_PATH",
        "STATE_PATH", "LATEST_PATH", "QUEUE_PATH", "LEDGER_PATH", "LATEST_MD_PATH",
        "MANIFEST_LATEST",
    ):
        monkeypatch.setattr(dispatcher, name, tmp_path / name)
    monkeypatch.setattr(dispatcher, "load_smtp_config", forbidden)
    monkeypatch.setattr(dispatcher, "hydrate_known_env", forbidden)
    monkeypatch.setattr(dispatcher, "load_env_file", forbidden)
    monkeypatch.setenv("LUMA_SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setenv("LUMA_USE_OUTLOOK_COM", "true")
    monkeypatch.setenv("LUMA_HUMAN_UNLOCK_TOKEN", "synthetic-not-authorization")
    return tmp_path


@pytest.mark.parametrize("value", [False, None, 0, 1, "true"])
def test_live_cycle_fails_before_reading_or_writing(isolated, monkeypatch, value):
    monkeypatch.setattr(dispatcher, "read_json", forbidden)
    with pytest.raises(RuntimeError, match="legacy_resume_delivery_disabled"):
        dispatcher.run_cycle(min_fit_score=0, limit=1, dry_run=value)
    assert not list(isolated.iterdir())


def test_direct_smtp_transport_is_disabled(isolated):
    with pytest.raises(RuntimeError, match="legacy_resume_delivery_disabled"):
        dispatcher.smtp_send(EmailMessage(), {"host": "smtp.example.invalid"})


def test_direct_outlook_transport_is_disabled(isolated):
    with pytest.raises(RuntimeError, match="legacy_resume_delivery_disabled"):
        dispatcher.outlook_send(recipient="test@example.invalid", subject="test", body="test")


def test_candidate_has_no_legacy_attachments_or_valuation_claims(isolated):
    dispatcher.RESUME_MD_PATH.write_text("unverified legacy resume", encoding="utf-8")
    dispatcher.RESUME_PDF_PATH.write_bytes(b"unverified legacy pdf")
    msg = dispatcher.make_message(
        sender="candidate@example.invalid", recipient="review@example.invalid",
        row={"opportunity_type": "job"}, profile={"company": {}, "pi": {}},
        truth={"master_valuation_proxy_usd": 52330000000, "status": "PRODUCTION"},
    )
    assert list(msg.iter_attachments()) == []
    body = msg.get_content()
    assert "NOT APPROVED FOR DELIVERY" in body
    assert "52,330,000,000" not in body
    assert "Current production truth" not in body
    assert "Attachments: none" in body


def test_dry_run_preserves_sent_ids_and_never_loads_transport(isolated, monkeypatch):
    dispatcher.EMAIL_QUEUE_PATH.write_text(json.dumps([
        {"id": "already-sent", "from": "old@example.invalid", "fit_score": 1},
        {"id": "new", "from": "new@example.invalid", "fit_score": 1},
    ]), encoding="utf-8")
    dispatcher.STATE_PATH.write_text(json.dumps({"sent_ids": ["already-sent"]}), encoding="utf-8")
    monkeypatch.setattr(dispatcher, "smtp_send", forbidden)
    monkeypatch.setattr(dispatcher, "outlook_send", forbidden)
    summary = dispatcher.run_cycle(min_fit_score=0.5, limit=10, dry_run=True)
    assert summary["sent_count"] == 0
    assert summary["dry_run_count"] == 1
    assert summary["smtp_configured"] is False
    assert summary["outlook_com_enabled"] is False
    state = json.loads(dispatcher.STATE_PATH.read_text(encoding="utf-8"))
    assert state["sent_ids"] == ["already-sent"]
    assert summary["events"][0]["action"] == "dry_run"


@pytest.mark.parametrize("arguments", [[], ["--once"]])
def test_cli_rejects_default_live_mode_without_entering_loop(tmp_path, arguments):
    result = subprocess.run(
        [sys.executable, str(ROOT / "code" / "email_resume_dispatcher.py"), *arguments],
        cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 2
    assert "legacy_resume_delivery_disabled" in result.stderr
    assert not list(tmp_path.iterdir())
