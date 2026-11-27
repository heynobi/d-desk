# How to Read & Use the Control Plane UI

If you are opening `d-desk` for the first time, start from **left to right** across the top header bar. Every tab maps directly to one persona and its single goal:

```text
Home (Overview)  →  Researcher (Signals)  →  Trader (Strategies)  →  Auditor (Survivorship)  →  Desk (System)
```

---

## Top Header Controls (Always Visible)

- **Persona Tabs:** Jump directly to the workspace that owns the question you are asking.
- **Auto-Refresh Dropdown (`Refresh: Manual / 1m / 5m / 15m`):** Controls how often the UI re-polls the local server without running heavy jobs.
- **Global `↻ Refresh`:** Reloads all 5 views from the latest vault files.
- **Widget-Level `↻` Buttons:** Nearly every card/table has its own `↻` button to refresh just that persona's section on demand.
- **Theme Toggle (`Auto / Light / Dark`):** Follows your OS theme by default or locks to Light / Dark (saved in browser storage).

---

## Tab 1 · `Home` (Your Daily 2-Minute Check)

Home is a **widget summary grid** — scan it once a day before looking at live stock prices:

1. **Needs My Attention:** Aggregated discipline alerts across all personas (reconcile mismatches, single-name cap breaches, holdings missing a confirmed human thesis, pending/vetoed trade plans). **Click any row** to jump directly to the tab that owns it.
2. **Survivorship Score (`0–100`):** Transparent health score starting at `100` with explicit deductions for reconcile errors, cap breaches, drawdown zone, illiquidity, and unconfirmed holdings. Never a black box — every lost point is listed underneath.
3. **Allocation Summary:** Total book value, unrealized/realized P&L, **Confirmed Human Thesis %** progress bar, and top thesis exposures.
4. **Swing Sleeve & Risk Room:** Ring-fenced swing capital, open positions vs. max slots, open stop-heat vs. heat cap, and realized sleeve P&L vs. your circuit breaker.
5. **Custom Widgets:** Any `.js` file dropped into `Desk/widgets/` appears automatically as a native card right here on Home.

---

## Tab 2 · `Researcher` *(Goal: Signals)*

Use this tab when asking: **"What is actually happening, what is noise, and did our signals work?"**

- **Signal Flow Sankey:**
  - **Signals Flow mode:** Read left-to-right: *Sources → Signals (thickness = strength score 0–100) → Used in Strategy vs. Filtered Out / Priced In → Target Thesis or Stock*. Instantly reveals if a noisy source is wasting your attention or if strong signals are going unused.
  - **Drivers → Theses → Holdings mode:** Switch the toggle at the top right of the Sankey card to see how macro drivers flow into your theses and actual portfolio capital.
- **Signals & Signal Testing Table:**
  - Filter by **Verdict** (`signal`, `knowledge`, `contradicted`, `noise`, `unverified`), **Usage** (`Used` vs. `Unused`), or keyword search.
  - Read both **Why** and **Counter-Evidence** side by side, plus the **Backtest / Validation** column (`sample size`, `hit rate`, `90-day average return`, `status`) so stories are always checked against base rates.

---

## Tab 3 · `Trader` *(Goal: Strategies)*

Use this tab when asking: **"What am I watching, why did I take or skip a trade, and where are my levels?"**

- **Stock Screener & Thesis Confluence:**
  - Displays your `Trader/screener.csv` (or falls back to your cards).
  - Turn on **"Thesis confluence only"** to immediately hide orphaned stock ideas that don't connect to any written thesis or macro driver.
- **Waiting & Cleared Plans (`Why`) vs. Vetoed, Missed & Passed (`Why Not`):**
  - Side-by-side accountability: cleared plans ready for your final decision on the left; mechanically vetoed or intentionally skipped trades with exact reasons on the right.
- **Ladder Flow:**
  - Visualizes each company card's `BUY`, `SELL`, `STOP`, and `REVIEW` levels alongside the **current price** (`Now: $...`), so you see planned tranches at a glance instead of chasing intraday candles.
- **Strategy & Ladder Backtest Scorecard:**
  - Append-only log (`Trader/journal/backtest_runs.jsonl`) of every backtest trial across `champion`, `challenger`, `bench`, and `rejected` recipes (logged via `ddesk backtest-log` from Python, VectorBT, TradingView, or custom scripts) — showing sample size, win rate, avg R, max drawdown, and edge vs. benchmark so nothing trades without historical evidence.
- **Trades We Did (Ledger Rounds & Post-Exit Mirror):**
  - Every open and closed round replayed from `Auditor/fills/*.csv`, showing hold days, return %, and **`+90d Post-Exit`** drift — click any symbol to open its full **Company Audit-Trail Modal**.

---

## Tab 4 · `Auditor` *(Goal: Survivorship)*

Use this tab when asking: **"Can anything hurt me badly, do the books match reality, and what happened?"**

- **Allocation Map:** Toggle between **Thesis · Driver · Sector · Company**. Use **Driver** view to spot hidden macro concentration (e.g., 4 different stocks all exposed to the same interest-rate or CapEx driver).
- **Survivorship & Drawdown:** Shows your cashflow-adjusted time-weighted drawdown curve (deposits/withdrawals never distort it) and every active cap breach (remember: breaches **block new buys**, they never force panic selling).
- **Cutthroat Stress Shocks:** Exact currency and % book impact if your top holding drops `-40%` or your largest sector drops `-30%`.
- **Audit Log (Expand Mode):**
  - Chronological, immutable record of every persona handoff, Auditor veto, human exception, and guardrail check.
  - Click any row to expand its full structured JSON payload, or click **`Expand All`** / filter by **Actor** (`Auditor`, `Trader`, `Researcher`, `Human`, `Desk`).

---

## Tab 5 · `Desk` *(Goal: System & Decisions)*

Use this tab to operate and inspect the engine itself:

- **Safe Action Buttons:** `▶ Rebuild Offline`, `↻ Refresh Prices`, `↓ Ingest Sources` (and `↻ Reconcile Now` on the Auditor tab). None of these ever place orders or touch a broker.
- **Pipeline Stages Table:** Shows status and runtime of every stage from `Desk/.cache/run.json`.
- **Custom Widgets & Active `desk.toml` Policy:** Confirms manifest integrity, lists loaded custom widgets, and displays your active `desk.toml` rules for audit transparency.

---

## Recommended Rhythm

| Cadence | What to Do in the UI |
|---|---|
| **Daily (2 min)** | Open **Home** → clear anything in *Needs My Attention* → check **Trader → Ladder Flow**. |
| **Before any trade** | Check **Trader → Trades We Did** (your mirror) and run `ddesk plan` so **Auditor** gates the proposal before you execute externally. |
| **Weekly (15 min)** | Open **Researcher** (review signal verdicts & unused strong signals) → **Auditor** (reconcile fills, check Allocation by Driver, scan Expandable Audit Log). |
| **Quarterly (30 min)** | Review every thesis card's *Sell if* rules and re-confirm or retire theses that played out or broke. |
