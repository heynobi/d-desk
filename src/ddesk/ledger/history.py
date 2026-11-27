"""Trade-History Mirror: your unfiltered past behavior in any stock.

Surfaces every completed and open round, realized P&L, hold duration,
averaging-down bursts, and post-exit price drift (+30d / +90d / +252d)
so you confront your real habits before entering again.
"""
from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass, field

from ..common import format_money
from .replay import EPS, Book


@dataclass
class RoundSummary:
    round_num: int
    symbol: str
    opened: str
    closed: str | None  # None if still open
    hold_days: int
    buy_count: int
    sell_count: int
    peak_qty: float
    remaining_qty: float
    avg_buy_price: float
    avg_sell_price: float | None
    realized_pnl: float
    charges: float
    return_pct: float | None
    averaging_down_buys: int
    post_exit_30d_pct: float | None = None
    post_exit_90d_pct: float | None = None
    post_exit_252d_pct: float | None = None


@dataclass
class SymbolHistory:
    symbol: str
    rounds: list[RoundSummary] = field(default_factory=list)
    total_realized_pnl: float = 0.0
    total_charges: float = 0.0
    win_count: int = 0
    loss_count: int = 0
    avg_hold_days: float = 0.0
    early_exit_flags: list[str] = field(default_factory=list)


def _price_after_days(price_rows: list[list], exit_date: str, days: int) -> float | None:
    """Return close price on the first trading bar on/after `exit_date + days`."""
    if not price_rows:
        return None
    target = (dt.date.fromisoformat(exit_date) + dt.timedelta(days=days)).isoformat()
    dates = [r[0] for r in price_rows]
    idx = bisect.bisect_left(dates, target)
    if idx >= len(price_rows):
        return None
    actual = dt.date.fromisoformat(price_rows[idx][0])
    if (actual - dt.date.fromisoformat(target)).days > 14:
        return None
    return float(price_rows[idx][1])


def symbol_history(
    book: Book,
    symbol: str,
    price_rows: list[list] | None = None,
    today: str | None = None,
) -> SymbolHistory:
    """Build complete round-by-round behavioral history for `symbol`."""
    sym = book.canonical(symbol)
    replay = book.replay()
    sym_events = [e for e in replay.events if e.symbol == sym]
    price_rows = price_rows or []
    ref_today = dt.date.fromisoformat(today) if today else dt.date.today()

    rounds: list[RoundSummary] = []
    cur: dict | None = None

    def finalize_round(r: dict, closed_date: str | None) -> RoundSummary:
        d_open = dt.date.fromisoformat(r["opened"])
        d_end = dt.date.fromisoformat(closed_date) if closed_date else ref_today
        hold_days = max(0, (d_end - d_open).days)
        avg_buy = (r["buy_value"] / r["buy_qty"]) if r["buy_qty"] > EPS else 0.0
        avg_sell = (r["sell_value"] / r["sell_qty"]) if r["sell_qty"] > EPS else None
        ret_pct = None
        if closed_date and r["buy_value"] > EPS:
            ret_pct = r["realized_pnl"] / r["buy_value"]

        p30 = p90 = p252 = None
        if closed_date and avg_sell and avg_sell > EPS and price_rows:
            c30 = _price_after_days(price_rows, closed_date, 30)
            c90 = _price_after_days(price_rows, closed_date, 90)
            c252 = _price_after_days(price_rows, closed_date, 252)
            if c30 is not None:
                p30 = (c30 - avg_sell) / avg_sell
            if c90 is not None:
                p90 = (c90 - avg_sell) / avg_sell
            if c252 is not None:
                p252 = (c252 - avg_sell) / avg_sell

        return RoundSummary(
            round_num=len(rounds) + 1,
            symbol=sym,
            opened=r["opened"],
            closed=closed_date,
            hold_days=hold_days,
            buy_count=r["buy_count"],
            sell_count=r["sell_count"],
            peak_qty=round(r["peak_qty"], 4),
            remaining_qty=round(r["qty"], 4),
            avg_buy_price=round(avg_buy, 4),
            avg_sell_price=round(avg_sell, 4) if avg_sell is not None else None,
            realized_pnl=round(r["realized_pnl"], 2),
            charges=round(r["charges"], 2),
            return_pct=ret_pct,
            averaging_down_buys=r["avg_down"],
            post_exit_30d_pct=p30,
            post_exit_90d_pct=p90,
            post_exit_252d_pct=p252,
        )

    for ev in sym_events:
        if ev.kind == "fill" and ev.fill is not None:
            f = ev.fill
            if cur is None:
                cur = {
                    "opened": f.date,
                    "qty": 0.0,
                    "peak_qty": 0.0,
                    "buy_count": 0,
                    "sell_count": 0,
                    "buy_qty": 0.0,
                    "buy_value": 0.0,
                    "sell_qty": 0.0,
                    "sell_value": 0.0,
                    "realized_pnl": 0.0,
                    "charges": 0.0,
                    "last_buy_price": None,
                    "avg_down": 0,
                }
            cur["charges"] += f.charges
            if f.side == "buy":
                if cur["last_buy_price"] is not None and f.price < cur["last_buy_price"] * 0.99:
                    cur["avg_down"] += 1
                cur["last_buy_price"] = f.price
                cur["buy_count"] += 1
                cur["buy_qty"] += f.qty
                cur["buy_value"] += f.qty * f.price
            else:
                cur["sell_count"] += 1
                cur["sell_qty"] += f.qty
                cur["sell_value"] += f.qty * f.price
                cur["realized_pnl"] += ev.realized_pnl

            cur["qty"] = ev.qty_after
            cur["peak_qty"] = max(cur["peak_qty"], cur["qty"])

            if ev.qty_after <= EPS:
                rounds.append(finalize_round(cur, closed_date=f.date))
                cur = None
        elif ev.kind == "action" and cur is not None:
            cur["qty"] = ev.qty_after
            cur["peak_qty"] = max(cur["peak_qty"], cur["qty"])
            if ev.action and ev.action.kind in ("split", "bonus") and ev.action.ratio > 0:
                cur["buy_qty"] *= ev.action.ratio
                if cur["last_buy_price"] is not None:
                    cur["last_buy_price"] /= ev.action.ratio
            if ev.qty_after <= EPS:
                rounds.append(finalize_round(cur, closed_date=ev.date))
                cur = None

    if cur is not None:
        rounds.append(finalize_round(cur, closed_date=None))

    closed_rounds = [r for r in rounds if r.closed is not None]
    wins = sum(1 for r in closed_rounds if r.realized_pnl > 0)
    losses = sum(1 for r in closed_rounds if r.realized_pnl < 0)
    avg_hold = (
        sum(r.hold_days for r in closed_rounds) / len(closed_rounds)
        if closed_rounds
        else 0.0
    )

    flags: list[str] = []
    for r in closed_rounds:
        if r.post_exit_90d_pct is not None and r.post_exit_90d_pct >= 0.20:
            flags.append(
                f"Round #{r.round_num} (exited {r.closed}): stock rose {r.post_exit_90d_pct:+.0%} in the 90 days after exit."
            )
        elif r.post_exit_252d_pct is not None and r.post_exit_252d_pct >= 0.30:
            flags.append(
                f"Round #{r.round_num} (exited {r.closed}): stock rose {r.post_exit_252d_pct:+.0%} in the year after exit (early exit)."
            )
        if r.averaging_down_buys >= 2 and r.realized_pnl < 0:
            flags.append(
                f"Round #{r.round_num} ({r.opened} -> {r.closed}): averaged down {r.averaging_down_buys}x and closed at a loss."
            )

    return SymbolHistory(
        symbol=sym,
        rounds=rounds,
        total_realized_pnl=round(sum(r.realized_pnl for r in rounds), 2),
        total_charges=round(sum(r.charges for r in rounds), 2),
        win_count=wins,
        loss_count=losses,
        avg_hold_days=round(avg_hold, 1),
        early_exit_flags=flags,
    )


def _fmt_pct(val: float | None) -> str:
    return f"{val:+.1%}" if val is not None else "—"


def render_history_markdown(
    hist: SymbolHistory,
    currency_symbol: str = "$",
    scale: str = "compact",
) -> str:
    """Render a concise Markdown Trade-History Mirror block."""
    if not hist.rounds:
        return f"### Trade history · {hist.symbol}\n\nNo past fills on record."

    lines = [
        f"### Trade history · {hist.symbol}",
        "",
        (
            f"**Summary:** {len(hist.rounds)} round(s) · "
            f"{hist.win_count}W / {hist.loss_count}L closed · "
            f"Realized P&L **{format_money(hist.total_realized_pnl, currency_symbol, scale)}** · "
            f"Charges {format_money(hist.total_charges, currency_symbol, scale)} · "
            f"Avg closed hold {hist.avg_hold_days:.0f}d"
        ),
        "",
        "| # | Opened | Closed | Hold | Buys/Sells | Peak Qty | Avg Buy | Avg Sell | Realized P&L | Return | +30d | +90d | +1Y |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in hist.rounds:
        closed_str = r.closed or "OPEN"
        avg_buy = f"{currency_symbol}{r.avg_buy_price:,.2f}"
        avg_sell = f"{currency_symbol}{r.avg_sell_price:,.2f}" if r.avg_sell_price is not None else "—"
        pnl_str = format_money(r.realized_pnl, currency_symbol, scale)
        lines.append(
            f"| {r.round_num} | {r.opened} | {closed_str} | {r.hold_days}d | "
            f"{r.buy_count}/{r.sell_count} | {r.peak_qty:g} | {avg_buy} | {avg_sell} | "
            f"{pnl_str} | {_fmt_pct(r.return_pct)} | {_fmt_pct(r.post_exit_30d_pct)} | "
            f"{_fmt_pct(r.post_exit_90d_pct)} | {_fmt_pct(r.post_exit_252d_pct)} |"
        )

    if hist.early_exit_flags:
        lines.append("")
        lines.append("**Behavioral flags:**")
        for flag in hist.early_exit_flags:
            lines.append(f"- {flag}")

    return "\n".join(lines)
