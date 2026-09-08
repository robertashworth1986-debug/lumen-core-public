import importlib.util
import json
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
            "registered": True,
            "enabled": True,
            "state": "Running",
            "execute": "C:\\Python\\python.exe",
            "arguments": module.quoted_arguments(root / spec["script"], spec["arguments"]),
            "working_directory": str(root),
            "run_level": "Limited",
            "logon_type": "Interactive",
            "triggers": [
                {"type": "MSFT_TaskLogonTrigger", "repetition_interval_seconds": 0},
                {
                    "type": "MSFT_TaskTimeTrigger",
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
