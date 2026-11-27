"""Unified read-only JSON view model for the d-desk Control Plane UI.

Aggregates single-source vault records into five clean API slices plus a
per-symbol audit-trail endpoint (`/api/stock/<SYMBOL>`):
  - home        Attention queue, Survivorship Score, Allocation KPIs, Playbooks mix, Custom Widgets
  - researcher  Signals table (strength, verdict, why, backtest), Strength-coded Sankey, Relationships
  - trader      Multi-bucket screeners + thesis confluence, KPI summary, Why/Why-Not, Did/Waiting/Missed, Ladders
  - auditor     Allocation map (thesis -> driver -> sector -> company), Survival & Stress, Expandable Audit Log
  - desk        Pipeline stages, desk.toml summary, manifest health, custom widget registry
"""
from __future__ import annotations

import csv
from dataclasses import asdict
from pathlib import Path

from ..common import VaultPaths, now_tz, read_json, read_jsonl
from ..config import DeskConfig
from ..ledger import Book, read_reconcile_gate, symbol_history
from ..manifest import validate_manifest
from ..planning import latest_handoff_states, load_backtests, load_plans, swing_sleeve_summary
from ..portfolio import load_cards, load_theses, validate_cards
from ..research import load_drivers, load_sources


def _load_signals(vault: VaultPaths) -> list[dict]:
    """Load validated/unvalidated signals from `Researcher/claims/signals.jsonl` + raw items."""
    signals_file = vault.researcher / "claims" / "signals.jsonl"
    raw_file = vault.researcher / "raw" / "items.jsonl"

    rows: list[dict] = []
    seen_ids: set[str] = set()
    for r in read_jsonl(signals_file):
        sid = str(r.get("id") or "")
        if sid:
            seen_ids.add(sid)
        rows.append(
            {
                "id": sid or f"sig-{len(rows) + 1}",
                "date": r.get("date", ""),
                "title": r.get("title", ""),
                "source": r.get("source", "manual"),
                "strength": int(r.get("strength", 50)),
                "verdict": str(r.get("verdict", "unverified")).lower(),
                "used": bool(r.get("used", False)),
                "used_in": r.get("used_in", ""),
                "why": r.get("why", ""),
                "counter_evidence": r.get("counter_evidence", ""),
                "drivers": r.get("drivers") or [],
                "symbols": r.get("symbols") or [],
                "backtest": r.get("backtest") or {},
            }
        )

    for r in read_jsonl(raw_file):
        rid = str(r.get("id") or "")
        if rid and rid in seen_ids:
            continue
        rows.append(
            {
                "id": rid or f"raw-{len(rows) + 1}",
                "date": str(r.get("ingested_at", ""))[:10],
                "title": r.get("title", ""),
                "source": r.get("source", "inbox"),
                "strength": 25,
                "verdict": str(r.get("grade", "unverified")).lower(),
                "used": False,
                "used_in": "",
                "why": r.get("excerpt", ""),
                "counter_evidence": "",
                "drivers": [],
                "symbols": [],
                "backtest": {},
            }
        )

    rows.sort(key=lambda x: (x.get("date", ""), x.get("strength", 0)), reverse=True)
    return rows


def _strength_band(strength: int) -> str:
    if strength >= 70:
        return "strong"
    if strength >= 45:
        return "medium"
    return "weak"


def _build_signal_sankey(signals: list[dict]) -> dict:
    """Build Sankey nodes & links: Sources -> Signals (strength) -> Used/Filtered -> Target."""
    nodes: list[dict] = []
    node_idx: dict[str, int] = {}
    links: list[dict] = []

    def idx_of(key: str, label: str, group: str, col: int, **meta) -> int:
        if key not in node_idx:
            node_idx[key] = len(nodes)
            nodes.append({"id": key, "name": label, "full_name": meta.pop("full_name", label), "group": group, "col": col, **meta})
        return node_idx[key]

    for s in signals:
        strength = max(10, int(s.get("strength", 30)))
        band = _strength_band(strength)
        verdict = s.get("verdict", "unverified")
        used = bool(s.get("used"))

        src_i = idx_of(f"src:{s['source']}", s["source"], "source", 0)
        short = s["title"][:30] + ("…" if len(s["title"]) > 30 else "")
        sig_i = idx_of(
            f"sig:{s['id']}",
            f"{short} ({strength})",
            f"signal-{band}",
            1,
            full_name=s["title"],
            signal_id=s["id"],
            strength=strength,
            strength_band=band,
            verdict=verdict,
            used=used,
            why=s.get("why", ""),
            counter_evidence=s.get("counter_evidence", ""),
            backtest=s.get("backtest") or {},
            source_name=s["source"],
            symbols=s.get("symbols") or [],
        )
        links.append({"source": src_i, "target": sig_i, "value": strength, "band": band, "signal_id": s["id"]})

        if used:
            status_i = idx_of("state:used", "Used in Strategy", "used", 2)
            links.append({"source": sig_i, "target": status_i, "value": strength, "band": band, "signal_id": s["id"]})
            dest = s.get("used_in") or (s["symbols"][0] if s.get("symbols") else "Portfolio")
            dest_i = idx_of(f"dest:{dest}", dest, "target", 3)
            links.append({"source": status_i, "target": dest_i, "value": strength, "band": band, "signal_id": s["id"]})
        else:
            bucket_label = {
                "signal": "Unused (Watch / Waiting)",
                "knowledge": "Priced In (Knowledge)",
                "contradicted": "Filtered: Contradicted",
                "noise": "Filtered: Noise",
            }.get(verdict, "Unverified Queue")
            status_i = idx_of(f"state:{bucket_label}", bucket_label, "unused", 2)
            links.append({"source": sig_i, "target": status_i, "value": strength, "band": band, "signal_id": s["id"]})

    return {
        "columns": ["Sources", "Signals (Strength)", "Usage / Filter", "Target Thesis / Stock"],
        "nodes": nodes,
        "links": links,
    }


def _build_thesis_driver_stock_sankey(
    theses: dict,
    drivers: dict,
    cards: dict,
    alloc: dict | None,
) -> dict:
    """Build Sankey matching the true causal flow: Theses -> Drivers -> Stocks -> Anti-Theses."""
    values = {
        r["group"]: float(r.get("value", 0.0))
        for r in (alloc or {}).get("tables", {}).get("company", [])
    }
    nodes: list[dict] = []
    node_idx: dict[str, int] = {}
    links: list[dict] = []
    link_acc: dict[tuple[int, int, str], float] = {}

    def idx_of(key: str, label: str, group: str, col: int, **meta) -> int:
        if key not in node_idx:
            node_idx[key] = len(nodes)
            nodes.append({"id": key, "name": label, "full_name": meta.pop("full_name", label), "group": group, "col": col, **meta})
        return node_idx[key]

    def add_link(s_idx: int, t_idx: int, val: float, band: str) -> None:
        k = (s_idx, t_idx, band)
        link_acc[k] = link_acc.get(k, 0.0) + max(1.0, val)

    for sym, card in sorted(cards.items()):
        val = max(2500.0, values.get(sym, 0.0))  # Keep watch names visible with a floor
        stock_i = idx_of(
            f"stock:{sym}",
            sym,
            "stock",
            2,
            full_name=f"{sym} · {card.company}",
            symbol=sym,
            sector=card.sector,
            playbook=card.playbook,
            value=round(values.get(sym, 0.0), 2),
            thesis_confirmed=card.is_human_confirmed,
        )

        # Positive drivers pull the stock up; negative drivers flow right as Anti-Theses
        pos_drivers = [d for d in card.drivers if d.direction >= 0]
        neg_drivers = [d for d in card.drivers if d.direction < 0]

        card_theses = card.theses or []
        if not card_theses:
            th_i = idx_of("thesis:untagged", "Untagged", "unused", 0)
            drv_i = idx_of("driver:none", "No Driver Stated", "unused", 1)
            add_link(th_i, drv_i, val, "weak")
            add_link(drv_i, stock_i, val, "weak")
        else:
            for tl in card_theses:
                tid = tl.thesis
                t_obj = theses.get(tid)
                t_label = t_obj.title if t_obj else ("Company-Specific" if tid == "company" else tid)
                t_group = "company-thesis" if tid == "company" else "thesis"
                th_i = idx_of(
                    f"thesis:{tid}",
                    t_label[:26] + ("…" if len(t_label) > 26 else ""),
                    t_group,
                    0,
                    full_name=t_label,
                    status=t_obj.status if t_obj else "card",
                )
                share_val = val * max(0.05, tl.weight)

                if tid == "company" or not pos_drivers:
                    drv_i = idx_of("driver:company-factors", "Company Story / Factors", "driver", 1)
                    add_link(th_i, drv_i, share_val, "medium" if tid == "company" else "strong")
                    add_link(drv_i, stock_i, share_val, "medium" if tid == "company" else "strong")
                else:
                    w_sum = sum(abs(d.weight) for d in pos_drivers) or 1.0
                    for dl in pos_drivers:
                        d_obj = drivers.get(dl.driver)
                        d_label = d_obj.title if d_obj else dl.driver
                        drv_i = idx_of(
                            f"driver:{dl.driver}",
                            d_label[:26] + ("…" if len(d_label) > 26 else ""),
                            "driver",
                            1,
                            full_name=d_label,
                            ticker=d_obj.ticker if d_obj else "",
                        )
                        part = share_val * (abs(dl.weight) / w_sum)
                        add_link(th_i, drv_i, part, "strong")
                        add_link(drv_i, stock_i, part, "strong")

                # Attach thesis-level anti-theses on the right (col 3)
                if t_obj and t_obj.anti_theses:
                    for anti in t_obj.anti_theses:
                        ai = idx_of(
                            f"anti:{anti.risk}",
                            anti.risk[:26] + ("…" if len(anti.risk) > 26 else ""),
                            "anti",
                            3,
                            full_name=anti.risk,
                            early_warning=anti.early_warning,
                        )
                        add_link(stock_i, ai, share_val * 0.35, "weak")

        for dl in neg_drivers:
            d_obj = drivers.get(dl.driver)
            d_label = d_obj.title if d_obj else dl.driver
            ai = idx_of(
                f"anti:{dl.driver}",
                f"Headwind: {d_label[:20]}",
                "anti",
                3,
                full_name=f"Negative driver: {d_label}",
                why=dl.why,
            )
            add_link(stock_i, ai, val * max(0.15, abs(dl.weight)), "weak")

    for (s_i, t_i, band), v in link_acc.items():
        links.append({"source": s_i, "target": t_i, "value": round(v, 2), "band": band})

    return {
        "columns": ["Theses", "Drivers", "Stocks", "Anti-Theses / Risks"],
        "nodes": nodes,
        "links": links,
    }


def _load_screeners(vault: VaultPaths, cards: dict) -> tuple[list[dict], list[dict]]:
    """Load multi-bucket screeners from `Trader/screener.csv` and `Trader/screeners/*.csv`."""
    files: list[tuple[str, Path]] = []
    main_csv = vault.trader / "screener.csv"
    if main_csv.is_file():
        files.append(("Default Screener", main_csv))
    scr_dir = vault.trader / "screeners"
    if scr_dir.is_dir():
        for p in sorted(scr_dir.glob("*.csv")):
            if not p.name.startswith("."):
                label = p.stem.replace("-", " ").replace("_", " ").title()
                files.append((label, p))

    rows: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    for default_bucket, path in files:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for raw in csv.DictReader(fh):
                norm = {str(k).strip().lower().replace(" ", "_"): (v or "").strip() for k, v in raw.items() if k}
                sym = norm.get("symbol", "").upper()
                if not sym:
                    continue
                bucket = norm.get("screener") or norm.get("bucket") or default_bucket
                key = (bucket, sym)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                card = cards.get(sym)
                confluence = (
                    norm.get("thesis_confluence")
                    or (", ".join(t.thesis for t in card.theses) if card and card.theses else "none")
                )
                rows.append(
                    {
                        "screener": bucket,
                        "source_file": path.relative_to(vault.root).as_posix(),
                        "symbol": sym,
                        "company": norm.get("company") or (card.company if card else sym),
                        "sector": norm.get("sector") or (card.sector if card else "Unclassified"),
                        "setup": norm.get("setup", "Watch"),
                        "price": norm.get("price", ""),
                        "score": int(float(norm["score"])) if norm.get("score") else 0,
                        "status": norm.get("status", "watching").lower(),
                        "thesis_confluence": confluence,
                        "thesis_confirmed": card.is_human_confirmed if card else False,
                        "playbook": card.playbook if card else "watch",
                        "notes": norm.get("notes", ""),
                    }
                )

    if not rows:
        for sym, card in sorted(cards.items()):
            rows.append(
                {
                    "screener": f"Playbook: {card.playbook.title()}",
                    "source_file": f"Trader/cards/{sym}.md",
                    "symbol": sym,
                    "company": card.company,
                    "sector": card.sector,
                    "setup": card.playbook,
                    "price": "",
                    "score": 80 if card.is_human_confirmed else 40,
                    "status": card.position,
                    "thesis_confluence": ", ".join(t.thesis for t in card.theses) or "none",
                    "thesis_confirmed": card.is_human_confirmed,
                    "playbook": card.playbook,
                    "notes": card.thesis_text[:120],
                }
            )

    bucket_counts: dict[str, dict] = {}
    for r in rows:
        b = bucket_counts.setdefault(r["screener"], {"name": r["screener"], "count": 0, "confluence": 0})
        b["count"] += 1
        if r["thesis_confluence"] and r["thesis_confluence"].lower() != "none":
            b["confluence"] += 1
    buckets = sorted(bucket_counts.values(), key=lambda x: (-x["count"], x["name"]))
    return rows, buckets


def _compute_playbooks_summary(alloc: dict | None, cards: dict, cfg: DeskConfig, sleeve: dict) -> dict:
    """Generic breakdown across ALL playbooks in the vault (not swing-only)."""
    by_pb: dict[str, dict] = {}
    book_val = float((alloc or {}).get("book_value", 0.0))
    denom = book_val if book_val > 0 else 1.0

    for r in (alloc or {}).get("tables", {}).get("company", []):
        pb = r.get("playbook") or "untagged"
        g = by_pb.setdefault(pb, {"playbook": pb, "value": 0.0, "count": 0, "symbols": []})
        g["value"] += float(r.get("value", 0.0))
        g["count"] += 1
        g["symbols"].append(r["group"])

    watch_syms = [sym for sym, c in sorted(cards.items()) if c.position == "watch"]
    if watch_syms:
        by_pb.setdefault("watch", {"playbook": "watch", "value": 0.0, "count": len(watch_syms), "symbols": watch_syms})

    rows = [
        {
            "playbook": g["playbook"],
            "value": round(g["value"], 2),
            "pct": round(g["value"] / denom, 4) if book_val > 0 else 0.0,
            "count": g["count"],
            "symbols": sorted(g["symbols"]),
        }
        for g in sorted(by_pb.values(), key=lambda x: (-x["value"], x["playbook"]))
    ]
    return {
        "total_capital_ref": cfg.budget.total_capital,
        "deployed_pct": round(book_val / cfg.budget.total_capital, 4) if cfg.budget.total_capital > 0 else 0.0,
        "rows": rows,
        "swing_enabled": cfg.budget.swing.enabled,
        "swing_sleeve": {
            **sleeve,
            "pool": cfg.budget.swing.pool,
            "max_open": cfg.budget.swing.max_open_positions,
            "max_heat": round(cfg.budget.swing.pool * cfg.budget.swing.max_heat_pct, 2),
            "circuit_breaker": cfg.budget.swing.circuit_breaker_loss,
        },
    }


def _compute_survivorship_score(reconcile: dict, alloc: dict | None, surv: dict | None) -> dict:
    """Compute a transparent 0-100 Survivorship & Discipline Score with exact deductions."""
    score = 100
    deductions: list[dict] = []

    rec_status = reconcile.get("status", "never_run")
    if rec_status in ("gaps", "error", "stale", "missing_snapshot"):
        score -= 35
        deductions.append({"reason": f"Reconcile gate {rec_status}", "points": -35})
    elif rec_status == "unverified":
        score -= 5
        deductions.append({"reason": "No broker snapshot verified", "points": -5})

    if surv:
        br = surv.get("breaches", {})
        n_name = len(br.get("single_name", []))
        if n_name:
            pts = min(25, n_name * 10)
            score -= pts
            deductions.append({"reason": f"{n_name} single-name cap breach(es)", "points": -pts})
        n_sec = len(br.get("sector", []))
        if n_sec:
            pts = min(15, n_sec * 10)
            score -= pts
            deductions.append({"reason": f"{n_sec} sector cap breach(es)", "points": -pts})
        n_liq = len(br.get("liquidity", []))
        if n_liq:
            pts = min(15, n_liq * 8)
            score -= pts
            deductions.append({"reason": f"{n_liq} illiquid position(s)", "points": -pts})
        dd_state = surv.get("drawdown", {}).get("state", "ok")
        if dd_state == "alarm":
            score -= 20
            deductions.append({"reason": "Drawdown in ALARM zone", "points": -20})
        elif dd_state == "alert":
            score -= 10
            deductions.append({"reason": "Drawdown in ALERT zone", "points": -10})

    if alloc:
        unconf_pct = float(alloc.get("thesis_coverage", {}).get("unconfirmed_pct", 0.0)) + float(
            alloc.get("thesis_coverage", {}).get("no_card_pct", 0.0)
        )
        if unconf_pct > 0.01:
            pts = min(20, max(5, int(round(unconf_pct * 40))))
            score -= pts
            deductions.append(
                {"reason": f"{unconf_pct:.0%} capital without confirmed human thesis", "points": -pts}
            )

    score = max(0, min(100, score))
    grade = "Strong" if score >= 80 else "Caution" if score >= 60 else "At Risk"
    return {"score": score, "grade": grade, "deductions": deductions}


def _collect_audit_log(vault: VaultPaths) -> list[dict]:
    """Merge append-only events, handoffs, and guard decisions into an expandable timeline."""
    entries: list[dict] = []
    seen: set[tuple] = set()

    for row in read_jsonl(vault.events_log):
        key = (row.get("ts"), row.get("id"), row.get("status"), row.get("actor"))
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {
                "ts": row.get("ts", ""),
                "kind": row.get("kind", "event"),
                "actor": row.get("actor", "system"),
                "target": row.get("id", ""),
                "status": row.get("status", ""),
                "summary": row.get("note", ""),
                "detail": row,
            }
        )

    for row in read_jsonl(vault.handoffs_log):
        key = (row.get("ts"), row.get("id"), row.get("status"), row.get("actor"))
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {
                "ts": row.get("ts", ""),
                "kind": "handoff",
                "actor": row.get("actor", "desk"),
                "target": row.get("id", ""),
                "status": row.get("status", ""),
                "summary": row.get("note", ""),
                "detail": row,
            }
        )

    guard_log = vault.cache / "logs" / "guard.jsonl"
    for row in read_jsonl(guard_log):
        entries.append(
            {
                "ts": row.get("ts", ""),
                "kind": "guardrail",
                "actor": row.get("persona", "Desk"),
                "target": row.get("tool", ""),
                "status": row.get("decision", ""),
                "summary": f"PreToolUse {row.get('decision', '')} on {row.get('tool', '')}",
                "detail": row,
            }
        )

    entries.sort(key=lambda e: e.get("ts", ""), reverse=True)
    return entries[:200]


def _custom_widgets(vault: VaultPaths) -> list[str]:
    wdir = vault.desk / "widgets"
    if not wdir.is_dir():
        return []
    return sorted(p.name for p in wdir.glob("*.js") if not p.name.startswith("."))


def build_symbol_detail(vault: VaultPaths, cfg: DeskConfig, symbol: str) -> dict:
    """Build complete Company Audit Trail popover payload for `/api/stock/<SYMBOL>`."""
    book = Book(vault)
    sym = book.canonical(symbol)
    cards = load_cards(vault)
    card = cards.get(sym)
    alloc = read_json(vault.cache / "allocation.json", None) or {}
    comp_row = next(
        (r for r in alloc.get("tables", {}).get("company", []) if r.get("group") == sym),
        None,
    )

    px_rows = (read_json(vault.prices_dir / f"{sym}.json", {}) or {}).get("rows", [])
    hist = symbol_history(book, sym, price_rows=px_rows)

    # Related signals, plans, and chronological timeline (fills + corporate actions + handoffs)
    signals = [s for s in _load_signals(vault) if sym in (s.get("symbols") or [])]
    plans = [p for p in load_plans(vault) if p.symbol == sym]
    plan_ids = {p.id for p in plans}
    sig_ids = {s["id"] for s in signals}

    timeline: list[dict] = []
    replay = book.replay()
    for ev in replay.events:
        if ev.symbol != sym:
            continue
        if ev.kind == "fill" and ev.fill:
            f = ev.fill
            timeline.append(
                {
                    "date": f.date,
                    "kind": "fill",
                    "actor": "auditor",
                    "status": f.side,
                    "summary": f"{f.side.upper()} {f.qty:g} @ {cfg.market.currency_symbol}{f.price:,.2f} (after: {ev.qty_after:g} sh)",
                    "note": f.notes or f.source_file,
                }
            )
        elif ev.kind == "action" and ev.action:
            timeline.append(
                {
                    "date": ev.date,
                    "kind": "corporate_action",
                    "actor": "auditor",
                    "status": ev.action.kind,
                    "summary": ev.note,
                    "note": ev.action.evidence,
                }
            )

    for entry in _collect_audit_log(vault):
        hay = f"{entry.get('target', '')} {entry.get('summary', '')}".upper()
        if sym in hay or entry.get("target") in plan_ids or entry.get("target") in sig_ids:
            timeline.append(
                {
                    "date": str(entry.get("ts", ""))[:10],
                    "kind": entry.get("kind", "handoff"),
                    "actor": entry.get("actor", "desk"),
                    "status": entry.get("status", ""),
                    "summary": f"{entry.get('target', '')}: {entry.get('summary', '')}",
                    "note": "",
                }
            )

    timeline.sort(key=lambda x: x.get("date", ""), reverse=True)

    inst = book.instruments.get(sym)
    return {
        "symbol": sym,
        "company": card.company if card else (inst.company if inst else sym),
        "sector": card.sector if card else (inst.sector if inst else "Unclassified"),
        "playbook": card.playbook if card else "watch",
        "position": card.position if card else ("held" if comp_row else "watch"),
        "thesis_confirmed": card.is_human_confirmed if card else False,
        "thesis_status": card.thesis_status if card else "none",
        "thesis_by": card.thesis_by if card else "none",
        "thesis_text": card.thesis_text if card else "",
        "sell_if": list(card.sell_if) if card else [],
        "theses": [asdict(t) for t in card.theses] if card else [],
        "drivers": [asdict(d) for d in card.drivers] if card else [],
        "levels": [asdict(lv) for lv in card.levels] if card else [],
        "allocation": comp_row,
        "history": {
            "rounds": [asdict(r) for r in hist.rounds],
            "total_realized_pnl": hist.total_realized_pnl,
            "total_charges": hist.total_charges,
            "win_count": hist.win_count,
            "loss_count": hist.loss_count,
            "avg_hold_days": hist.avg_hold_days,
            "early_exit_flags": hist.early_exit_flags,
        },
        "signals": signals,
        "plans": [
            {
                "id": p.id,
                "status": p.status,
                "created": p.created,
                "entry": p.entry,
                "stop": p.stop,
                "target": p.target,
                "shares": p.shares,
                "risk_amount": p.risk_amount,
            }
            for p in plans
        ],
        "timeline": timeline,
        "cli_commands": {
            "history": f"ddesk history {sym} --vault {vault.root}",
            "gate": f"ddesk gate {sym} 2500 --vault {vault.root}",
            "plan": f'ddesk plan {sym} --entry <PRICE> --stop <STOP> --invalidation "<SELL_IF>" --vault {vault.root}',
        },
    }


def build_board_payload(vault: VaultPaths, cfg: DeskConfig) -> dict:
    """Assemble the complete JSON snapshot for the Control Plane UI."""
    book = Book(vault)
    cards = load_cards(vault)
    theses = load_theses(vault)
    drivers = load_drivers(vault)
    sources = load_sources(vault)
    plans = load_plans(vault)
    handoffs = latest_handoff_states(vault)

    reconcile = read_reconcile_gate(vault)
    alloc = read_json(vault.cache / "allocation.json", None)
    surv = read_json(vault.cache / "survival.json", None)
    rels = read_json(vault.cache / "relationships.json", {"nodes": [], "links": []})
    run_meta = read_json(vault.cache / "run.json", {"run_date": None, "stages": []})

    card_problems = validate_cards(
        vault,
        cards,
        book=book,
        valid_theses=set(theses.keys()),
        valid_drivers=set(drivers.keys()),
        flag_untagged_holdings=cfg.review_cadence.flag_untagged_holdings,
    )

    # 1. Attention queue across the entire flow
    attention: list[dict] = []
    if reconcile.get("status") not in ("ok", "unverified"):
        attention.append(
            {
                "persona": "Auditor",
                "severity": "critical",
                "title": f"Reconcile gate is {reconcile.get('status', 'never_run').upper()}",
                "detail": f"{len(reconcile.get('gaps', []))} snapshot gap(s) · money reports blocked.",
                "tab": "auditor",
            }
        )
    if surv:
        for b in surv.get("breaches", {}).get("single_name", []):
            attention.append(
                {
                    "persona": "Auditor",
                    "severity": "warn",
                    "title": f"{b['symbol']} exceeds single-name cap ({b['pct']:.1%} vs {b['limit']:.0%})",
                    "detail": "New buys blocked mechanically; review trim plan in Trader tab.",
                    "tab": "auditor",
                    "symbol": b["symbol"],
                }
            )
    for prob in card_problems:
        attention.append(
            {
                "persona": "Trader" if prob.code in ("unconfirmed_thesis", "missing_invalidation") else "Auditor",
                "severity": "critical" if prob.severity == "error" else "warn",
                "title": f"{prob.symbol}: {prob.code.replace('_', ' ')}",
                "detail": prob.message,
                "tab": "trader",
                "symbol": prob.symbol,
            }
        )
    for plan in plans:
        if plan.status in ("proposed", "vetoed"):
            attention.append(
                {
                    "persona": "Desk",
                    "severity": "warn" if plan.status == "vetoed" else "info",
                    "title": f"Plan {plan.id} ({plan.symbol}) is {plan.status.upper()}",
                    "detail": f"Entry {cfg.market.currency_symbol}{plan.entry:,.2f} · Stop {cfg.market.currency_symbol}{plan.stop:,.2f} · {plan.shares} sh",
                    "tab": "trader",
                    "symbol": plan.symbol,
                }
            )

    surv_score = _compute_survivorship_score(reconcile, alloc, surv)
    sleeve = swing_sleeve_summary(vault, book)
    playbooks = _compute_playbooks_summary(alloc, cards, cfg, sleeve)

    # 2. Researcher slice (signals + strength Sankey + Thesis->Driver->Stock->Anti-Thesis Sankey)
    signals = _load_signals(vault)
    signal_sankey = _build_signal_sankey(signals)
    thesis_sankey = _build_thesis_driver_stock_sankey(theses, drivers, cards, alloc)

    # 3. Trader slice (multi-bucket screeners, summary header, plans, ladders, trades done)
    screener_rows, screener_buckets = _load_screeners(vault, cards)
    company_prices = {
        r["group"]: r["price"]
        for r in (alloc or {}).get("tables", {}).get("company", [])
    }

    trades_done: list[dict] = []
    for sym in book.all_symbols():
        px_rows = (read_json(vault.prices_dir / f"{sym}.json", {}) or {}).get("rows", [])
        hist = symbol_history(book, sym, price_rows=px_rows)
        for r in hist.rounds:
            trades_done.append(
                {
                    "symbol": sym,
                    "round": r.round_num,
                    "opened": r.opened,
                    "closed": r.closed or "OPEN",
                    "hold_days": r.hold_days,
                    "avg_buy": r.avg_buy_price,
                    "avg_sell": r.avg_sell_price,
                    "realized_pnl": r.realized_pnl,
                    "return_pct": r.return_pct,
                    "post_exit_90d": r.post_exit_90d_pct,
                    "flags": hist.early_exit_flags if r.closed else [],
                }
            )
    trades_done.sort(key=lambda x: x["opened"], reverse=True)

    plans_waiting: list[dict] = []
    plans_missed_or_vetoed: list[dict] = []
    for p in plans:
        ho = handoffs.get(p.id, {})
        item = {
            "id": p.id,
            "symbol": p.symbol,
            "playbook": p.playbook,
            "status": p.status,
            "created": p.created,
            "entry": p.entry,
            "stop": p.stop,
            "target": p.target,
            "shares": p.shares,
            "risk_amount": p.risk_amount,
            "reason": ho.get("note", ""),
        }
        if p.status in ("proposed", "approved", "open"):
            plans_waiting.append(item)
        elif p.status in ("vetoed", "rejected", "cancelled"):
            plans_missed_or_vetoed.append(item)

    ladders: list[dict] = []
    for sym, card in sorted(cards.items()):
        if not card.levels:
            continue
        ladders.append(
            {
                "symbol": sym,
                "company": card.company,
                "playbook": card.playbook,
                "current_price": company_prices.get(sym),
                "levels": [asdict(lv) for lv in card.levels],
            }
        )

    backtests = load_backtests(vault)
    confluence_cnt = sum(
        1 for r in screener_rows if r["thesis_confluence"] and r["thesis_confluence"].lower() != "none"
    )
    trader_summary = {
        "screener_buckets": len(screener_buckets),
        "candidates": len(screener_rows),
        "confluence_pct": round(confluence_cnt / len(screener_rows), 4) if screener_rows else 0.0,
        "waiting_plans": len(plans_waiting),
        "vetoed_or_passed": len(plans_missed_or_vetoed),
        "active_ladders": len(ladders),
        "open_rounds": sum(1 for t in trades_done if t["closed"] == "OPEN"),
        "backtest_trials": len(backtests),
        "champion_strategies": sum(1 for b in backtests if b.get("status") == "champion"),
    }

    # 4. Auditor slice
    audit_log = _collect_audit_log(vault)

    # 5. Desk / System slice
    manifest_errors = validate_manifest(vault.manifest_file)
    custom_widgets = _custom_widgets(vault)

    return {
        "generated_at": now_tz(cfg.vault.timezone).isoformat(),
        "vault": {
            "name": cfg.vault.name,
            "owner": cfg.vault.owner,
            "path": str(vault.root),
            "currency": cfg.market.currency,
            "currency_symbol": cfg.market.currency_symbol,
            "display_scale": cfg.market.display_scale,
            "timezone": cfg.vault.timezone,
            "benchmark": cfg.market.benchmark,
        },
        "home": {
            "attention": attention,
            "survivorship_score": surv_score,
            "allocation_summary": {
                "book_value": (alloc or {}).get("book_value", 0.0),
                "cost_basis": (alloc or {}).get("cost_basis", 0.0),
                "unrealized_pnl": (alloc or {}).get("unrealized_pnl", 0.0),
                "unrealized_pct": (alloc or {}).get("unrealized_pct", 0.0),
                "realized_pnl": (alloc or {}).get("realized_pnl_all_time", 0.0),
                "thesis_coverage": (alloc or {}).get("thesis_coverage", {}),
                "top_sectors": (alloc or {}).get("tables", {}).get("sector", [])[:4],
                "top_theses": (alloc or {}).get("tables", {}).get("thesis", [])[:4],
            },
            "playbooks": playbooks,
            "swing_sleeve": playbooks["swing_sleeve"],
            "signals_summary": {
                "total": len(signals),
                "used": sum(1 for s in signals if s["used"]),
                "strong": sum(1 for s in signals if s["strength"] >= 70),
                "filtered": sum(1 for s in signals if s["verdict"] in ("contradicted", "noise")),
            },
            "custom_widgets": custom_widgets,
        },
        "researcher": {
            "signals": signals,
            "sankey": signal_sankey,
            "thesis_sankey": thesis_sankey,
            "drivers": [
                {"id": d.id, "title": d.title, "ticker": d.ticker}
                for _, d in sorted(drivers.items())
            ],
            "sources": [
                {"id": s.id, "kind": s.kind, "status": s.status, "url": s.url}
                for s in sources
            ],
            "relationships": rels,
        },
        "trader": {
            "summary": trader_summary,
            "screener": screener_rows,
            "screener_buckets": screener_buckets,
            "backtests": backtests,
            "trades_done": trades_done,
            "plans_waiting": plans_waiting,
            "plans_missed_or_vetoed": plans_missed_or_vetoed,
            "ladders": ladders,
            "theses": [
                {
                    "id": th.id,
                    "title": th.title,
                    "status": th.status,
                    "steps": [asdict(s) for s in th.steps],
                    "anti_theses": [asdict(a) for a in th.anti_theses],
                }
                for _, th in sorted(theses.items())
            ],
        },
        "auditor": {
            "reconcile": reconcile,
            "allocation": alloc,
            "survival": surv,
            "relationships": rels,
            "audit_log": audit_log,
        },
        "desk": {
            "run": run_meta,
            "manifest_errors": manifest_errors,
            "custom_widgets": custom_widgets,
            "config_summary": {
                "market": asdict(cfg.market),
                "budget": asdict(cfg.budget),
                "survival": asdict(cfg.survival),
                "reconcile": asdict(cfg.reconcile),
                "guardrails": {
                    "forbid_order_execution": cfg.guardrails.forbid_order_execution,
                    "enforce_persona_boundaries": cfg.guardrails.enforce_persona_boundaries,
                    "require_human_approval_tools": list(cfg.guardrails.require_human_approval_tools),
                },
            },
        },
    }
