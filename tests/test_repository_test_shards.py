from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "code" / "ops" / "RUN_REPOSITORY_TEST_SHARDS.py"


def load_module():
    spec = importlib.util.spec_from_file_location("run_repository_test_shards", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_plan_covers_each_test_file_once_and_is_stable():
    module = load_module()
    first = module.build_plan()
    second = module.build_plan()
    discovered = module.discover_test_paths()
    planned = [path for shard in first["shards"] for path in shard["files"]]

    assert first == second
    assert sorted(planned) == discovered
    assert len(planned) == len(set(planned)) == first["test_file_count"]
    assert len(first["plan_sha256"]) == 64


def test_full_universe_replay_isolated_from_balanced_shards():
    module = load_module()
    plan = module.build_plan()
    isolated = [
        shard for shard in plan["shards"] if shard["kind"] == "isolated_full_universe"
    ]
    fast = [shard for shard in plan["shards"] if shard["kind"] == "balanced_fast"]

    assert len(isolated) == 1
    assert isolated[0]["files"] == [
        "tests/test_locked_source_baseline_replay_sweep.py"
    ]
    assert all(
        "tests/test_locked_source_baseline_replay_sweep.py" not in shard["files"]
        for shard in fast
    )
    assert max(shard["file_count"] for shard in fast) - min(
        shard["file_count"] for shard in fast
    ) <= 1


def test_build_shards_rejects_duplicates_and_invalid_count():
    module = load_module()

    with pytest.raises(ValueError, match="unique"):
        module.build_shards(["tests/test_a.py", "tests/test_a.py"])
    with pytest.raises(ValueError, match="at least 1"):
        module.build_shards(["tests/test_a.py"], fast_shard_count=0)


def test_pytest_command_is_explicit_and_uses_current_runtime():
    module = load_module()
    shard = {
        "files": ["tests/test_alpha.py", "tests/test_beta.py"],
    }
    command = module.pytest_command(shard)

    assert command[:3] == [sys.executable, "-m", "pytest"]
    assert command[3:5] == shard["files"]
    assert command[-3:] == ["-q", "--tb=short", "--durations=10"]


def test_child_environment_is_allowlisted_without_mutating_parent():
    module = load_module()
    parent = {
        "SystemRoot": "C:/Windows", "Path": "C:/Python", "TEMP": "C:/Temp",
        "PYTHONPATH": "C:/Libraries", "LANG": "C.UTF-8",
        "AIRNOW_API_KEY": "fixture-only-never-a-real-key",
        "APCA_API_SECRET_KEY": "fixture-only-alpaca-secret",
        "LUMA_HUMAN_UNLOCK_TOKEN": "fixture-only-not-authority",
        "UNCLASSIFIED_CREDENTIAL": "fixture-only-unknown-name",
        "PYTEST_ADDOPTS": "--showlocals", "LUMA_STACK_ROOT": "C:/WrongStack",
        "HTTPS_PROXY": "https://fixture-user:fixture-password@example.test",
    }
    original = dict(parent)
    child = module.build_test_environment(parent)

    assert parent == original
    assert child == {key: parent[key] for key in
                     ("SystemRoot", "Path", "TEMP", "PYTHONPATH", "LANG")}
    assert module.build_test_environment({}) == {}


@pytest.mark.parametrize("exit_code", [0, 1], ids=["pass", "failure"])
def test_shard_always_supplies_isolated_environment(monkeypatch, exit_code):
    module = load_module()
    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setattr(module, "build_test_environment", lambda: {"Path": "fixture"})
    shard = module.build_shards(["tests/test_alpha.py"], fast_shard_count=1)[0]
    result = module.run_shard(shard, 30)

    assert captured["env"] == {"Path": "fixture"}
    assert captured["stdin"] == subprocess.DEVNULL
    assert result["passed"] is (exit_code == 0)
    assert result["environment_policy"] == "runtime_allowlist_v1"
    assert result["inherited_environment_variable_count"] == 1
    assert "fixture" not in json.dumps(result)


def test_real_child_failure_and_junit_do_not_inherit_secret_canary(tmp_path):
    module = load_module()
    canary = "FIXTURE_ONLY_ENV_LEAK_CANARY_0919"
    parent = {**os.environ, "UNCLASSIFIED_CREDENTIAL": canary}
    child_environment = module.build_test_environment(parent)
    failing_test = tmp_path / "test_environment_failure.py"
    failing_test.write_text(
        "import os\ndef test_failure():\n    raise RuntimeError(repr(os.environ))\n",
        encoding="utf-8",
    )
    junit = tmp_path / "failure.junit.xml"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(failing_test), "-q", "--tb=long",
         "--junitxml=" + str(junit)],
        cwd=tmp_path, env=child_environment, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
    )

    assert result.returncode == 1
    assert junit.exists()
    assert canary not in result.stdout
    assert canary not in result.stderr
    assert canary not in junit.read_text(encoding="utf-8")
    assert "UNCLASSIFIED_CREDENTIAL" not in result.stdout
    assert parent["UNCLASSIFIED_CREDENTIAL"] == canary
