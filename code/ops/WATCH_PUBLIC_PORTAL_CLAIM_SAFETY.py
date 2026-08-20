"""Repair stale public claim artifacts left by an older refresh worker.

This is a temporary compatibility guard for a long-running dashboard worker
that imported older portal and rolling-performance builders before the
claim-safe implementations shipped.
Once that worker restarts, BUILD_ALL_PREMIUM_DASHBOARDS reloads the current
builder and this watcher is no longer needed.
"""

from __future__ import annotations

import argparse
import atexit
import importlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CODE = ROOT / "code"
PORTAL_PATH = ROOT / "dashboard" / "dashboard_portal.html"
ROLLING_PERFORMANCE_PATH = ROOT / "out" / "rolling_performance.json"
DASHBOARD_REFRESH_SOURCE = CODE / "dashboard_unified_refresh.py"
DASHBOARD_REFRESH_LOCK = ROOT / "out" / "dashboard_unified_refresh.loop.lock"
DEFAULT_STATUS_PATH = ROOT / "out" / "runtime" / "public_portal_claim_safety_watchdog.json"
LOCK_PATH = ROOT / "out" / "runtime" / "public_portal_claim_safety_watchdog.lock"

STALE_MARKERS = (
    "Reviewer-Safe Winner State",
    "Current strongest family",
)
REQUIRED_MARKERS = (
    "No Current Performance Champion",
    "No performance, savings, field-validation, or autonomous-execution claim is authorized.",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_utc(value: object) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def portal_needs_repair(text: str) -> bool:
    return any(marker in text for marker in STALE_MARKERS) or not all(
        marker in text for marker in REQUIRED_MARKERS
    )


def load_object(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def rolling_claim_needs_repair(payload: dict[str, object]) -> bool:
    return not (
        payload.get("live_now") is False
        and payload.get("live_orders_enabled") is False
        and str(payload.get("claim_status") or "").upper() == "PAPER_ONLY"
        and str(payload.get("execution_mode") or "").lower() == "paper"
    )


def repair_rolling_claim() -> dict[str, object]:
    if str(CODE) not in sys.path:
        sys.path.insert(0, str(CODE))
    import dashboard_unified_refresh as dashboard

    importlib.reload(dashboard)
    result = dashboard.build_paper_metrics()
    if rolling_claim_needs_repair(result):
        raise RuntimeError("current rolling-performance builder did not preserve the paper-only boundary")
    return result


def write_status(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def process_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return ctypes.get_last_error() == 5
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def legacy_writer_status() -> dict[str, object]:
    payload = load_object(DASHBOARD_REFRESH_LOCK)
    owner_pid = int(payload.get("pid") or 0)
    created_utc = str(payload.get("created_utc") or "")
    source_modified_utc = ""
    if DASHBOARD_REFRESH_SOURCE.exists():
        source_modified_utc = datetime.fromtimestamp(
            DASHBOARD_REFRESH_SOURCE.stat().st_mtime,
            tz=timezone.utc,
        ).isoformat().replace("+00:00", "Z")
    process_running = process_is_running(owner_pid)
    created = parse_utc(created_utc)
    source_modified = parse_utc(source_modified_utc)
    return {
        "lock_present": DASHBOARD_REFRESH_LOCK.exists(),
        "process_id": owner_pid or None,
        "process_running": process_running,
        "process_created_utc": created_utc or None,
        "current_source_modified_utc": source_modified_utc or None,
        "restart_required": bool(
            process_running
            and created is not None
            and source_modified is not None
            and created < source_modified
        ),
    }


def acquire_lock(path: Path = LOCK_PATH, *, exit_if_active: bool = False) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        existing = load_object(path)
        owner_pid = int(existing.get("pid") or 0)
        if process_is_running(owner_pid):
            if exit_if_active:
                return False
            raise RuntimeError(f"claim-safety watchdog already active as PID {owner_pid}")
        path.unlink(missing_ok=True)
    descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        payload = json.dumps({"pid": os.getpid(), "created_utc": utc_now()}).encode("ascii")
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)
    atexit.register(lambda: path.unlink(missing_ok=True))
    return True


def repair_if_needed(status_path: Path) -> bool:
    previous_status = load_object(status_path)
    text = PORTAL_PATH.read_text(encoding="utf-8") if PORTAL_PATH.exists() else ""
    portal_repaired = False
    rolling_repaired = False
    errors: list[str] = []

    if portal_needs_repair(text):
        try:
            if str(CODE) not in sys.path:
                sys.path.insert(0, str(CODE))
            import BUILD_DASHBOARD_PORTAL as portal

            importlib.reload(portal)
            portal.main()
            repaired_text = PORTAL_PATH.read_text(encoding="utf-8")
            if portal_needs_repair(repaired_text):
                raise RuntimeError("current portal builder did not produce a claim-safe surface")
            portal_repaired = True
        except Exception as exc:  # keep the guard alive through transient write races
            errors.append(f"portal: {type(exc).__name__}: {exc}")

    rolling = load_object(ROLLING_PERFORMANCE_PATH)
    if rolling_claim_needs_repair(rolling):
        try:
            rolling = repair_rolling_claim()
            rolling_repaired = True
        except Exception as exc:  # keep guarding through transient write races
            errors.append(f"rolling_performance: {type(exc).__name__}: {exc}")

    portal_safe = (
        PORTAL_PATH.exists()
        and not portal_needs_repair(PORTAL_PATH.read_text(encoding="utf-8"))
    )
    rolling_safe = not rolling_claim_needs_repair(load_object(ROLLING_PERFORMANCE_PATH))
    checked_utc = utc_now()
    cycle_count = int(previous_status.get("cycle_count") or 0) + 1
    portal_repair_count = int(previous_status.get("portal_repair_count") or 0) + int(portal_repaired)
    rolling_repair_count = int(previous_status.get("rolling_repair_count") or 0) + int(rolling_repaired)

    write_status(
        status_path,
        {
            "checked_utc": checked_utc,
            "process_id": os.getpid(),
            "portal_path": str(PORTAL_PATH),
            "rolling_performance_path": str(ROLLING_PERFORMANCE_PATH),
            "portal_repaired": portal_repaired,
            "rolling_repaired": rolling_repaired,
            "cycle_count": cycle_count,
            "portal_repair_count": portal_repair_count,
            "rolling_repair_count": rolling_repair_count,
            "last_portal_repair_utc": (
                checked_utc if portal_repaired else previous_status.get("last_portal_repair_utc")
            ),
            "last_rolling_repair_utc": (
                checked_utc if rolling_repaired else previous_status.get("last_rolling_repair_utc")
            ),
            "legacy_writer": legacy_writer_status(),
            "portal_claim_safe": portal_safe,
            "rolling_claim_safe": rolling_safe,
            "claim_safe": not errors and portal_safe and rolling_safe,
            "errors": errors,
            "temporary_guard": True,
            "execution_authorized": False,
            "claim_boundary": (
                "The watchdog repairs local claim artifacts only. It does not submit orders, "
                "prove alpha or profitability, or authorize live execution."
            ),
            "retirement_condition": (
                "Restart the SYSTEM dashboard_unified_refresh --loop worker so it imports "
                "the current BUILD_ALL_PREMIUM_DASHBOARDS module."
            ),
        },
    )
    return portal_repaired or rolling_repaired


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval-seconds", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--status-path", type=Path, default=DEFAULT_STATUS_PATH)
    parser.add_argument("--exit-if-active", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not acquire_lock(exit_if_active=args.exit_if_active):
        print(json.dumps({"status": "ALREADY_ACTIVE", "execution_authorized": False}))
        return 0
    while True:
        repair_if_needed(args.status_path)
        if args.once:
            return 0
        time.sleep(max(args.interval_seconds, 0.25))


if __name__ == "__main__":
    raise SystemExit(main())
