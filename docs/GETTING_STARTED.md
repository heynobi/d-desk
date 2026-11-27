# Getting Started with `d-desk`

This guide takes you from zero to running your own private **Decision Desk** vault in about 10 minutes — locally or self-hosted via Docker.

> Want to explore first without importing your own data? Run the isolated demo in [`demo/README.md`](../demo/README.md) (`./demo/run-demo.sh`).

---

## 1 · Prerequisites & Installation

- **Python 3.11+** (zero third-party `pip` dependencies required for the core engine or web UI).
- Optional: **Obsidian** (recommended for reading/editing Markdown cards & theses), **Docker** (for self-hosting), or **Claude Code / Antigravity / Codex** (for bring-your-own AI personas).

```bash
git clone https://github.com/heynobi/d-desk.git
cd d-desk

# Editable install puts `ddesk` on your PATH (or use `PYTHONPATH=src python3 -m ddesk.cli`)
pip install --no-deps -e .
ddesk --version
```

---

## 2 · Create Your Private Vault

Keep your vault in a **separate private folder** (never commit your real fills to the public `d-desk` repo):

```bash
ddesk init ~/my-desk-vault
cd ~/my-desk-vault
```

This scaffolds the four persona folders (`Desk/`, `Researcher/`, `Trader/`, `Auditor/`), starter Markdown templates, `MANIFEST.json`, and `desk.toml`.

Optional: install the portable 4-persona charters, guardrail hook, and generic AI skills:

```bash
ddesk init-agents --vault ~/my-desk-vault
```

---

## 3 · Configure Your Market, Budget & Limits (`desk.toml`)

Open `~/my-desk-vault/desk.toml` and tailor four blocks to your reality:

1. **`[vault]` & `[market]`:** Set `timezone`, `currency`, `currency_symbol`, `display_scale` (`compact` for `$1.2M / $45K`, `indian` for `₹1.2 Cr / ₹45 L`, or `raw`), `ticker_suffix` (`""` for US, `".NS"` for NSE India, `".L"` for London), and `benchmark` (`^GSPC`, `^NSEI`, etc.).
2. **`[budget]` & `[budget.swing]`:** Set your reference `total_capital`, ring-fenced swing `pool`, `sizing_mode` (`risk_pct` or `fixed_ticket`), max heat, ATR stop floor, and loss circuit breaker.
3. **`[survival]`:** Set the hard mechanical caps enforced by **Auditor** (`max_single_name_pct`, `max_sector_pct`, `max_thesis_pct`, drawdown alert/alarm, liquidity exit days, and losing-trade re-entry cooldown).
4. **`[reconcile]`:** Keep `mode = "auto"` to verify against `holdings_snapshot.csv` when present (or `strict` to require a broker snapshot before any money report publishes).

Validate your setup anytime:

```bash
ddesk check
```

---

## 4 · Bring Your Own Data (CSV + Markdown)

### A. Your Fills (`Auditor/fills/*.csv`)
Drop one or more immutable CSV files into `Auditor/fills/` (never hand-edit past files; add new monthly/daily files as you trade):

```csv
date,time,symbol,side,qty,price,charges,exchange,playbook_tag,plan_id,trade_id,notes
2025-02-10,10:15:00,AAPL,buy,25,228.50,1.00,NASDAQ,hold,,T-001,Starter tranche
```

- **Required columns:** `date`, `symbol`, `side` (`buy`/`sell`), `qty`, `price`.
- **Splits / Bonuses / Renames:** Record them in `Auditor/book/corporate_actions.json`.
- **Optional Reconcile Check:** Export your current broker holdings into `Auditor/book/holdings_snapshot.csv` (`as_of,symbol,qty,avg_cost`).

### B. Your Theses & Cards (`Trader/cards/<SYMBOL>.md`)
Copy `Trader/templates/Company Card Template.md` to `Trader/cards/<SYMBOL>.md` for each holding. Fill in:
- Frontmatter: `playbook` (`hold | swing | trim-exit | watch`), `position: held`, `thesis_status: confirmed`, `thesis_by: human`.
- **Thesis** and **Sell if (invalidation)** — in your own words.
- **Theses table** (weights summing to `1.00` across macro theses in `Trader/theses/` and/or `company`).
- **Plan & Levels** (`BUY / SELL / STOP / REVIEW` rows) to populate the **Ladder Flow** in the UI.

### C. Your Signal Sources (`Researcher/sources/*.md` & `Researcher/drivers/*.md`)
Add open RSS feeds or local inbox folders in `Researcher/sources/` and macro drivers (with optional Yahoo tickers like `^TNX`, `GC=F`, `CL=F`) in `Researcher/drivers/`.

---

## 5 · Run the Pipeline & Open the Control Plane UI

```bash
# 1. Run all deterministic stages (reconcile -> cards -> prices -> allocation -> survival -> Home)
ddesk run

# 2. Launch the local Control Plane UI
ddesk board --open
```

If port `8765` is already in use, `ddesk board` automatically selects the next available port (or pass `--port 8770`).

### Self-Hosting with Docker

```bash
# Edit docker-compose.yml to mount your vault at /vault, then:
docker compose up -d
```

For remote access, set `auth_mode = "bearer_env"` in `desk.toml`, pass a strong `DDESK_AUTH_TOKEN` environment variable, or run behind a reverse proxy (Caddy / Nginx / Tailscale) with `--read-only` if you only want mobile viewing.

---

## Next Guides
- **First time in the browser?** Read [`UI_GUIDE.md`](UI_GUIDE.md).
- **Unsure when to use CLI vs. UI?** Read [`CLI_VS_UI.md`](CLI_VS_UI.md).
- **Want to plug in custom skills, screeners, MCPs, or broker importers?** Read [`EXTENDING.md`](EXTENDING.md).
