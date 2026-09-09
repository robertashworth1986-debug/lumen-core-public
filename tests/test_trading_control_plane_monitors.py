import importlib.util
import json
import os
import subprocess
import pytest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "VERIFY_TRADING_CONTROL_PLANE_MONITORS.py"


def load_module():
    spec = importlib.util.spec_from_file_location("trading_control_plane_monitors", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def configure(monkeypatch, module, tmp_path: Path, reference: datetime):
    root = tmp_path / "stack"
    policy_path = root / "config" / "policy.json"
    output = root / "out" / "verification.json"
    task_specs = [
        {
            "id": "paper_observation",
            "task_name": "paper-task",
            "script": "code/paper.py",
            "arguments": ["--loop", "--interval-sec", "300", "--timeout-sec", "180", "--exit-if-active"],
            "process_arguments": ["--loop", "--interval-sec", "300", "--timeout-sec", "180"],
            "receipt": "out/paper.json",
            "receipt_timestamp_field": "generated_utc",
            "receipt_max_age_seconds": 900,
        },
        {
            "id": "claim_safety",
            "task_name": "claim-task",
            "script": "code/claim.py",
            "arguments": ["--interval-seconds", "0.5", "--exit-if-active"],
            "process_arguments": ["--interval-seconds", "0.5"],
            "receipt": "out/claim.json",
            "receipt_timestamp_field": "checked_utc",
            "receipt_max_age_seconds": 60,
        },
        {
            "id": "production_slo",
            "task_name": "slo-task",
            "script": "code/slo.py",
            "arguments": ["--loop", "--interval-seconds", "300", "--exit-if-active"],
            "process_arguments": ["--loop", "--interval-seconds", "300"],
            "receipt": "out/slo.json",
            "receipt_timestamp_field": "generated_utc",
            "receipt_max_age_seconds": 900,
        },
        {
            "id": "daily_assurance",
            "task_mode": "periodic",
            "task_name": "daily-assurance-task",
            "script": "code/daily_assurance.py",
            "arguments": [],
            "process_arguments": [],
            "recovery_interval_seconds": 43200,
            "receipt": "out/daily_assurance.json",
            "receipt_timestamp_field": "generated_utc",
            "receipt_max_age_seconds": 46800,
        },
    ]
    policy = {
        "schema": "trading_control_plane_monitor_policy_v1",
        "tasks": task_specs,
        "task_settings": {
            "hidden": True,
            "multiple_instances": "IgnoreNew",
            "restart_count": 3,
            "restart_interval_seconds": 60,
            "execution_time_limit_seconds": 0,
            "recovery_interval_seconds": 300,
            "recovery_duration_days": 3650,
        },
        "forbidden_command_markers": ["live_executor.py", "--live-orders"],
        "claim_boundary": "fixture",
    }
    write_json(policy_path, policy)
    for spec in task_specs:
        script = root / spec["script"]
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("SAFE = True\n", encoding="utf-8")
    write_json(
        root / "out" / "paper.json",
        {
            "generated_utc": reference.isoformat(),
            "status": "PASS",
            "observation_only": True,
            "child_args": ["--no-orders"],
            "execution_authorized": False,
        },
    )
    write_json(
        root / "out" / "claim.json",
        {
            "checked_utc": reference.isoformat(),
            "claim_safe": True,
            "portal_claim_safe": True,
            "rolling_claim_safe": True,
            "execution_authorized": False,
        },
    )
    write_json(
        root / "out" / "slo.json",
        {
            "generated_utc": reference.isoformat(),
            "status": "ACCUMULATING",
            "history": {"chain_valid": True},
            "execution_authorized": False,
        },
    )
    write_json(
        root / "out" / "daily_assurance.json",
        {
            "generated_utc": reference.isoformat(),
            "status": "PASS",
            "gate_pass": True,
            "external_calls_made": False,
            "orders_submitted": False,
            "execution_authorized": False,
        },
    )
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "POLICY_FILE", policy_path)
    monkeypatch.setattr(module, "OUTPUT_FILE", output)
    monkeypatch.setattr(module, "SOURCE_FILES", (policy_path,))
    return root, task_specs


def healthy_task_rows(module, root: Path, specs: list[dict]) -> list[dict]:
    return [
        {
            "task_name": spec["task_name"],
            "task_path": "\\",
            "action_count": 1,
            "action_type": "MSFT_TaskExecAction",
            "registered": True,
            "enabled": True,
            "state": "Running",
            "execute": "C:\\Python\\python.exe",
            "arguments": module.quoted_arguments(root / spec["script"], spec["arguments"]),
            "working_directory": str(root),
            "run_level": "Limited",
            "logon_type": "Interactive",
            "triggers": [
                {"type": "MSFT_TaskLogonTrigger", "enabled": True,
                 "repetition_interval_seconds": 0},
                {
                    "type": "MSFT_TaskTimeTrigger",
                    "enabled": True,
                    "repetition_interval_seconds": int(spec.get("recovery_interval_seconds") or 300),
                    "repetition_duration_seconds": 3650 * 86400,
                },
            ],
            "hidden": True,
            "multiple_instances": "IgnoreNew",
            "restart_count": 999,
            "restart_interval_seconds": 60,
            "execution_time_limit_seconds": 0,
            "start_when_available": True,
        }
        for spec in specs
    ]


def healthy_process_rows(root: Path, specs: list[dict]) -> list[dict]:
    return [
        {
            "process_id": index + 100,
            "executable_path": "C:\\Python\\python.exe",
            "created_utc": "2026-08-19T00:00:00Z",
            "argv": ["python.exe", str(root / spec["script"]), *spec["process_arguments"]],
            "command_parse_status": "parsed",
            "command_line": f'python.exe "{root / spec["script"]}" '
            + " ".join(f'"{value}"' for value in spec["process_arguments"]),
        }
        for index, spec in enumerate(specs)
        if spec.get("task_mode", "daemon") != "periodic"
    ]


def test_verifier_passes_only_exact_least_privilege_singletons(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is True
    assert result["status"] == "PASS"
    assert result["execution_authorized"] is False
    assert all(
        row["matching_process_count"] == (0 if row["task_mode"] == "periodic" else 1)
        for row in result["tasks"]
    )
    assert all(row["process_count_valid"] for row in result["tasks"])


def test_verifier_blocks_order_capable_task_action(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    tasks = healthy_task_rows(module, root, specs)
    tasks[0]["arguments"] += ' "live_executor.py"'

    result = module.verify(
        reference,
        task_query=lambda names: tasks,
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is False
    row = result["tasks"][0]
    assert row["task_checks"]["exact_arguments"] is False
    assert row["task_checks"]["forbidden_markers_absent"] is False


def test_verifier_blocks_duplicate_process_and_stale_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    processes = healthy_process_rows(root, specs)
    processes.append({**processes[2], "process_id": 999})
    stale = json.loads((root / "out" / "claim.json").read_text(encoding="utf-8"))
    stale["checked_utc"] = (reference - timedelta(minutes=2)).isoformat()
    write_json(root / "out" / "claim.json", stale)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: processes,
    )

    assert result["gate_pass"] is False
    assert result["tasks"][1]["receipt_checks"]["current"] is False
    assert result["tasks"][2]["matching_process_count"] == 2


def test_verifier_blocks_execution_authority(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    slo = json.loads((root / "out" / "slo.json").read_text(encoding="utf-8"))
    slo["execution_authorized"] = True
    write_json(root / "out" / "slo.json", slo)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is False
    assert "execution_authority_not_false" in result["tasks"][2]["receipt_blockers"]


def test_verifier_blocks_unsafe_periodic_assurance_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    daily = json.loads((root / "out" / "daily_assurance.json").read_text(encoding="utf-8"))
    daily["orders_submitted"] = True
    write_json(root / "out" / "daily_assurance.json", daily)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is False
    periodic = next(row for row in result["tasks"] if row["id"] == "daily_assurance")
    assert periodic["matching_process_count"] == 0
    assert "daily_assurance_not_isolated" in periodic["receipt_blockers"]


def test_verifier_rejects_future_assurance_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    path = root / "out" / "daily_assurance.json"
    daily = json.loads(path.read_text(encoding="utf-8"))
    daily["generated_utc"] = (reference + timedelta(seconds=1)).isoformat()
    write_json(path, daily)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    periodic = next(row for row in result["tasks"] if row["id"] == "daily_assurance")
    assert periodic["receipt_age_seconds"] == -1.0
    assert periodic["receipt_checks"]["current"] is False
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False


def test_verifier_rejects_timezone_naive_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    path = root / "out" / "paper.json"
    paper = json.loads(path.read_text(encoding="utf-8"))
    paper["generated_utc"] = reference.replace(tzinfo=None).isoformat()
    write_json(path, paper)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["tasks"][0]["receipt_age_seconds"] is None
    assert result["tasks"][0]["receipt_checks"]["current"] is False
    assert result["gate_pass"] is False


def test_verifier_preserves_equivalent_timezone_instant(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    path = root / "out" / "daily_assurance.json"
    daily = json.loads(path.read_text(encoding="utf-8"))
    daily["generated_utc"] = "2026-08-19T19:00:00-05:00"
    write_json(path, daily)

    result = module.verify(
        reference,
        task_query=lambda names: healthy_task_rows(module, root, specs),
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is True
    periodic = next(row for row in result["tasks"] if row["id"] == "daily_assurance")
    assert periodic["receipt_age_seconds"] == 0.0


def test_live_receipt_refresh_during_task_query_uses_read_time(monkeypatch, tmp_path):
    module = load_module()
    started = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, started)
    clock = [started]
    monkeypatch.setattr(module, "now_utc", lambda: clock[0])

    def slow_query(names):
        clock[0] += timedelta(seconds=5)
        path = root / "out" / "claim.json"
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipt["checked_utc"] = clock[0].isoformat()
        write_json(path, receipt)
        clock[0] += timedelta(seconds=1)
        return healthy_task_rows(module, root, specs)

    result = module.verify(
        task_query=slow_query,
        process_query=lambda: healthy_process_rows(root, specs),
    )

    assert result["gate_pass"] is True
    claim = next(row for row in result["tasks"] if row["id"] == "claim_safety")
    assert claim["receipt_age_seconds"] == 1.0
    assert claim["receipt_checked_utc"] == module.iso_utc(clock[0])
    assert result["generated_utc"] == module.iso_utc(clock[0])
    assert result["started_utc"] == module.iso_utc(started)


@pytest.mark.parametrize("mutation", ["interval_prefix", "extra_argument", "reordered",
    "script_suffix", "inline_code", "different_executable", "missing_executable", "missing_creation"])
def test_monitor_identity_rejects_near_matches(monkeypatch, tmp_path, mutation):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    processes = healthy_process_rows(root, specs)
    row = processes[0]
    if mutation == "interval_prefix":
        row["command_line"] = row["command_line"].replace('"300"', '3000')
        row["argv"][4] = "3000"
    elif mutation == "extra_argument":
        row["command_line"] += ' --unapproved private-marker'
        row["argv"] += ["--unapproved", "private-marker"]
    elif mutation == "reordered":
        row["command_line"] = 'python.exe "' + str(root / specs[0]["script"]) + '" --timeout-sec 180 --interval-sec 300 --loop'
        row["argv"][2:] = ["--timeout-sec", "180", "--interval-sec", "300", "--loop"]
    elif mutation == "script_suffix":
        row["command_line"] = row["command_line"].replace('paper.py"', 'paper.py.bak"')
        row["argv"][1] += ".bak"
    elif mutation == "inline_code":
        row["command_line"] = 'python.exe -c "' + row["command_line"] + '"'
        row["argv"] = ["python.exe", "-c", row["command_line"]]
    elif mutation == "different_executable":
        row["executable_path"] = "C:\\Other\\python.exe"
    elif mutation == "missing_executable":
        row["executable_path"] = None
    else:
        row["created_utc"] = None
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: processes)
    assert result["gate_pass"] is False
    assert result["tasks"][0]["passed"] is False
    assert "private-marker" not in json.dumps(result)
    assert result["execution_authorized"] is False


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell query contract")
@pytest.mark.parametrize("mutation", ["healthy", "extra_action", "duplicate_folder", "missing"])
def test_native_task_query_preserves_cardinality_and_trigger_pairing(monkeypatch, mutation):
    module = load_module()
    native = {
        "TaskName": "paper-task", "TaskPath": "\\", "State": "Running",
        "Actions": [{"CimClass": {"CimClassName": "MSFT_TaskExecAction"},
                     "Execute": "C:\\Python\\python.exe", "Arguments": '"C:\\stack\\paper.py"',
                     "WorkingDirectory": "C:\\stack"}],
        "Principal": {"UserId": "fixture", "LogonType": "Interactive", "RunLevel": "Limited"},
        "Settings": {"Enabled": True, "Hidden": True, "MultipleInstances": "IgnoreNew",
                     "RestartCount": 999, "RestartInterval": "PT1M", "ExecutionTimeLimit": "PT0S",
                     "StartWhenAvailable": True},
        "Triggers": [
            {"CimClass": {"CimClassName": "MSFT_TaskLogonTrigger"}, "Enabled": True},
            {"CimClass": {"CimClassName": "MSFT_TaskTimeTrigger"}, "Enabled": True,
             "Repetition": {"Interval": "PT5M", "Duration": "P3650D"}},
        ],
    }
    inventory = [native]
    if mutation == "extra_action":
        native["Actions"].append({"CimClass": {"CimClassName": "MSFT_TaskExecAction"},
                                  "Execute": "private-marker.exe"})
    elif mutation == "duplicate_folder":
        inventory.append({**native, "TaskPath": "\\unapproved\\"})
    elif mutation == "missing":
        inventory = []
    raw_query = module.run_powershell_json
    fixture_json = json.dumps(inventory).replace("'", "''")
    prelude = ("function Get-ScheduledTask { param($ErrorAction) "
               f"foreach ($item in ('{fixture_json}' | ConvertFrom-Json)) {{ $item }} }}\n")
    monkeypatch.setattr(module, "run_powershell_json", lambda script: raw_query(prelude + script))
    rows = module.query_tasks(["paper-task"])
    if mutation == "missing":
        assert rows == [{"task_name": "paper-task", "registered": False}]
        return
    assert len(rows) == (2 if mutation == "duplicate_folder" else 1)
    assert rows[0]["task_path"] == "\\"
    assert rows[0]["action_count"] == (2 if mutation == "extra_action" else 1)
    assert rows[0]["triggers"][1] == {"type": "MSFT_TaskTimeTrigger", "enabled": True,
        "repetition_interval_seconds": 300, "repetition_duration_seconds": 3650 * 86400}
    if mutation == "extra_action":
        assert rows[0]["execute"] == rows[0]["arguments"] == rows[0]["action_type"] == ""
        assert "private-marker" not in json.dumps(rows)
    else:
        assert rows[0]["action_type"] == "MSFT_TaskExecAction"
    if mutation == "duplicate_folder":
        assert rows[1]["task_path"] == "\\unapproved\\"


def test_duplicate_task_name_across_folders_fails_closed(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    tasks = healthy_task_rows(module, root, specs)
    tasks.append({**tasks[0], "task_path": "\\unapproved\\"})
    result = module.verify(reference, task_query=lambda names: tasks,
                           process_query=lambda: healthy_process_rows(root, specs))
    assert result["gate_pass"] is False
    assert result["task_query_error"] == "task_query_failed"
    assert result["execution_authorized"] is False


def test_extra_same_script_owner_blocks_even_when_one_exact_owner_exists(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    processes = healthy_process_rows(root, specs)
    other = dict(processes[0], process_id=900, argv=[*processes[0]["argv"], "--unapproved"])
    other["command_line"] += ' --unapproved'
    processes.append(other)
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: processes)
    assert result["gate_pass"] is False
    assert result["tasks"][0]["matching_process_count"] == 1
    assert result["tasks"][0]["conflicting_process_count"] == 1


@pytest.mark.parametrize("status", ["unreadable", "invalid", "parser_unavailable"])
def test_unknown_python_identity_cannot_prove_singleton(monkeypatch, tmp_path, status):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    processes = healthy_process_rows(root, specs)
    processes.append({"process_id": 900, "command_line": "", "argv": None,
                      "command_parse_status": status, "executable_path": None, "created_utc": None})
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: processes)
    assert result["gate_pass"] is False
    assert result["process_inventory"]["complete"] is False
    assert result["process_inventory"]["unresolved_process_count"] == 1


def test_known_unrelated_python_script_is_not_a_monitor(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    processes = healthy_process_rows(root, specs)
    processes.append({"process_id": 999, "command_line": "python.exe unrelated.py",
        "argv": ["python.exe", "unrelated.py"], "command_parse_status": "parsed",
        "executable_path": "C:\\Python\\python.exe", "created_utc": "2026-08-19T00:00:00Z"})
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: processes)
    assert result["gate_pass"] is True
    assert result["tasks"][0]["matching_process_count"] == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows native argument parser")
@pytest.mark.parametrize("arguments", [
    [], ["--loop", "--interval-sec", "300"], [""],
    ["C:\\input folder\\"], ['C:\\folder\\literal"quote'],
])
def test_native_windows_parser_round_trip(arguments):
    module = load_module()
    argv = ["C:\\Program Files\\Python\\python.exe", "C:\\stack folder\\monitor.py", *arguments]
    parsed, status = module.parse_windows_command_line(subprocess.list2cmdline(argv))
    assert status == "parsed"
    assert parsed == argv


@pytest.mark.parametrize("value,status", [
    (None, "unreadable"), (42, "unreadable"), ("", "unreadable"), ("  ", "unreadable"),
    ("python.exe\x00 --loop", "invalid"), pytest.param("x" * 32768, "invalid", id="oversize"),
])
def test_native_parser_rejects_unreadable_or_invalid_inputs(value, status):
    assert load_module().parse_windows_command_line(value) == (None, status)


@pytest.mark.skipif(os.name != "nt", reason="Windows native argument parser")
def test_process_query_retains_unreadable_python_and_removes_raw_commands(monkeypatch):
    module = load_module()
    command = subprocess.list2cmdline(["C:\\Python\\pythonw.exe", "C:\\stack folder\\monitor.py", "--loop"])
    rows = [{"process_id": 101, "executable_path": "C:\\Python\\pythonw.exe",
             "created_utc": "2026-08-19T00:00:00Z", "command_line": command},
            {"process_id": 102, "executable_path": None, "created_utc": None, "command_line": None}]
    queries = []

    def query(script):
        queries.append(script)
        return rows

    monkeypatch.setattr(module, "run_powershell_json", query)
    result = module.query_python_processes()
    assert len(result) == 2
    assert result[0]["argv"][1] == "C:\\stack folder\\monitor.py"
    assert result[0]["command_parse_status"] == "parsed"
    assert result[1]["command_parse_status"] == "unreadable"
    assert all("command_line" not in row for row in result)
    assert "'pythonw.exe'" in queries[0]
    assert "IsNullOrWhiteSpace" not in queries[0]


@pytest.mark.parametrize("payload", [None, 3, "invalid", [None], [{}, False]])
def test_malformed_native_process_result_fails_closed(monkeypatch, payload):
    module = load_module()
    monkeypatch.setattr(module, "run_powershell_json", lambda script: payload)
    with pytest.raises(ValueError, match="process_query_shape_invalid"):
        module.query_python_processes()


@pytest.mark.parametrize("field,value", [
    ("process_id", True), ("process_id", 0), ("process_id", "101"),
    ("created_utc", "2026-08-21T00:00:00Z"), ("created_utc", "2026-08-19T00:00:00"),
    ("created_utc", "0001-01-01T00:00:00+23:59"),
    ("created_utc", "9999-12-31T23:59:59-23:59"),
    ("executable_path", "python.exe"), ("argv", []), ("argv", ["python.exe", 7]),
])
def test_invalid_process_identity_blocks_inventory(monkeypatch, tmp_path, field, value):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    rows = healthy_process_rows(root, specs)
    rows[0][field] = value
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: rows)
    assert result["gate_pass"] is False
    assert result["process_inventory"]["unresolved_process_count"] == 1
    assert result["process_inventory"]["complete"] is False


def test_exact_current_arguments_and_case_normalized_paths_pass(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    rows = healthy_process_rows(root, specs)
    for row, spec in zip(rows, specs):
        row["argv"][1] = row["argv"][1].upper().replace("\\", "/")
        row["argv"][2:] = spec["arguments"]
        row["executable_path"] = row["executable_path"].upper()
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: rows)
    assert result["gate_pass"] is True
    assert result["tasks"][0]["matching_process_identities"] == [
        {"process_id": rows[0]["process_id"], "created_utc": "2026-08-19T00:00:00Z"}]
    assert result["process_inventory"]["loaded_source_identity_verified"] is False
    assert result["process_inventory"]["activation_authorized"] is False


def test_duplicate_pid_blocks_inventory(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    rows = healthy_process_rows(root, specs)
    rows[1]["process_id"] = rows[0]["process_id"]
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: rows)
    assert result["gate_pass"] is False
    assert result["process_inventory"]["duplicate_process_id_count"] == 1


@pytest.mark.parametrize("failure", ["os_error", "timeout", "json_error", "wrong_shape"])
@pytest.mark.parametrize("query_name", ["task_query", "process_query"])
def test_inventory_query_failure_replaces_old_pass(monkeypatch, tmp_path, failure, query_name):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True

    def fail(*args):
        if failure == "wrong_shape":
            return {"private-marker": "not a query list"}
        if failure == "os_error":
            raise OSError("private-marker")
        if failure == "timeout":
            raise subprocess.TimeoutExpired("private-marker", 30)
        raise ValueError("private-marker")

    queries[query_name] = fail
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["status"] == "BLOCKED"
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False
    saved = json.loads(module.OUTPUT_FILE.read_text(encoding="utf-8"))
    assert saved == result
    assert saved["generated_utc"] == module.iso_utc(reference + timedelta(seconds=1))
    assert "private-marker" not in json.dumps(saved)
    if query_name == "task_query":
        assert result["task_query_error"] == "task_query_failed"
    else:
        assert result["process_inventory"]["query_error"] == "process_query_failed"


def test_alternate_interpreter_flags_expose_same_script_conflict(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    rows = healthy_process_rows(root, specs)
    alternate = dict(rows[0], process_id=999, argv=[rows[0]["argv"][0], "-u", *rows[0]["argv"][1:]])
    rows.append(alternate)
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: rows)
    assert result["gate_pass"] is False
    assert result["tasks"][0]["matching_process_count"] == 1
    assert result["tasks"][0]["conflicting_process_count"] == 1


@pytest.mark.parametrize("mutation", [
    "extra_action", "missing_action_count", "boolean_action_count", "wrong_action_type",
    "wrong_folder", "missing_folder", "split_recovery_settings", "disabled_recovery",
    "disabled_logon", "extra_trigger", "unknown_trigger_type", "malformed_triggers",
])
def test_unapproved_task_structure_replaces_old_pass(monkeypatch, tmp_path, mutation):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    tasks = healthy_task_rows(module, root, specs)
    queries = {"task_query": lambda names: tasks,
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    task = tasks[0]
    if mutation == "extra_action":
        task["action_count"] = 2
    elif mutation == "missing_action_count":
        del task["action_count"]
    elif mutation == "boolean_action_count":
        task["action_count"] = True
    elif mutation == "wrong_action_type":
        task["action_type"] = "MSFT_TaskComHandlerAction"
    elif mutation == "wrong_folder":
        task["task_path"] = "\\unapproved\\"
    elif mutation == "missing_folder":
        del task["task_path"]
    elif mutation == "split_recovery_settings":
        task["triggers"][0]["repetition_interval_seconds"] = 300
        task["triggers"][1]["repetition_interval_seconds"] = 301
    elif mutation == "disabled_recovery":
        task["triggers"][1]["enabled"] = False
    elif mutation == "disabled_logon":
        task["triggers"][0]["enabled"] = False
    elif mutation == "extra_trigger":
        task["triggers"].append({"type": "MSFT_TaskBootTrigger", "enabled": True})
    elif mutation == "unknown_trigger_type":
        task["triggers"][1]["type"] = "private-marker-MSFT_TaskTimeTrigger"
    else:
        task["triggers"] = [None]
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["gate_pass"] is False
    assert result["tasks"][0]["passed"] is False
    assert result["execution_authorized"] is False
    assert json.loads(module.OUTPUT_FILE.read_text(encoding="utf-8")) == result
    assert "private-marker" not in json.dumps(result)


@pytest.mark.parametrize("target", ["policy", "paper", "slo"])
@pytest.mark.parametrize("mutation", ["truncated", "duplicate", "nested_duplicate", "nan",
    "overflow", "wrong_root", "invalid_utf8", "oversize", "missing"])
def test_invalid_monitor_json_replaces_old_pass(monkeypatch, tmp_path, target, mutation):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    path = module.POLICY_FILE if target == "policy" else root / "out" / f"{target}.json"
    original = path.read_text(encoding="utf-8")
    replacement = {
        "truncated": '{"private-marker":',
        "duplicate": original[:-1] + ', "execution_authorized":true,"execution_authorized":false}',
        "nested_duplicate": original[:-1] + ',"extension":{"value":false,"value":true}}',
        "nan": original[:-1] + ',"extension":NaN}',
        "overflow": original[:-1] + ',"extension":1e10000}',
        "wrong_root": '["private-marker"]',
        "oversize": original[:-1] + ',"extension":"' + ('x' * (1024 * 1024)) + '"}',
    }
    if mutation == "missing":
        path.unlink()
    elif mutation == "invalid_utf8":
        path.write_bytes(b'\xffprivate-marker')
    else:
        path.write_text(replacement[mutation], encoding="utf-8")
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["status"] == "BLOCKED"
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False
    assert result["generated_utc"] == module.iso_utc(reference + timedelta(seconds=1))
    assert json.loads(module.OUTPUT_FILE.read_text(encoding="utf-8")) == result
    assert "private-marker" not in json.dumps(result)


@pytest.mark.parametrize("mutation", ["missing_monitor", "duplicate_monitor", "wrong_schema",
    "bad_settings", "bad_age", "boolean_age", "bad_script", "bad_receipt", "bad_args",
    "bad_task_mode", "boolean_restart", "bad_forbidden_markers"])
def test_invalid_monitor_policy_replaces_old_pass(monkeypatch, tmp_path, mutation):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    policy = json.loads(module.POLICY_FILE.read_text())
    if mutation == "missing_monitor":
        policy["tasks"].pop()
    elif mutation == "duplicate_monitor":
        policy["tasks"].append(policy["tasks"][0])
    elif mutation == "wrong_schema":
        policy["schema"] = "private-marker"
    elif mutation == "bad_settings":
        policy["task_settings"] = ["private-marker"]
    elif mutation == "bad_age":
        policy["tasks"][0]["receipt_max_age_seconds"] = "private-marker"
    elif mutation == "boolean_age":
        policy["tasks"][0]["receipt_max_age_seconds"] = True
    elif mutation == "bad_script":
        policy["tasks"][0]["script"] = "../private-marker.py"
    elif mutation == "bad_receipt":
        policy["tasks"][0]["receipt"] = "../private-marker.json"
    elif mutation == "bad_args":
        policy["tasks"][0]["arguments"] = "private-marker"
    elif mutation == "bad_task_mode":
        policy["tasks"][0]["task_mode"] = "periodic"
    elif mutation == "boolean_restart":
        policy["task_settings"]["restart_count"] = True
    else:
        policy["forbidden_command_markers"] = []
    write_json(module.POLICY_FILE, policy)
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["status"] == "BLOCKED"
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False
    assert json.loads(module.OUTPUT_FILE.read_text()) == result
    assert "private-marker" not in json.dumps(result)


@pytest.mark.parametrize("field", ["restart_count", "restart_interval_seconds", "execution_time_limit_seconds"])
@pytest.mark.parametrize("value", ["private-marker", [], {}, True, 60.1])
def test_malformed_numeric_task_metadata_blocks(monkeypatch, tmp_path, field, value):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    tasks = healthy_task_rows(module, root, specs)
    queries = {"task_query": lambda names: tasks,
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    tasks[0][field] = value
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["gate_pass"] is False
    assert result["execution_authorized"] is False
    assert json.loads(module.OUTPUT_FILE.read_text()) == result
    assert "private-marker" not in json.dumps(result)


def test_bad_nested_receipt_replaces_old_pass(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    path = root / "out/slo.json"
    receipt = json.loads(path.read_text())
    receipt["history"] = ["private-marker"]
    write_json(path, receipt)
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["gate_pass"] is False
    assert json.loads(module.OUTPUT_FILE.read_text()) == result
    assert "private-marker" not in json.dumps(result)


def test_interrupted_verification_does_not_leave_old_pass(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True

    def interrupt(_names):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        module.verify(reference + timedelta(seconds=1), task_query=interrupt,
                      process_query=queries["process_query"])
    saved = json.loads(module.OUTPUT_FILE.read_text())
    assert saved["gate_pass"] is False
    assert saved["status"] == "BLOCKED"
    assert saved["execution_authorized"] is False


@pytest.mark.parametrize("failure", ["policy_denied", "receipt_denied", "source_missing", "policy_changed"])
def test_input_custody_failure_is_fresh_and_redacted(monkeypatch, tmp_path, failure):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    if failure.endswith("denied"):
        original = module.INPUT_CONTRACT.load_object_with_sha256
        denied = module.POLICY_FILE if failure == "policy_denied" else root / "out/paper.json"

        def load(path):
            if path == denied:
                raise PermissionError("private-marker")
            return original(path)

        monkeypatch.setattr(module.INPUT_CONTRACT, "load_object_with_sha256", load)
    elif failure == "source_missing":
        monkeypatch.setattr(module, "SOURCE_FILES", (*module.SOURCE_FILES, root / "missing-source.py"))
    else:
        def change_policy(names):
            with module.POLICY_FILE.open("a") as handle:
                handle.write(" ")
            return healthy_task_rows(module, root, specs)

        queries["task_query"] = change_policy
    result = module.verify(reference + timedelta(seconds=1), **queries)
    assert result["status"] == "BLOCKED"
    assert result["verification_error"] == "verification_failed"
    assert result["tasks"] == []
    assert result["source_hashes"] == {}
    assert result["process_inventory"]["complete"] is False
    assert result["execution_authorized"] is False
    assert json.loads(module.OUTPUT_FILE.read_text()) == result
    assert "private-marker" not in json.dumps(result)


def test_completed_result_write_failure_retains_incomplete_receipt(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    queries = {"task_query": lambda names: healthy_task_rows(module, root, specs),
               "process_query": lambda: healthy_process_rows(root, specs)}
    assert module.verify(reference, **queries)["gate_pass"] is True
    original = module.atomic_write_json

    def write(path, payload):
        if payload.get("verification_error") != "verification_incomplete":
            raise PermissionError("private-marker")
        original(path, payload)

    monkeypatch.setattr(module, "atomic_write_json", write)
    with pytest.raises(PermissionError):
        module.verify(reference + timedelta(seconds=1), **queries)
    saved = json.loads(module.OUTPUT_FILE.read_text())
    assert saved["gate_pass"] is False
    assert saved["verification_error"] == "verification_incomplete"
    assert "private-marker" not in json.dumps(saved)


def test_receipt_hashes_are_of_exact_parsed_bytes(monkeypatch, tmp_path):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    root, specs = configure(monkeypatch, module, tmp_path, reference)
    result = module.verify(reference, task_query=lambda names: healthy_task_rows(module, root, specs),
                           process_query=lambda: healthy_process_rows(root, specs))
    assert result["gate_pass"] is True
    for row, spec in zip(result["tasks"], specs):
        assert row["receipt_sha256"] == module.sha256_file(root / spec["receipt"])
    assert (SCRIPT.with_name("VERIFY_TRADING_REVIEW_INPUTS.py")) in load_module().SOURCE_FILES


@pytest.mark.parametrize("raw", [
    pytest.param('{"value":1,"value":2}', id="duplicate-member"),
    pytest.param('[NaN]', id="nan"), pytest.param('[1e10000]', id="overflow"),
    pytest.param('"' + ('x' * 1048576) + '"', id="oversize"),
])
def test_native_json_query_rejects_ambiguous_or_excessive_output(monkeypatch, raw):
    module = load_module()
    monkeypatch.setattr(module.subprocess, "run", lambda *a, **kw:
                        subprocess.CompletedProcess([], 0, raw, ""))
    with pytest.raises(ValueError):
        module.run_powershell_json("read-only fixture")


def test_main_exits_nonzero_and_sanitizes_input_failure(monkeypatch, tmp_path, capsys):
    module = load_module()
    reference = datetime(2026, 8, 20, tzinfo=timezone.utc)
    configure(monkeypatch, module, tmp_path, reference)
    module.POLICY_FILE.write_text('{"private-marker":', encoding="utf-8")
    monkeypatch.setattr(module, "now_utc", lambda: reference)
    assert module.main() == 1
    printed = capsys.readouterr().out
    assert json.loads(printed)["status"] == "BLOCKED"
    assert "private-marker" not in printed
