# `ddesk` CLI vs. `ddesk` Control Plane UI — Role & Purpose

`d-desk` deliberately separates **state-mutating, scriptable workflows (CLI)** from **visual synthesis, triage, and monitoring (UI)**. Both read the exact same plain-text vault files — neither ever places broker orders.

---

## At a Glance

| Dimension | `ddesk` CLI (Command Line) | `ddesk` UI (`ddesk board`) |
|---|---|---|
| **Primary role** | **Engine, Gates & Automation** — mutate structured records, run pre-trade vetoes, power cron/CI and AI agent tool calls. | **Cockpit, Synthesis & Visibility** — see the whole portfolio, spot hidden bias/concentration, monitor freshness, and inspect the audit trail. |
| **Best used by** | You (during trade planning/reconcile), cron/GitHub Actions, and your AI agents (Researcher / Trader / Auditor skills). | You — on desktop or mobile (local or self-hosted Docker). |
| **Write scope** | Creates vaults, runs pipelines, writes sized plans (`Trader/plans/`), appends handoffs (`status.jsonl`), updates generated Markdown card blocks. | **Read-mostly by design.** Only triggers allowlisted safe refresh actions (`rebuild_offline`, `refresh_prices`, `reconcile`, `ingest`), and supports `--read-only`. |
| **Scriptable / AI-callable?** | Yes — clean exit codes (`0` pass / `2` mechanical veto or reconcile block / `1` config error). | No — human-facing visual layer consuming `/api/board` and `/api/section/<tab>` JSON contracts. |
| **Works headless / offline?** | Yes (`--offline`). | Serves locally on `127.0.0.1` or self-hosted in Docker (`0.0.0.0` + auth token), zero external CDN calls. |

---

## When to Use the CLI

Use `ddesk` in your terminal (or let your AI agent invoke it through skills) whenever you need **precision, gating, or automation**:

1. **Setup & Validation:** `ddesk init`, `ddesk init-agents`, `ddesk check`.
2. **Scheduled / Unattended Runs:** `ddesk run` (or `ddesk run --ingest`) via cron, `launchd`, or Docker scheduler.
3. **Truth Gate & Point-in-Time Forensics:**
   - `ddesk reconcile` (exit code `2` blocks downstream scripts if a gap exists).
   - `ddesk positions --as-of 2024-12-31` and `ddesk allocation --as-of 2024-12-31` (no-hindsight historical queries).
4. **Pre-Trade Discipline Gates:**
   - `ddesk history <SYMBOL>` — print your unfiltered behavioral mirror before thinking about an entry.
   - `ddesk gate <SYMBOL> <AMOUNT>` — run the Auditor's mechanical buy veto check.
   - `ddesk plan <SYMBOL> --entry ... --stop ... --invalidation "..."` — generate a sized, audited plain-text plan.
5. **Audit-Trail Sign-Offs:**
   - `ddesk handoff <ID> --status approved|overridden --actor human --note "..."` — record explicit human approvals or dated veto exceptions.

---

## When to Use the Control Plane UI

Use `ddesk board` whenever you need **pattern recognition across the whole desk**:

1. **Morning Triage (`Home`):** Spot every alert, cap breach, unconfirmed holding, and your 0–100 Survivorship Score in one glance.
2. **Visual Flows (`Researcher` & `Trader`):** Inspect the Signal Sankey flow, filter your stock screener by thesis confluence, and compare current prices against your planned Ladder Flow.
3. **Hidden Concentration (`Auditor`):** Switch Allocation Map between Thesis, Driver, Sector, and Company; inspect the drawdown curve and cutthroat stress shocks.
4. **Audit Inspection (`Auditor` Expand Mode):** Filter and expand individual handoffs, vetoes, and guardrail events without grepping JSONL files.
5. **Safe 1-Click Refreshes (`Desk`):** Trigger offline rebuilds, open-price refreshes, or reconciliation checks from the browser (or disable them completely with `--read-only` for remote viewing).

---

## Why This Split Matters

- **Zero UI Lock-In:** Because every visual screen reads clean JSON endpoints (`/api/board`, `/api/section/<tab>`) built from plain Markdown/CSV files, you can replace or redesign the entire frontend without touching a single line of accounting, risk, or guardrail logic.
- **Agent Safety:** AI agents call deterministic CLI commands with strict exit codes and hook enforcement (`persona_guard.py`) rather than clicking through a browser.
