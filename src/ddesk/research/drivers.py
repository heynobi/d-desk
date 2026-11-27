"""Macro/sector driver definitions (`Researcher/drivers/<id>.md`)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..common import VaultPaths, split_frontmatter


@dataclass(frozen=True)
class Driver:
    id: str
    path: Path
    title: str
    ticker: str = ""
    direction_note: str = ""


def load_drivers(vault: VaultPaths) -> dict[str, Driver]:
    if not vault.drivers_dir.is_dir():
        return {}
    out: dict[str, Driver] = {}
    for md in sorted(vault.drivers_dir.glob("*.md")):
        if md.name.startswith(".") or md.stem.upper().startswith("TEMPLATE"):
            continue
        fm, _, _ = split_frontmatter(md.read_text(encoding="utf-8"))
        did = str(fm.get("id") or md.stem).strip().lower()
        out[did] = Driver(
            id=did,
            path=md,
            title=str(fm.get("title") or did),
            ticker=str(fm.get("ticker") or "").strip(),
            direction_note=str(fm.get("direction_note") or "").strip(),
        )
    return out
