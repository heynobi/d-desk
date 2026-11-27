"""Money-blind portfolio view (`Desk/.cache/universe.json`) for the Researcher persona.

Contains ONLY symbols, sectors, playbooks, thesis links, drivers, and company factors.
NEVER contains quantities, average cost, position value, weights of money, or P&L.
"""
from __future__ import annotations

from dataclasses import asdict

from ..common import VaultPaths, write_json
from ..portfolio.cards import Card
from ..portfolio.theses import Thesis


def build_universe(
    vault: VaultPaths,
    cards: dict[str, Card],
    theses: dict[str, Thesis],
    *,
    write: bool = True,
) -> dict:
    symbols: list[dict] = []
    for sym, card in sorted(cards.items()):
        symbols.append(
            {
                "symbol": sym,
                "company": card.company,
                "sector": card.sector,
                "playbook": card.playbook,
                "position": card.position,
                "thesis_status": card.thesis_status,
                "thesis_kind": card.thesis_kind,
                "theses": [t.thesis for t in card.theses],
                "drivers": [{"driver": d.driver, "direction": d.direction} for d in card.drivers],
                "factors": [
                    {"factor": f.factor, "kind": f.kind, "direction": f.direction, "state": f.state}
                    for f in card.factors
                ],
                "sell_if": list(card.sell_if),
            }
        )

    thesis_summary = [
        {
            "id": th.id,
            "title": th.title,
            "status": th.status,
            "steps": [asdict(s) for s in th.steps],
            "anti_theses": [asdict(a) for a in th.anti_theses],
        }
        for _, th in sorted(theses.items())
    ]

    payload = {
        "_notice": "Money-blind universe for Researcher (Goal: Signals). Contains zero quantities, costs, or P&L.",
        "symbols": symbols,
        "theses": thesis_summary,
    }
    if write:
        write_json(vault.cache / "universe.json", payload)
    return payload
