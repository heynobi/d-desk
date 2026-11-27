"""Deterministic price-state snapshot per symbol (no LLM required).

Computes zone vs 52-week high/low, 200-day moving average distance,
trailing 13-week stock vs benchmark attribution, >=2-sigma outlier weeks,
and 20-day median traded value (for Auditor liquidity exit days).
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from ..common import format_money


@dataclass(frozen=True)
class PriceState:
    symbol: str
    as_of: str
    close: float
    high_52w: float
    low_52w: float
    pct_from_52w_high: float
    pct_vs_200dma: float | None
    ret_1m: float | None
    ret_3m: float | None
    ret_1y: float | None
    bench_ret_3m: float | None
    excess_ret_3m: float | None
    outlier_weeks_13w: int
    median_adv20: float | None  # 20-session median daily traded value in currency units


def _ret_over(closes: list[float], bars: int) -> float | None:
    if len(closes) <= bars or closes[-1 - bars] <= 0:
        return None
    return (closes[-1] - closes[-1 - bars]) / closes[-1 - bars]


def compute_price_state(
    symbol: str,
    rows: list[list],
    bench_rows: list[list] | None = None,
) -> PriceState | None:
    if not rows:
        return None

    as_of = str(rows[-1][0])
    closes = [float(r[1]) for r in rows]
    adj = [float(r[2]) if len(r) > 2 else float(r[1]) for r in rows]
    close = closes[-1]

    win_52w = closes[-252:]
    high_52w = max(win_52w)
    low_52w = min(win_52w)
    pct_from_high = (close - high_52w) / high_52w if high_52w > 0 else 0.0

    pct_vs_200 = None
    if len(closes) >= 200:
        sma200 = sum(closes[-200:]) / 200.0
        if sma200 > 0:
            pct_vs_200 = (close - sma200) / sma200

    ret_1m = _ret_over(adj, 21)
    ret_3m = _ret_over(adj, 63)
    ret_1y = _ret_over(adj, 252)

    bench_ret_3m = None
    excess_3m = None
    if bench_rows:
        b_adj = [float(r[2]) if len(r) > 2 else float(r[1]) for r in bench_rows]
        bench_ret_3m = _ret_over(b_adj, 63)
        if ret_3m is not None and bench_ret_3m is not None:
            excess_3m = ret_3m - bench_ret_3m

    # Count >= 2-sigma weekly moves in trailing 13 weeks (65 trading days)
    outlier_weeks = 0
    if len(adj) >= 70:
        weekly = [
            (adj[i] - adj[i - 5]) / adj[i - 5]
            for i in range(5, len(adj), 5)
            if adj[i - 5] > 0
        ]
        if len(weekly) >= 15:
            hist = weekly[-52:]
            mean = statistics.fmean(hist)
            stdev = statistics.pstdev(hist)
            if stdev > 1e-6:
                for w in weekly[-13:]:
                    if abs(w - mean) >= 2.0 * stdev:
                        outlier_weeks += 1

    # 20-session median traded value when volume column (index 3) is present
    adv20: float | None = None
    turnovers = [float(r[1]) * float(r[3]) for r in rows[-20:] if len(r) > 3 and r[3]]
    if len(turnovers) >= 5:
        adv20 = float(statistics.median(turnovers))

    return PriceState(
        symbol=symbol,
        as_of=as_of,
        close=round(close, 4),
        high_52w=round(high_52w, 4),
        low_52w=round(low_52w, 4),
        pct_from_52w_high=round(pct_from_high, 4),
        pct_vs_200dma=round(pct_vs_200, 4) if pct_vs_200 is not None else None,
        ret_1m=round(ret_1m, 4) if ret_1m is not None else None,
        ret_3m=round(ret_3m, 4) if ret_3m is not None else None,
        ret_1y=round(ret_1y, 4) if ret_1y is not None else None,
        bench_ret_3m=round(bench_ret_3m, 4) if bench_ret_3m is not None else None,
        excess_ret_3m=round(excess_3m, 4) if excess_3m is not None else None,
        outlier_weeks_13w=outlier_weeks,
        median_adv20=round(adv20, 2) if adv20 is not None else None,
    )


def _pct(val: float | None) -> str:
    return f"{val:+.1%}" if val is not None else "—"


def render_price_state_markdown(
    ps: PriceState,
    currency_symbol: str = "$",
    scale: str = "compact",
) -> str:
    adv_str = format_money(ps.median_adv20, currency_symbol, scale) if ps.median_adv20 else "n/a"
    lines = [
        f"### Price state · {ps.symbol} (as of {ps.as_of})",
        "",
        "| Close | vs 52W High | vs 200DMA | 1M | 3M | 1Y | 3M vs Bench | 2σ Weeks (13w) | Median ADV(20) |",
        "|---|---|---|---|---|---|---|---|---|",
        (
            f"| {currency_symbol}{ps.close:,.2f} | {_pct(ps.pct_from_52w_high)} | "
            f"{_pct(ps.pct_vs_200dma)} | {_pct(ps.ret_1m)} | {_pct(ps.ret_3m)} | "
            f"{_pct(ps.ret_1y)} | {_pct(ps.excess_ret_3m)} | {ps.outlier_weeks_13w} | {adv_str} |"
        ),
    ]
    return "\n".join(lines)
