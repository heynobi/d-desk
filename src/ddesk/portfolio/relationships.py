"""Relationship graph (`Desk/.cache/relationships.json`): Drivers <-> Theses <-> Holdings.

Exposes hidden macro concentration across different stocks and powers any
custom UX or D3 Sankey/force visualization.
"""
from __future__ import annotations

from ..common import VaultPaths, write_json
from ..research.drivers import Driver
from .cards import Card
from .theses import Thesis


def build_relationships(
    vault: VaultPaths,
    drivers: dict[str, Driver],
    theses: dict[str, Thesis],
    cards: dict[str, Card],
    alloc: dict | None = None,
    *,
    write: bool = True,
) -> dict:
    values = {
        r["group"]: r["value"]
        for r in (alloc or {}).get("tables", {}).get("company", [])
    }
    pcts = {
        r["group"]: r["pct"]
        for r in (alloc or {}).get("tables", {}).get("company", [])
    }

    nodes: list[dict] = []
    links: list[dict] = []
    seen_nodes: set[str] = set()

    def add_node(nid: str, kind: str, label: str, **extra) -> None:
        if nid in seen_nodes:
            return
        seen_nodes.add(nid)
        nodes.append({"id": nid, "kind": kind, "label": label, **extra})

    for did, drv in sorted(drivers.items()):
        add_node(f"driver:{did}", "driver", drv.title, ticker=drv.ticker)

    for tid, th in sorted(theses.items()):
        add_node(
            f"thesis:{tid}",
            "thesis",
            th.title,
            status=th.status,
            anti_theses=[{"risk": a.risk, "opposes": a.opposes, "early_warning": a.early_warning} for a in th.anti_theses],
        )
        for st in th.steps:
            add_node(f"driver:{st.driver}", "driver", st.driver)
            links.append(
                {
                    "source": f"driver:{st.driver}",
                    "target": f"thesis:{tid}",
                    "kind": "path",
                    "needs": st.needs,
                    "why": st.why,
                }
            )

    for sym, card in sorted(cards.items()):
        val = values.get(sym, 0.0)
        add_node(
            f"card:{sym}",
            "card",
            f"{sym} · {card.company}",
            symbol=sym,
            sector=card.sector,
            playbook=card.playbook,
            position=card.position,
            thesis_confirmed=card.is_human_confirmed,
            value=round(val, 2),
            pct=pcts.get(sym, 0.0),
        )
        for tl in card.theses:
            target = f"thesis:{tl.thesis}"
            if tl.thesis == "company":
                add_node("thesis:company", "thesis", "Company-Specific Story", status="card")
            else:
                add_node(target, "thesis", tl.thesis, status="unknown")
            links.append(
                {
                    "source": target,
                    "target": f"card:{sym}",
                    "kind": "allocation",
                    "weight": round(tl.weight, 4),
                    "value": round(val * tl.weight, 2),
                }
            )
        for dl in card.drivers:
            add_node(f"driver:{dl.driver}", "driver", dl.driver)
            links.append(
                {
                    "source": f"driver:{dl.driver}",
                    "target": f"card:{sym}",
                    "kind": "driver_exposure",
                    "direction": dl.direction,
                    "weight": round(dl.weight, 4),
                    "value": round(val * abs(dl.weight), 2),
                }
            )

    payload = {
        "as_of": (alloc or {}).get("as_of"),
        "book_value": (alloc or {}).get("book_value", 0.0),
        "nodes": nodes,
        "links": links,
    }
    if write:
        write_json(vault.cache / "relationships.json", payload)
    return payload
