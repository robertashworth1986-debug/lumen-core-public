"""Exercise relocated observation code with fake provider data and no network."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
PROBE = r'''
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy
import sys
import requests

def forbidden(*args, **kwargs):
    raise AssertionError("Network, order mutation or report subprocess attempted")

requests.sessions.Session.request = forbidden
source, expected, flag = sys.argv[1:]
expected = Path(expected).resolve()
module = runpy.run_path(source, run_name="isolated_observation_probe")
assert module["ROOT"] == expected, "Executor ignored relocated stack root"
for name in ("ENV_FILE", "RUNTIME_FILE", "PAPER_RUNTIME_FILE", "SELECTION_FILE",
             "STATE_FILE", "LEDGER_FILE", "STATUS_FILE", "EXECUTION_INTENT_FILE"):
    assert module[name].is_relative_to(expected), name
execute = module["execute_once"]
execute.__globals__["run_periodic_artifacts"] = forbidden

class WeekdayClock(datetime):
    @classmethod
    def now(cls, tz=None):
        value = cls(2026, 9, 8, 15, 0, tzinfo=timezone.utc)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)

execute.__globals__["datetime"] = WeekdayClock
candidate = {"symbol": "QQQ", "score": 90, "confidence": 0.9, "edge_bps": 100}
execute.__globals__["choose_candidate"] = lambda *args: (candidate, [candidate])

class FakeProvider:
    def get_account(self):
        return {"equity": "100000", "cash": "90000", "buying_power": "100000"}
    def list_positions(self):
        return [{"symbol": "SPY", "unrealized_plpc": "-0.5"},
                {"symbol": "TLT", "unrealized_plpc": "0.5"}]
    def list_active_us_equity_assets(self):
        return [{"symbol": symbol, "tradable": True, "fractionable": True,
                 "class": "us_equity"} for symbol in ("SPY", "TLT", "QQQ")]
    def get_snapshots(self, symbols):
        return {}
    def get_clock(self):
        return {"is_open": True, "timestamp": "2026-09-08T15:00:00Z"}
    def list_open_orders(self):
        return [{"id": "fixture-order", "symbol": "SPY", "filled_qty": "0",
                 "submitted_at": "2026-01-01T00:00:00Z"}]
    def __getattr__(self, name):
        return forbidden

runtime = {"mode": "paper", "paper_enabled": True, "allow_live_orders": False,
           "kill_switch": True}
paper_runtime = {"symbols": ["SPY", "TLT", "QQQ"], "enabled": True}
args = argparse.Namespace(no_orders=flag == "--no-orders", status_only=flag == "--status-only")
for maximum_positions in (1, 8):
    paper_runtime["max_positions"] = maximum_positions
    result = execute(FakeProvider(), runtime, paper_runtime, {}, args)
    assert result["observation_only"] is True
    assert result["observation_completed"] is True
    assert result["execution_meta"]["can_submit_orders"] is False
    assert "last_order_result" not in result
    assert "last_order_results" not in result
    assert not module["LEDGER_FILE"].exists()
    state = json.loads(module["STATE_FILE"].read_text())
    assert state["can_submit_orders"] is False
    assert state["symbol_universe_gate_pass"] is True
    assert module["STATUS_FILE"].exists()
print(json.dumps({"cycles": 2, "observation_only": True, "live_requests": 0,
                  "order_mutations": 0, "state_in_expected_root": True}))
'''


def copy_executor_tree(root):
    package = root / "code" / "execution"
    package.mkdir(parents=True)
    for name in ("__init__.py", "alpaca_paper_executor.py", "adaptive_regime_router.py",
                 "symbol_universe_guard.py"):
        shutil.copy2(ROOT / "code" / "execution" / name, package / name)
    config = root / "config"
    config.mkdir()
    (config / "paper_execution_intent_universe_v1.json").write_text(json.dumps({
        "schema": "paper_execution_intent_universe_v1", "venue": "ALPACA_PAPER",
        "status": "ACTIVE_PAPER_RESEARCH_ONLY",
        "authority": {"paper_observation_only": True, "live_orders_allowed": False,
                      "capital_movement_allowed": False},
        "symbols": [{"symbol": symbol, "execution_intent_approved": True}
                    for symbol in ("SPY", "TLT", "QQQ")],
    }), encoding="utf-8")
    return package / "alpaca_paper_executor.py"


@pytest.mark.parametrize("override", ["absent", "empty", "configured"])
@pytest.mark.parametrize("flag", ["--no-orders", "--status-only"])
def test_relocated_observation_keeps_state_and_authority_isolated(tmp_path, override, flag):
    source_root = tmp_path / "installed stack"
    source = copy_executor_tree(source_root)
    expected = source_root
    env = {name: os.environ[name] for name in ("SystemRoot", "TEMP", "TMP", "PATH")
           if name in os.environ}
    if override == "configured":
        expected = tmp_path / "configured stack"
        copy_executor_tree(expected)
        env["LUMA_STACK_ROOT"] = str(expected)
    elif override == "empty":
        env["LUMA_STACK_ROOT"] = ""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, str(source), str(expected), flag],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["cycles"] == 2
    assert result["order_mutations"] == 0
    if expected != source_root:
        assert not (source_root / "out").exists()


def test_reviewer_policy_includes_observation_dependencies_and_regressions():
    policy = json.loads((ROOT / "config/trading_operational_review_policy_v1.json").read_text())
    required = set(policy["required_sources"])
    for relative in (
        "code/execution/__init__.py", "code/execution/alpaca_paper_executor.py",
        "code/execution/adaptive_regime_router.py", "code/execution/symbol_universe_guard.py",
        "code/execution/paper_observation_runtime.py", "tests/test_alpaca_observation_portability.py",
        "tests/test_paper_observation_runtime.py", "tests/test_alpaca_observation_failure.py",
        "docs/TRADING_OBSERVATION_HOSTING_PLAN.md",
    ):
        assert relative in required
        assert (ROOT / relative).is_file()
