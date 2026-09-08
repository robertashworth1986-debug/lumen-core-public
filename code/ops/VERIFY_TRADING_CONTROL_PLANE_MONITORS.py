from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


ROOT = Path(os.environ.get("LUMA_STACK_ROOT", Path(__file__).resolve().parents[2])).resolve()
POLICY_FILE = ROOT / "config" / "trading_control_plane_monitor_policy_v1.json"
INSTALLER_FILE = ROOT / "code" / "ops" / "INSTALL_TRADING_CONTROL_PLANE_MONITORS.ps1"
OUTPUT_FILE = ROOT / "out" / "ops" / "trading_control_plane_monitor_verification_latest.json"
SOURCE_FILES = (
    ROOT / "code" / "ops" / "VERIFY_TRADING_CONTROL_PLANE_MONITORS.py",
    INSTALLER_FILE,
    POLICY_FILE,
)
ALLOWED_TASK_STATES = {"READY", "RUNNING"}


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
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def load_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object: {path}")
    return payload


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def relative(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def quote_argument(value: Any) -> str:
    escaped = str(value).replace('"', '\\"')
    return f'"{escaped}"'


def quoted_arguments(script: Path, arguments: list[str]) -> str:
    return " ".join(quote_argument(value) for value in [script, *arguments])


def run_powershell_json(script: str) -> Any:
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("PowerShell task query failed without exposing command output")
    raw = completed.stdout.strip()
    return json.loads(raw) if raw else []


def query_tasks(task_names: list[str]) -> list[dict[str, Any]]:
    names = ",".join("'" + name.replace("'", "''") + "'" for name in task_names)
    script = f"""
$names = @({names})
$rows = foreach ($name in $names) {{
  $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
  if ($null -eq $task) {{
    [pscustomobject]@{{ task_name=$name; registered=$false }}
    continue
  }}
  $action = @($task.Actions)[0]
  $triggers = @($task.Triggers | ForEach-Object {{
    [pscustomobject]@{{
      type = [string]$_.CimClass.CimClassName
      repetition_interval_seconds = if ([string]::IsNullOrWhiteSpace([string]$_.Repetition.Interval)) {{
        0
      }} else {{
        [int][System.Xml.XmlConvert]::ToTimeSpan([string]$_.Repetition.Interval).TotalSeconds
      }}
      repetition_duration_seconds = if ([string]::IsNullOrWhiteSpace([string]$_.Repetition.Duration)) {{
        0
      }} else {{
        [long][System.Xml.XmlConvert]::ToTimeSpan([string]$_.Repetition.Duration).TotalSeconds
      }}
    }}
  }})
  [pscustomobject]@{{
    task_name = $name
    registered = $true
    state = [string]$task.State
    enabled = [bool]$task.Settings.Enabled
    execute = [string]$action.Execute
    arguments = [string]$action.Arguments
    working_directory = [string]$action.WorkingDirectory
    principal_user_id = [string]$task.Principal.UserId
    logon_type = [string]$task.Principal.LogonType
    run_level = [string]$task.Principal.RunLevel
    hidden = [bool]$task.Settings.Hidden
    multiple_instances = [string]$task.Settings.MultipleInstances
    restart_count = [int]$task.Settings.RestartCount
    restart_interval_seconds = [int][System.Xml.XmlConvert]::ToTimeSpan([string]$task.Settings.RestartInterval).TotalSeconds
    execution_time_limit_seconds = [long][System.Xml.XmlConvert]::ToTimeSpan([string]$task.Settings.ExecutionTimeLimit).TotalSeconds
    start_when_available = [bool]$task.Settings.StartWhenAvailable
    triggers = $triggers
  }}
}}
@($rows) | ConvertTo-Json -Depth 8 -Compress
"""
    result = run_powershell_json(script)
    return result if isinstance(result, list) else [result]


def query_python_processes() -> list[dict[str, Any]]:
    script = """
$rows = Get-CimInstance Win32_Process | Where-Object {
  $_.Name -eq 'python.exe' -and -not [string]::IsNullOrWhiteSpace($_.CommandLine)
} | ForEach-Object {
  [pscustomobject]@{ process_id=[int]$_.ProcessId; command_line=[string]$_.CommandLine }
}
@($rows) | ConvertTo-Json -Depth 4 -Compress
"""
    result = run_powershell_json(script)
    return result if isinstance(result, list) else [result]


def receipt_safety(task_id: str, receipt: dict[str, Any]) -> tuple[bool, list[str]]:
    blockers: list[str] = []
    if task_id == "paper_observation":
        if receipt.get("status") != "PASS":
            blockers.append("paper_observation_not_pass")
        if receipt.get("observation_only") is not True or receipt.get("child_args") != ["--no-orders"]:
            blockers.append("paper_observation_not_no_orders")
    elif task_id == "claim_safety":
        if not all(receipt.get(key) is True for key in ("claim_safe", "portal_claim_safe", "rolling_claim_safe")):
            blockers.append("claim_surface_not_safe")
    elif task_id == "production_slo":
        if receipt.get("status") not in {"ACCUMULATING", "PENDING_INDEPENDENT_REVIEW", "PASS"}:
            blockers.append("production_slo_status_invalid")
        if (receipt.get("history") or {}).get("chain_valid") is not True:
            blockers.append("production_slo_chain_invalid")
    elif task_id == "daily_assurance":
        if receipt.get("status") != "PASS" or receipt.get("gate_pass") is not True:
            blockers.append("daily_assurance_not_pass")
        if receipt.get("external_calls_made") is not False or receipt.get("orders_submitted") is not False:
            blockers.append("daily_assurance_not_isolated")
    else:
        blockers.append("unknown_task_id")
    if receipt.get("execution_authorized") is not False:
        blockers.append("execution_authority_not_false")
    return not blockers, blockers


def verify(
    reference: datetime | None = None,
    *,
    task_query: Callable[[list[str]], list[dict[str, Any]]] = query_tasks,
    process_query: Callable[[], list[dict[str, Any]]] = query_python_processes,
) -> dict[str, Any]:
    observed = reference or now_utc()
    if observed.tzinfo is None or observed.utcoffset() is None:
        raise ValueError("Monitor reference must be timezone-aware")
    policy = load_object(POLICY_FILE)
    specs = list(policy.get("tasks") or [])
    task_names = [str(spec.get("task_name") or "") for spec in specs]
    actual_tasks = {str(row.get("task_name") or ""): row for row in task_query(task_names)}
    processes = process_query()
    settings = policy.get("task_settings") or {}
    forbidden = [str(value).lower() for value in policy.get("forbidden_command_markers") or []]
    rows: list[dict[str, Any]] = []

    for spec in specs:
        task_id = str(spec.get("id") or "")
        task_name = str(spec.get("task_name") or "")
        script = ROOT / str(spec.get("script") or "")
        expected_arguments = quoted_arguments(script, [str(value) for value in spec.get("arguments") or []])
        process_arguments = [str(value) for value in spec.get("process_arguments") or spec.get("arguments") or []]
        task_mode = str(spec.get("task_mode") or "daemon").lower()
        expected_recovery_interval = int(
            spec.get("recovery_interval_seconds") or settings.get("recovery_interval_seconds") or 0
        )
        actual = actual_tasks.get(task_name, {"registered": False})
        triggers = list(actual.get("triggers") or [])
        trigger_types = [str(row.get("type") or "").lower() for row in triggers]
        recovery_intervals = [int(row.get("repetition_interval_seconds") or 0) for row in triggers]
        recovery_durations = [int(row.get("repetition_duration_seconds") or 0) for row in triggers]
        command_text = f"{actual.get('execute') or ''} {actual.get('arguments') or ''}".lower()
        task_checks = {
            "registered": actual.get("registered") is True,
            "enabled": actual.get("enabled") is True,
            "state_allowed": str(actual.get("state") or "").upper() in ALLOWED_TASK_STATES,
            "python_action": Path(str(actual.get("execute") or "")).name.lower() == "python.exe",
            "exact_arguments": str(actual.get("arguments") or "") == expected_arguments,
            "working_directory": Path(str(actual.get("working_directory") or "")).resolve() == ROOT,
            "least_privilege": str(actual.get("run_level") or "").lower() == "limited",
            "interactive_logon": "interactive" in str(actual.get("logon_type") or "").lower(),
            "logon_trigger": sum("logontrigger" in value for value in trigger_types) == 1,
            "periodic_recovery_trigger": (
                sum("timetrigger" in value for value in trigger_types) == 1
                and expected_recovery_interval in recovery_intervals
                and int(settings.get("recovery_duration_days") or 0) * 86400 in recovery_durations
            ),
            "hidden": actual.get("hidden") is bool(settings.get("hidden")),
            "singleton_task_policy": str(actual.get("multiple_instances") or "") == str(settings.get("multiple_instances") or ""),
            "restart_policy": int(actual.get("restart_count") or 0) >= int(settings.get("restart_count") or 0),
            "restart_interval": int(actual.get("restart_interval_seconds") or 0)
            == int(settings.get("restart_interval_seconds") or 0),
            "unlimited_execution_time": actual.get("execution_time_limit_seconds") is not None
            and int(actual.get("execution_time_limit_seconds"))
            == int(settings.get("execution_time_limit_seconds") or 0),
            "start_when_available": actual.get("start_when_available") is True,
            "forbidden_markers_absent": not any(marker in command_text for marker in forbidden),
        }
        matching_processes = [
            row
            for row in processes
            if str(script).lower() in str(row.get("command_line") or "").lower()
            and all(
                f'"{argument}"'.lower() in str(row.get("command_line") or "").lower()
                or f" {argument.lower()}" in str(row.get("command_line") or "").lower()
                for argument in process_arguments
            )
        ]
        receipt_path = ROOT / str(spec.get("receipt") or "")
        receipt = load_object(receipt_path)
        # A producer can refresh while Windows task/process queries are running.
        receipt_checked_at = reference or now_utc()
        stamp = parse_utc(receipt.get(str(spec.get("receipt_timestamp_field") or "")))
        age = (receipt_checked_at - stamp).total_seconds() if stamp else None
        receipt_safe, receipt_blockers = receipt_safety(task_id, receipt)
        receipt_checks = {
            "present": receipt_path.exists(),
            "current": age is not None and 0 <= age <= float(spec.get("receipt_max_age_seconds") or 0),
            "safe": receipt_safe,
        }
        process_count_valid = (
            len(matching_processes) <= 1 if task_mode == "periodic" else len(matching_processes) == 1
        )
        passed = all(task_checks.values()) and process_count_valid and all(receipt_checks.values())
        rows.append(
            {
                "id": task_id,
                "task_mode": task_mode,
                "task_name": task_name,
                "passed": passed,
                "task_checks": task_checks,
                "matching_process_count": len(matching_processes),
                "process_count_valid": process_count_valid,
                "process_ids": [int(row.get("process_id") or 0) for row in matching_processes],
                "receipt_path": relative(receipt_path),
                "receipt_checked_utc": iso_utc(receipt_checked_at),
                "receipt_age_seconds": round(age, 3) if age is not None else None,
                "receipt_checks": receipt_checks,
                "receipt_blockers": receipt_blockers,
            }
        )

    gate_pass = bool(rows) and all(row["passed"] for row in rows)
    result = {
        "schema": "trading_control_plane_monitor_verification_v1",
        "started_utc": iso_utc(observed),
        "generated_utc": iso_utc(reference or now_utc()),
        "status": "PASS" if gate_pass else "BLOCKED",
        "gate_pass": gate_pass,
        "tasks": rows,
        "source_hashes": {relative(path): sha256_file(path) for path in SOURCE_FILES if path.exists()},
        "execution_authorized": False,
        "claim_boundary": policy.get("claim_boundary"),
    }
    atomic_write_json(OUTPUT_FILE, result)
    return result


def main() -> int:
    result = verify()
    print(
        json.dumps(
            {
                "status": result["status"],
                "gate_pass": result["gate_pass"],
                "task_count": len(result["tasks"]),
                "passed_task_count": sum(1 for row in result["tasks"] if row["passed"]),
                "execution_authorized": False,
                "output": relative(OUTPUT_FILE),
            },
            indent=2,
        )
    )
    return 0 if result["gate_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
