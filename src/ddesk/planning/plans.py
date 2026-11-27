"""Plain-text Trade Plan generator & swing sleeve tracker (`Trader/plans/P-YYYYMMDD-NN <SYMBOL>.md`).

Zero SQLite — every plan is human-readable Markdown with structured frontmatter,
automatically embedding:
  1. Mandatory Trade-History Mirror (your past behavior in the stock)
  2. Position sizing from `desk.toml`
  3. Mechanical Auditor Survivorship Gate verdict (CLEARED or VETOED)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..common import (
    VaultPaths,
    format_money,
    split_frontmatter,
    today_tz,
    write_text_atomic,
)
from ..config import DeskConfig
from ..ledger import Book, render_history_markdown, symbol_history
from ..portfolio.survival import GateCheck, GateVerdict, evaluate_buy_gate
from ..research.prices import get_price_history
from .handoffs import log_handoff
from .sizing import SizingResult, size_swing_trade


@dataclass(frozen=True)
class PlanRecord:
    id: str
    path: Path
    symbol: str
    playbook: str
    status: str
    created: str
    entry: float
    stop: float
    target: float
    shares: int
    risk_amount: float
    compliant: str = "pending"
    realized_r: float | None = None


def _to_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _to_int(val, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def load_plans(vault: VaultPaths) -> list[PlanRecord]:
    if not vault.plans_dir.is_dir():
        return []
    out: list[PlanRecord] = []
    for md in sorted(vault.plans_dir.glob("*.md")):
        if md.name.startswith(".") or md.stem.upper().startswith("TEMPLATE"):
            continue
        fm, _, _ = split_frontmatter(md.read_text(encoding="utf-8"))
        pid = str(fm.get("id") or md.stem.split(" ", 1)[0])
        sym = str(fm.get("symbol") or "").upper()
        if not sym:
            continue
        rr = fm.get("realized_r")
        out.append(
            PlanRecord(
                id=pid,
                path=md,
                symbol=sym,
                playbook=str(fm.get("playbook") or "swing").lower(),
                status=str(fm.get("status") or "proposed").lower(),
                created=str(fm.get("created") or ""),
                entry=_to_float(fm.get("entry")),
                stop=_to_float(fm.get("stop")),
                target=_to_float(fm.get("target")),
                shares=_to_int(fm.get("shares")),
                risk_amount=_to_float(fm.get("risk_amount")),
                compliant=str(fm.get("compliant") or "pending"),
                realized_r=_to_float(rr) if rr not in ("", None) else None,
            )
        )
    return out


def swing_sleeve_summary(vault: VaultPaths, book: Book) -> dict:
    """Compute live swing sleeve heat, open count, and realized swing P&L."""
    plans = load_plans(vault)
    open_plans = [p for p in plans if p.playbook == "swing" and p.status == "open"]
    open_heat = sum(p.risk_amount for p in open_plans)

    # Realized P&L from fills explicitly tagged `swing`
    swing_pnl = 0.0
    replay = book.replay()
    for ev in replay.events:
        if ev.kind == "fill" and ev.fill and ev.fill.playbook_tag == "swing" and ev.fill.side == "sell":
            swing_pnl += ev.realized_pnl

    closed_plans = [p for p in plans if p.playbook == "swing" and p.status == "closed"]
    compliant_closed = sum(1 for p in closed_plans if p.compliant.upper() == "Y")

    return {
        "open_count": len(open_plans),
        "open_heat": round(open_heat, 2),
        "realized_pnl": round(swing_pnl, 2),
        "closed_count": len(closed_plans),
        "compliant_closed": compliant_closed,
    }


def _next_plan_id(vault: VaultPaths, today: str) -> str:
    compact = today.replace("-", "")
    prefix = f"P-{compact}-"
    existing = [
        p.name for p in vault.plans_dir.glob(f"{prefix}*.md")
    ] if vault.plans_dir.is_dir() else []
    seq = len(existing) + 1
    while any(name.startswith(f"{prefix}{seq:02d}") for name in existing):
        seq += 1
    return f"{prefix}{seq:02d}"


def create_trade_plan(
    vault: VaultPaths,
    cfg: DeskConfig,
    *,
    symbol: str,
    entry: float,
    stop: float,
    invalidation: str,
    thesis: str = "",
    sector: str | None = None,
    playbook: str = "swing",
    atr_14: float | None = None,
    time_stop_days: int = 20,
    alloc: dict | None = None,
    date: str | None = None,
    write: bool = True,
) -> tuple[PlanRecord, SizingResult, GateVerdict]:
    """Run all mechanical checks (Mirror + Sizing + Auditor Veto Gate) and write a plain-text plan."""
    if not invalidation.strip():
        raise ValueError("Trader Charter violation: write explicit `invalidation` ('Sell if') before sizing.")

    today = date or today_tz(cfg.vault.timezone)
    book = Book(vault)
    sym = book.canonical(symbol)
    sleeve = swing_sleeve_summary(vault, book)

    sizing = size_swing_trade(
        entry=entry,
        stop=stop,
        cfg=cfg.budget.swing,
        open_heat=sleeve["open_heat"],
        atr_14=atr_14,
    )

    # Combine Auditor survivorship checks + swing sleeve guardrails
    alloc_data = alloc or {"book_value": 0.0, "tables": {"company": [], "sector": []}}
    base_gate = evaluate_buy_gate(
        sym,
        sizing.position_value,
        alloc_data,
        cfg,
        book,
        today=today,
        sector=sector,
    )
    checks: list[GateCheck] = list(base_gate.checks)

    if playbook == "swing":
        sw = cfg.budget.swing
        if not sw.enabled:
            checks.append(GateCheck("swing_enabled", "VETO", "Swing playbook is disabled in desk.toml."))
        if sleeve["open_count"] >= sw.max_open_positions:
            checks.append(
                GateCheck(
                    "max_open_swing",
                    "VETO",
                    f"Already at {sleeve['open_count']}/{sw.max_open_positions} open swing positions.",
                )
            )
        if sleeve["realized_pnl"] <= sw.circuit_breaker_loss:
            checks.append(
                GateCheck(
                    "swing_circuit_breaker",
                    "VETO",
                    f"Realized swing P&L ({sleeve['realized_pnl']:,.2f}) hit circuit breaker ({sw.circuit_breaker_loss:,.2f}).",
                )
            )
        if sizing.shares <= 0:
            checks.append(
                GateCheck("sizing_shares", "VETO", "Calculated position size is 0 shares (insufficient heat or budget).")
            )
        if sizing.stop_atr_ok is False:
            checks.append(
                GateCheck(
                    "stop_atr_floor",
                    "VETO",
                    f"Stop distance {sizing.stop_atr:.2f}x ATR < minimum {sw.stop_atr_min:.2f}x ATR.",
                )
            )

    verdict = GateVerdict(
        symbol=sym,
        verdict="VETOED" if any(c.status == "VETO" for c in checks) else "CLEARED",
        checks=checks,
    )

    plan_id = _next_plan_id(vault, today)
    status = "vetoed" if verdict.verdict == "VETOED" else "proposed"
    plan_path = vault.plans_dir / f"{plan_id} {sym}.md"

    price_rows = get_price_history(vault, cfg, sym, instruments=book.instruments, refresh=False)
    hist = symbol_history(book, sym, price_rows=price_rows, today=today)
    hist_md = render_history_markdown(hist, cfg.market.currency_symbol, cfg.market.display_scale)

    cur = cfg.market.currency_symbol
    scale = cfg.market.display_scale
    gate_lines = "\n".join(f"- **[{c.status}] `{c.rule}`:** {c.detail}" for c in verdict.checks)
    warn_block = (
        "\n".join(f"- {w}" for w in sizing.warnings) if sizing.warnings else "- None."
    )

    content = f"""---
type: swing-plan
id: {plan_id}
symbol: {sym}
playbook: {playbook}
status: {status}
created: {today}
entry: {sizing.entry}
stop: {sizing.stop}
target: {sizing.target_2r}
shares: {sizing.shares}
risk_amount: {sizing.risk_amount}
time_stop_days: {time_stop_days}
compliant: pending
exit_reason: ""
realized_r: ""
---

# {plan_id} · {sym} ({verdict.verdict})

## 1 · Anti-Thesis & Invalidation (Required Before Sizing)
- **Thesis:** {thesis.strip() or "(Fill in thesis or link Trader/cards/" + sym + ".md)"}
- **Sell if / Invalidation:** {invalidation.strip()}

## 2 · Sizing & Levels ({sizing.mode})

| Field | Value |
|---|---|
| Entry | {cur}{sizing.entry:,.2f} |
| Hard Stop | {cur}{sizing.stop:,.2f} (risk/sh {cur}{sizing.risk_per_share:,.2f}) |
| Shares | {sizing.shares} |
| Position Value | {format_money(sizing.position_value, cur, scale)} |
| Risk at Stop | {format_money(sizing.risk_amount, cur, scale)} |
| Breakeven Move | {cur}{sizing.be_trigger:,.2f} |
| 2R Target | {cur}{sizing.target_2r:,.2f} |
| Time Stop | {time_stop_days} sessions |

**Sizing warnings:**
{warn_block}

## 3 · Auditor Survivorship Gate: **{verdict.verdict}**

{gate_lines}

## 4 · Trade-History Mirror (Mandatory)

<!-- ddesk:history:start -->
{hist_md}
<!-- ddesk:history:end -->
"""

    record = PlanRecord(
        id=plan_id,
        path=plan_path,
        symbol=sym,
        playbook=playbook,
        status=status,
        created=today,
        entry=sizing.entry,
        stop=sizing.stop,
        target=sizing.target_2r,
        shares=sizing.shares,
        risk_amount=sizing.risk_amount,
    )

    if write:
        write_text_atomic(plan_path, content)
        log_handoff(
            vault,
            item_id=plan_id,
            status="proposed",
            actor="trader",
            note=f"{sym} {playbook} entry={sizing.entry} stop={sizing.stop} shares={sizing.shares}",
            tz_name=cfg.vault.timezone,
        )
        log_handoff(
            vault,
            item_id=plan_id,
            status="vetoed" if verdict.verdict == "VETOED" else "cleared",
            actor="auditor",
            note="; ".join(c.detail for c in verdict.checks if c.status == "VETO") or "All survivorship limits passed",
            tz_name=cfg.vault.timezone,
        )

    return record, sizing, verdict
