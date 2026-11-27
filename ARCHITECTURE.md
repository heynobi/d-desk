# Architecture — `d-desk` (Decision Desk)

> **Philosophy:** Retail investors rarely fail from a shortage of indicators or news. They fail from **buying without a written thesis, rationalizing losses after the fact, hiding concentration behind different tickers, and trading without an audit trail**.
>
> `d-desk` is a plain-text (Markdown + CSV + TOML), zero-dependency starter framework that separates **Signal**, **Strategy**, **Survivorship**, and **Decision** into four isolated personas — so bias cannot quietly cross boundaries, while letting anyone plug in their own skills, data sources, rules, and UX.

---

## 1 · The Four Personas & Their Ultimate Goals

<p align="center">
  <img src="docs/personas-venn.svg" alt="d-desk Four Personas Venn Diagram" width="620" />
</p>

Every persona can adopt any number of **skills** and **data sources**, as long as they serve its single ultimate goal and respect its hard boundaries:

| Persona | Folder | Ultimate Goal | Why It Exists | Hard Blindness / Boundary |
|---|---|---|---|---|
| **Researcher** | `Researcher/` | **Signals** | Separate verifiable, independent, non-priced-in signals from market noise and narratives. | **Blind to money.** Sees only `Desk/.cache/universe.json` (symbols, sectors, drivers, playbooks — zero quantities, cost basis, or P&L). Never recommends a buy/sell or sizes a position. |
| **Trader** | `Trader/` | **Strategies** | Turn validated signals into explicit theses, anti-theses, playbooks, levels, sizing, and testable strategies. | **No confirmation-bias hunting & no execution.** Cannot fabricate its own web research to justify a trade it already wants, cannot size before invalidation ("Sell if") is written, and never places orders. |
| **Auditor** | `Auditor/` | **Survivorship** | Keep the investor in the game first, then guarantee truth, expose behavioral leakage, measure attribution without hindsight, and score every persona. | **Zero trade opinions; mechanical veto only.** Never says "buy/sell this." Enforces pre-committed survival limits from `desk.toml` and blocks money reports if the ledger fails reconciliation. |
| **Desk** | `Desk/` | **Decisions** | Route work across personas in sequence, serve the Control Plane UI, log handoffs, and present clear choices to the human. | **No persona freelancing.** Passes *documents* (notes, proposals, audits), never raw reasoning transcripts, so one persona's bias doesn't infect the next. Only the human approves capital actions. |

### Authority Order When Personas Disagree

```text
Human (dated exception)  >  Auditor (Survivorship)  >  Trader (Strategy)  >  Researcher (Signal)
```

1. **Researcher's signal** never triggers a trade on its own — it hands a dated Signal Brief to the Trader.
2. **Trader's strategy** turns signals + past trade history into a Trade Proposal with explicit invalidation and sizing.
3. **Auditor's survivorship gate** checks the proposal mechanically against `desk.toml` limits (single-name cap, sector/thesis concentration, swing-pool wall, drawdown alarm, liquidity exit days, re-entry cooldown). A breach returns `vetoed`.
4. **Desk** presents cleared proposals (or explicit veto overrides requiring a dated human exception) to **you**.

---

## 2 · End-to-End Decision Loop

<p align="center">
  <img src="docs/decision-loop.svg" alt="d-desk End-to-End Decision and Feedback Loop" width="820" />
</p>

1. **Signals (`Researcher`):** Ingests open feeds/filings, validates claims against primary evidence + base rates, and emits immutable Signal Briefs — blind to portfolio dollars.
2. **Strategies (`Trader`):** Combines Signal Briefs, thesis cards, and the mandatory **Trade-History Mirror** into sized plans (`Trader/plans/`) with explicit *Sell if* invalidation written before sizing.
3. **Survivorship (`Auditor`):** Runs the mechanical veto gate (`desk.toml` caps, cooldown, drawdown, swing heat). Returns `CLEARED` or `VETOED` — never market opinions.
4. **Decisions (`Desk` + Human):** Surfaces cleared plans, breaches, and alerts in `ddesk board` / CLI. You decide and execute externally; `d-desk` never places orders.
5. **Feedback Loop:** New executions land as immutable `Auditor/fills/*.csv` → `Auditor` reconciles truth, updates the Trade-History Mirror, and computes no-hindsight attribution & scorecards.

---

## 3 · Three Data Grades (Never Mixed)

| Grade | Examples | Rule |
|---|---|---|
| **Fact** | `Auditor/fills/*.csv`, `corporate_actions.json`, `holdings_snapshot.csv`, EOD prices | Exact, immutable inputs or deterministic replays. Never hand-edited by scripts; verified by the reconcile gate. |
| **Label** | `sector`, `playbook`, `thesis_kind`, `driver links`, `thesis weights` | Dated and appended to `card_history.jsonl` / `thesis_history.jsonl`. Historical reports use only the labels active on that date (**no hindsight**). |
| **Opinion** | Thesis prose, invalidation rules, entry/exit levels, review verdicts | Human-owned. Agents may draft; only explicit human review marks `thesis_by: human` + `thesis_status: confirmed`. |

---

## 4 · Extension Architecture

`d-desk` keeps its **core engine** (`src/ddesk/`) minimal, deterministic, and zero-dependency. Every customization plugs in through file-based contracts inside your vault — **no core code edits required**.

### Core vs. Vault Boundary

```text
Core Engine (src/ddesk/)        ← Immutable, stdlib Python, zero pip deps, zero broker lock-in
  └── reads/writes strictly via contracts ──▶
User Vault (~/my-vault/)        ← Your rules, CSVs, Markdown, skills, MCP config & custom widgets
```

### Supported Extension Surfaces

| Surface | Owner Persona | Contract / Vault Path | How Core Consumes It |
|---|---|---|---|
| **Policy & Risk Rules** | Desk / Auditor | `desk.toml` | Loaded via `ddesk.config`; governs market suffix, currency, budget, sizing, caps, drawdown, and guardrails. |
| **Broker Fills & Reconcile** | Auditor | `Auditor/fills/*.csv` + `holdings_snapshot.csv` | Any standalone broker importer (IBKR, Schwab, Zerodha, etc.) emits standard CSVs; `ddesk.ledger` replays & reconciles. |
| **Market Prices** | Researcher | `Researcher/prices/<SYM>.csv` or Yahoo API | `ddesk.research.prices` resolves via `price_provider` (`yahoo` or `csv`) + per-symbol overrides in `instruments.json`. |
| **Signal Feeds & Backtests** | Researcher | `Researcher/sources/*.md` + `claims/signals.jsonl` | `ddesk run --ingest` syncs RSS/local folders; `signals.jsonl` feeds the Researcher table & Sankey flow. |
| **Custom Screeners** | Trader | `Trader/screener.csv` · `Trader/screeners/*.csv` | Loaded by the Trader UI tab as multi-screener buckets and enriched automatically with thesis confluence from `Trader/cards/*.md`. |
| **Backtesting & Signal Testing** | Researcher / Trader / Auditor | `Trader/journal/backtest_runs.jsonl` · `ddesk test-signals` | Plug in any backtest engine (Python, VectorBT, TradingView Pine) via `ddesk backtest-log` (`champion / challenger / bench / rejected`), plus built-in forward-return testing (`ddesk test-signals`). Append-only trial count guards against overfitting. |
| **AI Skills & Agents** | Any Persona | `.agents/skills/` · `.claude/skills/` · `CHARTER.md` | Drop-in `SKILL.md` packs governed mechanically by `persona_guard.py` (`desk.toml` `[guardrails]`). |
| **MCP Servers** | Any Persona | Harness `.mcp.json` + `desk.toml` `[guardrails]` | Read-only MCPs attach to personas; write-capable tools are gated via `require_human_approval_tools` (`place_order` always denied). |
| **Home UI Widgets & Custom UX** | Desk | `Desk/widgets/*.js` · `/api/board` · `/api/section/*` | Drop-in JS widgets auto-mount on Home under strict CSP, or point any custom frontend at the JSON APIs. |

For step-by-step recipes and schemas for every surface above, see **[`docs/EXTENDING.md`](docs/EXTENDING.md)**.
