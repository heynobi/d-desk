"""Corporate actions (`corporate_actions.json`) and instrument registry (`instruments.json`)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..common import read_json

VALID_ACTION_KINDS = ("split", "bonus", "rename", "spinoff", "adjust")


@dataclass(frozen=True)
class CorporateAction:
    date: str
    kind: str  # split | bonus | rename | spinoff | adjust
    symbol: str
    ratio: float = 1.0  # new_qty / old_qty for split/bonus/rename/spinoff
    new_symbol: str = ""  # target symbol for rename or child symbol for spinoff
    cost_pct: float = 0.0  # share of parent cost transferred to child in spinoff (0..1)
    qty_delta: float = 0.0  # explicit share change for `adjust`
    cost_delta: float = 0.0  # explicit cost change for `adjust`
    evidence: str = ""
    provisional: bool = False


@dataclass(frozen=True)
class Instrument:
    symbol: str
    company: str = ""
    sector: str = "Unclassified"
    ticker_override: str = ""
    aliases: tuple[str, ...] = field(default_factory=tuple)


def load_actions(path: Path) -> tuple[list[CorporateAction], list[str]]:
    raw = read_json(path, [])
    if isinstance(raw, dict):
        raw = raw.get("actions", [])
    if not isinstance(raw, list):
        return [], [f"{path.name}: expected a JSON list or {{\"actions\": [...]}}"]

    actions: list[CorporateAction] = []
    errors: list[str] = []
    for i, item in enumerate(raw):
        kind = str(item.get("kind", "")).lower()
        date = str(item.get("date", ""))[:10]
        symbol = str(item.get("symbol", "")).upper()
        if kind not in VALID_ACTION_KINDS:
            errors.append(f"{path.name}[{i}]: invalid kind {kind!r}")
            continue
        if not date or not symbol:
            errors.append(f"{path.name}[{i}]: missing date or symbol")
            continue
        evidence = str(item.get("evidence", "")).strip()
        if kind == "adjust" and not evidence:
            errors.append(f"{path.name}[{i}]: adjust entry for {symbol} on {date} requires non-empty evidence")
            continue

        actions.append(
            CorporateAction(
                date=date,
                kind=kind,
                symbol=symbol,
                ratio=float(item.get("ratio", 1.0)),
                new_symbol=str(item.get("new_symbol", "")).upper(),
                cost_pct=float(item.get("cost_pct", 0.0)),
                qty_delta=float(item.get("qty_delta", 0.0)),
                cost_delta=float(item.get("cost_delta", 0.0)),
                evidence=evidence,
                provisional=bool(item.get("provisional", False)),
            )
        )

    actions.sort(key=lambda a: (a.date, a.symbol, a.kind))
    return actions, errors


def load_instruments(path: Path) -> dict[str, Instrument]:
    raw = read_json(path, {})
    if isinstance(raw, dict) and "instruments" in raw and isinstance(raw["instruments"], dict):
        raw = raw["instruments"]
    if not isinstance(raw, dict):
        return {}

    out: dict[str, Instrument] = {}
    for sym, meta in raw.items():
        if not isinstance(meta, dict):
            continue
        s = str(sym).upper()
        aliases = tuple(str(a).upper() for a in (meta.get("aliases") or []))
        out[s] = Instrument(
            symbol=s,
            company=str(meta.get("company", s)),
            sector=str(meta.get("sector", "Unclassified")),
            ticker_override=str(meta.get("ticker_override", "")),
            aliases=aliases,
        )
    return out


def alias_map(instruments: dict[str, Instrument]) -> dict[str, str]:
    """Map every alias -> canonical symbol."""
    mapping: dict[str, str] = {}
    for sym, inst in instruments.items():
        mapping[sym] = sym
        for alias in inst.aliases:
            mapping[alias] = sym
    return mapping
