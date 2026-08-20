from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "code" / "ops" / "WATCH_PUBLIC_PORTAL_CLAIM_SAFETY.py"
SPEC = importlib.util.spec_from_file_location("portal_claim_safety_watchdog", MODULE_PATH)
assert SPEC and SPEC.loader
watchdog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(watchdog)


def test_stale_or_incomplete_portal_requires_repair() -> None:
    assert watchdog.portal_needs_repair("Reviewer-Safe Winner State")
    assert watchdog.portal_needs_repair("No Current Performance Champion")


def test_current_claim_safe_portal_does_not_require_repair() -> None:
    text = "\n".join(watchdog.REQUIRED_MARKERS)
    assert not watchdog.portal_needs_repair(text)


def test_rolling_claim_requires_explicit_paper_only_authority() -> None:
    assert watchdog.rolling_claim_needs_repair({"live_now": True})
    assert watchdog.rolling_claim_needs_repair(
        {
            "live_now": False,
            "live_orders_enabled": False,
            "claim_status": "PAPER_ONLY",
            "execution_mode": "unknown",
        }
    )
    assert not watchdog.rolling_claim_needs_repair(
        {
            "live_now": False,
            "live_orders_enabled": False,
            "claim_status": "PAPER_ONLY",
            "execution_mode": "paper",
        }
    )


def test_repair_cycle_repairs_both_claim_surfaces_without_authorizing_execution(
    tmp_path, monkeypatch
) -> None:
    portal = tmp_path / "dashboard_portal.html"
    rolling = tmp_path / "rolling_performance.json"
    status = tmp_path / "watchdog.json"
    portal.write_text("Reviewer-Safe Winner State", encoding="utf-8")
    rolling.write_text(json.dumps({"live_now": True}), encoding="utf-8")
    monkeypatch.setattr(watchdog, "PORTAL_PATH", portal)
    monkeypatch.setattr(watchdog, "ROLLING_PERFORMANCE_PATH", rolling)

    def repair_portal() -> None:
        portal.write_text("\n".join(watchdog.REQUIRED_MARKERS), encoding="utf-8")

    monkeypatch.setattr(watchdog, "repair_rolling_claim", lambda: {
        "live_now": False,
        "live_orders_enabled": False,
        "claim_status": "PAPER_ONLY",
        "execution_mode": "paper",
    })
    monkeypatch.setattr(watchdog.importlib, "reload", lambda module: module)

    class PortalModule:
        @staticmethod
        def main() -> None:
            repair_portal()

    monkeypatch.setitem(__import__("sys").modules, "BUILD_DASHBOARD_PORTAL", PortalModule)

    def persist_rolling() -> dict[str, object]:
        result = {
            "live_now": False,
            "live_orders_enabled": False,
            "claim_status": "PAPER_ONLY",
            "execution_mode": "paper",
        }
        rolling.write_text(json.dumps(result), encoding="utf-8")
        return result

    monkeypatch.setattr(watchdog, "repair_rolling_claim", persist_rolling)

    repaired = watchdog.repair_if_needed(status)
    receipt = json.loads(status.read_text(encoding="utf-8"))

    assert repaired is True
    assert receipt["claim_safe"] is True
    assert receipt["portal_claim_safe"] is True
    assert receipt["rolling_claim_safe"] is True
    assert receipt["execution_authorized"] is False
    assert receipt["cycle_count"] == 1
    assert receipt["portal_repair_count"] == 1
    assert receipt["rolling_repair_count"] == 1

    watchdog.repair_if_needed(status)
    receipt = json.loads(status.read_text(encoding="utf-8"))
    assert receipt["cycle_count"] == 2
    assert receipt["portal_repair_count"] == 1
    assert receipt["rolling_repair_count"] == 1


def test_singleton_lock_reclaims_stale_owner_and_rejects_live_owner(tmp_path, monkeypatch) -> None:
    lock = tmp_path / "watchdog.lock"
    lock.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")
    monkeypatch.setattr(watchdog, "process_is_running", lambda pid: pid == 42)

    watchdog.acquire_lock(lock)
    payload = json.loads(lock.read_text(encoding="utf-8"))
    assert payload["pid"] > 0
    lock.write_text(json.dumps({"pid": 42}), encoding="utf-8")

    assert watchdog.acquire_lock(lock, exit_if_active=True) is False

    try:
        watchdog.acquire_lock(lock)
    except RuntimeError as exc:
        assert "already active" in str(exc)
    else:
        raise AssertionError("live lock owner was not rejected")


def test_legacy_writer_status_marks_pre_revision_worker_for_restart(tmp_path, monkeypatch) -> None:
    source = tmp_path / "dashboard_unified_refresh.py"
    lock = tmp_path / "dashboard.loop.lock"
    source.write_text("CURRENT = True\n", encoding="utf-8")
    lock.write_text(
        json.dumps({"pid": 42, "created_utc": "2026-01-01T00:00:00Z"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(watchdog, "DASHBOARD_REFRESH_SOURCE", source)
    monkeypatch.setattr(watchdog, "DASHBOARD_REFRESH_LOCK", lock)
    monkeypatch.setattr(watchdog, "process_is_running", lambda pid: pid == 42)

    status = watchdog.legacy_writer_status()

    assert status["process_running"] is True
    assert status["restart_required"] is True
