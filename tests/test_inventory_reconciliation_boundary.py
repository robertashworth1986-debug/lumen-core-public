"""No account/engine construction: execute only the relevant production methods."""
import ast
import copy
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "code/execution/live_executor.py"
spec = importlib.util.spec_from_file_location("inventory_portfolio_fixture", ROOT / "code/execution/portfolio_brain.py")
portfolio_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = portfolio_module
spec.loader.exec_module(portfolio_module)
NOW = datetime(2026, 9, 3, 21, 0, tzinfo=timezone.utc)


def fixture(balance=0, age=120):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RobustLiveExecutor")
    methods = [node for node in cls.body if isinstance(node, ast.FunctionDef)
               and node.name in {"_mark_inventory_reconciliation_required", "_reconcile_zero_inventory_positions"}]
    namespace = {"datetime": datetime, "_write_live_heartbeat": Mock()}
    safe_cls = ast.ClassDef(name="Executor", bases=[], keywords=[], body=methods, decorator_list=[])
    exec(compile(ast.fix_missing_locations(ast.Module(body=[safe_cls], type_ignores=[])), str(SOURCE), "exec"), namespace)
    executor = namespace["Executor"]()
    executor.portfolio = portfolio_module.PortfolioBrain(100)
    for price in [2, 3]:
        executor.portfolio.add_position(portfolio_module.Position(
            "TEST/USD", "long", price, price, 10, (NOW - timedelta(seconds=age)).isoformat()))
    executor.router = Mock()
    executor.router.get_asset_balance.return_value = balance
    executor.audit_chain = Mock()
    executor._trip_runtime_kill_switch = Mock(return_value={"applied": False, "disabled": True})
    executor._position_peaks = {"existing": 7}
    executor._position_prev_price = {"existing": 6}
    executor._phantom_skip_symbols = {}
    return executor, namespace["_write_live_heartbeat"]


def snapshot(executor):
    return copy.deepcopy((vars(executor.portfolio), executor._position_peaks,
                          executor._position_prev_price, executor._phantom_skip_symbols))


@pytest.mark.parametrize("quote", [0, 1, 999999])
@pytest.mark.parametrize("balance", [0, None, -1])
def test_zero_inventory_never_realizes_quote_pnl_or_removes_exposure(balance, quote):
    executor, heartbeat = fixture(balance=balance)
    before = snapshot(executor)
    assert executor._reconcile_zero_inventory_positions("TEST", quote, NOW) == 0
    assert snapshot(executor) == before
    assert executor.portfolio.total_trades == 0
    assert executor.portfolio.exposure() == 50
    event = heartbeat.call_args.args[0]
    assert event["unresolved_position_count"] == 2
    assert event["reconciled_count"] == 0 and event["realized_pnl_updated"] is False
    executor.router.place_order.assert_not_called()
    executor._trip_runtime_kill_switch.assert_called_once()


@pytest.mark.parametrize("balance,age,symbol", [(1, 120, "TEST"), (0, 30, "TEST"), (0, 120, "OTHER")])
def test_existing_positive_balance_grace_and_symbol_filters_preserved(balance, age, symbol):
    executor, heartbeat = fixture(balance, age)
    before = snapshot(executor)
    assert executor._reconcile_zero_inventory_positions(symbol, 100, NOW) == 0
    assert snapshot(executor) == before
    heartbeat.assert_not_called()


def test_zero_inventory_failure_does_not_write_a_false_close():
    executor, _ = fixture()
    executor._trip_runtime_kill_switch.side_effect = OSError("fixture write failure")
    before = snapshot(executor)
    with pytest.raises(OSError):
        executor._reconcile_zero_inventory_positions("TEST", 100, NOW)
    assert snapshot(executor) == before


def test_all_four_other_inference_branches_preserve_position_state():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8-sig"))
    branches = [node for node in ast.walk(tree) if isinstance(node, ast.If) and any(
        isinstance(child, ast.Expr) and isinstance(child.value, ast.Call)
        and isinstance(child.value.func, ast.Attribute)
        and child.value.func.attr == "_mark_inventory_reconciliation_required" for child in node.body)]
    assert len(branches) == 4
    for branch in branches:
        executor, heartbeat = fixture()
        before = snapshot(executor)
        fn = ast.parse("def check():\n    for _ in [0]:\n        pass\n").body[0]
        fn.body[0].body = [branch]
        namespace = {"self": executor, "now": NOW, "symbol": "TEST", "base": "TEST",
                     "is_insufficient": True, "_is_phantom": True, "available_close_qty": 0,
                     "close_balance_error": "", "best": {"base_symbol": "TEST", "last": 100},
                     "requested_close_qty": 10, "result": {"executed": False}}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])), str(SOURCE), "exec"), namespace)
        assert namespace["check"]() is not True
        assert snapshot(executor) == before
        assert heartbeat.call_args.args[0]["position_state_preserved"] is True
        assert "position_reconciled_no_inventory" not in str(namespace["result"])


def test_legacy_false_reconciliation_success_events_removed():
    source = SOURCE.read_text(encoding="utf-8-sig")
    for event in ["positions_reconciled_zero_inventory", "position_reconciled_no_inventory",
                  "phantom_position_reconciled"]:
        assert event not in source
