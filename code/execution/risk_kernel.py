from dataclasses import dataclass
import math
from numbers import Integral, Real


def _finite_number(value, minimum=None):
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(value) and (minimum is None or value >= minimum)
    except (OverflowError, ValueError, TypeError):
        return False

@dataclass
class RiskState:
    day_pnl_usd: float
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
        if s.day_pnl_usd <= -self.max_daily_loss_usd:
            reasons.append("daily_loss_limit_hit")
        if s.portfolio_heat > self.max_heat:
            reasons.append("portfolio_heat_too_high")
        if s.symbol_cooldown_active:
            reasons.append("symbol_cooldown")
        if s.open_positions >= s.max_open_positions:
            reasons.append("max_positions_reached")
        return (len(reasons) == 0, reasons)
