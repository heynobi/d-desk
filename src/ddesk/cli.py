"""Command-line interface for `ddesk` (Decision Desk).

Commands:
  - ddesk init [DIR] [--demo] [--force]
  - ddesk init-agents [--vault DIR] [--target all|claude|agents] [--force]
  - ddesk check [--vault DIR]
  - ddesk reconcile [--vault DIR] [--no-write]
  - ddesk positions [--vault DIR] [--as-of YYYY-MM-DD]
  - ddesk history <SYMBOL> [--vault DIR]
  - ddesk run [--vault DIR] [--offline] [--ingest]
  - ddesk allocation [--vault DIR] [--as-of YYYY-MM-DD]
  - ddesk survival [--vault DIR]
  - ddesk gate <SYMBOL> <ADD_AMOUNT> [--vault DIR]
  - ddesk plan <SYMBOL> --entry E --stop S --invalidation "..." [--vault DIR]
  - ddesk handoff <ID> --status S --actor A [--note "..."] [--vault DIR]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .agents import install_agent_pack
from .common import format_money, read_json, resolve_vault, today_tz
from .config import load_config
from .ledger import Book, render_history_markdown, run_reconcile, symbol_history
from .manifest import validate_manifest
from .pipeline import run_pipeline
from .planning import (
    VALID_BACKTEST_KINDS,
    VALID_BACKTEST_STATUSES,
    VALID_STATUSES,
    create_trade_plan,
    load_backtests,
    log_backtest,
    log_handoff,
)
from .portfolio import (
    compute_allocation,
    evaluate_buy_gate,
    load_cards,
    load_theses,
    render_allocation_markdown,
    render_survival_markdown,
)
from .research import get_price_history, test_signals_forward
from .scaffold import init_vault
from .ui import serve_board


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.dir)
    try:
        vault = init_vault(target, demo=args.demo, force=args.force)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    kind = "demo vault" if args.demo else "starter vault"
    print(f"Initialized d-desk {kind} at {vault.root}")
    print(f"Next: ddesk run --vault {vault.root}" + (" --offline" if args.demo else ""))
    return 0


def _cmd_init_agents(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    counts = install_agent_pack(vault, target=args.target, force=args.force)
    print(
        f"Installed d-desk agent pack into {vault.root} (target={args.target}): "
        f"{counts['charters']} charter(s), {counts['hooks']} hook(s), {counts['skills']} skill install(s)."
    )
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    manifest_errors = validate_manifest(vault.manifest_file)
    book = Book(vault)

    problems = [*manifest_errors, *book.errors]
    if problems:
        print(f"CHECK FAILED ({len(problems)} issue(s)) in {vault.root}:")
        for p in problems:
            print(f"  - {p}")
        return 1

    print(
        f"OK · {cfg.vault.name} ({cfg.market.currency}) · "
        f"{len(book.fills)} fills · {len(book.actions)} corporate actions · "
        f"manifest valid"
    )
    return 0


def _cmd_reconcile(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    res = run_reconcile(vault, cfg, write=not args.no_write)

    print(
        f"Reconcile: {res.status.upper()} (mode={res.mode}) · "
        f"fills_to={res.fills_to or 'none'} · "
        f"snapshot={res.snapshot_as_of or 'none'} · "
        f"matched={res.matched}/{res.snapshot_names}"
    )
    for err in res.errors:
        print(f"  [ERROR] {err}")
    for gap in res.oversold_gaps:
        print(
            f"  [OVERSOLD] {gap['date']} {gap['symbol']}: sold {gap['sold_qty']:g}, "
            f"held {gap['held_before']:g} (shortfall {gap['shortfall']:g})"
        )
    for gap in res.gaps:
        print(
            f"  [MISMATCH] {gap['symbol']}: snapshot={gap['snapshot']:g} vs "
            f"ledger={gap['ledger']:g} ({gap['kind']})"
        )
    for prov in res.provisional_actions:
        print(
            f"  [PROVISIONAL] {prov['date']} {prov['symbol']} ({prov['kind']}): {prov['evidence']}"
        )

    return 0 if res.allows_money_reports else 2


def _cmd_positions(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    book = Book(vault)
    positions = book.open_positions(as_of=args.as_of)

    if not positions:
        print("No open positions.")
        return 0

    sym = cfg.market.currency_symbol
    scale = cfg.market.display_scale
    header = f"Open positions ({args.as_of or 'latest'}) · {cfg.vault.name}"
    print(header)
    print("-" * len(header))
    print(f"{'Symbol':<12} {'Qty':>10} {'Avg Cost':>12} {'Cost Basis':>14} {'Sector':<16}")
    total_cost = 0.0
    for ticker in sorted(positions):
        pos = positions[ticker]
        inst = book.instruments.get(ticker)
        sector = inst.sector if inst else "Unclassified"
        total_cost += pos.cost_basis
        print(
            f"{ticker:<12} {pos.qty:>10.2f} {sym + f'{pos.avg_cost:,.2f}':>12} "
            f"{format_money(pos.cost_basis, sym, scale):>14} {sector:<16}"
        )
    print("-" * len(header))
    print(f"{'Total cost':<36} {format_money(total_cost, sym, scale):>14}")
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    book = Book(vault)
    canonical = book.canonical(args.symbol)

    price_rows = get_price_history(vault, cfg, canonical, instruments=book.instruments, refresh=False)
    hist = symbol_history(book, canonical, price_rows=price_rows)
    print(render_history_markdown(hist, cfg.market.currency_symbol, cfg.market.display_scale))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    res = run_pipeline(vault, cfg, offline=args.offline, ingest=args.ingest)
    return 2 if res.has_failures else 0


def _cmd_allocation(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    if args.as_of:
        book = Book(vault)
        rec = run_reconcile(vault, cfg, book=book, write=False)
        cards = load_cards(vault)
        theses = load_theses(vault)
        price_map = {
            s: get_price_history(vault, cfg, s, instruments=book.instruments, refresh=False)
            for s in book.all_symbols()
        }
        alloc = compute_allocation(
            vault, cfg, book, cards, theses, price_map, rec, as_of=args.as_of, write=False
        )
        print(render_allocation_markdown(alloc))
        return 0

    cached = read_json(vault.cache / "allocation.json", None)
    if not cached:
        print("No cached allocation.json — run `ddesk run` first.", file=sys.stderr)
        return 1
    print(render_allocation_markdown(cached))
    return 0


def _cmd_survival(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cached = read_json(vault.cache / "survival.json", None)
    if not cached:
        print("No cached survival.json — run `ddesk run` first.", file=sys.stderr)
        return 1
    print(render_survival_markdown(cached))
    return 0


def _cmd_gate(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    alloc = read_json(vault.cache / "allocation.json", None)
    if not alloc:
        print("No cached allocation.json — run `ddesk run` first.", file=sys.stderr)
        return 1
    book = Book(vault)
    today = args.date or today_tz(cfg.vault.timezone)
    verdict = evaluate_buy_gate(
        args.symbol,
        float(args.amount),
        alloc,
        cfg,
        book,
        today=today,
        sector=args.sector,
    )
    print(f"Auditor Survivorship Gate · {verdict.symbol}: {verdict.verdict}")
    for c in verdict.checks:
        print(f"  [{c.status}] {c.rule}: {c.detail}")
    return 0 if verdict.verdict == "CLEARED" else 2


def _cmd_plan(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    alloc = read_json(vault.cache / "allocation.json", None)
    record, sizing, verdict = create_trade_plan(
        vault,
        cfg,
        symbol=args.symbol,
        entry=args.entry,
        stop=args.stop,
        invalidation=args.invalidation,
        thesis=args.thesis or "",
        sector=args.sector,
        playbook=args.playbook,
        atr_14=args.atr,
        time_stop_days=args.time_stop,
        alloc=alloc,
        date=args.date,
        write=not args.dry_run,
    )
    print(
        f"Plan {record.id} · {record.symbol} · {verdict.verdict} · "
        f"shares={sizing.shares} · value={format_money(sizing.position_value, cfg.market.currency_symbol, cfg.market.display_scale)} · "
        f"risk={format_money(sizing.risk_amount, cfg.market.currency_symbol, cfg.market.display_scale)}"
    )
    for c in verdict.checks:
        print(f"  [{c.status}] {c.rule}: {c.detail}")
    if not args.dry_run:
        print(f"Wrote: {record.path}")
    return 0 if verdict.verdict == "CLEARED" else 2


def _cmd_handoff(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    row = log_handoff(
        vault,
        item_id=args.item_id,
        status=args.status,
        actor=args.actor,
        note=args.note or "",
        tz_name=cfg.vault.timezone,
    )
    print(f"Logged handoff: {row['id']} -> {row['status']} (by {row['actor']})")
    return 0


def _cmd_board(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    serve_board(
        vault,
        cfg,
        host=args.host,
        port=args.port,
        open_browser=args.open,
        read_only=args.read_only,
    )
    return 0


def _cmd_backtest_log(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    if args.list:
        rows = load_backtests(vault)
        if not rows:
            print("No backtest runs logged yet (Trader/journal/backtest_runs.jsonl).")
            return 0
        print(f"Backtest Run Log ({len(rows)} trial(s)) · {cfg.vault.name}")
        for r in rows:
            avg_r = f"{r['avg_r']:+.2f}R" if r.get("avg_r") is not None else "—"
            dd = f"{r['max_dd']:+.1%}" if r.get("max_dd") is not None else "—"
            print(
                f"  {r['id']} [{r['status'].upper():<10}] {r['name']} ({r['kind']}, {r['period']}) · "
                f"n={r['trades']} · win={r['win_rate']:.0%} · avgR={avg_r} · maxDD={dd}"
            )
        return 0

    if not args.name:
        print("error: pass --name <STRATEGY> to log a run, or --list to view logged trials.", file=sys.stderr)
        return 1
    row = log_backtest(
        vault,
        name=args.name,
        kind=args.kind,
        status=args.status,
        period=args.period,
        trades=args.trades,
        win_rate=args.win_rate,
        avg_r=args.avg_r,
        expectancy=args.expectancy,
        max_dd=args.max_dd,
        vs_benchmark=args.vs_benchmark,
        engine=args.engine,
        notes=args.notes,
        date=args.date,
        tz_name=cfg.vault.timezone,
    )
    print(f"Logged backtest trial {row['id']}: {row['name']} ({row['status']}, n={row['trades']})")
    return 0


def _cmd_test_signals(args: argparse.Namespace) -> int:
    vault = resolve_vault(args.vault)
    cfg = load_config(vault.config_file)
    rows = test_signals_forward(vault, cfg, offline=args.offline)
    if not rows:
        print("No symbol-linked dated signals found in Researcher/claims/signals.jsonl.")
        return 0
    print(f"Signal Forward-Return Check ({len(rows)} signal-symbol pair(s)):")
    for r in rows:
        f = lambda v: f"{v:+.1%}" if v is not None else "pending"  # noqa: E731
        bt = r.get("reported_backtest") or {}
        bt_str = f"prior n={bt['sample_size']} hit={bt['hit_rate']:.0%}" if bt.get("sample_size") else "no prior test"
        print(
            f"  {r['id']} {r['date']} {r['symbol']:<8} [{r['verdict']}] str={r['strength']} · "
            f"+30d={f(r['ret_30d'])} · +90d={f(r['ret_90d'])} (vs bench {f(r['excess_90d'])}) · {bt_str}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ddesk",
        description="d-desk (Decision Desk) — plain-text investment discipline & audit OS",
    )
    ap.add_argument("--version", action="version", version=f"d-desk {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create a new starter or demo vault")
    p_init.add_argument("dir", nargs="?", default=".", help="Target directory (default: current dir)")
    p_init.add_argument("--demo", action="store_true", help="Populate with a 5-stock synthetic demo vault")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing scaffold files")
    p_init.set_defaults(func=_cmd_init)

    p_ag = sub.add_parser("init-agents", help="Install persona charters, guardrail hook, and skills into a vault")
    p_ag.add_argument("--vault", help="Path to vault root")
    p_ag.add_argument("--target", choices=("all", "claude", "agents"), default="all")
    p_ag.add_argument("--force", action="store_true")
    p_ag.set_defaults(func=_cmd_init_agents)

    p_check = sub.add_parser("check", help="Validate desk.toml, MANIFEST.json, fills, and corporate actions")
    p_check.add_argument("--vault", help="Path to vault root")
    p_check.set_defaults(func=_cmd_check)

    p_rec = sub.add_parser("reconcile", help="Run the reconcile gate against optional holdings_snapshot.csv")
    p_rec.add_argument("--vault", help="Path to vault root")
    p_rec.add_argument("--no-write", action="store_true", help="Do not update Auditor/book/reconcile.json")
    p_rec.set_defaults(func=_cmd_reconcile)

    p_pos = sub.add_parser("positions", help="Show open positions replayed from fills + corporate actions")
    p_pos.add_argument("--vault", help="Path to vault root")
    p_pos.add_argument("--as-of", help="Point-in-time date (YYYY-MM-DD)")
    p_pos.set_defaults(func=_cmd_positions)

    p_hist = sub.add_parser("history", help="Print the Trade-History Mirror for a symbol")
    p_hist.add_argument("symbol", help="Ticker symbol")
    p_hist.add_argument("--vault", help="Path to vault root")
    p_hist.set_defaults(func=_cmd_history)

    p_run = sub.add_parser("run", help="Run the full deterministic pipeline (reconcile -> reports -> Home)")
    p_run.add_argument("--vault", help="Path to vault root")
    p_run.add_argument("--offline", action="store_true", help="Use cached/CSV prices without network calls")
    p_run.add_argument("--ingest", action="store_true", help="Sync active Researcher/sources/*.md first")
    p_run.set_defaults(func=_cmd_run)

    p_alloc = sub.add_parser("allocation", help="Print Allocation & Attribution report (current or --as-of)")
    p_alloc.add_argument("--vault", help="Path to vault root")
    p_alloc.add_argument("--as-of", help="No-hindsight point-in-time allocation date (YYYY-MM-DD)")
    p_alloc.set_defaults(func=_cmd_allocation)

    p_surv = sub.add_parser("survival", help="Print Auditor Survivorship & Stress report")
    p_surv.add_argument("--vault", help="Path to vault root")
    p_surv.set_defaults(func=_cmd_survival)

    p_gate = sub.add_parser("gate", help="Run Auditor mechanical survivorship veto gate for a proposed buy")
    p_gate.add_argument("symbol", help="Ticker symbol")
    p_gate.add_argument("amount", type=float, help="Proposed buy value in vault currency")
    p_gate.add_argument("--sector", help="Optional sector for new symbols not yet held")
    p_gate.add_argument("--date", help="Override evaluation date (YYYY-MM-DD)")
    p_gate.add_argument("--vault", help="Path to vault root")
    p_gate.set_defaults(func=_cmd_gate)

    p_plan = sub.add_parser("plan", help="Size and gate a plain-text Trade Plan with Trade-History Mirror")
    p_plan.add_argument("symbol", help="Ticker symbol")
    p_plan.add_argument("--entry", type=float, required=True, help="Planned entry price")
    p_plan.add_argument("--stop", type=float, required=True, help="Hard invalidation stop price")
    p_plan.add_argument("--invalidation", required=True, help="Explicit 'Sell if' condition (required before sizing)")
    p_plan.add_argument("--thesis", default="", help="One-line thesis summary")
    p_plan.add_argument("--sector", help="Sector (for new symbols not yet held)")
    p_plan.add_argument("--playbook", choices=("swing", "hold"), default="swing")
    p_plan.add_argument("--atr", type=float, help="Optional 14-day ATR to enforce stop ATR bounds")
    p_plan.add_argument("--time-stop", type=int, default=20, help="Time stop in sessions (default: 20)")
    p_plan.add_argument("--date", help="Override plan date (YYYY-MM-DD)")
    p_plan.add_argument("--dry-run", action="store_true", help="Evaluate without writing Trader/plans/")
    p_plan.add_argument("--vault", help="Path to vault root")
    p_plan.set_defaults(func=_cmd_plan)

    p_ho = sub.add_parser("handoff", help="Append an authorized persona handoff event")
    p_ho.add_argument("item_id", help="Brief, Proposal, or Plan ID (e.g. P-20260120-01)")
    p_ho.add_argument("--status", choices=VALID_STATUSES, required=True)
    p_ho.add_argument("--actor", choices=("researcher", "trader", "auditor", "human"), required=True)
    p_ho.add_argument("--note", default="", help="Reason or evidence (required for `overridden`)")
    p_ho.add_argument("--vault", help="Path to vault root")
    p_ho.set_defaults(func=_cmd_handoff)

    p_bd = sub.add_parser("board", help="Launch the Control Plane Web UI (local or self-hosted)")
    p_bd.add_argument("--vault", help="Path to vault root")
    p_bd.add_argument("--host", help="Bind host (default from desk.toml, e.g. 127.0.0.1 or 0.0.0.0)")
    p_bd.add_argument("--port", type=int, help="Bind port (default from desk.toml, e.g. 8765)")
    p_bd.add_argument("--open", action="store_true", help="Open browser automatically on localhost")
    p_bd.add_argument("--read-only", action="store_true", help="Disable refresh/write endpoints")
    p_bd.set_defaults(func=_cmd_board)

    p_bt = sub.add_parser("backtest-log", help="Log or list immutable strategy/ladder backtest trials (overfitting guard)")
    p_bt.add_argument("--list", action="store_true", help="List all logged backtest trials")
    p_bt.add_argument("--name", help="Strategy, ladder, or signal recipe name")
    p_bt.add_argument("--kind", choices=VALID_BACKTEST_KINDS, default="strategy")
    p_bt.add_argument("--status", choices=VALID_BACKTEST_STATUSES, default="challenger")
    p_bt.add_argument("--period", default="", help="Backtest date window (e.g. 2019-2026)")
    p_bt.add_argument("--trades", type=int, default=0, help="Number of trades tested")
    p_bt.add_argument("--win-rate", type=float, default=0.0, help="Win rate as decimal (e.g. 0.58)")
    p_bt.add_argument("--avg-r", type=float, help="Average R-multiple")
    p_bt.add_argument("--expectancy", type=float, help="Expectancy per trade (decimal return)")
    p_bt.add_argument("--max-dd", type=float, help="Max drawdown as negative decimal (e.g. -0.14)")
    p_bt.add_argument("--vs-benchmark", type=float, help="Excess return vs benchmark (decimal)")
    p_bt.add_argument("--engine", default="custom", help="Tool used (vectorbt, tradingview, python, etc.)")
    p_bt.add_argument("--notes", default="", help="Key findings or failure modes")
    p_bt.add_argument("--date", help="Override log date (YYYY-MM-DD)")
    p_bt.add_argument("--vault", help="Path to vault root")
    p_bt.set_defaults(func=_cmd_backtest_log)

    p_ts = sub.add_parser("test-signals", help="Measure forward +30d/+90d/+1Y returns of dated signals vs benchmark")
    p_ts.add_argument("--offline", action="store_true", help="Use cached/CSV prices only")
    p_ts.add_argument("--vault", help="Path to vault root")
    p_ts.set_defaults(func=_cmd_test_signals)

    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, PermissionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
