"""Vault scaffolding for `ddesk init` and `ddesk init --demo`.

Creates a clean, hackable starter vault (Markdown + CSV + TOML) or a 5-stock
synthetic demo vault that works 100% offline to test every bias-breaking check.
"""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

from .common import VaultPaths, append_jsonl, write_json, write_text_atomic
from .config import DEFAULT_DESK_TOML
from .manifest import DEFAULT_MANIFEST

COMPANY_CARD_TEMPLATE = """---
type: company-card
symbol: SYMBOL
company: Company Name
sector: Unclassified
playbook: watch            # hold | swing | trim-exit | watch
position: watch            # held | watch | exited
thesis_status: draft       # draft | assumed | confirmed
thesis_by: agent           # human | agent
thesis_kind: company       # driver | company | time-correction
tags: [investing, card]
---

# SYMBOL · Company Name

> [!important] Next
> 1. Define thesis and invalidation rules before allocating capital.

## 1 · Plan & Levels

| # | Side | Price | Qty | Condition | Status |
|---|---|---|---|---|---|
| B1 | BUY | | | | planned |
| S1 | SELL | | | | planned |
| R1 | REVIEW | | — | Thesis break check | active |

## 2 · Company & Thesis

**Thesis:** One paragraph explaining why this business wins, in your own words.

**What has to go right:**
- 

**Sell if (invalidation):**
- 

### Theses

| Thesis | Weight | Why | Stated by |
|---|---|---|---|
| company | 1.00 | | human, YYYY-MM-DD |

### Company Factors

| Factor | Kind | Dir | Since | State | Evidence | Stated by |
|---|---|---|---|---|---|---|

### Drivers

| Driver | Direction | Weight | Why | Stated by |
|---|---|---|---|---|

<!-- ddesk:price_state:start -->
<!-- ddesk:price_state:end -->

## 3 · What We Did

### Lessons

- 

<!-- ddesk:history:start -->
<!-- ddesk:history:end -->

## 4 · Signals

<!-- ddesk:signals:start -->
<!-- ddesk:signals:end -->

## 5 · Review Log

| Date | Event | Verdict |
|---|---|---|
"""

THESIS_TEMPLATE = """---
type: thesis
id: my-thesis-id
title: Short Thesis Title
status: forming            # forming | active | weakening | broken | played-out
created: YYYY-MM-DD
tags: [thesis]
---

# Short Thesis Title

**Core claim:** One clear causal chain from external drivers to company cash flows.

### Path

| Driver | Needs | Why |
|---|---|---|
| [[driver-id]] | up | Explain causal link |

### Anti-Theses

| Risk | Opposes | Early warning signal |
|---|---|---|
| Counter-trend | [[driver-id]] | What observable data disproves this thesis |
"""

DRIVER_TEMPLATE = """---
type: driver
id: my-driver-id
title: Driver Title
ticker: ""                 # Optional open Yahoo ticker (e.g. ^TNX, CL=F, GC=F)
direction_note: ""
tags: [driver]
---

# Driver Title

Describe what this external force measures and which sectors/theses depend on it.
"""

SWING_PLAN_TEMPLATE = """---
type: swing-plan
id: P-YYYYMMDD-01
symbol: SYMBOL
playbook: swing
status: proposed           # proposed | approved | open | closed | cancelled
created: YYYY-MM-DD
entry: 0.0
stop: 0.0
target: 0.0
shares: 0
risk_amount: 0.0
time_stop_days: 20
compliant: pending         # Y | N | pending
exit_reason: ""
realized_r: ""
---

# P-YYYYMMDD-01 · SYMBOL

## Setup & Catalyst
- 

## Invalidation
- Hard price stop at `stop`; time stop after `time_stop_days` sessions.

## Trade-History Mirror
<!-- ddesk:history:start -->
<!-- ddesk:history:end -->
"""

FILLS_HEADER = "date,time,symbol,side,qty,price,charges,exchange,playbook_tag,plan_id,trade_id,notes\n"

DEMO_FILLS_CSV = """date,time,symbol,side,qty,price,charges,exchange,playbook_tag,plan_id,trade_id,notes
2024-02-10,10:15:00,ACME,buy,100,80.00,2.00,NASDAQ,hold,,D-1001,Initial robotics thesis starter
2024-06-18,14:20:00,ACME,buy,50,92.00,1.50,NASDAQ,hold,,D-1002,Added on backlog acceleration
2025-07-08,11:05:00,ACME,sell,60,64.00,1.50,NASDAQ,hold,,D-1003,Trimmed 20% post 2:1 split at +45%
2024-03-05,10:30:00,SOLARX,buy,120,50.00,2.00,NASDAQ,hold,,D-2001,Grid capex cycle entry
2024-07-15,15:10:00,SOLARX,sell,120,59.00,2.00,NASDAQ,hold,,D-2002,Sold full position early on +18% gain
2025-02-20,10:45:00,SOLARX,buy,100,84.00,2.00,NASDAQ,hold,,D-2003,Re-entered after watching rally continue
2024-04-12,09:50:00,MEDCO,buy,260,115.00,3.00,NASDAQ,hold,,D-3001,Core diagnostics compounder
2024-05-02,10:00:00,RUSTY,buy,100,40.00,1.50,NASDAQ,hold,,D-4001,Turnaround bet without thesis
2024-06-20,11:15:00,RUSTY,buy,100,33.00,1.50,NASDAQ,hold,,D-4002,Averaged down #1
2024-08-14,13:40:00,RUSTY,buy,100,26.00,1.50,NASDAQ,hold,,D-4003,Averaged down #2
2024-10-03,15:30:00,RUSTY,sell,300,22.00,2.50,NASDAQ,hold,,D-4004,Capitulated at loss
2026-01-15,10:20:00,ORBIT,buy,150,42.00,1.50,NASDAQ,swing,P-20260115-01,D-5001,Impulse buy lacking confirmed thesis
"""

DEMO_SNAPSHOT_CSV = """as_of,symbol,qty,avg_cost
2026-01-20,ACME,240,42.02
2026-01-20,SOLARX,100,84.02
2026-01-20,MEDCO,260,115.01
2026-01-20,ORBIT,150,42.01
"""

DEMO_CORPORATE_ACTIONS = [
    {
        "date": "2025-03-01",
        "kind": "split",
        "symbol": "ACME",
        "ratio": 2.0,
        "evidence": "2-for-1 stock split effective 2025-03-01",
    }
]

DEMO_INSTRUMENTS = {
    "ACME": {"company": "Acme Robotics Corp", "sector": "Technology", "aliases": []},
    "SOLARX": {"company": "SolarX Grid Systems", "sector": "Energy", "aliases": []},
    "MEDCO": {"company": "MedCo Diagnostics", "sector": "Healthcare", "aliases": []},
    "RUSTY": {"company": "Rusty Retail Group", "sector": "Consumer", "aliases": []},
    "ORBIT": {"company": "Orbit Logistics", "sector": "Industrials", "aliases": []},
}


def _demo_price_series(
    start: dt.date,
    end: dt.date,
    start_price: float,
    end_price: float,
    wave_amp: float = 0.04,
    phase: float = 0.0,
) -> list[list]:
    """Generate deterministic weekday synthetic prices for offline demo runs."""
    days: list[dt.date] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    n = max(1, len(days) - 1)
    rows: list[list] = []
    for i, d in enumerate(days):
        t = i / n
        base = start_price * ((end_price / start_price) ** t)
        wave = 1.0 + wave_amp * math.sin(2 * math.pi * t * 5.0 + phase)
        px = round(base * wave, 2)
        rows.append([d.isoformat(), px, px])
    return rows


def _write_demo_cards(vault: VaultPaths) -> None:
    cards = {
        "ACME": """---
type: company-card
symbol: ACME
company: Acme Robotics Corp
sector: Technology
playbook: hold
position: held
thesis_status: confirmed
thesis_by: human
thesis_kind: driver
tags: [investing, card]
---

# ACME · Acme Robotics Corp

> [!important] Next
> 1. Hold core post-split position; review quarterly order backlog.

## 1 · Plan & Levels

| # | Side | Price | Qty | Condition | Status |
|---|---|---|---|---|---|
| B1 | BUY | 52.00 | 50 | Pullback to 200-day average | planned |
| S1 | SELL | 95.00 | 60 | Trim 25% if valuation stretches | planned |

## 2 · Company & Thesis

**Thesis:** Industrial automation leader compounding recurring maintenance revenue as factory labor tightens.

**Sell if (invalidation):**
- Gross margin drops below 42% for two consecutive quarters.

### Theses

| Thesis | Weight | Why | Stated by |
|---|---|---|---|
| ai-automation | 0.70 | Secular factory automation spend | human, 2024-02-10 |
| company | 0.30 | Proprietary servo controller moat | human, 2024-02-10 |

### Drivers

| Driver | Direction | Weight | Why | Stated by |
|---|---|---|---|---|
| [[industrial-capex]] | +1 | 0.70 | Direct equipment orders | human, 2024-02-10 |
| [[us-rates]] | -1 | 0.30 | Higher financing costs slow CapEx | human, 2024-02-10 |

<!-- ddesk:history:start -->
<!-- ddesk:history:end -->
""",
        "SOLARX": """---
type: company-card
symbol: SOLARX
company: SolarX Grid Systems
sector: Energy
playbook: hold
position: held
thesis_status: confirmed
thesis_by: human
thesis_kind: driver
tags: [investing, card]
---

# SOLARX · SolarX Grid Systems

> [!important] Next
> 1. Do not repeat 2024 early exit — hold core while grid backlog grows.

## 1 · Plan & Levels

| # | Side | Price | Qty | Condition | Status |
|---|---|---|---|---|---|
| B1 | BUY | 96.00 | 25 | Pullback to 50-day average | active |
| B2 | BUY | 84.00 | 40 | Re-test of prior base | planned |
| S1 | SELL | 145.00 | 30 | Trim 30% on valuation stretch | planned |
| R1 | REVIEW | 78.00 | — | Check book-to-bill ratio | active |

## 2 · Company & Thesis

**Thesis:** High-voltage transformer and storage integrator riding multi-year grid modernization.

**Sell if (invalidation):**
- Book-to-bill ratio falls below 1.0x.

### Theses

| Thesis | Weight | Why | Stated by |
|---|---|---|---|
| grid-electrification | 0.80 | Transformer shortage & grid upgrades | human, 2024-03-05 |
| company | 0.20 | Execution margin expansion | human, 2024-03-05 |

### Drivers

| Driver | Direction | Weight | Why | Stated by |
|---|---|---|---|---|
| [[industrial-capex]] | +1 | 0.80 | Utility CapEx budgets | human, 2024-03-05 |

<!-- ddesk:history:start -->
<!-- ddesk:history:end -->
""",
        "MEDCO": """---
type: company-card
symbol: MEDCO
company: MedCo Diagnostics
sector: Healthcare
playbook: hold
position: held
thesis_status: confirmed
thesis_by: human
thesis_kind: company
tags: [investing, card]
---

# MEDCO · MedCo Diagnostics

> [!important] Next
> 1. Above 20% single-name cap — hold existing shares, block new buys.

## 1 · Plan & Levels

| # | Side | Price | Qty | Condition | Status |
|---|---|---|---|---|---|
| S1 | SELL | 160.00 | 50 | Trim back toward 20% cap | planned |
| R1 | REVIEW | 125.00 | — | Operating margin check | active |

## 2 · Company & Thesis

**Thesis:** High-ROIC diagnostics network with sticky hospital lab contracts.

**Sell if (invalidation):**
- Reimbursement cuts reduce operating margin below 18%.

### Theses

| Thesis | Weight | Why | Stated by |
|---|---|---|---|
| company | 1.00 | Defensive healthcare cashflows | human, 2024-04-12 |

<!-- ddesk:history:start -->
<!-- ddesk:history:end -->
""",
        "ORBIT": """---
type: company-card
symbol: ORBIT
company: Orbit Logistics
sector: Industrials
playbook: swing
position: held
thesis_status: draft
thesis_by: agent
thesis_kind: company
tags: [investing, card]
---

# ORBIT · Orbit Logistics

> [!important] Next
> 1. Missing confirmed human thesis — review or exit.

## 2 · Company & Thesis

**Thesis:** Draft placeholder — bought before writing invalidation rules.

### Theses

| Thesis | Weight | Why | Stated by |
|---|---|---|---|
| company | 1.00 | Unconfirmed draft | agent, 2026-01-15 |

<!-- ddesk:history:start -->
<!-- ddesk:history:end -->
""",
    }
    for sym, content in cards.items():
        write_text_atomic(vault.cards_dir / f"{sym}.md", content)


def _write_demo_theses_and_drivers(vault: VaultPaths) -> None:
    write_text_atomic(
        vault.drivers_dir / "industrial-capex.md",
        """---
type: driver
id: industrial-capex
title: Industrial CapEx Cycle
ticker: XLI
tags: [driver]
---

# Industrial CapEx Cycle

Tracks multi-year reshoring, factory automation, and grid investment cycles.
""",
    )
    write_text_atomic(
        vault.drivers_dir / "us-rates.md",
        """---
type: driver
id: us-rates
title: US 10Y Treasury Yield
ticker: ^TNX
tags: [driver]
---

# US 10Y Treasury Yield

Discount rate and financing cost headwind for capital-intensive growth businesses.
""",
    )
    write_text_atomic(
        vault.theses_dir / "ai-automation.md",
        """---
type: thesis
id: ai-automation
title: Factory AI & Robotics Automation
status: active
created: 2024-02-01
tags: [thesis]
---

# Factory AI & Robotics Automation

**Core claim:** Structural manufacturing labor shortages accelerate multi-year robotics adoption.

### Path

| Driver | Needs | Why |
|---|---|---|
| [[industrial-capex]] | up | Sustained factory re-tooling spend |
| [[us-rates]] | down | Cheaper CapEx financing |

### Anti-Theses

| Risk | Opposes | Early warning signal |
|---|---|---|
| Prolonged CapEx freeze | [[industrial-capex]] | PMI below 46 for 3 consecutive months |
""",
    )
    write_text_atomic(
        vault.theses_dir / "grid-electrification.md",
        """---
type: thesis
id: grid-electrification
title: Grid Modernization & Electrification
status: active
created: 2024-03-01
tags: [thesis]
---

# Grid Modernization & Electrification

**Core claim:** Data-center load growth and renewable interconnection force decade-long grid upgrades.

### Path

| Driver | Needs | Why |
|---|---|---|
| [[industrial-capex]] | up | Utility grid budgets expanding |

### Anti-Theses

| Risk | Opposes | Early warning signal |
|---|---|---|
| Utility rate-case pushback | [[industrial-capex]] | Regulator rejections of grid CapEx plans |
""",
    )


def init_vault(target: Path, *, demo: bool = False, force: bool = False) -> VaultPaths:
    """Create a starter vault (or synthetic demo vault) at `target`."""
    vault = VaultPaths(target.expanduser().resolve())
    if vault.config_file.exists() and not force:
        raise FileExistsError(
            f"Vault already exists at {vault.root} (pass --force to overwrite scaffold files)."
        )

    # Create persona directories
    for folder in (
        vault.desk / "handoffs",
        vault.cache / "prices",
        vault.researcher / "sources",
        vault.researcher / "drivers",
        vault.researcher / "notes",
        vault.trader / "cards",
        vault.trader / "theses",
        vault.trader / "plans",
        vault.trader / "templates",
        vault.auditor / "fills",
        vault.auditor / "book",
        vault.auditor / "ledger",
        vault.auditor / "reports",
    ):
        folder.mkdir(parents=True, exist_ok=True)

    # Core config & manifest
    cfg_text = DEFAULT_DESK_TOML
    if demo:
        cfg_text = cfg_text.replace('name = "My Decision Desk"', 'name = "Demo Decision Desk"')
        cfg_text = cfg_text.replace('price_provider = "yahoo"', 'price_provider = "csv"')
    write_text_atomic(vault.config_file, cfg_text)
    write_json(vault.manifest_file, DEFAULT_MANIFEST)

    # Starter templates
    write_text_atomic(vault.trader / "templates" / "Company Card Template.md", COMPANY_CARD_TEMPLATE)
    write_text_atomic(vault.trader / "templates" / "Thesis Template.md", THESIS_TEMPLATE)
    write_text_atomic(vault.trader / "templates" / "Driver Template.md", DRIVER_TEMPLATE)
    write_text_atomic(vault.trader / "templates" / "Swing Plan Template.md", SWING_PLAN_TEMPLATE)
    write_text_atomic(
        vault.researcher / "Inbox.md",
        "# Research Inbox\n\nPaste raw notes, links, or transcripts here for review.\n",
    )

    if demo:
        write_text_atomic(vault.fills_dir / "2024_2026_demo_fills.csv", DEMO_FILLS_CSV)
        write_text_atomic(vault.holdings_snapshot, DEMO_SNAPSHOT_CSV)
        write_json(vault.corporate_actions, DEMO_CORPORATE_ACTIONS)
        write_json(vault.instruments, DEMO_INSTRUMENTS)
        _write_demo_cards(vault)
        _write_demo_theses_and_drivers(vault)

        # Synthetic offline prices so post-exit drift & valuations work with zero network calls.
        start, end = dt.date(2024, 1, 2), dt.date(2026, 1, 20)
        demo_prices = {
            "ACME": _demo_price_series(start, end, 40.0, 74.0, wave_amp=0.05, phase=0.2),
            # SOLARX ramps strongly after the 2024-07-15 exit ($59 -> ~$85+ in 90d -> $112)
            "SOLARX": _demo_price_series(start, end, 46.0, 118.0, wave_amp=0.06, phase=1.1),
            "MEDCO": _demo_price_series(start, end, 110.0, 145.0, wave_amp=0.03, phase=2.0),
            "RUSTY": _demo_price_series(start, end, 42.0, 16.0, wave_amp=0.04, phase=0.7),
            "ORBIT": _demo_price_series(start, end, 38.0, 44.0, wave_amp=0.05, phase=2.8),
            "_GSPC": _demo_price_series(start, end, 4750.0, 6050.0, wave_amp=0.03, phase=0.0),
        }
        for sym, rows in demo_prices.items():
            write_json(
                vault.prices_dir / f"{sym}.json",
                {"symbol": sym, "fetched": end.isoformat(), "rows": rows},
            )
        _write_demo_ux_data(vault)
    else:
        write_text_atomic(vault.fills_dir / "fills.csv", FILLS_HEADER)
        write_json(vault.corporate_actions, [])
        write_json(vault.instruments, {})

    return vault


def _write_demo_ux_data(vault: VaultPaths) -> None:
    """Seed synthetic signals, screener, sample plans, audit trail, and a starter custom widget."""
    demo_signals = [
        {
            "id": "SIG-01",
            "date": "2026-01-12",
            "title": "Utility transformer lead times hit 110 weeks",
            "source": "Grid Industry Filings",
            "strength": 88,
            "verdict": "signal",
            "used": True,
            "used_in": "grid-electrification",
            "why": "Confirmed across 3 independent utility filings; order backlogs up 42% YoY with pricing power intact.",
            "counter_evidence": "New Asian capacity scheduled for late 2027 could ease bottlenecks.",
            "drivers": ["industrial-capex"],
            "symbols": ["SOLARX"],
            "backtest": {"sample_size": 18, "hit_rate": 0.72, "avg_return_90d": 0.142, "status": "passed"},
        },
        {
            "id": "SIG-02",
            "date": "2026-01-14",
            "title": "Factory wage inflation accelerates +6.4% YoY",
            "source": "Macro Labor Series",
            "strength": 79,
            "verdict": "signal",
            "used": True,
            "used_in": "ai-automation",
            "why": "Primary payroll survey confirms sustained payback compression on factory robotics.",
            "counter_evidence": "Higher interest rates delay small-manufacturer CapEx.",
            "drivers": ["industrial-capex", "us-rates"],
            "symbols": ["ACME"],
            "backtest": {"sample_size": 24, "hit_rate": 0.67, "avg_return_90d": 0.118, "status": "passed"},
        },
        {
            "id": "SIG-03",
            "date": "2026-01-16",
            "title": "Data-center cooling RFP surge in Midwest",
            "source": "Regional Utility Dockets",
            "strength": 74,
            "verdict": "signal",
            "used": False,
            "used_in": "",
            "why": "Verified permit filings from 2 separate operators; watching valuation before building a card.",
            "counter_evidence": "Power grid interconnection delays may push revenue into 2027.",
            "drivers": ["industrial-capex"],
            "symbols": ["GRIDCO"],
            "backtest": {"sample_size": 11, "hit_rate": 0.64, "avg_return_90d": 0.095, "status": "thin_sample"},
        },
        {
            "id": "SIG-04",
            "date": "2026-01-17",
            "title": "Consensus expects 2 rate cuts by Q4",
            "source": "Market Media RSS",
            "strength": 45,
            "verdict": "knowledge",
            "used": False,
            "used_in": "",
            "why": "True statement of consensus, but already fully reflected in Treasury futures (no edge).",
            "counter_evidence": "Sticky services inflation could keep yields elevated.",
            "drivers": ["us-rates"],
            "symbols": [],
            "backtest": {"sample_size": 30, "hit_rate": 0.50, "avg_return_90d": 0.008, "status": "no_edge"},
        },
        {
            "id": "SIG-05",
            "date": "2026-01-18",
            "title": "Viral post claims Rusty Retail turnaround imminent",
            "source": "Social Feed",
            "strength": 20,
            "verdict": "contradicted",
            "used": False,
            "used_in": "",
            "why": "Single anonymous origin; contradicted by Q3 same-store sales (-9%) and rising inventory days.",
            "counter_evidence": "Primary 10-Q shows negative free cash flow for 4 straight quarters.",
            "drivers": [],
            "symbols": ["RUSTY"],
            "backtest": {"sample_size": 15, "hit_rate": 0.27, "avg_return_90d": -0.084, "status": "failed"},
        },
        {
            "id": "SIG-06",
            "date": "2026-01-19",
            "title": "Broker upgrade headline on Orbit Logistics",
            "source": "Market Media RSS",
            "strength": 30,
            "verdict": "noise",
            "used": False,
            "used_in": "",
            "why": "Price-target raise with zero change to revenue or margin estimates; restatement only.",
            "counter_evidence": "Freight rates remain flat QoQ.",
            "drivers": [],
            "symbols": ["ORBIT"],
            "backtest": {"sample_size": 40, "hit_rate": 0.48, "avg_return_90d": -0.004, "status": "no_edge"},
        },
    ]
    append_jsonl(vault.researcher / "claims" / "signals.jsonl", demo_signals)

    demo_screener = """screener,symbol,company,sector,setup,price,score,status,thesis_confluence,notes
Macro CapEx Leaders,ACME,Acme Robotics Corp,Technology,Core Hold,74.74,88,held,ai-automation,Post-split leader; wait for 200DMA pullback to add
Macro CapEx Leaders,SOLARX,SolarX Grid Systems,Energy,Pullback Ladder,124.31,85,held,grid-electrification,Strong backlog; ladder B1 active at $96
Macro CapEx Leaders,GRIDCO,GridCo Power Tech,Utilities,Base Breakout,58.40,82,watching,grid-electrification,Clean thesis confluence with SIG-03; plan proposed
Quality Compounders,MEDCO,MedCo Diagnostics,Healthcare,Cap Breached,148.92,70,held,company,Above 20% single-name cap — buys blocked by Auditor
Risk & Review,ORBIT,Orbit Logistics,Industrials,Unconfirmed,44.74,35,held,none,Needs confirmed human thesis & sell-if rule
Risk & Review,RUSTY,Rusty Retail Group,Consumer,Avoid,16.10,18,avoid,none,Contradicted turnaround narrative; past averaging-down loss
"""
    write_text_atomic(vault.trader / "screener.csv", demo_screener)
    (vault.trader / "screeners").mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        vault.trader / "screeners" / "value-dip-watch.csv",
        """symbol,company,sector,setup,price,score,status,thesis_confluence,notes
SOLARX,SolarX Grid Systems,Energy,50DMA Dip Zone,124.31,84,watching,grid-electrification,Matches B1 buy ladder zone if pullback triggers
VOLTCO,VoltCo Storage,Energy,Multi-Month Base,31.20,76,watching,grid-electrification,Candidate for Researcher signal brief before planning
""",
    )

    # Sample waiting plan (CLEARED) + vetoed plan (VETOED) so Trader tab shows Why / Why Not immediately
    write_text_atomic(
        vault.plans_dir / "P-20260118-01 GRIDCO.md",
        """---
type: swing-plan
id: P-20260118-01
symbol: GRIDCO
playbook: swing
status: proposed
created: 2026-01-18
entry: 59.0
stop: 54.0
target: 69.0
shares: 50
risk_amount: 250.0
time_stop_days: 20
compliant: pending
---

# P-20260118-01 · GRIDCO (CLEARED)

- **Why:** Direct beneficiary of Midwest data-center cooling RFPs (SIG-03) with clean base risk/reward.
- **Sell if:** Daily close below $54.00 or utility permit cancellation.
""",
    )
    write_text_atomic(
        vault.plans_dir / "P-20260119-02 MEDCO.md",
        """---
type: swing-plan
id: P-20260119-02
symbol: MEDCO
playbook: hold
status: vetoed
created: 2026-01-19
entry: 148.0
stop: 136.0
target: 172.0
shares: 35
risk_amount: 420.0
time_stop_days: 30
compliant: pending
---

# P-20260119-02 · MEDCO (VETOED)

- **Why not:** Vetoed mechanically by Auditor — MEDCO already at 51.1% vs 20% single-name cap.
""",
    )

    demo_handoffs = [
        {
            "ts": "2026-01-16T09:15:00+00:00",
            "id": "SIG-03",
            "status": "briefed",
            "actor": "researcher",
            "note": "Validated Midwest utility cooling RFP filings (strength 74, thin backtest sample).",
        },
        {
            "ts": "2026-01-18T11:00:00+00:00",
            "id": "P-20260118-01",
            "status": "proposed",
            "actor": "trader",
            "note": "GRIDCO swing plan: entry $59, stop $54, 50 sh ($250 risk); aligned with grid-electrification.",
        },
        {
            "ts": "2026-01-18T11:01:00+00:00",
            "id": "P-20260118-01",
            "status": "cleared",
            "actor": "auditor",
            "note": "All survivorship limits passed (2.9% post-buy weight, 2.9% Utilities sector, cooldown clear).",
        },
        {
            "ts": "2026-01-19T14:20:00+00:00",
            "id": "P-20260119-02",
            "status": "proposed",
            "actor": "trader",
            "note": "MEDCO add proposal: 35 sh @ $148.",
        },
        {
            "ts": "2026-01-19T14:20:05+00:00",
            "id": "P-20260119-02",
            "status": "vetoed",
            "actor": "auditor",
            "note": "VETO single_name_cap (51.1% > 20%) and sector_cap Healthcare (51.1% > 35%).",
        },
    ]
    append_jsonl(vault.handoffs_log, demo_handoffs)
    append_jsonl(vault.events_log, [{"kind": "handoff", **r} for r in demo_handoffs])

    # Seed append-only Strategy & Ladder Backtest Trials (overfitting trial counter)
    demo_backtests = [
        {
            "id": "BT-20260110-01",
            "date": "2026-01-10",
            "name": "Back-Loaded Drawdown Ladder (15/20/28/37%)",
            "kind": "ladder",
            "status": "champion",
            "period": "2018-2025",
            "trades": 48,
            "win_rate": 0.71,
            "avg_r": 1.65,
            "expectancy": 0.148,
            "max_dd": -0.135,
            "vs_benchmark": 0.042,
            "engine": "python",
            "notes": "Beats equal-weight averaging on drawdowns; requires confirmed thesis + permanent core trim rule.",
        },
        {
            "id": "BT-20260114-02",
            "date": "2026-01-14",
            "name": "Thesis-Confluent 50DMA Pullback",
            "kind": "strategy",
            "status": "challenger",
            "period": "2019-2025",
            "trades": 34,
            "win_rate": 0.56,
            "avg_r": 0.88,
            "expectancy": 0.064,
            "max_dd": -0.112,
            "vs_benchmark": 0.029,
            "engine": "vectorbt",
            "notes": "In 4-week shadow validation; 1.5x ATR stop floor removes premature stop-outs.",
        },
        {
            "id": "BT-20260116-03",
            "date": "2026-01-16",
            "name": "Unfiltered Social Turnaround Dip Buy",
            "kind": "strategy",
            "status": "rejected",
            "period": "2019-2025",
            "trades": 62,
            "win_rate": 0.34,
            "avg_r": -0.42,
            "expectancy": -0.058,
            "max_dd": -0.384,
            "vs_benchmark": -0.195,
            "engine": "python",
            "notes": "Negative expectancy net of costs; kept in log permanently so we never retry this trap.",
        },
    ]
    append_jsonl(vault.trader / "journal" / "backtest_runs.jsonl", demo_backtests)

    # Example plug-in widget showing users how to extend the Home dashboard in ~15 lines
    (vault.desk / "widgets").mkdir(parents=True, exist_ok=True)
    write_text_atomic(
        vault.desk / "widgets" / "01-discipline-mantra.js",
        """// Example custom Home widget — drop any .js file in Desk/widgets/ to add your own card.
window.DDESK_WIDGETS = window.DDESK_WIDGETS || [];
window.DDESK_WIDGETS.push({
  id: "discipline-mantra",
  title: "Weekly Discipline Check (Custom Widget)",
  render(data, helpers) {
    const cov = data.home?.allocation_summary?.thesis_coverage || {};
    const pct = Math.round((cov.confirmed_pct || 0) * 100);
    const wrap = document.createElement("div");
    wrap.className = "widget-body";
    wrap.innerHTML =
      `<p class="muted">Drop custom <code>.js</code> widgets in <code>Desk/widgets/</code> to extend Home.</p>` +
      `<div class="stat-row"><span>Confirmed thesis coverage</span><strong>${pct}%</strong></div>` +
      `<div class="stat-row"><span>Active signals tracked</span><strong>${(data.researcher?.signals || []).length}</strong></div>`;
    return wrap;
  },
});
""",
    )
