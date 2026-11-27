"""Single-writer ownership manifest (`MANIFEST.json`) for a d-desk vault.

Enforces persona boundaries and data grades:
  - Fact    (immutable inputs or derived exact replays)
  - Label   (versioned classifications, never retroactively rewritten)
  - Opinion (human-owned theses, levels, and review verdicts)
"""
from __future__ import annotations

from pathlib import Path

from .common import read_json

VALID_OWNERS = ("Desk", "Researcher", "Trader", "Auditor")
VALID_GRADES = ("input", "check", "record", "generated", "label", "opinion")

DEFAULT_MANIFEST = {
    "_about": (
        "Single-writer ownership manifest for a d-desk vault. "
        "Each entry names its owner persona (matching its top-level folder), data grade, "
        "and allowed writers."
    ),
    "files": [
        {
            "path": "desk.toml",
            "owner": "Desk",
            "grade": "input",
            "writers": ["human"],
            "note": "Vault configuration: market, budget, survival caps, hosting, guardrails",
        },
        {
            "path": "Auditor/fills/*.csv",
            "owner": "Auditor",
            "grade": "input",
            "writers": ["human", "ddesk.ledger.fills"],
            "note": "Immutable trade fill CSVs; never edited in place",
        },
        {
            "path": "Auditor/book/corporate_actions.json",
            "owner": "Auditor",
            "grade": "input",
            "writers": ["human"],
            "note": "Splits, bonuses, renames, spinoffs, or evidence-backed adjustments",
        },
        {
            "path": "Auditor/book/instruments.json",
            "owner": "Auditor",
            "grade": "label",
            "writers": ["human", "ddesk.ledger.replay"],
            "note": "Symbol metadata: company, sector, ticker override, aliases",
        },
        {
            "path": "Auditor/book/holdings_snapshot.csv",
            "owner": "Auditor",
            "grade": "check",
            "writers": ["human"],
            "note": "Optional broker holdings export used strictly as a reconcile gate",
        },
        {
            "path": "Auditor/book/reconcile.json",
            "owner": "Auditor",
            "grade": "generated",
            "writers": ["ddesk.ledger.reconcile"],
            "note": "Reconcile gate status; blocks money reports when gaps/stale",
        },
        {
            "path": "Auditor/ledger/card_history.jsonl",
            "owner": "Auditor",
            "grade": "record",
            "writers": ["ddesk.portfolio.cards"],
            "note": "Append-only dated label history for no-hindsight attribution",
        },
        {
            "path": "Auditor/ledger/events.jsonl",
            "owner": "Auditor",
            "grade": "record",
            "writers": ["ddesk.planning.handoffs"],
            "note": "Append-only decision and gate audit trail",
        },
        {
            "path": "Trader/cards/*.md",
            "owner": "Trader",
            "grade": "opinion",
            "writers": ["human", "ddesk.portfolio.cards", "ddesk.ledger.history"],
            "note": "One living thesis card per symbol; machine sections stay inside ddesk markers",
        },
        {
            "path": "Trader/theses/*.md",
            "owner": "Trader",
            "grade": "opinion",
            "writers": ["human", "ddesk.portfolio.theses"],
            "note": "Macro driver paths + anti-theses",
        },
        {
            "path": "Trader/plans/*.md",
            "owner": "Trader",
            "grade": "opinion",
            "writers": ["human", "ddesk.planning.plans"],
            "note": "Plain-text swing trade plans and closed-trade compliance records",
        },
        {
            "path": "Researcher/drivers/*.md",
            "owner": "Researcher",
            "grade": "label",
            "writers": ["human", "ddesk.research.sources"],
            "note": "External shared macro/sector drivers",
        },
        {
            "path": "Researcher/sources/*.md",
            "owner": "Researcher",
            "grade": "input",
            "writers": ["human"],
            "note": "Signal source definitions (RSS, local inbox, manual)",
        },
        {
            "path": "Desk/.cache/*",
            "owner": "Desk",
            "grade": "generated",
            "writers": ["ddesk.pipeline.run", "ddesk.ui.board"],
            "note": "Reproducible machine cache (prices, allocation, board, universe)",
        },
        {
            "path": "Desk/handoffs/status.jsonl",
            "owner": "Desk",
            "grade": "record",
            "writers": ["ddesk.planning.handoffs"],
            "note": "Append-only persona handoff lifecycle log",
        },
    ],
}


def validate_manifest(manifest_path: Path) -> list[str]:
    """Validate ownership and grade invariants of MANIFEST.json."""
    data = read_json(manifest_path, None)
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        return [f"Missing or malformed MANIFEST.json at {manifest_path}"]

    errors: list[str] = []
    seen_paths: set[str] = set()
    for idx, entry in enumerate(data["files"]):
        rel = entry.get("path", "")
        owner = entry.get("owner", "")
        grade = entry.get("grade", "")
        writers = entry.get("writers")

        if not rel:
            errors.append(f"row {idx}: missing path")
            continue
        if rel in seen_paths:
            errors.append(f"duplicate manifest path: {rel}")
        seen_paths.add(rel)

        if owner not in VALID_OWNERS:
            errors.append(f"{rel}: invalid owner {owner!r}")
        elif "/" in rel:
            top = rel.split("/", 1)[0]
            if top in VALID_OWNERS and top != owner:
                errors.append(f"{rel}: top-level folder {top!r} != owner {owner!r}")

        if grade not in VALID_GRADES:
            errors.append(f"{rel}: invalid grade {grade!r}")
        if not isinstance(writers, list) or not writers:
            errors.append(f"{rel}: writers must be a non-empty list")

    return errors
