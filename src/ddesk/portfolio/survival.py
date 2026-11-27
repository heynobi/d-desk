"""Auditor Survivorship Engine (Goal #1: Survivorship).

Checks mechanical limits configured in `desk.toml`:
  - Per-name, sector, and thesis concentration caps
  - Cashflow-adjusted time-weighted drawdown vs alert/alarm thresholds
  - Liquidity exit days at 10% of 20-day median traded value
  - Cutthroat stress shocks (-40% top name, -30% top sector, -30% weakening theses)
  - Mechanical pre-trade Buy Gate (`evaluate_buy_gate`) returning cleared or vetoed
"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field

from ..common import VaultPaths, format_money, read_json, write_json, write_text_atomic
from ..config import DeskConfig
from ..ledger.replay import Book
from ..research.price_state import PriceState


@dataclass(frozen=True)
class GateCheck:
    rule: str
    status: str  # "PASS" | "WARN" | "VETO"
    detail: str


@dataclass(frozen=True)
class GateVerdict:
    symbol: str
    verdict: str  # "CLEARED" | "VETOED"
    checks: list[GateCheck] = field(default_factory=list)


def _daily_flows(book: Book) -> dict[str, float]:
    """Net external cash put into (+) or taken out of (-) positions per day."""
    flows: dict[str, float] = {}
    for f in book.fills:
        val = f.qty * f.price * (1.0 if f.side == "buy" else -1.0)
        flows[f.date] = flows.get(f.date, 0.0) + val
    return flows


def compute_drawdown(daily: dict[str, dict[str, float]], book: Book) -> dict:
    """Cashflow-adjusted time-weighted drawdown (deposits/withdrawals never look like losses)."""
    days = sorted(daily.keys())
    if len(days) < 2:
        return {"status": "unmeasured", "current_dd": 0.0, "max_dd": 0.0, "max_dd_date": None, "series": []}

    flows = _daily_flows(book)
    flow_days = sorted(flows.keys())
    totals = {d: sum(v for v in daily[d].values() if isinstance(v, (int, float))) for d in days}

    idx = 1.0
    peak = 1.0
    max_dd = 0.0
    max_dd_date = days[0]
    prev = totals[days[0]]
    j = 0
    while j < len(flow_days) and flow_days[j] <= days[0]:
        j += 1

    series: list[dict] = [{"date": days[0], "index": 1.0, "drawdown": 0.0, "book_value": round(prev, 2)}]
    for d in days[1:]:
        flow = 0.0
        while j < len(flow_days) and flow_days[j] <= d:
            flow += flows[flow_days[j]]
            j += 1
        if prev > 100.0:
            r = (totals[d] - flow) / prev - 1.0
            # Guard against extreme data glitches (> +-50% single step)
            if -0.50 < r < 0.50:
                idx *= 1.0 + r
        prev = totals[d]
        peak = max(peak, idx)
        dd = (idx / peak) - 1.0
        if dd < max_dd:
            max_dd = dd
            max_dd_date = d
        series.append({"date": d, "index": round(idx, 4), "drawdown": round(dd, 4), "book_value": round(prev, 2)})

    current_dd = series[-1]["drawdown"]
    return {
        "status": "ok",
        "current_dd": round(current_dd, 4),
        "max_dd": round(max_dd, 4),
        "max_dd_date": max_dd_date,
        "series": series,
    }


def compute_survival(
    vault: VaultPaths,
    cfg: DeskConfig,
    alloc: dict,
    book: Book,
    price_states: dict[str, PriceState],
    *,
    daily: dict[str, dict[str, float]] | None = None,
    write: bool = True,
) -> dict:
    """Compute the full Survivorship report against `desk.toml` limits."""
    sv = cfg.survival
    shocks = sv.stress_shocks
    book_val = float(alloc.get("book_value") or 0.0)
    denom = book_val if book_val > 0 else 1.0

    companies = alloc.get("tables", {}).get("company", [])
    sectors = alloc.get("tables", {}).get("sector", [])
    theses = alloc.get("tables", {}).get("thesis", [])

    name_breaches = [
        {"symbol": r["group"], "pct": r["pct"], "limit": sv.max_single_name_pct, "value": r["value"]}
        for r in companies
        if r.get("pct", 0.0) > sv.max_single_name_pct
    ]
    sector_breaches = [
        {"sector": r["group"], "pct": r["pct"], "limit": sv.max_sector_pct, "value": r["value"]}
        for r in sectors
        if r.get("pct", 0.0) > sv.max_sector_pct
    ]
    thesis_breaches = [
        {"thesis": r["group"], "pct": r["pct"], "limit": sv.max_thesis_pct, "value": r["value"]}
        for r in theses
        if r["group"] not in ("company", "untagged") and r.get("pct", 0.0) > sv.max_thesis_pct
    ]

    # Liquidity exit days at 10% of 20-day median traded value
    liq_rows: list[dict] = []
    liq_breaches: list[dict] = []
    for r in companies:
        ps = price_states.get(r["group"])
        if ps and ps.median_adv20 and ps.median_adv20 > 0:
            days = r["value"] / (0.10 * ps.median_adv20)
            row = {
                "symbol": r["group"],
                "value": r["value"],
                "adv20": ps.median_adv20,
                "exit_days": round(days, 2),
            }
            liq_rows.append(row)
            if days > sv.liquidity_exit_days:
                liq_breaches.append(row)
    liq_rows.sort(key=lambda x: -x["exit_days"])

    # Time-weighted drawdown
    daily_data = daily if daily is not None else read_json(vault.cache / "allocation_daily.json", {})
    dd = compute_drawdown(daily_data, book)
    dd_state = "ok"
    if dd["current_dd"] <= sv.drawdown_alarm_pct:
        dd_state = "alarm"
    elif dd["current_dd"] <= sv.drawdown_alert_pct:
        dd_state = "alert"

    # Stress shocks
    top_name_shocks = [
        {
            "symbol": r["group"],
            "shock_pct": -shocks.single_name_drop,
            "loss": round(r["value"] * shocks.single_name_drop, 2),
            "book_impact_pct": round((r["value"] * shocks.single_name_drop) / denom, 4),
        }
        for r in companies[:5]
    ]
    top_sector = sectors[0] if sectors else None
    sector_shock = (
        {
            "sector": top_sector["group"],
            "shock_pct": -shocks.largest_sector_drop,
            "loss": round(top_sector["value"] * shocks.largest_sector_drop, 2),
            "book_impact_pct": round((top_sector["value"] * shocks.largest_sector_drop) / denom, 4),
        }
        if top_sector
        else None
    )
    weak_theses = [t for t in theses if t.get("status") in ("weakening", "broken")]
    weak_val = sum(t["value"] for t in weak_theses)
    weak_shock = {
        "theses": [t["group"] for t in weak_theses],
        "shock_pct": -shocks.weakening_thesis_drop,
        "loss": round(weak_val * shocks.weakening_thesis_drop, 2),
        "book_impact_pct": round((weak_val * shocks.weakening_thesis_drop) / denom, 4),
    }

    payload = {
        "as_of": alloc.get("as_of"),
        "currency_symbol": cfg.market.currency_symbol,
        "display_scale": cfg.market.display_scale,
        "limits": {
            "max_single_name_pct": sv.max_single_name_pct,
            "max_sector_pct": sv.max_sector_pct,
            "max_thesis_pct": sv.max_thesis_pct,
            "drawdown_alert_pct": sv.drawdown_alert_pct,
            "drawdown_alarm_pct": sv.drawdown_alarm_pct,
            "liquidity_exit_days": sv.liquidity_exit_days,
        },
        "breaches": {
            "single_name": name_breaches,
            "sector": sector_breaches,
            "thesis": thesis_breaches,
            "liquidity": liq_breaches,
        },
        "drawdown": {**dd, "state": dd_state},
        "liquidity": liq_rows,
        "stress_shocks": {
            "top_names": top_name_shocks,
            "largest_sector": sector_shock,
            "weakening_theses": weak_shock,
        },
        "unconfirmed_holdings": alloc.get("thesis_coverage", {}).get("unconfirmed_symbols", []),
    }

    if write:
        write_json(vault.cache / "survival.json", payload)
        write_text_atomic(vault.auditor / "reports" / "Survival.md", render_survival_markdown(payload))

    return payload


def evaluate_buy_gate(
    symbol: str,
    add_value: float,
    alloc: dict,
    cfg: DeskConfig,
    book: Book,
    *,
    today: str,
    sector: str | None = None,
) -> GateVerdict:
    """Mechanical Auditor Survivorship Veto Gate for any proposed buy/add."""
    sym = book.canonical(symbol)
    sv = cfg.survival
    checks: list[GateCheck] = []

    book_val = float(alloc.get("book_value") or 0.0)
    base_cap = max(book_val + add_value, cfg.budget.total_capital, 1.0)
    companies = {r["group"]: r for r in alloc.get("tables", {}).get("company", [])}
    cur_val = companies[sym]["value"] if sym in companies else 0.0
    post_pct = (cur_val + add_value) / base_cap

    if post_pct > sv.max_single_name_pct:
        checks.append(
            GateCheck(
                "single_name_cap",
                "VETO",
                f"{sym} would reach {post_pct:.1%} of capital (limit {sv.max_single_name_pct:.0%}).",
            )
        )
    else:
        checks.append(
            GateCheck(
                "single_name_cap",
                "PASS",
                f"{sym} post-buy weight {post_pct:.1%} <= {sv.max_single_name_pct:.0%} cap.",
            )
        )

    # Sector cap check
    sec = sector or (companies[sym]["sector"] if sym in companies else None)
    if sec:
        sectors = {r["group"]: r for r in alloc.get("tables", {}).get("sector", [])}
        sec_val = sectors[sec]["value"] if sec in sectors else 0.0
        post_sec = (sec_val + add_value) / base_cap
        if post_sec > sv.max_sector_pct:
            checks.append(
                GateCheck(
                    "sector_cap",
                    "VETO",
                    f"Sector '{sec}' would reach {post_sec:.1%} (limit {sv.max_sector_pct:.0%}).",
                )
            )
        else:
            checks.append(
                GateCheck(
                    "sector_cap",
                    "PASS",
                    f"Sector '{sec}' post-buy {post_sec:.1%} <= {sv.max_sector_pct:.0%} cap.",
                )
            )

    # Re-entry cooldown after a losing exit (anti-revenge-trading)
    if sv.reentry_cooldown_days > 0:
        replay = book.replay()
        loss_sells = [
            ev for ev in replay.events
            if ev.symbol == sym and ev.kind == "fill" and ev.fill and ev.fill.side == "sell" and ev.realized_pnl < 0
        ]
        if loss_sells:
            last_loss = dt.date.fromisoformat(loss_sells[-1].date)
            days_since = (dt.date.fromisoformat(today) - last_loss).days
            if 0 <= days_since < sv.reentry_cooldown_days:
                checks.append(
                    GateCheck(
                        "reentry_cooldown",
                        "VETO",
                        f"Closed {sym} at a loss {days_since}d ago on {loss_sells[-1].date} "
                        f"(cooldown {sv.reentry_cooldown_days}d).",
                    )
                )
            else:
                checks.append(
                    GateCheck("reentry_cooldown", "PASS", f"Last losing exit was {days_since}d ago.")
                )
        else:
            checks.append(GateCheck("reentry_cooldown", "PASS", "No recent losing exit."))

    verdict = "VETOED" if any(c.status == "VETO" for c in checks) else "CLEARED"
    return GateVerdict(symbol=sym, verdict=verdict, checks=checks)


def render_survival_markdown(surv: dict) -> str:
    sym = surv.get("currency_symbol", "$")
    scale = surv.get("display_scale", "compact")
    br = surv["breaches"]
    dd = surv["drawdown"]

    lines = [
        f"# Survivorship Report (as of {surv.get('as_of')})",
        "",
        (
            f"**Drawdown:** current {dd['current_dd']:+.1%} · max {dd['max_dd']:+.1%} "
            f"(on {dd.get('max_dd_date') or '—'}) · status **{dd['state'].upper()}**"
        ),
        "",
        "## Active Limit Breaches (Block New Buys — Never Force Sales)",
        "",
    ]

    if not any(br.values()):
        lines.append("- None. All survivorship limits are within bounds.")
    else:
        for b in br["single_name"]:
            lines.append(
                f"- **Single-name cap:** `{b['symbol']}` is {b['pct']:.1%} "
                f"(limit {b['limit']:.0%}, value {format_money(b['value'], sym, scale)})."
            )
        for b in br["sector"]:
            lines.append(
                f"- **Sector cap:** `{b['sector']}` is {b['pct']:.1%} "
                f"(limit {b['limit']:.0%}, value {format_money(b['value'], sym, scale)})."
            )
        for b in br["thesis"]:
            lines.append(
                f"- **Thesis cap:** `{b['thesis']}` is {b['pct']:.1%} "
                f"(limit {b['limit']:.0%}, value {format_money(b['value'], sym, scale)})."
            )
        for b in br["liquidity"]:
            lines.append(
                f"- **Liquidity:** `{b['symbol']}` needs {b['exit_days']:.1f} days to exit at 10% ADV."
            )

    if surv.get("unconfirmed_holdings"):
        lines += [
            "",
            "## Unconfirmed Holdings (Missing Confirmed Human Thesis)",
            "",
            "- " + ", ".join(f"`{s}`" for s in surv["unconfirmed_holdings"]),
        ]

    lines += [
        "",
        "## Cutthroat Stress Shocks",
        "",
        "| Scenario | Estimated Loss | Book Impact |",
        "|---|---|---|",
    ]
    for sh in surv["stress_shocks"]["top_names"]:
        lines.append(
            f"| `{sh['symbol']}` {sh['shock_pct']:.0%} | "
            f"{format_money(sh['loss'], sym, scale)} | {-sh['book_impact_pct']:.1%} |"
        )
    sec_sh = surv["stress_shocks"]["largest_sector"]
    if sec_sh:
        lines.append(
            f"| Largest sector (`{sec_sh['sector']}`) {sec_sh['shock_pct']:.0%} | "
            f"{format_money(sec_sh['loss'], sym, scale)} | {-sec_sh['book_impact_pct']:.1%} |"
        )

    return "\n".join(lines) + "\n"
