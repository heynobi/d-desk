# `d-desk` Demo Walkthrough

This folder keeps the synthetic demo workflow isolated from your real vault so you can explore every feature offline in under 60 seconds.

## 1 · One-Command Launch

From the repository root:

```bash
./demo/run-demo.sh
```

What the script does:
1. Creates a fresh synthetic vault at `demo/vault` (git-ignored).
2. Installs the portable 4-persona agent pack (`ddesk init-agents`).
3. Runs the full deterministic pipeline offline (`ddesk run --offline`).
4. Opens the Control Plane UI in your browser (auto-selecting a free port if `8765` is busy).

*(Prefer manual steps? Run the three commands inside [`demo/run-demo.sh`](run-demo.sh).)*

---

## 2 · What's Inside the Synthetic Demo Vault

The demo contains **5 fictional companies** crafted to trigger real behavioral & risk checks:

| Symbol | Role in Demo | What to Look For in the UI |
|---|---|---|
| **ACME** | Core robotics hold with a **2-for-1 stock split** | Open **Trader → Trades We Did** and **Auditor → Allocation** to verify split-adjusted cost basis and macro thesis split (`70% ai-automation / 30% company`). |
| **SOLARX** | Grid equipment winner sold too early in 2024 | Run `ddesk history SOLARX --vault demo/vault` or inspect **Trader → Trades We Did** to see the **`+44%` 1-year post-exit early-exit flag** and active **Ladder Flow** (`B1 / B2 / S1 / R1`). |
| **MEDCO** | Diagnostics compounder grown above the 20% cap | Check **Home → Needs My Attention**, **Auditor → Survivorship** (51.1% single-name breach), and **Trader → Vetoed Plans** (`P-20260119-02` mechanically vetoed). |
| **RUSTY** | Closed losing turnaround with **2 averaging-down buys** | Run `ddesk history RUSTY --vault demo/vault` to see the averaging-down loss flag, and check **Researcher → Signals** (`SIG-05` marked `contradicted`). |
| **ORBIT** | Impulse swing buy with **no confirmed human thesis** | Surfaced in **Home → Needs My Attention** and **Auditor → Survivorship** (`ORBIT` unconfirmed, reducing the Survivorship Score). |
| **GRIDCO** | Watchlist candidate with **Thesis Confluence** | Appears in **Trader → Screener** and **Waiting & Cleared Plans** (`P-20260118-01` cleared by Auditor). |

Plus:
- **6 sample signals** (`Researcher/claims/signals.jsonl`) with strength scores, verdicts, counter-evidence, and backtest metrics powering the **Researcher Sankey Flow**.
- **1 drop-in custom widget** (`Desk/widgets/01-discipline-mantra.js`) showing how to add your own Home widget in ~15 lines of vanilla JS.

---

## 3 · Try Breaking the Guardrails (Safe Sandbox)

```bash
# Test the Auditor's mechanical buy veto on an over-cap stock (MEDCO)
PYTHONPATH=src python3 -m ddesk.cli gate MEDCO 5000 --vault demo/vault

# Create a new sized plan with Trade-History Mirror + Survivorship check
PYTHONPATH=src python3 -m ddesk.cli plan NEWCO --entry 50 --stop 45 \
  --invalidation "Weekly close below 45" --sector Utilities --vault demo/vault

# Break reconciliation on purpose: edit demo/vault/Auditor/book/holdings_snapshot.csv
# (change ACME from 240 to 250) and click "Reconcile Now" in the Auditor tab — watch
# money reports lock until the mismatch is fixed!
```

Clean up anytime by deleting `demo/vault`.
