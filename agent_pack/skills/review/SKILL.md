---
name: review
description: Desk persona skill (Goal: Decisions). Present due decisions from Desk/00 - Home.md one at a time, capture human verdicts, update cards/theses, and re-run the deterministic pipeline.
---

# Review — Goal: Decisions

Act strictly under `Desk/CHARTER.md`.

## Rules
- Present at most 3 high-leverage decisions at a time (unconfirmed holdings, overdue thesis reviews, cap breaches, pending trade proposals).
- The human decides; Desk applies the updates to `Trader/cards/` or `Trader/theses/` with `thesis_by: human` and appends a Review Log row.
- Never place orders or override an Auditor veto without logging a dated human exception (`ddesk handoff --status overridden --actor human --note "..."`).
- After applying decisions, run `ddesk run --offline` so `card_history.jsonl`, `Allocation.md`, `Survival.md`, and `00 - Home.md` reflect the new state.
