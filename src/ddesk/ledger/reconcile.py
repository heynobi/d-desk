"""The Reconcile Gate: ledger replay vs optional broker holdings snapshot.

Status values:
  - ok                ledger is gap-free and matches snapshot (or ledger_only mode)
  - unverified        ledger is gap-free, no holdings_snapshot.csv present (mode = auto)
  - stale             fills end before the snapshot date (missing recent fills)
  - gaps              oversold ledger gaps or quantity mismatch vs snapshot
  - missing_snapshot  mode = strict and no holdings_snapshot.csv exists
  - error             malformed fills or corporate_actions.json

Money reports (allocation, survival) refuse to publish on `gaps`, `stale`,
`missing_snapshot`, or `error`.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..common import VaultPaths, read_json, today_tz, write_json
from ..config import DeskConfig
from .replay import EPS, Book


@dataclass
class SnapshotRow:
    as_of: str
    symbol: str
    qty: float
    avg_cost: float | None = None


@dataclass
class ReconcileResult:
    checked: str
    status: str
    mode: str
    fills_to: str | None
    snapshot_as_of: str | None
    matched: int
    snapshot_names: int
    gaps: list[dict] = field(default_factory=list)
    oversold_gaps: list[dict] = field(default_factory=list)
    provisional_actions: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def allows_money_reports(self) -> bool:
        return self.status in ("ok", "unverified")


def load_snapshot(path: Path) -> tuple[str | None, dict[str, float], list[str]]:
    """Load `Auditor/book/holdings_snapshot.csv` if it exists."""
    if not path.is_file():
        return None, {}, []

    as_of_dates: list[str] = []
    holdings: dict[str, float] = {}
    errors: list[str] = []

    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row_num, raw in enumerate(reader, start=2):
            norm = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            if not any(norm.values()):
                continue
            sym = norm.get("symbol", "").upper()
            as_of = norm.get("as_of", "")[:10]
            try:
                qty = float(norm["qty"])
            except (KeyError, ValueError):
                errors.append(f"{path.name}:{row_num}: invalid qty")
                continue
            if not sym:
                errors.append(f"{path.name}:{row_num}: missing symbol")
                continue
            if as_of:
                as_of_dates.append(as_of)
            holdings[sym] = holdings.get(sym, 0.0) + qty

    snap_date = max(as_of_dates) if as_of_dates else None
    return snap_date, holdings, errors


def run_reconcile(
    vault: VaultPaths,
    cfg: DeskConfig,
    book: Book | None = None,
    write: bool = True,
) -> ReconcileResult:
    book = book or Book(vault)
    checked = today_tz(cfg.vault.timezone)
    mode = cfg.reconcile.mode
    tol = cfg.reconcile.qty_tolerance

    snap_as_of, raw_snap, snap_errors = load_snapshot(vault.holdings_snapshot)
    all_errors = [*book.errors, *snap_errors]

    # Canonicalize snapshot symbols
    snapshot = {book.canonical(sym): qty for sym, qty in raw_snap.items()}
    fills_to = book.coverage.get("last")

    # Compare on snapshot date if fills continue past the snapshot date
    replay_as_of = snap_as_of if (snap_as_of and fills_to and snap_as_of < fills_to) else None
    replay = book.replay(as_of=replay_as_of)
    oversold = [asdict(g) for g in replay.oversold_gaps]
    provisional = [
        {"symbol": a.symbol, "date": a.date, "kind": a.kind, "evidence": a.evidence}
        for a in book.actions
        if a.provisional
    ]

    gaps: list[dict] = []
    matched = 0

    if all_errors:
        status = "error"
    elif mode == "ledger_only":
        status = "gaps" if oversold else "ok"
    elif not vault.holdings_snapshot.is_file():
        if oversold:
            status = "gaps"
        elif mode == "strict":
            status = "missing_snapshot"
        else:
            status = "unverified"
    else:
        ledger_qtys = {
            sym: pos.qty for sym, pos in replay.positions.items() if pos.qty > EPS
        }
        for sym in sorted(set(snapshot) | set(ledger_qtys)):
            s_qty = snapshot.get(sym, 0.0)
            l_qty = ledger_qtys.get(sym, 0.0)
            if abs(s_qty - l_qty) <= tol:
                if sym in snapshot:
                    matched += 1
            else:
                kind = (
                    "not in snapshot"
                    if s_qty <= EPS
                    else "not in ledger"
                    if l_qty <= EPS
                    else "quantity differs"
                )
                gaps.append(
                    {
                        "symbol": sym,
                        "snapshot": round(s_qty, 4),
                        "ledger": round(l_qty, 4),
                        "diff": round(s_qty - l_qty, 4),
                        "kind": kind,
                    }
                )

        if gaps or oversold:
            status = "gaps"
        elif snap_as_of and fills_to and fills_to > snap_as_of and mode == "strict":
            status = "stale"
        else:
            status = "ok"

    result = ReconcileResult(
        checked=checked,
        status=status,
        mode=mode,
        fills_to=fills_to,
        snapshot_as_of=snap_as_of,
        matched=matched,
        snapshot_names=len(snapshot),
        gaps=gaps,
        oversold_gaps=oversold,
        provisional_actions=provisional,
        errors=all_errors,
    )

    if write:
        write_json(vault.reconcile_json, asdict(result))

    return result


def read_reconcile_gate(vault: VaultPaths) -> dict:
    return read_json(vault.reconcile_json, {"status": "never_run", "gaps": []})
