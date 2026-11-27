"""Ordered, idempotent, zero-LLM pipeline runner (`ddesk run`).

Stages:
  1. reconcile      fills + corporate actions vs optional snapshot (Auditor)
  2. theses         validate macro theses & sync thesis_history.jsonl (Trader)
  3. cards          validate cards vs ledger, sync card_history.jsonl (Trader/Desk)
  4. universe       write money-blind Desk/.cache/universe.json (Researcher boundary)
  5. prices         fetch/cache open EOD prices + compute price_state (Researcher)
  6. card_blocks    refresh generated history & price_state blocks on cards
  7. allocation     no-hindsight Allocation.md + JSON (Auditor; blocked unless reconcile ok/unverified)
  8. survival       Survivorship report, drawdown, stress shocks (Auditor; needs allocation)
  9. relationships  Drivers <-> Theses <-> Holdings graph JSON (Desk/Trader)
 10. home           Desk/00 - Home.md summary & decisions banner (Desk)
"""
from __future__ import annotations

import time
import traceback
from dataclasses import asdict, dataclass, field

from ..common import (
    VaultPaths,
    format_money,
    replace_generated_block,
    today_tz,
    write_json,
    write_text_atomic,
)
from ..config import DeskConfig
from ..ledger import Book, render_history_markdown, run_reconcile, symbol_history
from ..portfolio import (
    build_relationships,
    compute_allocation,
    compute_survival,
    load_cards,
    load_theses,
    sync_card_history,
    sync_thesis_history,
    validate_cards,
    validate_theses,
)
from ..research import (
    build_universe,
    compute_price_state,
    get_price_history,
    ingest_sources,
    load_drivers,
    render_price_state_markdown,
)


@dataclass
class StageRecord:
    stage: str
    status: str  # ok | warn | blocked | skipped | failed
    note: str = ""
    seconds: float = 0.0


@dataclass
class PipelineResult:
    run_date: str
    stages: list[StageRecord] = field(default_factory=list)
    allocation: dict | None = None
    survival: dict | None = None
    relationships: dict | None = None

    def status_of(self, stage: str) -> str | None:
        for s in reversed(self.stages):
            if s.stage == stage:
                return s.status
        return None

    @property
    def has_failures(self) -> bool:
        return any(s.status in ("failed", "blocked") for s in self.stages)


def _render_home(
    cfg: DeskConfig,
    result: PipelineResult,
    card_problems: list,
    thesis_errors: list[str],
) -> str:
    sym = cfg.market.currency_symbol
    scale = cfg.market.display_scale
    lines = [
        f"# {cfg.vault.name} · Home",
        "",
        f"*Last run: {result.run_date}*",
        "",
        "## Pipeline Status",
        "",
        "| Stage | Status | Details |",
        "|---|---|---|",
    ]
    for st in result.stages:
        lines.append(f"| `{st.stage}` | **{st.status}** | {st.note} |")

    if result.allocation:
        al = result.allocation
        cov = al.get("thesis_coverage", {})
        lines += [
            "",
            "## Portfolio Snapshot",
            "",
            (
                f"- **Book value:** {format_money(al['book_value'], sym, scale)} "
                f"(Unrealized {format_money(al['unrealized_pnl'], sym, scale)}, {al['unrealized_pct']:+.1%})"
            ),
            (
                f"- **Thesis coverage:** {cov.get('confirmed_pct', 0):.0%} confirmed human thesis"
                + (
                    f" — missing confirmation: {', '.join(cov.get('unconfirmed_symbols', []))}"
                    if cov.get("unconfirmed_symbols")
                    else ""
                )
            ),
        ]

    lines += ["", "## Decisions & Discipline Alerts", ""]
    alerts: list[str] = []
    if result.survival:
        br = result.survival["breaches"]
        for b in br["single_name"]:
            alerts.append(
                f"**Cap breach (`{b['symbol']}`):** {b['pct']:.1%} vs {b['limit']:.0%} cap — new buys blocked."
            )
        for b in br["sector"]:
            alerts.append(
                f"**Sector cap (`{b['sector']}`):** {b['pct']:.1%} vs {b['limit']:.0%} cap."
            )
        for b in br["thesis"]:
            alerts.append(
                f"**Thesis concentration (`{b['thesis']}`):** {b['pct']:.1%} vs {b['limit']:.0%} cap."
            )
        dd = result.survival["drawdown"]
        if dd["state"] in ("alert", "alarm"):
            alerts.append(
                f"**Drawdown {dd['state'].upper()}:** current {dd['current_dd']:+.1%} (max {dd['max_dd']:+.1%})."
            )
    for p in card_problems:
        alerts.append(f"**Card `{p.symbol}` ({p.severity}):** {p.message}")
    for err in thesis_errors:
        alerts.append(f"**Thesis error:** {err}")

    if alerts:
        for a in alerts:
            lines.append(f"- {a}")
    else:
        lines.append("- No open alerts. All discipline checks pass.")

    return "\n".join(lines) + "\n"


def run_pipeline(
    vault: VaultPaths,
    cfg: DeskConfig,
    *,
    offline: bool = False,
    ingest: bool = False,
    quiet: bool = False,
) -> PipelineResult:
    """Execute all deterministic stages in fixed dependency order."""
    run_date = today_tz(cfg.vault.timezone)
    res = PipelineResult(run_date=run_date)
    ctx: dict = {}

    def run_stage(name: str, fn, *, needs: tuple[str, ...] = ()):
        missing = [n for n in needs if res.status_of(n) not in ("ok", "warn")]
        if missing:
            rec = StageRecord(name, "skipped", f"needs {', '.join(missing)}", 0.0)
            res.stages.append(rec)
            if not quiet:
                print(f"· {name}: skipped ({rec.note})")
            return
        t0 = time.monotonic()
        try:
            out = fn()
            status, note = out if isinstance(out, tuple) else ("ok", str(out or ""))
        except Exception as exc:  # noqa: BLE001 - isolate failing stages
            status, note = "failed", f"{type(exc).__name__}: {exc}"
            if not quiet:
                traceback.print_exc()
        rec = StageRecord(name, status, note, round(time.monotonic() - t0, 3))
        res.stages.append(rec)
        if not quiet:
            icon = "OK" if status == "ok" else "WARN" if status == "warn" else status.upper()
            print(f"[{icon}] {name}: {note}")

    def stage_reconcile():
        book = Book(vault)
        ctx["book"] = book
        rec = run_reconcile(vault, cfg, book=book, write=True)
        ctx["reconcile"] = rec
        note = f"status={rec.status} · fills_to={rec.fills_to or 'none'} · matched={rec.matched}/{rec.snapshot_names}"
        if rec.status == "ok":
            return "ok", note
        if rec.status == "unverified":
            return "warn", note + " (no snapshot)"
        return "blocked", note

    def stage_theses():
        drivers = load_drivers(vault)
        theses = load_theses(vault)
        ctx["drivers"] = drivers
        ctx["theses"] = theses
        errors = validate_theses(vault, theses)
        ctx["thesis_errors"] = errors
        logged = sync_thesis_history(vault, theses, run_date)
        note = f"{len(theses)} theses · {len(drivers)} drivers · +{logged} history"
        return ("warn" if errors else "ok"), (note + f" · {len(errors)} error(s)" if errors else note)

    def stage_cards():
        cards = load_cards(vault)
        ctx["cards"] = cards
        problems = validate_cards(
            vault,
            cards,
            book=ctx.get("book"),
            valid_theses=set((ctx.get("theses") or {}).keys()),
            valid_drivers=set((ctx.get("drivers") or {}).keys()),
            flag_untagged_holdings=cfg.review_cadence.flag_untagged_holdings,
        )
        ctx["card_problems"] = problems
        logged = sync_card_history(vault, cards, run_date)
        errs = sum(1 for p in problems if p.severity == "error")
        warns = sum(1 for p in problems if p.severity == "warn")
        note = f"{len(cards)} cards · +{logged} history · {errs} err / {warns} warn"
        return ("warn" if (errs or warns) else "ok"), note

    def stage_universe():
        uni = build_universe(vault, ctx.get("cards", {}), ctx.get("theses", {}), write=True)
        return "ok", f"{len(uni['symbols'])} symbols (money-blind)"

    def stage_prices():
        book: Book = ctx["book"]
        cards = ctx.get("cards", {})
        symbols = sorted(set(book.all_symbols()) | set(cards.keys()))
        refresh = not offline
        bench_rows = get_price_history(vault, cfg, cfg.market.benchmark, refresh=refresh)
        price_map: dict[str, list[list]] = {}
        price_states: dict = {}
        for sym in symbols:
            rows = get_price_history(vault, cfg, sym, instruments=book.instruments, refresh=refresh)
            price_map[sym] = rows
            ps = compute_price_state(sym, rows, bench_rows=bench_rows)
            if ps is not None:
                price_states[sym] = ps
        ctx["price_map"] = price_map
        ctx["price_states"] = price_states
        return "ok", f"{len(price_states)}/{len(symbols)} symbols priced"

    def stage_card_blocks():
        book: Book = ctx["book"]
        cards = ctx.get("cards", {})
        price_map = ctx.get("price_map", {})
        price_states = ctx.get("price_states", {})
        updated = 0
        for sym, card in cards.items():
            text = card.path.read_text(encoding="utf-8")
            new_text = text
            hist = symbol_history(book, sym, price_rows=price_map.get(sym), today=run_date)
            if "<!-- ddesk:history:start -->" in new_text:
                new_text = replace_generated_block(
                    new_text,
                    "history",
                    render_history_markdown(hist, cfg.market.currency_symbol, cfg.market.display_scale),
                )
            ps = price_states.get(sym)
            if ps is not None and "<!-- ddesk:price_state:start -->" in new_text:
                new_text = replace_generated_block(
                    new_text,
                    "price_state",
                    render_price_state_markdown(ps, cfg.market.currency_symbol, cfg.market.display_scale),
                )
            if new_text != text:
                write_text_atomic(card.path, new_text)
                updated += 1
        return "ok", f"refreshed {updated} card(s)"

    def stage_allocation():
        alloc = compute_allocation(
            vault,
            cfg,
            ctx["book"],
            ctx.get("cards", {}),
            ctx.get("theses", {}),
            ctx.get("price_map", {}),
            ctx["reconcile"],
            write=True,
        )
        res.allocation = alloc
        return (
            "ok",
            f"book={format_money(alloc['book_value'], cfg.market.currency_symbol, cfg.market.display_scale)} · "
            f"confirmed={alloc['thesis_coverage']['confirmed_pct']:.0%}",
        )

    def stage_survival():
        surv = compute_survival(
            vault,
            cfg,
            res.allocation,
            ctx["book"],
            ctx.get("price_states", {}),
            write=True,
        )
        res.survival = surv
        breach_cnt = sum(len(v) for v in surv["breaches"].values())
        return (
            "warn" if breach_cnt or surv["drawdown"]["state"] != "ok" else "ok",
            f"{breach_cnt} breach(es) · dd={surv['drawdown']['current_dd']:+.1%}",
        )

    def stage_relationships():
        rel = build_relationships(
            vault,
            ctx.get("drivers", {}),
            ctx.get("theses", {}),
            ctx.get("cards", {}),
            res.allocation,
            write=True,
        )
        res.relationships = rel
        return "ok", f"{len(rel['nodes'])} nodes · {len(rel['links'])} links"

    def stage_home():
        home_md = _render_home(
            cfg,
            res,
            ctx.get("card_problems", []),
            ctx.get("thesis_errors", []),
        )
        write_text_atomic(vault.desk / "00 - Home.md", home_md)
        return "ok", "wrote Desk/00 - Home.md"

    def stage_ingest():
        stats = ingest_sources(vault, offline=offline, tz_name=cfg.vault.timezone)
        return (
            "ok",
            f"{stats['active_sources']} active source(s) · +{stats['new_items']} new ({stats['total_items']} total)",
        )

    if ingest:
        run_stage("ingest", stage_ingest)
    run_stage("reconcile", stage_reconcile)
    run_stage("theses", stage_theses)
    run_stage("cards", stage_cards)
    run_stage("universe", stage_universe)
    run_stage("prices", stage_prices)
    run_stage("card_blocks", stage_card_blocks)
    run_stage("allocation", stage_allocation, needs=("reconcile",))
    run_stage("survival", stage_survival, needs=("allocation",))
    run_stage("relationships", stage_relationships)
    run_stage("home", stage_home)

    write_json(
        vault.cache / "run.json",
        {
            "run_date": res.run_date,
            "stages": [asdict(s) for s in res.stages],
        },
    )
    return res
