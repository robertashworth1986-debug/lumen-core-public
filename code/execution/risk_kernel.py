from dataclasses import dataclass, replace
from decimal import Decimal
import importlib.util
import math
from numbers import Integral, Real
from pathlib import Path


def _load_daily_loss_reader():
    path = Path(__file__).with_name("daily_loss_window.py")
    spec = importlib.util.spec_from_file_location("daily_loss_window_risk", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.read_daily_loss_window


read_daily_loss_window = _load_daily_loss_reader()


def _finite_number(value, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        return False
    try:
        return math.isfinite(value) and (minimum is None or value >= minimum)
    except (OverflowError, ValueError, TypeError):
        return False


def _loss_limit_reached(day_pnl, limit):
    if isinstance(day_pnl, Decimal) and isinstance(limit, (int, float)):
        limit = Decimal(str(limit))
    if isinstance(limit, Decimal):
        if isinstance(day_pnl, (int, float)):
            day_pnl = Decimal(str(day_pnl))
        return day_pnl <= limit.copy_negate()
    return day_pnl <= -limit

@dataclass
class RiskState:
    day_pnl_usd: float | Decimal | None
    open_risk_usd: float
    portfolio_heat: float
    symbol_cooldown_active: bool
    open_positions: int
    max_open_positions: int
    live_mode: bool
    kill_switch: bool

class RiskKernel:
    def __init__(self, max_daily_loss_usd: float = 20.0, max_heat: float = 0.02):
        self.max_daily_loss_usd = max_daily_loss_usd
        self.max_heat = max_heat

    def allow_with_daily_accounting(self, s: RiskState, *, window_path, account_scope, now=None) -> tuple:
        """Check the bound daily window without trusting caller-supplied PnL.

        This is a risk decision only, not provider authentication or order authority.
        Missing evidence must never become a heat-only rejection that could recycle assets.
        """
        if not isinstance(s, RiskState):
            return False, ["invalid_risk_state"]
        daily = read_daily_loss_window(window_path, account_scope=account_scope, now=now)
        if daily["valid"] is not True:
            _, reasons = self.allow(replace(s, day_pnl_usd=None))
            return False, reasons + ["daily_loss_evidence_required:" + item for item in daily["reasons"]]
        return self.allow(replace(s, day_pnl_usd=Decimal(daily["day_pnl_usd"])))

    def allow(self, s: RiskState) -> tuple:
        if not isinstance(s, RiskState):
            return False, ["invalid_risk_state"]

        # Limits are mutable at runtime, so validate both policy and inputs per decision.
        invalid = []
        for name, value, minimum in (
            ("max_daily_loss_usd", self.max_daily_loss_usd, 0),
            ("max_heat", self.max_heat, 0),
            ("day_pnl_usd", s.day_pnl_usd, None),
            ("open_risk_usd", s.open_risk_usd, 0),
            ("portfolio_heat", s.portfolio_heat, 0),
        ):
            if not _finite_number(value, minimum):
                invalid.append(f"invalid_{name}")
        for name in ("open_positions", "max_open_positions"):
            value = getattr(s, name)
            if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
                invalid.append(f"invalid_{name}")
        for name in ("symbol_cooldown_active", "live_mode", "kill_switch"):
            if type(getattr(s, name)) is not bool:
                invalid.append(f"invalid_{name}")
        if invalid:
            if s.kill_switch is True:
                invalid.append("kill_switch_on")
            if s.symbol_cooldown_active is True:
                invalid.append("symbol_cooldown")
            return False, invalid

        reasons = []
        if s.kill_switch:
            reasons.append("kill_switch_on")
        if _loss_limit_reached(s.day_pnl_usd, self.max_daily_loss_usd):
            reasons.append("daily_loss_limit_hit")
        if s.portfolio_heat > self.max_heat:
            reasons.append("portfolio_heat_too_high")
        if s.symbol_cooldown_active:
            reasons.append("symbol_cooldown")
        if s.open_positions >= s.max_open_positions:
            reasons.append("max_positions_reached")
        return (len(reasons) == 0, reasons)
