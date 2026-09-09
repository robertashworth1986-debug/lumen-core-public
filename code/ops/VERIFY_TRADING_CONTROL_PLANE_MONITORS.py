from __future__ import annotations

import hashlib
import importlib.util
import json
import ntpath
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
    ROOT / "code" / "ops" / "VERIFY_TRADING_REVIEW_INPUTS.py",
)
ALLOWED_TASK_STATES = {"READY", "RUNNING"}
REQUIRED_TASK_MODES = {
    "paper_observation": "daemon", "claim_safety": "daemon",
    "production_slo": "daemon", "daily_assurance": "periodic",
}

_spec = importlib.util.spec_from_file_location(
    "monitor_input_contract", Path(__file__).with_name("VERIFY_TRADING_REVIEW_INPUTS.py"),
)
if _spec is None or _spec.loader is None:
    raise ImportError("trading review input contract unavailable")
INPUT_CONTRACT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(INPUT_CONTRACT)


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
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def load_object(path: Path) -> dict[str, Any]:
    return INPUT_CONTRACT.load_object(path)


def validate_policy(policy: dict[str, Any]) -> None:
    def require(condition: bool) -> None:
        if not condition:
            raise ValueError("monitor_policy_invalid")

    def text(value: Any, limit: int = 32767) -> bool:
        return isinstance(value, str) and 0 < len(value) <= limit and "\x00" not in value

    def arguments(value: Any) -> bool:
        return isinstance(value, list) and len(value) <= 32 and all(text(v) for v in value)

    require(policy.get("schema") == "trading_control_plane_monitor_policy_v1")
    specs = policy.get("tasks")
    require(isinstance(specs, list) and len(specs) == len(REQUIRED_TASK_MODES))
    require(all(isinstance(spec, dict) for spec in specs))
    require(all(text(spec.get("id"), 64) for spec in specs))
    require({spec["id"] for spec in specs} == set(REQUIRED_TASK_MODES))
    settings = policy.get("task_settings")
    require(isinstance(settings, dict))
    require(settings.get("hidden") is True and settings.get("multiple_instances") == "IgnoreNew")
    for key in ("restart_count", "restart_interval_seconds", "recovery_interval_seconds", "recovery_duration_days"):
        require(type(settings.get(key)) is int and 0 < settings[key] <= 2**31 - 1)
    require(type(settings.get("execution_time_limit_seconds")) is int
            and settings["execution_time_limit_seconds"] == 0)
    markers = policy.get("forbidden_command_markers")
    require(isinstance(markers, list) and bool(markers) and all(text(v, 256) for v in markers))
    require(text(policy.get("claim_boundary"), 4096))
    for spec in specs:
        require(text(spec.get("task_name"), 256))
        require(spec.get("task_mode", "daemon") == REQUIRED_TASK_MODES[spec["id"]])
        require(arguments(spec.get("arguments")))
        require(arguments(spec.get("process_arguments", spec["arguments"])))
        require(text(spec.get("receipt_timestamp_field"), 64))
        require(type(spec.get("receipt_max_age_seconds")) is int
                and 0 < spec["receipt_max_age_seconds"] <= 2**31 - 1)
        if "recovery_interval_seconds" in spec:
            require(type(spec["recovery_interval_seconds"]) is int
                    and 0 < spec["recovery_interval_seconds"] <= 2**31 - 1)
        for field, prefix, suffix in (("script", "code/", ".py"), ("receipt", "out/", ".json")):
            value = spec.get(field)
            require(text(value, 1024) and value.startswith(prefix) and value.endswith(suffix))
            INPUT_CONTRACT.safe_path(ROOT, value)
    for field in ("task_name", "script", "receipt"):
        require(len({spec[field].casefold() for spec in specs}) == len(specs))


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
    if len(raw.encode("utf-8")) > INPUT_CONTRACT.MAX_OBJECT_BYTES:
        raise ValueError("query_output_limit_exceeded")
    return INPUT_CONTRACT.parse_json(raw) if raw else []


def query_tasks(task_names: list[str]) -> list[dict[str, Any]]:
    names = ",".join("'" + name.replace("'", "''") + "'" for name in task_names)
    script = f"""
$ErrorActionPreference = 'Stop'
$names = @({names})
$inventory = @(Get-ScheduledTask -ErrorAction Stop)
$rows = foreach ($name in $names) {{
  $matches = @($inventory | Where-Object {{ $_.TaskName -eq $name }})
  if ($matches.Count -eq 0) {{
    [pscustomobject]@{{ task_name=$name; registered=$false }}
    continue
  }}
  foreach ($task in $matches) {{
  $actions = @($task.Actions)
  $action = if ($actions.Count -eq 1) {{ $actions[0] }} else {{ $null }}
  $triggers = @($task.Triggers | ForEach-Object {{
    [pscustomobject]@{{
      type = [string]$_.CimClass.CimClassName
      enabled = [bool]$_.Enabled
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
    task_path = [string]$task.TaskPath
    action_count = $actions.Count
    action_type = [string]$action.CimClass.CimClassName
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
}}
@($rows) | ConvertTo-Json -Depth 8 -Compress
"""
    result = run_powershell_json(script)
    return result if isinstance(result, list) else [result]


def parse_windows_command_line(value: Any) -> tuple[list[str] | None, str]:
    if not isinstance(value, str) or not value.strip():
        return None, "unreadable"
    if len(value) > 32767 or "\x00" in value:
        return None, "invalid"
    if os.name != "nt":
        return None, "parser_unavailable"
    import ctypes
    from ctypes import wintypes

    try:
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        parser = shell.CommandLineToArgvW
        parser.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        parser.restype = ctypes.POINTER(wintypes.LPWSTR)
        kernel.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel.LocalFree.restype = wintypes.HLOCAL
        count = ctypes.c_int()
        pointer = parser(value, ctypes.byref(count))
        if not pointer:
            return None, "invalid"
        try:
            argv = [pointer[index] for index in range(count.value)]
        finally:
            kernel.LocalFree(ctypes.cast(pointer, wintypes.HLOCAL))
        if not argv or not argv[0]:
            return None, "invalid"
        return argv, "parsed"
    except (AttributeError, OSError):
        return None, "parser_unavailable"


def query_python_processes() -> list[dict[str, Any]]:
    script = """
$ErrorActionPreference = 'Stop'
$rows = Get-CimInstance Win32_Process | Where-Object {
  $_.Name -in @('python.exe', 'pythonw.exe')
} | ForEach-Object {
  [pscustomobject]@{
    process_id=[int]$_.ProcessId
    executable_path=[string]$_.ExecutablePath
    created_utc=if ($null -ne $_.CreationDate) { $_.CreationDate.ToUniversalTime().ToString('o') } else { $null }
    command_line=[string]$_.CommandLine
  }
}
@($rows) | ConvertTo-Json -Depth 4 -Compress
"""
    result = run_powershell_json(script)
    rows = result if isinstance(result, list) else [result]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("process_query_shape_invalid")
    rows = [dict(row) for row in rows]
    for row in rows:
        argv, status = parse_windows_command_line(row.pop("command_line", None))
        row["argv"], row["command_parse_status"] = argv, status
    return rows


def same_windows_path(left: Any, right: Any) -> bool:
    return (isinstance(left, str) and isinstance(right, str)
            and ntpath.isabs(left) and ntpath.isabs(right)
            and ntpath.normcase(ntpath.normpath(left)) == ntpath.normcase(ntpath.normpath(right)))


def process_identity_known(row: Any, reference: datetime) -> bool:
    if not isinstance(row, dict):
        return False
    argv = row.get("argv")
    created = parse_utc(row.get("created_utc"))
    return (type(row.get("process_id")) is int and row["process_id"] > 0
            and row.get("command_parse_status") == "parsed"
            and isinstance(argv, list) and bool(argv)
            and all(isinstance(value, str) for value in argv) and bool(argv[0])
            and isinstance(row.get("executable_path"), str) and ntpath.isabs(row["executable_path"])
            and created is not None and created <= reference)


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
        if not isinstance(receipt.get("history"), dict) or receipt["history"].get("chain_valid") is not True:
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


def evaluate_verification(
    reference: datetime | None = None,
    *,
    task_query: Callable[[list[str]], list[dict[str, Any]]] = query_tasks,
    process_query: Callable[[], list[dict[str, Any]]] = query_python_processes,
) -> dict[str, Any]:
    observed = reference or now_utc()
    if observed.tzinfo is None or observed.utcoffset() is None:
        raise ValueError("Monitor reference must be timezone-aware")
    policy, policy_hash = INPUT_CONTRACT.load_object_with_sha256(POLICY_FILE)
    validate_policy(policy)
    specs = list(policy.get("tasks") or [])
    task_names = [str(spec.get("task_name") or "") for spec in specs]
    task_query_error = None
    try:
        tasks = task_query(task_names)
        if (not isinstance(tasks, list)
                or any(not isinstance(row, dict) or row.get("task_name") not in task_names for row in tasks)):
            raise ValueError("task_query_shape_invalid")
        actual_tasks = {row["task_name"]: row for row in tasks}
        if len(actual_tasks) != len(tasks):
            raise ValueError("task_query_duplicate_identity")
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        actual_tasks, task_query_error = {}, "task_query_failed"
    process_query_error = None
    try:
        processes = process_query()
        if not isinstance(processes, list):
            raise ValueError("process_list_required")
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError):
        processes, process_query_error = [], "process_query_failed"
    process_checked_at = reference or now_utc()
    known_processes = [row for row in processes if process_identity_known(row, process_checked_at)]
    known_ids = [row["process_id"] for row in known_processes]
    inventory_complete = (process_query_error is None and len(known_processes) == len(processes)
                          and len(set(known_ids)) == len(known_ids))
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
        triggers = actual.get("triggers")
        trigger_shape_valid = isinstance(triggers, list) and all(isinstance(row, dict) for row in triggers)
        triggers = triggers if trigger_shape_valid else []
        logon_triggers = [row for row in triggers if row.get("type") == "MSFT_TaskLogonTrigger"]
        recovery_triggers = [row for row in triggers if row.get("type") == "MSFT_TaskTimeTrigger"]
        # Both repetition values must belong to the same enabled time trigger.
        recovery = recovery_triggers[0] if len(recovery_triggers) == 1 else {}
        command_text = f"{actual.get('execute') or ''} {actual.get('arguments') or ''}".lower()
        task_checks = {
            "registered": actual.get("registered") is True,
            "root_task_path": actual.get("task_path") == "\\",
            "single_exec_action": type(actual.get("action_count")) is int
            and actual["action_count"] == 1 and actual.get("action_type") == "MSFT_TaskExecAction",
            "enabled": actual.get("enabled") is True,
            "state_allowed": str(actual.get("state") or "").upper() in ALLOWED_TASK_STATES,
            "python_action": ntpath.basename(str(actual.get("execute") or "")).lower() == "python.exe",
            "exact_arguments": str(actual.get("arguments") or "") == expected_arguments,
            "working_directory": Path(str(actual.get("working_directory") or "")).resolve() == ROOT,
            "least_privilege": str(actual.get("run_level") or "").lower() == "limited",
            "interactive_logon": str(actual.get("logon_type") or "").lower() == "interactive",
            "exact_trigger_set": trigger_shape_valid and len(triggers) == 2
            and len(logon_triggers) == 1 and len(recovery_triggers) == 1,
            "logon_trigger": len(logon_triggers) == 1 and logon_triggers[0].get("enabled") is True,
            "periodic_recovery_trigger": (
                recovery.get("enabled") is True
                and type(recovery.get("repetition_interval_seconds")) is int
                and recovery["repetition_interval_seconds"] == expected_recovery_interval
                and type(recovery.get("repetition_duration_seconds")) is int
                and recovery["repetition_duration_seconds"] == int(settings.get("recovery_duration_days") or 0) * 86400
            ),
            "hidden": actual.get("hidden") is bool(settings.get("hidden")),
            "singleton_task_policy": str(actual.get("multiple_instances") or "") == str(settings.get("multiple_instances") or ""),
            "restart_policy": type(actual.get("restart_count")) is int
            and actual["restart_count"] >= settings["restart_count"],
            "restart_interval": type(actual.get("restart_interval_seconds")) is int
            and actual["restart_interval_seconds"] == settings["restart_interval_seconds"],
            "unlimited_execution_time": type(actual.get("execution_time_limit_seconds")) is int
            and actual["execution_time_limit_seconds"] == settings["execution_time_limit_seconds"],
            "start_when_available": actual.get("start_when_available") is True,
            "forbidden_markers_absent": not any(marker in command_text for marker in forbidden),
        }
        # Only the declared Python script invocation counts, never a command substring.
        candidates = [row for row in known_processes
                      if any(same_windows_path(argument, str(script)) for argument in row["argv"][1:])]
        allowed_arguments = [process_arguments, [str(value) for value in spec.get("arguments") or []]]
        matching_processes = [row for row in candidates
                              if same_windows_path(row["argv"][1], str(script))
                              and same_windows_path(row["executable_path"], actual.get("execute"))
                              and row["argv"][2:] in allowed_arguments]
        conflicting_processes = [row for row in candidates if row not in matching_processes]
        receipt_path = ROOT / str(spec.get("receipt") or "")
        receipt, receipt_hash = INPUT_CONTRACT.load_object_with_sha256(receipt_path)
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
        process_count_valid = (inventory_complete and not conflicting_processes and (
            len(matching_processes) <= 1 if task_mode == "periodic" else len(matching_processes) == 1
        ))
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
                "process_inventory_complete": inventory_complete,
                "conflicting_process_count": len(conflicting_processes),
                "process_ids": [int(row.get("process_id") or 0) for row in matching_processes],
                "matching_process_identities": [{"process_id": row["process_id"],
                    "created_utc": iso_utc(parse_utc(row["created_utc"]))} for row in matching_processes],
                "receipt_path": relative(receipt_path),
                "receipt_sha256": receipt_hash,
                "receipt_checked_utc": iso_utc(receipt_checked_at),
                "receipt_age_seconds": round(age, 3) if age is not None else None,
                "receipt_checks": receipt_checks,
                "receipt_blockers": receipt_blockers,
            }
        )

    source_hashes = {relative(path): sha256_file(path) for path in SOURCE_FILES}
    if source_hashes.get(relative(POLICY_FILE)) != policy_hash:
        raise ValueError("monitor_policy_changed_during_verification")
    gate_pass = bool(rows) and all(row["passed"] for row in rows)
    result = {
        "schema": "trading_control_plane_monitor_verification_v1",
        "started_utc": iso_utc(observed),
        "generated_utc": iso_utc(reference or now_utc()),
        "status": "PASS" if gate_pass else "BLOCKED",
        "gate_pass": gate_pass,
        "verification_error": None,
        "task_query_error": task_query_error,
        "tasks": rows,
        "process_inventory": {
            "checked_utc": iso_utc(process_checked_at),
            "complete": inventory_complete,
            "query_error": process_query_error,
            "observed_process_count": len(processes),
            "unresolved_process_count": len(processes) - len(known_processes),
            "duplicate_process_id_count": len(known_ids) - len(set(known_ids)),
            "scope": "Win32_Process python.exe and pythonw.exe, exact declared direct-script invocations only",
            "loaded_source_identity_verified": False,
            "activation_authorized": False,
        },
        "source_hashes": source_hashes,
        "execution_authorized": False,
        "claim_boundary": policy.get("claim_boundary"),
    }
    return result


def blocked_result(observed: datetime, generated: datetime, reason: str) -> dict[str, Any]:
    return {
        "schema": "trading_control_plane_monitor_verification_v1",
        "started_utc": iso_utc(observed),
        "generated_utc": iso_utc(generated),
        "status": "BLOCKED",
        "gate_pass": False,
        "verification_error": reason,
        "task_query_error": "verification_incomplete",
        "tasks": [],
        "process_inventory": {
            "checked_utc": None, "complete": False, "query_error": "verification_incomplete",
            "observed_process_count": None, "unresolved_process_count": None,
            "duplicate_process_id_count": None,
            "loaded_source_identity_verified": False, "activation_authorized": False,
        },
        "source_hashes": {},
        "execution_authorized": False,
        "claim_boundary": "Incomplete monitor verification is not liveness, execution authority or production readiness.",
    }


def verify(
    reference: datetime | None = None,
    *,
    task_query: Callable[[list[str]], list[dict[str, Any]]] = query_tasks,
    process_query: Callable[[], list[dict[str, Any]]] = query_python_processes,
) -> dict[str, Any]:
    observed = reference or now_utc()
    if observed.tzinfo is None or observed.utcoffset() is None:
        raise ValueError("Monitor reference must be timezone-aware")
    # Invalidate a prior PASS before any input or query can fail or be interrupted.
    atomic_write_json(OUTPUT_FILE, blocked_result(observed, observed, "verification_incomplete"))
    try:
        result = evaluate_verification(reference, task_query=task_query, process_query=process_query)
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, RecursionError,
            OverflowError, subprocess.SubprocessError):
        result = blocked_result(observed, reference or now_utc(), "verification_failed")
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
