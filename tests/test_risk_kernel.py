import ast
import importlib.util
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "risk_kernel_under_test", ROOT / "code/execution/risk_kernel.py"
)
risk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(risk)


def healthy_state(**changes):
    state = risk.RiskState(0.0, 0.0, 0.0, False, 0, 5, False, False)
    return replace(state, **changes)


@pytest.mark.parametrize("field", ["day_pnl_usd", "open_risk_usd", "portfolio_heat"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), None, "0", True])
def test_invalid_numeric_state_never_allows_risk(field, value):
    allowed, reasons = risk.RiskKernel().allow(healthy_state(**{field: value}))
    assert allowed is False
    assert f"invalid_{field}" in reasons


@pytest.mark.parametrize("field", ["open_risk_usd", "portfolio_heat"])
def test_negative_exposure_is_not_treated_as_available_capacity(field):
    allowed, reasons = risk.RiskKernel().allow(healthy_state(**{field: -0.1}))
    assert allowed is False
    assert f"invalid_{field}" in reasons


@pytest.mark.parametrize("field", ["open_positions", "max_open_positions"])
@pytest.mark.parametrize("value", [-1, 0.5, "1", None, True, float("nan"), float("inf")])
def test_position_counts_are_nonnegative_integers(field, value):
    allowed, reasons = risk.RiskKernel().allow(healthy_state(**{field: value}))
    assert allowed is False
    assert f"invalid_{field}" in reasons


@pytest.mark.parametrize("field", ["kill_switch", "symbol_cooldown_active", "live_mode"])
@pytest.mark.parametrize("value", [None, "false", 0, 1])
def test_flags_must_be_explicit_booleans(field, value):
    allowed, reasons = risk.RiskKernel().allow(healthy_state(**{field: value}))
    assert allowed is False
    assert f"invalid_{field}" in reasons


@pytest.mark.parametrize("field", ["max_daily_loss_usd", "max_heat"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0, None, "1", True])
def test_runtime_mutated_limits_are_rechecked_at_each_decision(field, value):
    kernel = risk.RiskKernel()
    setattr(kernel, field, value)
    allowed, reasons = kernel.allow(healthy_state())
    assert allowed is False
    assert f"invalid_{field}" in reasons


def test_bad_state_container_fails_closed():
    assert risk.RiskKernel().allow(None) == (False, ["invalid_risk_state"])


def test_valid_decisions_and_existing_threshold_semantics():
    kernel = risk.RiskKernel()
    assert kernel.allow(healthy_state()) == (True, [])
    assert kernel.allow(healthy_state(day_pnl_usd=100, portfolio_heat=0.02)) == (True, [])
    assert kernel.allow(healthy_state(day_pnl_usd=-19.99)) == (True, [])
    assert kernel.allow(healthy_state(day_pnl_usd=-20)) == (False, ["daily_loss_limit_hit"])
    assert kernel.allow(healthy_state(max_open_positions=0)) == (False, ["max_positions_reached"])
    assert kernel.allow(healthy_state(
        kill_switch=True, day_pnl_usd=-20, portfolio_heat=0.03,
        symbol_cooldown_active=True, open_positions=5,
    )) == (False, ["kill_switch_on", "daily_loss_limit_hit", "portfolio_heat_too_high",
                  "symbol_cooldown", "max_positions_reached"])


def test_invalid_state_keeps_safety_flags_and_has_no_heat_only_reason():
    allowed, reasons = risk.RiskKernel().allow(healthy_state(
        portfolio_heat=float("nan"), kill_switch=True, symbol_cooldown_active=True,
    ))
    assert allowed is False
    assert "invalid_portfolio_heat" in reasons
    assert "kill_switch_on" in reasons
    assert "symbol_cooldown" in reasons
    assert reasons != ["portfolio_heat_too_high"]


def run_executor_risk_rejection(reasons):
    # Compile the actual rejection branch without importing the live launcher.
    path = ROOT / "code/execution/live_executor.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    branches = [node for node in ast.walk(tree) if isinstance(node, ast.If)
                and ast.unparse(node.test) == "not risk_allowed"]
    assert len(branches) == 1
    function = ast.FunctionDef(
        name="reject", args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
        kw_defaults=[], defaults=[]), body=[branches[0]], decorator_list=[],
    )
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    executor = SimpleNamespace(
        _heat_blocked_since_utc="previous", _heat_recycle_attempt=Mock(),
        risk_kernel=risk.RiskKernel(), max_open_positions=5,
        min_collateral_convert_usd=1.0, orphan_recovery_min_value_usd=1.0,
        _to_float=lambda value, default: float(value),
    )
    heartbeat = Mock()
    namespace = dict(self=executor, risk_allowed=False, risk_reasons=reasons,
                     now=datetime.now(timezone.utc), symbol="TEST", risk_snapshot={},
                     _write_live_heartbeat=heartbeat)
    exec(compile(module, str(path), "exec"), namespace)
    namespace["reject"]()
    return executor, heartbeat


@pytest.mark.parametrize("reasons", [
    ["portfolio_heat_too_high", "kill_switch_on"],
    ["daily_loss_limit_hit", "portfolio_heat_too_high"],
    ["portfolio_heat_too_high", "max_positions_reached"],
    ["portfolio_heat_too_high", "symbol_cooldown"],
    ["invalid_portfolio_heat"], ["invalid_max_heat"], [], None,
])
def test_executor_does_not_recycle_with_any_other_risk_blocker(reasons):
    executor, heartbeat = run_executor_risk_rejection(reasons)
    executor._heat_recycle_attempt.assert_not_called()
    assert executor._heat_blocked_since_utc == ""
    assert heartbeat.call_args.args[0]["status"] == "blocked"


def test_executor_retains_heat_only_route_without_sending_orders():
    executor, heartbeat = run_executor_risk_rejection(["portfolio_heat_too_high"])
    executor._heat_recycle_attempt.assert_called_once()
    assert executor._heat_blocked_since_utc == "previous"
    assert heartbeat.call_args.args[0]["status"] == "blocked"


@pytest.mark.parametrize("changes", [
    {"kill_switch": True}, {"day_pnl_usd": -20}, {"open_positions": 5},
    {"symbol_cooldown_active": True}, {"open_risk_usd": float("nan")},
])
def test_real_kernel_rejection_cannot_trigger_recycle_when_multiple_gates_fail(changes):
    allowed, reasons = risk.RiskKernel().allow(healthy_state(portfolio_heat=0.1, **changes))
    assert allowed is False
    executor, _ = run_executor_risk_rejection(reasons)
    executor._heat_recycle_attempt.assert_not_called()


def test_unrepresentable_numeric_value_fails_closed_without_overflow():
    allowed, reasons = risk.RiskKernel().allow(healthy_state(day_pnl_usd=10 ** 1000))
    assert allowed is False
    assert reasons == ["invalid_day_pnl_usd"]
