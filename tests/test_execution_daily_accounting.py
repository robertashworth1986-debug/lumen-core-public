import ast
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_daily_loss_window import NOW, window, write_bound_window
from test_risk_kernel import risk, healthy_state, run_executor_risk_rejection


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("legacy_pnl", [1000000, -1000000, None])
@pytest.mark.parametrize("current,allowed", [("980", False), ("1005", True)])
def test_provider_window_overrides_untrusted_lifetime_state(tmp_path, legacy_pnl, current, allowed):
    path = tmp_path / "window.json"
    write_bound_window(path, window(current=current))
    state = healthy_state(day_pnl_usd=legacy_pnl)
    before = path.read_bytes()
    result, reasons = risk.RiskKernel().allow_with_daily_accounting(
        state, window_path=path, account_scope="fixture-account", now=NOW,
    )
    assert result is allowed
    assert reasons == ([] if allowed else ["daily_loss_limit_hit"])
    assert state.day_pnl_usd == legacy_pnl
    assert path.read_bytes() == before


@pytest.mark.parametrize("defect", ["missing", "stale", "scope", "fees", "tampered", "rollover"])
def test_accounting_gap_blocks_heat_recycle_and_never_falls_back_to_zero(tmp_path, defect):
    path = tmp_path / "window.json"
    payload = window()
    scope, now = "fixture-account", NOW
    if defect == "fees":
        payload["completeness"]["fees"] = False
    if defect != "missing":
        write_bound_window(path, payload)
    if defect == "stale":
        now += timedelta(seconds=61)
    if defect == "scope":
        scope = "different-account"
    if defect == "tampered":
        (tmp_path / "provider_accounting/current.json").write_text("{}")
    if defect == "rollover":
        now += timedelta(days=1)
    allowed, reasons = risk.RiskKernel().allow_with_daily_accounting(
        healthy_state(day_pnl_usd=1000000, portfolio_heat=0.1, kill_switch=True),
        window_path=path, account_scope=scope, now=now,
    )
    assert allowed is False
    assert any(item.startswith("daily_loss_evidence_required:") for item in reasons)
    assert "kill_switch_on" in reasons
    executor, heartbeat = run_executor_risk_rejection(reasons)
    executor._heat_recycle_attempt.assert_not_called()
    assert heartbeat.call_args.args[0]["status"] == "blocked"


@pytest.mark.parametrize("amount,allowed", [
    ("-19.999999999999999999", True), ("-20", False), ("-20.000000000000000001", False),
])
def test_daily_money_keeps_decimal_precision_at_loss_boundary(tmp_path, amount, allowed):
    path = tmp_path / "window.json"
    write_bound_window(path, window(opening="0", current=amount))
    result, _ = risk.RiskKernel().allow_with_daily_accounting(
        healthy_state(day_pnl_usd=None), window_path=path, account_scope="fixture-account", now=NOW,
    )
    assert result is allowed
    assert risk.RiskKernel().allow(healthy_state(day_pnl_usd=Decimal(amount)))[0] is allowed


def test_invalid_state_still_fails_closed(tmp_path):
    assert risk.RiskKernel().allow_with_daily_accounting(
        None, window_path=tmp_path / "absent.json", account_scope=None, now=NOW,
    ) == (False, ["invalid_risk_state"])


def test_source_change_blocks_risk_and_heat_recycle(tmp_path, monkeypatch):
    path = tmp_path / "window.json"
    write_bound_window(path, window(current="1005"))
    original_open = Path.open
    changed = False

    def change_before_current(file, *args, **kwargs):
        nonlocal changed
        if file.name == "current.json" and not changed:
            changed = True
            (tmp_path / "provider_accounting/opening.json").write_text("{}", encoding="utf-8")
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", change_before_current)
    allowed, reasons = risk.RiskKernel().allow_with_daily_accounting(
        healthy_state(day_pnl_usd=1000000, portfolio_heat=0.1),
        window_path=path, account_scope="fixture-account", now=NOW,
    )
    assert allowed is False
    assert any(item.startswith("daily_loss_evidence_required:") for item in reasons)
    executor, _ = run_executor_risk_rejection(reasons)
    executor._heat_recycle_attempt.assert_not_called()


@pytest.mark.parametrize("pnl,limit,hit", [
    (Fraction(-1, 2), 20.0, False), (Decimal("-0.5"), Fraction(1, 2), True),
    (Fraction(-1, 2), Decimal("0.5"), True), (Decimal("-0.1"), 0.1, True),
    (-0.1, Decimal("0.1"), True),
])
def test_supported_real_number_types_do_not_crash_or_round_the_boundary(pnl, limit, hit):
    allowed, reasons = risk.RiskKernel(max_daily_loss_usd=limit).allow(healthy_state(day_pnl_usd=pnl))
    assert allowed is not hit
    assert reasons == (["daily_loss_limit_hit"] if hit else [])


@pytest.mark.parametrize("filename", ["live_executor.py", "execution_orchestrator.py"])
def test_actual_execution_call_uses_account_scope_and_bound_window(tmp_path, filename):
    # Execute only the actual RiskKernel call expression, never a launcher or order path.
    path = ROOT / "code/execution" / filename
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute)
             and node.func.attr == "allow_with_daily_accounting"]
    assert len(calls) == 1
    call = calls[0]
    state_call = call.args[0]
    assert isinstance(state_call, ast.Call)
    day = next(keyword.value for keyword in state_call.keywords if keyword.arg == "day_pnl_usd")
    assert isinstance(day, ast.Constant) and day.value is None
    runtime = {"accounting_account_scope": "fixture-account", "mode": "live", "kill_switch": False}
    portfolio = SimpleNamespace(exposure=lambda: 0.0, current_equity=100,
                                get_open_positions=lambda: [])
    kernel = risk.RiskKernel()
    executor = SimpleNamespace(risk_kernel=kernel, runtime_cfg=runtime, max_open_positions=5)
    namespace = dict(ROOT=tmp_path, OUT=tmp_path / "out/execution", risk_kernel=kernel,
                     RiskState=risk.RiskState, self=executor, portfolio=portfolio,
                     runtime_cfg=runtime, open_risk_usd=0.0, portfolio_heat=0.0,
                     open_positions=0, runtime_live_mode=True, runtime_kill_switch=False)
    expression = compile(ast.Expression(body=call), str(path), "eval")
    snapshot = tmp_path / "out/execution/live_daily_loss_window.json"
    allowed, reasons = eval(expression, namespace)
    assert allowed is False
    assert any(reason.startswith("daily_loss_evidence_required:") for reason in reasons)
    from datetime import datetime, timezone
    write_bound_window(snapshot, window(now=datetime.now(timezone.utc), current="980"))
    assert eval(expression, namespace) == (False, ["daily_loss_limit_hit"])
