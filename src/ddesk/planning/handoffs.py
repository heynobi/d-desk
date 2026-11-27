"""Append-only persona handoff log (`Desk/handoffs/status.jsonl`) and audit event trail.

Enforces which persona is allowed to set each lifecycle status so no persona
can self-approve its own proposal or silently override a survivorship veto.
"""
from __future__ import annotations

from ..common import VaultPaths, append_jsonl, now_tz, read_jsonl

# Status -> allowed setters (strict separation of concerns)
ALLOWED_SETTERS: dict[str, tuple[str, ...]] = {
    "briefed": ("researcher",),
    "proposed": ("trader", "human"),
    "cleared": ("auditor",),
    "vetoed": ("auditor",),
    "approved": ("human",),
    "overridden": ("human",),
    "rejected": ("human", "trader"),
    "open": ("auditor", "human"),
    "closed": ("auditor", "human"),
    "cancelled": ("trader", "human"),
}

VALID_STATUSES = tuple(ALLOWED_SETTERS.keys())


def log_handoff(
    vault: VaultPaths,
    *,
    item_id: str,
    status: str,
    actor: str,
    note: str = "",
    tz_name: str = "UTC",
) -> dict:
    """Append a validated status transition to `Desk/handoffs/status.jsonl` and `Auditor/ledger/events.jsonl`."""
    st = status.strip().lower()
    who = actor.strip().lower()
    if st not in ALLOWED_SETTERS:
        raise ValueError(f"Invalid handoff status {status!r}; expected one of {VALID_STATUSES}")
    if who not in ALLOWED_SETTERS[st]:
        raise PermissionError(
            f"Actor {who!r} is not allowed to set status {st!r} "
            f"(allowed: {', '.join(ALLOWED_SETTERS[st])})."
        )
    if st == "overridden" and not note.strip():
        raise ValueError("Overriding an Auditor veto requires an explicit dated reason in `note`.")

    row = {
        "ts": now_tz(tz_name).isoformat(),
        "id": item_id,
        "status": st,
        "actor": who,
        "note": note.strip(),
    }
    append_jsonl(vault.handoffs_log, [row])
    append_jsonl(vault.events_log, [{"kind": "handoff", **row}])
    return row


def latest_handoff_states(vault: VaultPaths) -> dict[str, dict]:
    """Return the latest status event per item id."""
    out: dict[str, dict] = {}
    for row in read_jsonl(vault.handoffs_log):
        item_id = row.get("id")
        if item_id:
            out[item_id] = row
    return out
