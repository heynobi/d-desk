"""No-hindsight Allocation & Attribution engine (grouped by Thesis, Driver, Sector, Company).

Refuses to publish if the Reconcile Gate does not allow money reports.
Every historical `--as-of` run reads `card_history.jsonl` so labels never leak from the future.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict

from ..common import VaultPaths, format_money, read_jsonl, write_json, write_text_atomic
from ..config import DeskConfig
from ..ledger.reconcile import ReconcileResult
from ..ledger.replay import EPS, Book
from ..research.prices import close_on_or_before
from .cards import Card, labels_on
from .theses import Thesis


def _build_daily_series(
    book: Book,
    price_map: dict[str, list[list]],
    end_date: str,
) -> dict[str, dict[str, float]]:
    """Compute end-of-day mark-to-market book value per symbol across trading dates."""
    if not book.fills:
        return {}

    start_date = book.fills[0].date
    # Collect union of available trading dates within [start_date, end_date]
    date_set: set[str] = set()
    for rows in price_map.values():
        for r in rows:
            d = str(r[0])
            if start_date <= d <= end_date:
                date_set.add(d)
    for f in book.fills:
        if start_date <= f.date <= end_date:
            date_set.add(f.date)

    dates = sorted(date_set)
    if not dates:
        return {}

    # Sample weekly if series is very long (>400 days), always keeping first & last days + fill days
    fill_dates = {f.date for f in book.fills}
    if len(dates) > 400:
        sampled = [
            d for i, d in enumerate(dates)
            if i == 0 or i == len(dates) - 1 or i % 5 == 0 or d in fill_dates
        ]
        dates = sampled

    daily: dict[str, dict[str, float]] = {}
    for d in dates:
        positions = book.open_positions(as_of=d)
        day_vals: dict[str, float] = {}
        for sym, pos in positions.items():
            px = close_on_or_before(price_map.get(sym, []), d)
            val = pos.qty * (px if px is not None else pos.avg_cost)
            day_vals[sym] = round(val, 2)
        if day_vals:
            daily[d] = day_vals
    return daily


def compute_allocation(
    vault: VaultPaths,
    cfg: DeskConfig,
    book: Book,
    cards: dict[str, Card],
    theses: dict[str, Thesis],
    price_map: dict[str, list[list]],
    reconcile: ReconcileResult,
    *,
    as_of: str | None = None,
    write: bool = True,
) -> dict:
    """Compute portfolio allocation & attribution. Raises PermissionError if reconcile blocks."""
    if not reconcile.allows_money_reports:
        raise PermissionError(
            f"Allocation blocked by Reconcile Gate (status={reconcile.status}). "
            "Fix ledger gaps or refresh fills/snapshot before publishing money reports."
        )

    eff_date = as_of or reconcile.snapshot_as_of or book.coverage.get("last") or reconcile.checked
    history_rows = read_jsonl(vault.card_history)
    replay = book.replay(as_of=as_of)

    company_rows: list[dict] = []
    total_value = 0.0
    total_cost = 0.0
    total_unrealized = 0.0
    total_realized = 0.0

    # Include open positions + any closed positions with realized P&L
    for sym, pos in sorted(replay.positions.items()):
        total_realized += pos.realized_pnl
        if pos.qty <= EPS:
            continue

        px = close_on_or_before(price_map.get(sym, []), eff_date)
        price_source = "market" if px is not None else "cost_fallback"
        eff_price = px if px is not None else pos.avg_cost
        value = pos.qty * eff_price
        unrealized = value - pos.cost_basis
        unrealized_pct = (unrealized / pos.cost_basis) if pos.cost_basis > EPS else 0.0

        # Use historical labels on eff_date if history exists (no hindsight); else current card if live
        hist_labels = labels_on(history_rows, sym, eff_date) if as_of else None
        card = cards.get(sym)
        inst = book.instruments.get(sym)

        if hist_labels is not None:
            sector = hist_labels.get("sector", inst.sector if inst else "Unclassified")
            playbook = hist_labels.get("playbook", "untagged")
            thesis_confirmed = (
                hist_labels.get("thesis_status") == "confirmed"
                and hist_labels.get("thesis_by") == "human"
            )
            thesis_links = hist_labels.get("theses") or []
            driver_links = hist_labels.get("drivers") or []
            has_card = True
        elif card is not None and not as_of:
            sector = card.sector or (inst.sector if inst else "Unclassified")
            playbook = card.playbook
            thesis_confirmed = card.is_human_confirmed
            thesis_links = [{"thesis": t.thesis, "weight": t.weight} for t in card.theses]
            driver_links = [
                {"driver": d.driver, "direction": d.direction, "weight": d.weight}
                for d in card.drivers
            ]
            has_card = True
        else:
            sector = inst.sector if inst else "Unclassified"
            playbook = "untagged"
            thesis_confirmed = False
            thesis_links = []
            driver_links = []
            has_card = card is not None

        total_value += value
        total_cost += pos.cost_basis
        total_unrealized += unrealized

        company_rows.append(
            {
                "group": sym,
                "company": card.company if card else (inst.company if inst else sym),
                "sector": sector,
                "playbook": playbook,
                "has_card": has_card,
                "thesis_confirmed": thesis_confirmed,
                "qty": round(pos.qty, 4),
                "avg_cost": round(pos.avg_cost, 4),
                "price": round(eff_price, 4),
                "price_source": price_source,
                "cost_basis": round(pos.cost_basis, 2),
                "value": round(value, 2),
                "unrealized_pnl": round(unrealized, 2),
                "unrealized_pct": round(unrealized_pct, 4),
                "realized_pnl": round(pos.realized_pnl, 2),
                "_theses": thesis_links,
                "_drivers": driver_links,
            }
        )

    denom = total_value if total_value > EPS else 1.0
    for row in company_rows:
        row["pct"] = round(row["value"] / denom, 4)

    company_rows.sort(key=lambda r: -r["value"])

    # Sector grouping
    sector_acc: dict[str, dict] = {}
    for r in company_rows:
        sec = r["sector"]
        g = sector_acc.setdefault(
            sec,
            {"group": sec, "value": 0.0, "cost_basis": 0.0, "unrealized_pnl": 0.0, "names": []},
        )
        g["value"] += r["value"]
        g["cost_basis"] += r["cost_basis"]
        g["unrealized_pnl"] += r["unrealized_pnl"]
        g["names"].append(r["group"])
    sector_rows = [
        {
            "group": g["group"],
            "value": round(g["value"], 2),
            "pct": round(g["value"] / denom, 4),
            "cost_basis": round(g["cost_basis"], 2),
            "unrealized_pnl": round(g["unrealized_pnl"], 2),
            "names": sorted(g["names"]),
            "count": len(g["names"]),
        }
        for g in sorted(sector_acc.values(), key=lambda x: -x["value"])
    ]

    # Thesis grouping (weighted split — untagged holdings explicitly surfaced!)
    thesis_acc: dict[str, dict] = {}
    for r in company_rows:
        links = r["_theses"]
        if not links:
            links = [{"thesis": "untagged", "weight": 1.0}]
        for link in links:
            tid = link["thesis"]
            w = float(link.get("weight", 0.0))
            if w <= 0:
                continue
            g = thesis_acc.setdefault(
                tid,
                {
                    "group": tid,
                    "title": theses[tid].title if tid in theses else ("Company-specific" if tid == "company" else tid),
                    "status": theses[tid].status if tid in theses else ("card" if tid == "company" else "untagged"),
                    "value": 0.0,
                    "unrealized_pnl": 0.0,
                    "names": set(),
                },
            )
            g["value"] += r["value"] * w
            g["unrealized_pnl"] += r["unrealized_pnl"] * w
            g["names"].add(r["group"])
    thesis_rows = [
        {
            "group": g["group"],
            "title": g["title"],
            "status": g["status"],
            "value": round(g["value"], 2),
            "pct": round(g["value"] / denom, 4),
            "unrealized_pnl": round(g["unrealized_pnl"], 2),
            "names": sorted(g["names"]),
            "count": len(g["names"]),
        }
        for g in sorted(thesis_acc.values(), key=lambda x: -x["value"])
    ]

    # Driver exposure grouping (both gross |weight| and net signed exposure)
    driver_acc: dict[str, dict] = {}
    for r in company_rows:
        dlinks = r["_drivers"]
        if not dlinks:
            g = driver_acc.setdefault(
                "company-specific",
                {"group": "company-specific", "gross_value": 0.0, "net_value": 0.0, "names": set()},
            )
            g["gross_value"] += r["value"]
            g["net_value"] += r["value"]
            g["names"].add(r["group"])
            continue
        for dl in dlinks:
            did = dl["driver"]
            w = abs(float(dl.get("weight", 0.0)))
            direction = int(dl.get("direction", 1))
            if w <= 0:
                continue
            g = driver_acc.setdefault(
                did,
                {"group": did, "gross_value": 0.0, "net_value": 0.0, "names": set()},
            )
            g["gross_value"] += r["value"] * w
            g["net_value"] += r["value"] * w * direction
            g["names"].add(r["group"])
    driver_rows = [
        {
            "group": g["group"],
            "gross_value": round(g["gross_value"], 2),
            "gross_pct": round(g["gross_value"] / denom, 4),
            "net_value": round(g["net_value"], 2),
            "net_pct": round(g["net_value"] / denom, 4),
            "names": sorted(g["names"]),
            "count": len(g["names"]),
        }
        for g in sorted(driver_acc.values(), key=lambda x: -x["gross_value"])
    ]

    # Thesis coverage KPI (core discipline metric)
    confirmed_val = sum(r["value"] for r in company_rows if r["thesis_confirmed"])
    unconfirmed_val = sum(r["value"] for r in company_rows if r["has_card"] and not r["thesis_confirmed"])
    no_card_val = sum(r["value"] for r in company_rows if not r["has_card"])

    # Clean internal helper keys from serialized company rows
    clean_companies = [{k: v for k, v in r.items() if not k.startswith("_")} for r in company_rows]

    payload = {
        "as_of": eff_date,
        "reconcile_status": reconcile.status,
        "currency": cfg.market.currency,
        "currency_symbol": cfg.market.currency_symbol,
        "display_scale": cfg.market.display_scale,
        "book_value": round(total_value, 2),
        "cost_basis": round(total_cost, 2),
        "unrealized_pnl": round(total_unrealized, 2),
        "unrealized_pct": round(total_unrealized / total_cost, 4) if total_cost > EPS else 0.0,
        "realized_pnl_all_time": round(total_realized, 2),
        "thesis_coverage": {
            "confirmed_pct": round(confirmed_val / denom, 4) if total_value > EPS else 0.0,
            "unconfirmed_pct": round(unconfirmed_val / denom, 4) if total_value > EPS else 0.0,
            "no_card_pct": round(no_card_val / denom, 4) if total_value > EPS else 0.0,
            "unconfirmed_symbols": [r["group"] for r in clean_companies if not r["thesis_confirmed"]],
        },
        "tables": {
            "company": clean_companies,
            "sector": sector_rows,
            "thesis": thesis_rows,
            "driver": driver_rows,
        },
    }

    if write and not as_of:
        write_json(vault.cache / "allocation.json", payload)
        daily = _build_daily_series(book, price_map, eff_date)
        write_json(vault.cache / "allocation_daily.json", daily)
        write_text_atomic(
            vault.auditor / "reports" / "Allocation.md",
            render_allocation_markdown(payload),
        )

    return payload


def render_allocation_markdown(alloc: dict) -> str:
    sym = alloc.get("currency_symbol", "$")
    scale = alloc.get("display_scale", "compact")
    cov = alloc.get("thesis_coverage", {})
    notice = (
        "> [!warning] Unverified against broker snapshot (ledger-only mode)\n\n"
        if alloc.get("reconcile_status") == "unverified"
        else ""
    )

    lines = [
        f"# Allocation & Attribution (as of {alloc['as_of']})",
        "",
        notice.rstrip(),
        (
            f"**Book value:** {format_money(alloc['book_value'], sym, scale)} · "
            f"**Cost:** {format_money(alloc['cost_basis'], sym, scale)} · "
            f"**Unrealized:** {format_money(alloc['unrealized_pnl'], sym, scale)} ({alloc['unrealized_pct']:+.1%}) · "
            f"**Realized (all-time):** {format_money(alloc['realized_pnl_all_time'], sym, scale)}"
        ),
        (
            f"**Thesis discipline:** {cov.get('confirmed_pct', 0):.0%} confirmed human thesis · "
            f"{cov.get('unconfirmed_pct', 0):.0%} draft/unconfirmed · "
            f"{cov.get('no_card_pct', 0):.0%} missing card"
        ),
        "",
        "## By Thesis",
        "",
        "| Thesis | Status | Value | % Book | Unrealized | Names |",
        "|---|---|---|---|---|---|",
    ]
    for r in alloc["tables"]["thesis"]:
        lines.append(
            f"| {r['title']} (`{r['group']}`) | {r['status']} | {format_money(r['value'], sym, scale)} | "
            f"{r['pct']:.1%} | {format_money(r['unrealized_pnl'], sym, scale)} | {', '.join(r['names'])} |"
        )

    lines += [
        "",
        "## By Driver Exposure",
        "",
        "| Driver | Gross Exposure | % Gross | Net Signed | % Net | Names |",
        "|---|---|---|---|---|---|",
    ]
    for r in alloc["tables"]["driver"]:
        lines.append(
            f"| {r['group']} | {format_money(r['gross_value'], sym, scale)} | {r['gross_pct']:.1%} | "
            f"{format_money(r['net_value'], sym, scale)} | {r['net_pct']:+.1%} | {', '.join(r['names'])} |"
        )

    lines += [
        "",
        "## By Sector",
        "",
        "| Sector | Value | % Book | Unrealized | Names |",
        "|---|---|---|---|---|",
    ]
    for r in alloc["tables"]["sector"]:
        lines.append(
            f"| {r['group']} | {format_money(r['value'], sym, scale)} | {r['pct']:.1%} | "
            f"{format_money(r['unrealized_pnl'], sym, scale)} | {', '.join(r['names'])} |"
        )

    lines += [
        "",
        "## By Company",
        "",
        "| Symbol | Sector | Playbook | Confirmed | Qty | Avg Cost | Price | Value | % Book | Unrealized |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in alloc["tables"]["company"]:
        conf = "yes" if r["thesis_confirmed"] else "NO"
        lines.append(
            f"| {r['group']} | {r['sector']} | {r['playbook']} | {conf} | {r['qty']:g} | "
            f"{sym}{r['avg_cost']:,.2f} | {sym}{r['price']:,.2f} | "
            f"{format_money(r['value'], sym, scale)} | {r['pct']:.1%} | "
            f"{format_money(r['unrealized_pnl'], sym, scale)} ({r['unrealized_pct']:+.1%}) |"
        )

    return "\n".join(line for line in lines if line is not None) + "\n"
