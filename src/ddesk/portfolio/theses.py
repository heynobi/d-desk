"""Macro theses (`Trader/theses/<id>.md`) and append-only thesis history."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..common import (
    VaultPaths,
    append_jsonl,
    read_jsonl,
    split_frontmatter,
    table_after,
    wikilink_target,
)

THESIS_STATUSES = ("forming", "active", "weakening", "broken", "played-out")
DRIVER_NEEDS = ("up", "down", "stable")


@dataclass(frozen=True)
class PathStep:
    driver: str
    needs: str  # up | down | stable
    why: str = ""


@dataclass(frozen=True)
class AntiThesis:
    risk: str
    opposes: str
    early_warning: str = ""


@dataclass
class Thesis:
    id: str
    path: Path
    title: str
    status: str
    created: str = ""
    steps: list[PathStep] = field(default_factory=list)
    anti_theses: list[AntiThesis] = field(default_factory=list)


def parse_thesis(path: Path) -> Thesis:
    text = path.read_text(encoding="utf-8")
    fm, _, body = split_frontmatter(text)
    tid = str(fm.get("id") or path.stem).strip().lower()

    steps: list[PathStep] = []
    for row in table_after("Path", body):
        drv = wikilink_target(row.get("driver", "")).strip().lower()
        if not drv:
            continue
        steps.append(
            PathStep(
                driver=drv,
                needs=row.get("needs", "up").strip().lower(),
                why=row.get("why", "").strip(),
            )
        )

    antis: list[AntiThesis] = []
    for row in table_after("Anti-Theses", body):
        risk = row.get("risk", "").strip()
        if not risk:
            continue
        antis.append(
            AntiThesis(
                risk=risk,
                opposes=wikilink_target(row.get("opposes", "")).strip().lower(),
                early_warning=row.get("early warning signal", row.get("early warning", "")).strip(),
            )
        )

    return Thesis(
        id=tid,
        path=path,
        title=str(fm.get("title") or tid),
        status=str(fm.get("status") or "forming").strip().lower(),
        created=str(fm.get("created") or ""),
        steps=steps,
        anti_theses=antis,
    )


def load_theses(vault: VaultPaths) -> dict[str, Thesis]:
    if not vault.theses_dir.is_dir():
        return {}
    out: dict[str, Thesis] = {}
    for md in sorted(vault.theses_dir.glob("*.md")):
        if md.name.startswith(".") or md.stem.upper().startswith("TEMPLATE"):
            continue
        th = parse_thesis(md)
        out[th.id] = th
    return out


def validate_theses(vault: VaultPaths, theses: dict[str, Thesis]) -> list[str]:
    known_drivers = (
        {p.stem.lower() for p in vault.drivers_dir.glob("*.md")}
        if vault.drivers_dir.is_dir()
        else set()
    )
    errors: list[str] = []
    for tid, th in sorted(theses.items()):
        if th.status not in THESIS_STATUSES:
            errors.append(f"thesis {tid}: invalid status {th.status!r}")
        for st in th.steps:
            if st.needs not in DRIVER_NEEDS:
                errors.append(f"thesis {tid}: driver {st.driver!r} has invalid needs={st.needs!r}")
            if known_drivers and st.driver not in known_drivers:
                errors.append(f"thesis {tid}: references unknown driver {st.driver!r}")
    return errors


def sync_thesis_history(vault: VaultPaths, theses: dict[str, Thesis], today: str) -> int:
    history_file = vault.theses_dir / "thesis_history.jsonl"
    existing = read_jsonl(history_file)
    latest: dict[str, str] = {}
    for row in existing:
        if row.get("id"):
            latest[row["id"]] = row.get("status", "")

    new_rows: list[dict] = []
    for tid, th in sorted(theses.items()):
        if latest.get(tid) != th.status:
            eff_date = (th.created or today) if tid not in latest else today
            new_rows.append({"date": eff_date, "id": tid, "status": th.status, "title": th.title})

    append_jsonl(history_file, new_rows)
    return len(new_rows)
