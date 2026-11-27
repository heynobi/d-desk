"""Built-in zero-dependency Signal Forward-Return Tester (`ddesk test-signals`).

Evaluates dated entries in `Researcher/claims/signals.jsonl` against cached/open
EOD prices over +30d, +90d, and +1Y horizons (and excess return vs benchmark),
so every signal's real forward base rate can be audited without external tools.
"""
from __future__ import annotations

import bisect
import datetime as dt

from ..common import VaultPaths, read_jsonl
from ..config import DeskConfig
from ..ledger import Book
from .prices import get_price_history


def _close_on_or_after(rows: list[list], target_date: str, max_gap_days: int = 14) -> float | None:
    if not rows:
        return None
    dates = [str(r[0]) for r in rows]
    idx = bisect.bisect_left(dates, target_date)
    if idx >= len(rows):
        return None
    d_act = dt.date.fromisoformat(dates[idx])
    d_tgt = dt.date.fromisoformat(target_date)
    if (d_act - d_tgt).days > max_gap_days:
        return None
    return float(rows[idx][1])


def _forward_ret(rows: list[list], start_date: str, horizon_days: int) -> float | None:
    p0 = _close_on_or_after(rows, start_date)
    if not p0 or p0 <= 0:
        return None
    end_date = (dt.date.fromisoformat(start_date) + dt.timedelta(days=horizon_days)).isoformat()
    p1 = _close_on_or_after(rows, end_date)
    if p1 is None:
        return None
    return round((p1 - p0) / p0, 4)


def test_signals_forward(
    vault: VaultPaths,
    cfg: DeskConfig,
    *,
    offline: bool = True,
) -> list[dict]:
    """Compute forward +30d / +90d / +1Y returns for every dated symbol-linked signal."""
    signals = read_jsonl(vault.researcher / "claims" / "signals.jsonl")
    book = Book(vault)
    bench_rows = get_price_history(vault, cfg, cfg.market.benchmark, refresh=not offline)

    results: list[dict] = []
    for sig in signals:
        date = str(sig.get("date") or "")[:10]
        syms = sig.get("symbols") or []
        if not date or not syms:
            continue
        for sym in syms:
            rows = get_price_history(vault, cfg, sym, instruments=book.instruments, refresh=not offline)
            r30 = _forward_ret(rows, date, 30)
            r90 = _forward_ret(rows, date, 90)
            r252 = _forward_ret(rows, date, 252)
            b90 = _forward_ret(bench_rows, date, 90)
            excess_90 = round(r90 - b90, 4) if (r90 is not None and b90 is not None) else None
            results.append(
                {
                    "id": sig.get("id", ""),
                    "date": date,
                    "symbol": sym,
                    "verdict": sig.get("verdict", ""),
                    "strength": sig.get("strength", 0),
                    "ret_30d": r30,
                    "ret_90d": r90,
                    "ret_1y": r252,
                    "excess_90d": excess_90,
                    "reported_backtest": sig.get("backtest") or {},
                }
            )
    return results
