"""Single chronological ledger replay engine (weighted-average cost basis).

Every position, cost basis, realized P&L, and round in d-desk derives from
`Book.replay()` — never from hand-typed numbers or broker screenshots.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..common import VaultPaths
from .actions import CorporateAction, Instrument, alias_map, load_actions, load_instruments
from .fills import Fill, load_fills

EPS = 1e-6


@dataclass
class Position:
    symbol: str
    qty: float = 0.0
    cost_basis: float = 0.0
    realized_pnl: float = 0.0
    total_charges: float = 0.0

    @property
    def avg_cost(self) -> float:
        return (self.cost_basis / self.qty) if self.qty > EPS else 0.0


@dataclass
class LedgerEvent:
    date: str
    kind: str  # "fill" | "action"
    symbol: str
    fill: Fill | None = None
    action: CorporateAction | None = None
    qty_after: float = 0.0
    avg_cost_after: float = 0.0
    realized_pnl: float = 0.0
    note: str = ""


@dataclass
class OversoldGap:
    date: str
    symbol: str
    sold_qty: float
    held_before: float
    shortfall: float


@dataclass
class ReplayResult:
    positions: dict[str, Position] = field(default_factory=dict)
    events: list[LedgerEvent] = field(default_factory=list)
    oversold_gaps: list[OversoldGap] = field(default_factory=list)


class Book:
    """In-memory view of a vault's immutable fills, corporate actions, and instruments."""

    def __init__(self, vault: VaultPaths):
        self.vault = vault
        self.fills, self.fill_errors = load_fills(vault.fills_dir)
        self.actions, self.action_errors = load_actions(vault.corporate_actions)
        self.instruments: dict[str, Instrument] = load_instruments(vault.instruments)
        self._aliases = alias_map(self.instruments)

    @property
    def errors(self) -> list[str]:
        return [*self.fill_errors, *self.action_errors]

    @property
    def coverage(self) -> dict[str, str | None]:
        if not self.fills:
            return {"first": None, "last": None}
        return {"first": self.fills[0].date, "last": self.fills[-1].date}

    def canonical(self, symbol: str) -> str:
        s = symbol.upper()
        return self._aliases.get(s, s)

    def replay(self, as_of: str | None = None) -> ReplayResult:
        """Replay all fills and corporate actions up to `as_of` (inclusive)."""
        # Build merged timeline: corporate actions on date D run before fills on date D
        # so split-adjusted or renamed shares exist for same-day sells.
        timeline: list[tuple[str, int, str, Fill | CorporateAction]] = []
        for idx, act in enumerate(self.actions):
            if as_of and act.date > as_of:
                continue
            timeline.append((act.date, 0, f"{idx:06d}", act))
        for idx, fill in enumerate(self.fills):
            if as_of and fill.date > as_of:
                continue
            side_order = 1 if fill.side == "buy" else 2
            timeline.append((fill.date, side_order, f"{fill.time}|{idx:06d}", fill))

        timeline.sort(key=lambda item: (item[0], item[1], item[2]))

        positions: dict[str, Position] = {}
        events: list[LedgerEvent] = []
        gaps: list[OversoldGap] = []

        def get_pos(sym: str) -> Position:
            p = positions.get(sym)
            if p is None:
                p = Position(symbol=sym)
                positions[sym] = p
            return p

        for _, _, _, item in timeline:
            if isinstance(item, CorporateAction):
                self._apply_action(item, get_pos, events)
            else:
                self._apply_fill(item, get_pos, events, gaps)

        # Clean floating noise near zero
        for pos in positions.values():
            if abs(pos.qty) <= EPS:
                pos.qty = 0.0
                pos.cost_basis = 0.0

        return ReplayResult(positions=positions, events=events, oversold_gaps=gaps)

    def _apply_action(
        self,
        act: CorporateAction,
        get_pos,
        events: list[LedgerEvent],
    ) -> None:
        sym = self.canonical(act.symbol)
        pos = get_pos(sym)

        if act.kind in ("split", "bonus"):
            if pos.qty > EPS and act.ratio > 0:
                pos.qty *= act.ratio
                events.append(
                    LedgerEvent(
                        date=act.date,
                        kind="action",
                        symbol=sym,
                        action=act,
                        qty_after=pos.qty,
                        avg_cost_after=pos.avg_cost,
                        note=f"{act.kind} x{act.ratio:g}",
                    )
                )
        elif act.kind == "rename":
            target_sym = self.canonical(act.new_symbol or sym)
            if target_sym != sym and pos.qty > EPS:
                target = get_pos(target_sym)
                moved_qty = pos.qty * act.ratio
                moved_cost = pos.cost_basis
                pos.qty = 0.0
                pos.cost_basis = 0.0
                target.qty += moved_qty
                target.cost_basis += moved_cost
                events.append(
                    LedgerEvent(
                        date=act.date,
                        kind="action",
                        symbol=target_sym,
                        action=act,
                        qty_after=target.qty,
                        avg_cost_after=target.avg_cost,
                        note=f"renamed from {sym} (ratio {act.ratio:g})",
                    )
                )
        elif act.kind == "spinoff":
            if act.new_symbol and pos.qty > EPS:
                child_sym = self.canonical(act.new_symbol)
                child = get_pos(child_sym)
                child_qty = pos.qty * act.ratio
                transferred_cost = pos.cost_basis * act.cost_pct
                pos.cost_basis -= transferred_cost
                child.qty += child_qty
                child.cost_basis += transferred_cost
                events.append(
                    LedgerEvent(
                        date=act.date,
                        kind="action",
                        symbol=child_sym,
                        action=act,
                        qty_after=child.qty,
                        avg_cost_after=child.avg_cost,
                        note=f"spinoff from {sym} ({act.cost_pct:.0%} cost)",
                    )
                )
        elif act.kind == "adjust":
            pos.qty += act.qty_delta
            pos.cost_basis += act.cost_delta
            if pos.qty <= EPS:
                pos.qty = 0.0
                pos.cost_basis = 0.0
            events.append(
                LedgerEvent(
                    date=act.date,
                    kind="action",
                    symbol=sym,
                    action=act,
                    qty_after=pos.qty,
                    avg_cost_after=pos.avg_cost,
                    note=f"adjust ({act.evidence})",
                )
            )

    def _apply_fill(
        self,
        fill: Fill,
        get_pos,
        events: list[LedgerEvent],
        gaps: list[OversoldGap],
    ) -> None:
        sym = self.canonical(fill.symbol)
        pos = get_pos(sym)
        pos.total_charges += fill.charges

        if fill.side == "buy":
            pos.qty += fill.qty
            pos.cost_basis += fill.qty * fill.price + fill.charges
            events.append(
                LedgerEvent(
                    date=fill.date,
                    kind="fill",
                    symbol=sym,
                    fill=fill,
                    qty_after=pos.qty,
                    avg_cost_after=pos.avg_cost,
                )
            )
            return

        # Sell side
        if fill.qty > pos.qty + EPS:
            gaps.append(
                OversoldGap(
                    date=fill.date,
                    symbol=sym,
                    sold_qty=fill.qty,
                    held_before=round(pos.qty, 6),
                    shortfall=round(fill.qty - pos.qty, 6),
                )
            )
            matched_qty = max(0.0, pos.qty)
            cost_removed = pos.cost_basis
            pos.qty = 0.0
            pos.cost_basis = 0.0
            proceeds = matched_qty * fill.price - fill.charges
            pnl = proceeds - cost_removed
        else:
            avg = pos.avg_cost
            cost_removed = avg * fill.qty
            pos.qty -= fill.qty
            pos.cost_basis = max(0.0, pos.cost_basis - cost_removed)
            if pos.qty <= EPS:
                pos.qty = 0.0
                pos.cost_basis = 0.0
            proceeds = fill.qty * fill.price - fill.charges
            pnl = proceeds - cost_removed

        pos.realized_pnl += pnl
        events.append(
            LedgerEvent(
                date=fill.date,
                kind="fill",
                symbol=sym,
                fill=fill,
                qty_after=pos.qty,
                avg_cost_after=pos.avg_cost,
                realized_pnl=pnl,
            )
        )

    def open_positions(self, as_of: str | None = None) -> dict[str, Position]:
        res = self.replay(as_of=as_of)
        return {sym: pos for sym, pos in res.positions.items() if pos.qty > EPS}

    def all_symbols(self) -> list[str]:
        syms = {self.canonical(f.symbol) for f in self.fills}
        syms.update(self.instruments.keys())
        return sorted(syms)
