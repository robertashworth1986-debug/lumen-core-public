import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "code/ops/INSTALL_TRADING_CONTROL_PLANE_MONITORS.ps1"
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="Windows task installer")


def dry_run(*arguments):
    # Let Windows PowerShell build its own module path when pytest runs under pwsh.
    environment = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    return subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(INSTALLER), *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=environment,
    )


def test_selecting_daily_assurance_does_not_plan_existing_daemons():
    completed = dry_run("-TaskName", "Luma-Trading-DailyAssurance-v1")
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["scope"] == "SELECTED_TASKS"
    assert result["selected_task_names"] == ["Luma-Trading-DailyAssurance-v1"]
    assert len(result["tasks"]) == 1
    assert result["tasks"][0]["task_mode"] == "periodic"
    assert result["tasks"][0]["recovery_interval_seconds"] == 43200
    assert result["mutation_performed"] is False
    assert result["started_now"] is False


def test_default_still_plans_all_policy_tasks():
    completed = dry_run()
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    policy = json.loads((ROOT / "config/trading_control_plane_monitor_policy_v1.json").read_text())
    expected = [spec["task_name"] for spec in policy["tasks"]]
    assert result["scope"] == "ALL_POLICY_TASKS"
    assert result["selected_task_names"] == expected
    assert [task["task_name"] for task in result["tasks"]] == expected
    assert result["mutation_performed"] is False


@pytest.mark.parametrize("name", ["missing-task", "Luma-Trading-*", " "])
def test_unknown_or_wildcard_selection_is_rejected(name):
    completed = dry_run("-TaskName", name)
    assert completed.returncode != 0
    assert "Every -TaskName must exactly name a task" in completed.stderr
    assert not completed.stdout.strip()
