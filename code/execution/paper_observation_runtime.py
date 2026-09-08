from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(os.environ.get("LUMA_STACK_ROOT") or Path(__file__).resolve().parents[2]).resolve()
RUNTIME_FILE = ROOT / "config" / "runtime_control.json"
EXECUTOR_FILE = ROOT / "code" / "execution" / "alpaca_paper_executor.py"
STATUS_FILE = ROOT / "out" / "execution" / "alpaca_paper_status.json"
HEARTBEAT_FILE = ROOT / "out" / "execution" / "paper_observation_runtime_heartbeat.json"
LOCK_FILE = ROOT / "out" / "execution" / "paper_observation_runtime.lock"
FAILURE_CODES = frozenset({"dns_resolution_error", "connection_error", "proxy_error", "tls_error",
                           "request_timeout", "http_error", "request_error", "internal_error"})


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_utc(value: Any) -> datetime | None:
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


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "enabled"}
    return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def validate_runtime_authority(runtime: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    mode = str(runtime.get("mode") or runtime.get("runtime_mode") or "").strip().lower()
    if mode != "paper":
        blockers.append("canonical_runtime_not_paper")
    for flag in ("allow_live_orders", "paper_enabled", "kill_switch"):
        if type(runtime.get(flag)) is not bool:
            blockers.append(f"runtime_flag_invalid:{flag}")
    if truthy(runtime.get("allow_live_orders")):
        blockers.append("allow_live_orders_true")
    if not truthy(runtime.get("paper_enabled")):
        blockers.append("paper_enabled_false")
    if not truthy(runtime.get("kill_switch")):
        blockers.append("kill_switch_not_engaged")
    return blockers


def validate_observation_status(status: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    if status.get("observation_only") is not True:
        blockers.append("status_observation_only_not_true")
    if status.get("observation_completed") is not True:
        blockers.append("observation_cycle_not_completed")
    reported_status = status.get("status")
    if status.get("error") or status.get("error_type") or status.get("failure_code") or (isinstance(reported_status, str) and reported_status in {
        "NETWORK_RETRY_WAIT", "ERROR_RETRY_WAIT", "BLOCKED", "FAILED", "ERROR"
    }):
        blockers.append("observation_child_reported_failure")
    if reported_status is not None and not isinstance(reported_status, str):
        blockers.append("status_state_invalid")
    if str(status.get("mode") or "").upper() != "ALPACA_PAPER":
        blockers.append("status_mode_not_alpaca_paper")
    if status.get("allow_live_orders") is not False:
        blockers.append("status_allow_live_orders_not_false")
    if status.get("paper_enabled") is not True:
        blockers.append("status_paper_enabled_not_true")
    if status.get("last_order_result") is not None:
        blockers.append("unexpected_order_result")
    order_results = status.get("last_order_results")
    if isinstance(order_results, list) and order_results:
        blockers.append("unexpected_order_results")
    elif order_results is not None and not isinstance(order_results, list):
        blockers.append("order_results_invalid")
    return blockers


def build_heartbeat(
    *,
    runtime: dict[str, Any],
    status: dict[str, Any],
    return_code: int,
    started_utc: datetime,
    finished_utc: datetime,
    status_path: Path,
) -> dict[str, Any]:
    authority_blockers = validate_runtime_authority(runtime)
    status_blockers = validate_observation_status(status)
    blockers = [*authority_blockers, *status_blockers]
    if return_code != 0:
        blockers.append(f"child_return_code_{return_code}")
    if not status_path.exists():
        blockers.append("status_file_missing")
    status_generated = parse_utc(status.get("generated_utc"))
    if status_generated is None or status_generated < started_utc - timedelta(seconds=2):
        blockers.append("status_not_generated_in_current_cycle")
    elif status_generated > finished_utc + timedelta(seconds=2):
        blockers.append("status_timestamp_in_future")
    failure_code = status.get("failure_code")
    safe_failure_code = failure_code if isinstance(failure_code, str) and failure_code in FAILURE_CODES else None
    if safe_failure_code is None and (failure_code or status.get("error") or status.get("error_type")):
        safe_failure_code = "unspecified_failure"
    passed = not blockers
    return {
        "generated_utc": iso_utc(finished_utc),
        "schema": "paper_observation_runtime_heartbeat_v1",
        "status": "PASS" if passed else "BLOCKED",
        "observation_only": True,
        "child_args": ["--no-orders"],
        "cycle_duration_sec": round(max((finished_utc - started_utc).total_seconds(), 0.0), 3),
        "child_return_code": int(return_code),
        "canonical_authority": {
            "mode": str(runtime.get("mode") or runtime.get("runtime_mode") or "").lower(),
            "paper_enabled": truthy(runtime.get("paper_enabled")),
            "allow_live_orders": truthy(runtime.get("allow_live_orders")),
            "kill_switch": truthy(runtime.get("kill_switch")),
        },
        "source_status": {
            "path": str(status_path),
            "sha256": sha256_file(status_path) if status_path.exists() else None,
            "generated_utc": status.get("generated_utc"),
            "mode": status.get("mode"),
            "failure_code": safe_failure_code,
        },
        "blockers": blockers,
        "order_submission_authorized": False,
        "execution_authorized": False,
        "claim_boundary": "A fresh observation-only paper cycle proves runtime reachability and control posture only. It does not prove alpha, profitability, fill quality, live readiness, or production readiness.",
    }


def run_cycle(timeout_sec: float = 180.0) -> dict[str, Any]:
    started = now_utc()
    runtime = load_object(RUNTIME_FILE)
    authority_blockers = validate_runtime_authority(runtime)
    if authority_blockers:
        heartbeat = build_heartbeat(
            runtime=runtime,
            status={},
            return_code=2,
            started_utc=started,
            finished_utc=now_utc(),
            status_path=STATUS_FILE,
        )
        write_json(HEARTBEAT_FILE, heartbeat)
        return heartbeat

    try:
        child_env = os.environ.copy()
        child_env["LUMA_STACK_ROOT"] = str(ROOT)
        completed = subprocess.run(
            [sys.executable, str(EXECUTOR_FILE), "--no-orders"],
            cwd=str(ROOT),
            env=child_env,
            capture_output=True,
            text=True,
            timeout=max(float(timeout_sec), 10.0),
            check=False,
        )
        return_code = completed.returncode
    except subprocess.TimeoutExpired:
        return_code = 124
    except Exception:
        return_code = 125
    try:
        status = load_object(STATUS_FILE)
    except Exception:
        status = {}
    heartbeat = build_heartbeat(
        runtime=runtime,
        status=status,
        return_code=return_code,
        started_utc=started,
        finished_utc=now_utc(),
        status_path=STATUS_FILE,
    )
    write_json(HEARTBEAT_FILE, heartbeat)
    return heartbeat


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


def acquire_lock(*, exit_if_active: bool = False) -> bool:
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_FILE.exists():
        try:
            payload = load_object(LOCK_FILE)
            pid = int(payload.get("pid") or 0)
            if pid > 0 and pid != os.getpid() and process_is_running(pid):
                if exit_if_active:
                    return False
                raise RuntimeError(f"paper observation runtime already active as PID {pid}")
        except (ValueError, json.JSONDecodeError):
            pass
        LOCK_FILE.unlink(missing_ok=True)
    descriptor = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "created_utc": iso_utc(now_utc()),
                "mode": "OBSERVATION_ONLY_NO_ORDERS",
            }
        ).encode("ascii")
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)
    atexit.register(lambda: LOCK_FILE.unlink(missing_ok=True))
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run an observation-only Alpaca paper heartbeat.")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--interval-sec", type=float, default=300.0)
    parser.add_argument("--timeout-sec", type=float, default=180.0)
    parser.add_argument("--exit-if-active", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not acquire_lock(exit_if_active=args.exit_if_active):
        print(json.dumps({"status": "ALREADY_ACTIVE", "execution_authorized": False}))
        return 0
    while True:
        heartbeat = run_cycle(timeout_sec=args.timeout_sec)
        print(json.dumps(heartbeat, indent=2))
        if not args.loop:
            return 0 if heartbeat["status"] == "PASS" else 1
        time.sleep(max(float(args.interval_sec), 30.0))


if __name__ == "__main__":
    raise SystemExit(main())
