# Contributing to `d-desk`

Thank you for helping make investment discipline, transparency, and survivorship open to everyone!

---

## Core Principles (Please Respect in Every PR)

1. **Zero Runtime Dependencies in Core:** `src/ddesk/` must stay 100% Python 3.11+ standard library (zero `pip` requirements, zero frontend npm build steps, zero external JS CDNs). Optional integrations (broker APIs, PDF parsers, YouTube fetchers, specialized screeners) belong in standalone plugins or `agent_pack/` skills — not inside `src/ddesk/`.
2. **Never Execute Orders:** No PR may add live broker order placement, modification, or cancellation. `d-desk` is strictly a human-in-the-loop discipline and audit system.
3. **Preserve the Three Data Grades & Four Persona Boundaries:**
   - Facts (`fills.csv`, `corporate_actions.json`) are never mutated silently.
   - Labels (`card_history.jsonl`, `thesis_history.jsonl`) are append-only with zero hindsight.
   - `Researcher` remains strictly blind to money (`Desk/.cache/universe.json` never carries qty, cost, or P&L).
4. **No Personal Data in Commits:** Never commit real tradebooks, broker account IDs, tax IDs/PANs, API keys, or local home paths (`/Users/...`). All tests and demos use 100% synthetic data.

---

## Local Development Setup

```bash
git clone https://github.com/heynobi/d-desk.git
cd d-desk

# Run the full zero-dependency test suite
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v

# Smoke-test the isolated demo flow
./demo/run-demo.sh 8770
```

---

## What Makes a Great Contribution

- **Core Bug Fixes & Accounting Edge Cases:** Corporate actions (mergers, rights, fractional splits), timezone/currency formatting, reconcile edge cases, accessibility improvements in the Control Plane UI.
- **Community Importers & Skills (Standalone Guides/Examples):** Clean CSV normalizers for popular brokers (IBKR, Schwab, Fidelity, Degiro, Zerodha, Trading212) emitting standard `Auditor/fills/*.csv`, or reusable persona skills in `agent_pack/skills/`.
- **Starter Widgets & UX Polish:** Clean, minimal, accessible widgets and visualizations that work in both Light and Dark themes without adding external dependencies.

---

## Pull Request Checklist

- [ ] All unit & HTTP server tests pass (`python3 -m unittest discover -s tests -v`).
- [ ] Zero new third-party runtime dependencies added to `pyproject.toml`.
- [ ] New behavior includes tests in `tests/` using synthetic fixtures.
- [ ] Documentation updated (`README.md`, `ARCHITECTURE.md`, or `docs/*.md`) if CLI flags, `desk.toml` keys, or file schemas changed.
- [ ] Verified no personal symbols, account IDs, secrets, or local absolute paths exist in the diff.
