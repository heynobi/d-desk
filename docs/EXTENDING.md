# Extending `d-desk` (Starter-Pack Customization Guide)

`d-desk` is intentionally built as a **zero-dependency starter template**. You never need to fork the core ledger or risk engine to add your own AI skills, screeners, MCP tools, data feeds, broker importers, or UI widgets.

Every extension follows one rule: **assign it to the persona whose ultimate goal it serves** (`Researcher` → Signals · `Trader` → Strategies · `Auditor` → Survivorship · `Desk` → Decisions).

---

## 1 · Adding Custom Skills & Agents

After running `ddesk init-agents --vault <your-vault>`, your vault has portable skill folders for both **Antigravity / Codex** (`.agents/skills/`) and **Claude Code** (`.claude/skills/`).

Create a new folder `.agents/skills/<my-skill>/SKILL.md`:

```markdown
---
name: earnings-check
description: Researcher skill — summarize latest quarterly filing against the company card's Sell-if falsifiers.
---

# Earnings Check (Researcher · Goal: Signals)

1. Read `Desk/.cache/universe.json` (never read `Auditor/` or `Trader/` money files).
2. Check primary quarterly filing metrics against the symbol's `sell_if` criteria.
3. Append a graded entry (`signal` | `knowledge` | `contradicted`) to `Researcher/claims/signals.jsonl`.
```

**Ideas by persona:**
- **Researcher:** DCF / relative valuation, earnings-quality forensics, SEC/exchange filing parser, macro briefing, YouTube/podcast transcript extractor.
- **Trader:** Breakout/pullback scanner, options strategy modeler, valuation-ladder backtester, rebalancing playbook.
- **Auditor:** Brinson-Fachler attribution, Monte Carlo stress tester, wash-sale / tax-lot auditor, broker statement reconciler.

---

## 2 · Adding Your Own Screener (`Trader/screener.csv`)

The **Trader** tab reads `Trader/screener.csv` directly and automatically enriches each row with thesis confluence from `Trader/cards/<SYMBOL>.md`.

Drop any export (from TradingView, Finviz, Chartink, Screener.in, or your own Python script) mapped to this simple schema:

```csv
symbol,company,sector,setup,price,score,status,thesis_confluence,notes
NVDA,NVIDIA Corp,Technology,Pullback Base,138.50,86,watching,ai-automation,Near 50DMA with rising volume
```

- `thesis_confluence` is optional — if omitted, `d-desk` pulls the linked theses directly from `Trader/cards/<SYMBOL>.md`.
- Click **↻ Refresh Screener** in the UI anytime your script updates the CSV.

---

## 3 · Plugging In MCP Servers & Protecting Broker Tools

You can connect any read-only MCP server (e.g., **OpenBB**, **SEC EDGAR**, **TradingView**, **Yahoo**, **Kite**, **IBKR**) in your agent harness's `.mcp.json` while keeping `d-desk`'s guardrails active.

### Enforcing Human Approval & Order Denial via `desk.toml`

`agent_pack/hooks/persona_guard.py` reads `[guardrails]` directly from your vault's `desk.toml`:

```toml
[guardrails]
forbid_order_execution = true       # Hard-denies place/modify/cancel order tools for ALL agents
enforce_persona_boundaries = true   # Blocks cross-folder writes & keeps Researcher blind to money
require_human_approval_tools = [    # Denied inside sub-personas; asks human in Desk main session
  "mcp__.*__(gtt|alert|trigger)",
  "my_broker_cli.*apply"
]
```

**Best practice for MCPs:**
- Give **Researcher** read-only market/filing/news MCPs only (never portfolio/account tools).
- Give **Trader** read-only market/screener tools (never order execution or web-search rationalization).
- Give **Auditor** read-only holdings/trades/statements tools (for reconciliation).
- Route any optional external write (like price alerts) exclusively through **Desk**, after showing exact parameters and receiving an explicit human yes.

---

## 4 · Adding Custom Data Sources & Signal Backtests

### A. Open EOD Prices (Yahoo or Local CSV)
- **Global Markets via Yahoo:** Set `ticker_suffix` and `benchmark` in `desk.toml` (e.g. `".NS"` + `"^NSEI"`, `".L"` + `"^FTSE"`, `""` + `"^GSPC"`). For odd symbols, add `"ticker_override"` in `Auditor/book/instruments.json`.
- **Custom / Private Price Feeds (Zero Yahoo Dependency):** Set `price_provider = "csv"` in `desk.toml` and drop files at `Researcher/prices/<SYMBOL>.csv`:
  ```csv
  date,close,adjclose,volume
  2026-01-15,124.30,124.30,1450200
  ```

### B. Signal Sources (`Researcher/sources/*.md`)
Drop a Markdown file in `Researcher/sources/` and run `ddesk run --ingest`:

```markdown
---
id: central-bank-rss
kind: rss                  # rss | local_folder | manual
url: https://example.com/feed.xml
status: active
max_items: 20
---
# Central Bank Policy Feed
```

Raw items land in `Researcher/raw/items.jsonl` marked `grade: "unverified"`.

### C. Validated Signals & Signal Backtests (`Researcher/claims/signals.jsonl`)
To populate the **Researcher Sankey Flow** and **Backtest / Validation** column, append one JSON object per line to `Researcher/claims/signals.jsonl`:

```json
{
  "id": "SIG-101",
  "date": "2026-02-01",
  "title": "Transformer lead times hit 110 weeks",
  "source": "Grid Filings",
  "strength": 88,
  "verdict": "signal",
  "used": true,
  "used_in": "grid-electrification",
  "why": "Confirmed across 3 independent utility filings.",
  "counter_evidence": "New capacity expected in late 2027.",
  "drivers": ["industrial-capex"],
  "symbols": ["SOLARX"],
  "backtest": { "sample_size": 18, "hit_rate": 0.72, "avg_return_90d": 0.142, "status": "passed" }
}
```

---

## 5 · Plugging In Backtesting & Signal Testing

`d-desk` keeps the core engine zero-dependency rather than forcing one heavyweight backtest library. Instead, it enforces **evidence-first backtesting across all three personas**:

1. **Built-In Signal Forward-Return Check (`Researcher`):**
   Test dated entries in `Researcher/claims/signals.jsonl` against open EOD prices (`+30d`, `+90d`, `+1Y`, and excess return vs. benchmark) with zero external libraries:
   ```bash
   ddesk test-signals --offline --vault ~/my-desk-vault
   ```
2. **Bring-Your-Own Strategy / Ladder Backtester (`Trader`):**
   Run your backtest in whatever tool you prefer (**Python, VectorBT, Backtrader, TradingView Pine Script, or Excel**) and log every trial — *winners and failures alike* — to the append-only registry `Trader/journal/backtest_runs.jsonl`:
   ```bash
   ddesk backtest-log \
     --name "50DMA Pullback + Confirmed Thesis" \
     --kind strategy --status challenger --period 2019-2025 \
     --trades 34 --win-rate 0.56 --avg-r 0.88 --max-dd -0.112 \
     --vs-benchmark 0.029 --engine vectorbt \
     --notes "1.5x ATR stop floor; 4-week shadow test"
   ```
   Logged runs appear immediately in **Trader → Strategy & Ladder Backtest Scorecard** (`champion` · `challenger` · `bench` · `rejected`).
3. **Overfitting & Live-vs-Backtest Audit (`Auditor`):**
   Because `backtest_runs.jsonl` is append-only (never pruned), the **Auditor** sees the true trial count (guarding against p-hacking) and keeps rejected ideas permanently documented so you don't retry broken rules.

---

## 6 · Adding Broker Importers & Custom Reconcile Flows

The ledger is 100% broker-agnostic because every trade enters through `Auditor/fills/*.csv`.

### Writing a 25-Line Broker CSV Normalizer
Instead of coupling broker code into `d-desk`, write a tiny standalone script (e.g. `scripts/import_ibkr.py`, `import_schwab.py`, `import_zerodha.py`) that converts your broker's export into:
1. `Auditor/fills/YYYY-MM_<broker>.csv` with columns:
   `date,time,symbol,side,qty,price,charges,exchange,playbook_tag,plan_id,trade_id,notes`
2. Optionally, `Auditor/book/holdings_snapshot.csv` with columns:
   `as_of,symbol,qty,avg_cost`

Then run:

```bash
ddesk reconcile && ddesk run
```

### Choosing Your Reconcile Strictness (`desk.toml`)
- `mode = "auto"` *(default)*: verifies against `holdings_snapshot.csv` whenever present; runs in `unverified` ledger-only mode if no snapshot exists.
- `mode = "strict"`: **refuses** to publish `Allocation.md` or `Survival.md` unless a fresh `holdings_snapshot.csv` exists and matches 100% of ledger quantities.
- `mode = "ledger_only"`: skips broker snapshot checks (still blocks on oversold negative-quantity gaps).

### Handling Splits, Renames, Spinoffs & Evidence Adjustments
Record corporate actions in `Auditor/book/corporate_actions.json` (never rewrite old fill CSVs):

```json
[
  { "date": "2025-03-01", "kind": "split", "symbol": "ACME", "ratio": 2.0, "evidence": "2:1 split" },
  { "date": "2025-06-15", "kind": "spinoff", "symbol": "PARENT", "new_symbol": "CHILD", "ratio": 0.5, "cost_pct": 0.25, "evidence": "Form 10 spinoff" },
  { "date": "2025-09-01", "kind": "adjust", "symbol": "ACME", "qty_delta": 1, "cost_delta": 0, "evidence": "Fractional share rounding settled in cash", "provisional": false }
]
```

---

## 7 · Adding Custom UI Widgets & Customizing the UX

### Drop-In Home Widgets (Zero Build Step)
Create any `.js` file inside `<your-vault>/Desk/widgets/` (see `01-discipline-mantra.js` in the demo vault):

```javascript
window.DDESK_WIDGETS = window.DDESK_WIDGETS || [];
window.DDESK_WIDGETS.push({
  id: "my-custom-kpi",
  title: "My Cash & Margin Check",
  render(data, { fmtMoney, fmtPct, esc }) {
    const el = document.createElement("div");
    const book = data.home?.allocation_summary?.book_value || 0;
    el.innerHTML = `<div class="stat-row"><span>Tracked Equity</span><strong>${esc(fmtMoney(book))}</strong></div>`;
    return el;
  },
});
```

Refresh the browser — `ddesk board` auto-discovers and loads it onto **Home** under strict CSP (`script-src 'self'`).

### Customizing Layout, Theme, or Replacing the Frontend
- All UI assets live in three plain files: `src/ddesk/ui/static/index.html`, `styles.css`, and `app.js` (zero npm/React/Vite build step — edit and refresh).
- Want to build your own React/Next/Streamlit/iOS frontend? Point it directly at the read-only JSON APIs served by `ddesk board`:
  - `GET /api/board` (full payload)
  - `GET /api/section/{home|researcher|trader|auditor|desk}`
  - `POST /api/refresh` (with `X-Desk-Token` header)
