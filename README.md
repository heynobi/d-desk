# `d-desk` — Decision Desk

> **An open-source, plain-text Investment Discipline & Audit OS.**  
> Bring your own theses, CSV fills, budget, limits, skills, MCPs, and AI agents — **zero pip dependencies, zero broker lock-in, zero auto-order execution.**

Most retail investors don't fail from a shortage of indicators or stock tips. They fail from **buying without a written thesis, hiding concentration behind different tickers, selling winners too early, and trading without an audit trail**.

`d-desk` is a hackable starter template that separates **Signals**, **Strategies**, **Survivorship**, and **Decisions** into four isolated personas so confirmation bias cannot quietly cross boundaries.

<p align="center">
  <img src="docs/personas-venn.svg" alt="d-desk Four Personas Venn Diagram — Researcher (Signals), Trader (Strategies), Auditor (Survivorship), Desk (Decisions)" width="680" />
</p>

---


## 60-Second Quickstart (Isolated Demo)

```bash
git clone https://github.com/heynobi/d-desk.git
cd d-desk

# Spin up an isolated synthetic demo vault in demo/vault and open the UI
./demo/run-demo.sh
```

Or set up your own private vault right away:

```bash
pip install --no-deps -e .
ddesk init ~/my-desk-vault
ddesk init-agents --vault ~/my-desk-vault   # Optional: persona charters, guard hook & skills
ddesk run --vault ~/my-desk-vault
ddesk board --vault ~/my-desk-vault --open
```

---

## The Four Personas & Their Ultimate Goals

| Persona | Folder | Ultimate Goal | Core Discipline |
|---|---|---|---|
| **Researcher** | `Researcher/` | **Signals** | Separates verifiable signals from noise — **blind to money** (`Desk/.cache/universe.json` carries zero qty, cost, or P&L). |
| **Trader** | `Trader/` | **Strategies** | Turns signals into explicit theses, anti-theses, ladders, and sized plans. Must write *Sell if* before sizing; never places orders. |
| **Auditor** | `Auditor/` | **Survivorship** | Keeps you in the game first (`Survivorship → Truth → Leakage → Attribution → Scorecards`). Mechanical veto on `desk.toml` limits; blocks money reports on reconcile gaps. |
| **Desk** | `Desk/` | **Decisions** | Orchestrates the pipeline, serves the Control Plane UI, logs persona handoffs, and frames clear choices for the human. |

**Authority order:** `Human (dated exception) > Auditor (Survivorship) > Trader (Strategy) > Researcher (Signal)`

---

## Control Plane UI (Minimal · Light/Dark · Zero CDNs)

- **Home:** Summary widget grid (*Needs My Attention*, *Survivorship Score*, *Allocation Summary*, *Swing Sleeve*) + drop-in custom widgets from `Desk/widgets/*.js`, per-widget `↻` refresh, and auto-refresh interval selector.
- **Researcher:** Interactive pure-SVG **Sankey Flow** (*Sources → Signals → Used / Filtered → Targets* + *Theses › Drivers › Stocks › Anti-Theses*), strength color-coding, Live Inspector, signal backtest metrics, and `ddesk test-signals` forward-return checking.
- **Trader:** Multi-bucket screeners (`Trader/screener.csv` + `Trader/screeners/*.csv`) with **Thesis Confluence** filter, **Strategy & Ladder Backtest Scorecard** (`champion / challenger / bench / rejected` + trial count), **Why / Waiting** vs. **Why Not / Vetoed** plans, visual **Ladder Flow**, **Trades We Did** with post-exit drift, and clickable **Stock Audit-Trail modals**.
- **Auditor:** Switchable **Allocation Map** (*Thesis · Driver · Sector · Company*), cashflow-adjusted **Drawdown Curve**, **Cutthroat Stress Shocks**, and **Expandable Audit Log**.
- **Desk (System):** Safe pipeline triggers (`Rebuild Offline`, `Refresh Prices`, `Ingest Sources`), stage status, live `desk.toml` policy viewer, and custom extension registry.

___

## Documentation Map

| Guide | Read This When… |
|---|---|
| **[Demo Walkthrough (`demo/README.md`)](demo/README.md)** | You want to try the 5-stock synthetic demo offline in 60 seconds (`./demo/run-demo.sh`). |
| **[Getting Started (`docs/GETTING_STARTED.md`)](docs/GETTING_STARTED.md)** | You're ready to set up your own private vault (`desk.toml`, `fills.csv`, thesis cards, Docker). |
| **[Control Plane UI Guide (`docs/UI_GUIDE.md`)](docs/UI_GUIDE.md)** | You're opening the browser UI for the first time and want a tab-by-tab walkthrough. |
| **[CLI vs. UI (`docs/CLI_VS_UI.md`)](docs/CLI_VS_UI.md)** | You want to know what `ddesk` CLI owns vs. what the browser Control Plane owns. |
| **[Extending the Starter Pack (`docs/EXTENDING.md`)](docs/EXTENDING.md)** | You want to plug in custom skills, screeners, MCPs, data feeds, broker CSV importers, or UI widgets. |
| **[Architecture (`ARCHITECTURE.md`)](ARCHITECTURE.md)** | You want the system laws, 3 data grades, authority order, and handoff contracts. |
| **[Contributing (`CONTRIBUTING.md`)](CONTRIBUTING.md)** | You want to submit bug fixes, importers, skills, or UX improvements. |

---
### Self-Hosted (Docker)

```bash
ddesk init ./my-vault
ddesk run --vault ./my-vault
docker compose up -d
# Open http://localhost:8765
```

---

## License & Disclaimer

Released under the [Apache-2.0 License](LICENSE). `d-desk` is a record-keeping and investment-discipline tool, not financial advice — see [DISCLAIMER.md](DISCLAIMER.md).
