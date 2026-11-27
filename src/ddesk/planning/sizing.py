"""Rule-driven position sizing from `desk.toml` (`[budget.swing]`).

Supports `risk_pct` (risk a fixed % of swing pool per trade) and `fixed_ticket`
(fixed currency ticket per test/trade). Enforces remaining heat cap and ATR stop bounds.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..config import SwingBudgetConfig


@dataclass(frozen=True)
class SizingResult:
    mode: str
    entry: float
    stop: float
    risk_per_share: float
    shares: int
    position_value: float
    risk_amount: float
    be_trigger: float
    target_2r: float
    stop_atr: float | None
    stop_atr_ok: bool | None
    capped_by_heat: bool
    warnings: tuple[str, ...] = ()


def size_swing_trade(
    *,
    entry: float,
    stop: float,
    cfg: SwingBudgetConfig,
    open_heat: float = 0.0,
    atr_14: float | None = None,
) -> SizingResult:
    if entry <= 0 or stop <= 0:
        raise ValueError("entry and stop must be > 0")
    if entry <= stop:
        raise ValueError(f"entry ({entry}) must be above stop ({stop}) for a long plan")

    risk_per_share = entry - stop
    max_heat = cfg.pool * cfg.max_heat_pct
    remaining_heat = max(0.0, max_heat - open_heat)
    warnings: list[str] = []

    if cfg.sizing_mode == "fixed_ticket":
        raw_shares = math.floor(cfg.fixed_ticket / entry)
        raw_risk = raw_shares * risk_per_share
        capped_by_heat = raw_risk > remaining_heat
        if capped_by_heat and risk_per_share > 0:
            shares = math.floor(remaining_heat / risk_per_share)
        else:
            shares = raw_shares
    else:
        # risk_pct (default) or risk_ladder fallback
        target_risk = cfg.pool * cfg.risk_per_trade_pct
        allowed_risk = min(target_risk, remaining_heat)
        capped_by_heat = target_risk > remaining_heat
        shares = math.floor(allowed_risk / risk_per_share)

    if capped_by_heat:
        warnings.append(
            f"Sized down by remaining swing heat ({remaining_heat:,.2f} left of {max_heat:,.2f} cap)."
        )

    stop_atr: float | None = None
    stop_atr_ok: bool | None = None
    if atr_14 is not None and atr_14 > 0:
        stop_atr = round(risk_per_share / atr_14, 2)
        if stop_atr < cfg.stop_atr_min:
            stop_atr_ok = False
            warnings.append(
                f"Stop distance {stop_atr:.2f}x ATR is tighter than minimum {cfg.stop_atr_min:.2f}x ATR."
            )
        elif stop_atr > cfg.stop_atr_max:
            stop_atr_ok = True
            warnings.append(
                f"Stop distance {stop_atr:.2f}x ATR is wider than soft cap {cfg.stop_atr_max:.2f}x ATR."
            )
        else:
            stop_atr_ok = True

    return SizingResult(
        mode=cfg.sizing_mode,
        entry=round(entry, 4),
        stop=round(stop, 4),
        risk_per_share=round(risk_per_share, 4),
        shares=max(0, shares),
        position_value=round(max(0, shares) * entry, 2),
        risk_amount=round(max(0, shares) * risk_per_share, 2),
        be_trigger=round(entry + cfg.breakeven_move_r * risk_per_share, 4),
        target_2r=round(entry + 2.0 * risk_per_share, 4),
        stop_atr=stop_atr,
        stop_atr_ok=stop_atr_ok,
        capped_by_heat=capped_by_heat,
        warnings=tuple(warnings),
    )
