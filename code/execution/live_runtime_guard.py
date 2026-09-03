import json
import importlib.util
import math
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Tuple


def _load_authority_validator():
    try:
        from execution.live_action_authority import validate_live_action_authority
        return validate_live_action_authority
    except ImportError:
        try:
            from live_action_authority import validate_live_action_authority
            return validate_live_action_authority
        except ImportError:
            path = Path(__file__).with_name("live_action_authority.py")
            spec = importlib.util.spec_from_file_location("live_action_authority_guard", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("live action authority validator is unavailable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module.validate_live_action_authority


validate_live_action_authority = _load_authority_validator()


def _load_daily_loss_reader():
    path = Path(__file__).with_name("daily_loss_window.py")
    spec = importlib.util.spec_from_file_location("daily_loss_window_guard", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("daily loss window reader is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.read_daily_loss_window


read_daily_loss_window = _load_daily_loss_reader()


class LiveRuntimeGuard:
    """Central runtime control checks for paper/live execution safety."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.config = self.root / "config"
        self.runtime_file = self.config / "runtime_control.json"
        self.paper_file = self.config / "paper_trader_runtime.json"
        self.action_receipt_file = self.root / "out" / "execution" / "live_action_time_approval_receipt_latest.json"
        self.action_receipt_ttl_sec = 300
        self.daily_loss_file = self.root / "out" / "execution" / "live_daily_loss_window.json"

    def load(self) -> Dict:
        defaults = {
            "mode": "paper",
            "allow_live_orders": False,
            "paper_enabled": True,
            "futures_mode": False,
            "leverage_multiplier": 1.0,
            "kill_switch": True,
            "max_daily_loss_usd": 100.0,
            "max_open_positions": 5,
            "max_portfolio_heat": 0.10,
            "loop_seconds": 5,
            "max_position_usd": 50.0,
            "min_position_usd": 5.0,
            "reserve_usd": 15.0,
            "base_risk_fraction": 0.20,
            "pyramid_reinvestment_multiplier": 1.15,
            "max_consecutive_order_failures": 8,
            "order_failure_cooldown_sec": 30,
            "gate_override_enabled": False,
            "gate_override_min_confidence": 0.60,
            "gate_override_min_edge_bps": 12.0,
            "auto_convert_collateral": False,
            "collateral_sell_fraction": 0.10,
            "collateral_convert_cooldown_sec": 120,
            "fallback_buying_power_usd": 0.0,
            "symbol_skip_cooldown_sec": 45,
            "ticker_fail_cooldown_sec": 5,
            "min_order_cooldown_sec": 60,
            "capital_aware_ranking_enabled": True,
            "capital_aware_scan_size": 6,
            "pounce_edge_bps_bonus": 4.0,
        }
        if not self.runtime_file.exists():
            return defaults
        try:
            cfg = json.loads(self.runtime_file.read_text(encoding="utf-8"))
            out = defaults.copy()
            out.update(cfg if isinstance(cfg, dict) else {})
            return self._normalize(out)
        except Exception:
            return defaults

    @staticmethod
    def _clamp_float(value, low: float, high: float, default: float) -> float:
        try:
            v = float(value)
        except Exception:
            return float(default)
        return max(low, min(high, v))

    @staticmethod
    def _coerce_int(value, low: int, high: int, default: int) -> int:
        try:
            v = int(value)
        except Exception:
            return int(default)
        return max(low, min(high, v))

    @staticmethod
    def _coerce_bool(value, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        if isinstance(value, (int, float)):
            return value != 0
        return default

    def _normalize(self, runtime: Dict) -> Dict:
        mode = str(runtime.get("mode", "paper")).strip().lower()
        if mode not in {"paper", "live"}:
            mode = "paper"

        normalized = {
            "mode": mode,
            "accounting_account_scope": runtime.get("accounting_account_scope") if isinstance(
                runtime.get("accounting_account_scope"), str) else "",
            "allow_live_orders": self._coerce_bool(runtime.get("allow_live_orders", False), False),
            "paper_enabled": self._coerce_bool(runtime.get("paper_enabled", True), True),
            "futures_mode": self._coerce_bool(runtime.get("futures_mode", False), False),
            "leverage_multiplier": self._clamp_float(runtime.get("leverage_multiplier", 1.0), 1.0, 5.0, 1.0),
            "kill_switch": self._coerce_bool(runtime.get("kill_switch", True), True),
            "max_daily_loss_usd": self._clamp_float(runtime.get("max_daily_loss_usd", 100.0), 1.0, 1_000_000.0, 100.0),
            "max_open_positions": self._coerce_int(runtime.get("max_open_positions", 5), 1, 200, 5),
            "max_portfolio_heat": self._clamp_float(runtime.get("max_portfolio_heat", 0.10), 0.01, 1.00, 0.10),
            "loop_seconds": self._clamp_float(runtime.get("loop_seconds", 5), 0.25, 60.0, 5.0),
            "max_position_usd": self._clamp_float(runtime.get("max_position_usd", 50.0), 1.0, 1_000_000.0, 50.0),
            "min_position_usd": self._clamp_float(runtime.get("min_position_usd", 5.0), 0.5, 100_000.0, 5.0),
            "reserve_usd": self._clamp_float(runtime.get("reserve_usd", 15.0), 0.0, 1_000_000.0, 15.0),
            "base_risk_fraction": self._clamp_float(runtime.get("base_risk_fraction", 0.20), 0.01, 1.00, 0.20),
            "pyramid_reinvestment_multiplier": self._clamp_float(runtime.get("pyramid_reinvestment_multiplier", 1.15), 0.50, 5.00, 1.15),
            "max_consecutive_order_failures": self._coerce_int(runtime.get("max_consecutive_order_failures", 8), 1, 500, 8),
            "order_failure_cooldown_sec": self._clamp_float(runtime.get("order_failure_cooldown_sec", 30), 1.0, 3_600.0, 30.0),
            "gate_override_enabled": self._coerce_bool(runtime.get("gate_override_enabled", False), False),
            "gate_override_min_confidence": self._clamp_float(runtime.get("gate_override_min_confidence", 0.60), 0.0, 1.0, 0.60),
            "gate_override_min_edge_bps": self._clamp_float(runtime.get("gate_override_min_edge_bps", 12.0), 0.0, 10_000.0, 12.0),
            "auto_convert_collateral": self._coerce_bool(runtime.get("auto_convert_collateral", False), False),
            "collateral_sell_fraction": self._clamp_float(runtime.get("collateral_sell_fraction", 0.10), 0.01, 0.50, 0.10),
            "collateral_convert_cooldown_sec": self._clamp_float(runtime.get("collateral_convert_cooldown_sec", 120), 5.0, 3600.0, 120.0),
            "fallback_buying_power_usd": self._clamp_float(runtime.get("fallback_buying_power_usd", 0.0), 0.0, 10_000_000.0, 0.0),
            "symbol_skip_cooldown_sec": self._clamp_float(runtime.get("symbol_skip_cooldown_sec", 45), 5.0, 3600.0, 45.0),
            "ticker_fail_cooldown_sec": self._clamp_float(runtime.get("ticker_fail_cooldown_sec", 5), 1.0, 300.0, 5.0),
            "min_order_cooldown_sec": self._clamp_float(runtime.get("min_order_cooldown_sec", 60), 5.0, 3600.0, 60.0),
            "capital_aware_ranking_enabled": self._coerce_bool(runtime.get("capital_aware_ranking_enabled", True), True),
            "capital_aware_scan_size": self._coerce_int(runtime.get("capital_aware_scan_size", 1000), 1, 10000, 1000),
            "pounce_edge_bps_bonus": self._clamp_float(runtime.get("pounce_edge_bps_bonus", 4.0), 0.0, 50.0, 4.0),
        }

        for key, value in runtime.items():
            if key not in normalized:
                normalized[key] = value

        # Keep min_position <= max_position regardless of user config order.
        if normalized["min_position_usd"] > normalized["max_position_usd"]:
            normalized["min_position_usd"] = normalized["max_position_usd"]

        # Asset conversion is never a paper-mode convenience. It remains
        # unavailable until the runtime is fully and explicitly live-armed.
        fully_live_armed = (
            normalized["mode"] == "live"
            and normalized["allow_live_orders"]
            and not normalized["paper_enabled"]
            and not normalized["kill_switch"]
        )
        if not fully_live_armed:
            normalized["auto_convert_collateral"] = False

        return normalized

    def can_place_live_order(self, runtime: Dict, realized_pnl_total: float, portfolio_heat: float, open_positions: int) -> Tuple[bool, str]:
        if bool(runtime.get("kill_switch", False)):
            return False, "kill_switch_enabled"

        mode = str(runtime.get("mode", "paper")).lower()
        allow_live = bool(runtime.get("allow_live_orders", False))

        if mode != "live" or not allow_live:
            return False, "live_orders_not_armed"

        # Prevent conflicting modes from passing by mistake.
        if bool(runtime.get("paper_enabled", False)):
            return False, "paper_mode_conflict"

        authority = validate_live_action_authority(
            runtime_path=self.runtime_file,
            receipt_path=self.action_receipt_file,
            ttl_seconds=self.action_receipt_ttl_sec,
        )
        if not authority["authorized"]:
            first_reason = str((authority.get("reasons") or ["unknown"])[0])
            return False, f"action_time_authority_required:{first_reason}"

        # The legacy cumulative argument remains API-compatible but is not daily evidence.
        daily = read_daily_loss_window(
            self.daily_loss_file, account_scope=runtime.get("accounting_account_scope"),
        )
        if not daily["valid"]:
            return False, "daily_loss_evidence_required:" + daily["reasons"][0]
        max_daily_loss = runtime.get("max_daily_loss_usd", 100.0)
        if (isinstance(max_daily_loss, bool) or not isinstance(max_daily_loss, (int, float))
                or max_daily_loss <= 0 or max_daily_loss > 1e18 or not math.isfinite(max_daily_loss)):
            return False, "invalid_max_daily_loss_usd"
        if Decimal(daily["day_pnl_usd"]) <= -Decimal(str(max_daily_loss)):
            return False, "max_daily_loss_reached"

        max_heat = runtime.get("max_portfolio_heat", 0.10)
        for value in (max_heat, portfolio_heat):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or value < 0 or value > 1e18 or not math.isfinite(value)):
                return False, "invalid_portfolio_heat"
        if portfolio_heat > max_heat:
            return False, "portfolio_heat_limit"

        max_open = runtime.get("max_open_positions", 5)
        if any(type(value) is not int or value < 0 for value in (open_positions, max_open)):
            return False, "invalid_position_count"
        if open_positions >= max_open:
            return False, "max_open_positions_reached"

        return True, "live_orders_armed"

    @staticmethod
    def now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()
