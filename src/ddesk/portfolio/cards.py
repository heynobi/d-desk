"""Single parser, validator, and no-hindsight history log for `Trader/cards/<SYMBOL>.md`.

Every script that reads a company card goes through `load_cards()`.
`sync_card_history()` appends a dated row to `Auditor/ledger/card_history.jsonl`
whenever any label changes, so past attribution never uses future hindsight.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..common import (
    VaultPaths,
    append_jsonl,
    read_jsonl,
    split_frontmatter,
    table_after,
    wikilink_target,
)
from ..ledger.replay import Book

PLAYBOOKS = ("hold", "swing", "trim-exit", "watch")
POSITIONS = ("held", "watch", "exited")
THESIS_STATUSES = ("draft", "assumed", "confirmed")
THESIS_BY = ("human", "agent")
THESIS_KINDS = ("driver", "company", "time-correction")
LEVEL_SIDES = ("BUY", "SELL", "STOP", "REVIEW", "ZONE")
COMPANY_THESIS = "company"


@dataclass(frozen=True)
class ThesisLink:
    thesis: str
    weight: float
    why: str = ""
    stated_by: str = ""
    stated_on: str | None = None


@dataclass(frozen=True)
class DriverLink:
    driver: str
    direction: int  # +1 or -1
    weight: float
    why: str = ""
    stated_by: str = ""
    stated_on: str | None = None


@dataclass(frozen=True)
class CompanyFactor:
    factor: str
    kind: str
    direction: int
    since: str = ""
    state: str = "active"
    evidence: str = ""


@dataclass(frozen=True)
class PlanLevel:
    id: str
    side: str
    price: str
    qty: str
    condition: str
    status: str


@dataclass(frozen=True)
class ReviewEntry:
    date: str
    event: str
    verdict: str


@dataclass
class Card:
    symbol: str
    path: Path
    company: str
    sector: str
    playbook: str
    position: str
    thesis_status: str
    thesis_by: str
    thesis_kind: str
    thesis_text: str = ""
    sell_if: list[str] = field(default_factory=list)
    theses: list[ThesisLink] = field(default_factory=list)
    drivers: list[DriverLink] = field(default_factory=list)
    factors: list[CompanyFactor] = field(default_factory=list)
    levels: list[PlanLevel] = field(default_factory=list)
    reviews: list[ReviewEntry] = field(default_factory=list)

    @property
    def is_human_confirmed(self) -> bool:
        return self.thesis_status == "confirmed" and self.thesis_by == "human"


@dataclass(frozen=True)
class CardProblem:
    symbol: str
    severity: str  # "error" | "warn"
    code: str
    message: str


def _parse_stated(cell: str) -> tuple[str, str | None]:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", cell or "")
    date = m.group(1) if m else None
    who = re.sub(r",?\s*\d{4}-\d{2}-\d{2}", "", cell or "").strip().lower()
    return who or "unknown", date


def _parse_float(cell: str, default: float = 0.0) -> float:
    cleaned = re.sub(r"[^0-9.\-+]", "", cell or "")
    try:
        return float(cleaned)
    except ValueError:
        return default


def _parse_dir(cell: str) -> int:
    s = (cell or "").strip().replace("−", "-")
    if s.startswith("-"):
        return -1
    if s.startswith("+") or s == "1":
        return 1
    return 0


def _extract_thesis_text(body: str) -> str:
    m = re.search(r"\*\*Thesis:\*\*\s*(.+)", body)
    return m.group(1).strip() if m else ""


def _extract_sell_if(body: str) -> list[str]:
    m = re.search(r"\*\*Sell if[^:]*:\*\*\s*\n((?:\s*-\s+.+\n?)+)", body)
    if not m:
        return []
    return [line.strip().lstrip("-").strip() for line in m.group(1).splitlines() if line.strip().startswith("-")]


def parse_card(path: Path) -> Card:
    text = path.read_text(encoding="utf-8")
    fm, _, body = split_frontmatter(text)
    symbol = str(fm.get("symbol") or path.stem).upper()

    theses: list[ThesisLink] = []
    for row in table_after("Theses", body):
        tid = wikilink_target(row.get("thesis", "")).strip().lower()
        if not tid:
            continue
        who, date = _parse_stated(row.get("stated by", ""))
        theses.append(
            ThesisLink(
                thesis=tid,
                weight=_parse_float(row.get("weight", "0")),
                why=row.get("why", ""),
                stated_by=who,
                stated_on=date,
            )
        )

    drivers: list[DriverLink] = []
    for row in table_after("Drivers", body):
        did = wikilink_target(row.get("driver", "")).strip().lower()
        if not did:
            continue
        who, date = _parse_stated(row.get("stated by", ""))
        drivers.append(
            DriverLink(
                driver=did,
                direction=_parse_dir(row.get("direction", "")),
                weight=_parse_float(row.get("weight", "0")),
                why=row.get("why", ""),
                stated_by=who,
                stated_on=date,
            )
        )

    factors: list[CompanyFactor] = []
    for row in table_after("Company Factors", body):
        name = row.get("factor", "").strip()
        if not name:
            continue
        factors.append(
            CompanyFactor(
                factor=name,
                kind=row.get("kind", "fundamental").strip().lower(),
                direction=_parse_dir(row.get("dir", row.get("direction", "0"))),
                since=row.get("since", "").strip(),
                state=row.get("state", "active").strip().lower(),
                evidence=row.get("evidence", "").strip(),
            )
        )

    levels: list[PlanLevel] = []
    for heading in ("1 · Plan & Levels", "Levels"):
        for row in table_after(heading, body):
            lid = row.get("#", row.get("id", "")).strip()
            side = row.get("side", "").strip().upper()
            if not lid and not side:
                continue
            levels.append(
                PlanLevel(
                    id=lid,
                    side=side,
                    price=row.get("price", "").strip(),
                    qty=row.get("qty", "").strip(),
                    condition=row.get("condition", "").strip(),
                    status=row.get("status", "").strip().lower(),
                )
            )
        if levels:
            break

    reviews: list[ReviewEntry] = []
    for heading in ("5 · Review Log", "6 · Review log", "Review Log"):
        for row in table_after(heading, body):
            d = row.get("date", "").strip()
            if not d:
                continue
            reviews.append(
                ReviewEntry(
                    date=d,
                    event=row.get("event", "").strip(),
                    verdict=row.get("verdict", "").strip(),
                )
            )
        if reviews:
            break

    return Card(
        symbol=symbol,
        path=path,
        company=str(fm.get("company") or symbol),
        sector=str(fm.get("sector") or "Unclassified"),
        playbook=str(fm.get("playbook") or "watch").lower(),
        position=str(fm.get("position") or "watch").lower(),
        thesis_status=str(fm.get("thesis_status") or "draft").lower(),
        thesis_by=str(fm.get("thesis_by") or "agent").lower(),
        thesis_kind=str(fm.get("thesis_kind") or "company").lower(),
        thesis_text=_extract_thesis_text(body),
        sell_if=_extract_sell_if(body),
        theses=theses,
        drivers=drivers,
        factors=factors,
        levels=levels,
        reviews=reviews,
    )


def load_cards(vault: VaultPaths) -> dict[str, Card]:
    if not vault.cards_dir.is_dir():
        return {}
    cards: dict[str, Card] = {}
    for md in sorted(vault.cards_dir.glob("*.md")):
        if md.name.startswith(".") or md.stem.upper().startswith("TEMPLATE"):
            continue
        card = parse_card(md)
        cards[card.symbol] = card
    return cards


def validate_cards(
    vault: VaultPaths,
    cards: dict[str, Card],
    *,
    book: Book | None = None,
    valid_theses: set[str] | None = None,
    valid_drivers: set[str] | None = None,
    flag_untagged_holdings: bool = True,
) -> list[CardProblem]:
    """Validate card schema, weights, references, and ledger alignment."""
    problems: list[CardProblem] = []
    known_drivers = valid_drivers if valid_drivers is not None else {
        p.stem.lower() for p in vault.drivers_dir.glob("*.md")
    } if vault.drivers_dir.is_dir() else set()
    known_theses = valid_theses if valid_theses is not None else {
        p.stem.lower() for p in vault.theses_dir.glob("*.md")
    } if vault.theses_dir.is_dir() else set()

    open_syms = set(book.open_positions().keys()) if book is not None else set()

    for sym, card in sorted(cards.items()):
        if card.playbook not in PLAYBOOKS:
            problems.append(CardProblem(sym, "error", "invalid_playbook", f"Invalid playbook {card.playbook!r}"))
        if card.position not in POSITIONS:
            problems.append(CardProblem(sym, "error", "invalid_position", f"Invalid position {card.position!r}"))
        if card.thesis_status not in THESIS_STATUSES:
            problems.append(CardProblem(sym, "error", "invalid_status", f"Invalid thesis_status {card.thesis_status!r}"))
        if card.thesis_by not in THESIS_BY:
            problems.append(CardProblem(sym, "error", "invalid_by", f"Invalid thesis_by {card.thesis_by!r}"))
        if card.thesis_kind not in THESIS_KINDS:
            problems.append(CardProblem(sym, "error", "invalid_kind", f"Invalid thesis_kind {card.thesis_kind!r}"))

        if card.theses:
            w_sum = sum(t.weight for t in card.theses)
            if abs(w_sum - 1.0) > 0.02:
                problems.append(
                    CardProblem(sym, "error", "thesis_weights", f"Theses weights sum to {w_sum:.2f}, expected 1.00")
                )
            for t in card.theses:
                if t.thesis != COMPANY_THESIS and known_theses and t.thesis not in known_theses:
                    problems.append(
                        CardProblem(sym, "error", "missing_thesis", f"References unknown thesis {t.thesis!r}")
                    )

        for d in card.drivers:
            if d.direction not in (-1, 1):
                problems.append(
                    CardProblem(sym, "error", "driver_dir", f"Driver {d.driver!r} direction must be +1 or -1")
                )
            if known_drivers and d.driver not in known_drivers:
                problems.append(
                    CardProblem(sym, "error", "missing_driver", f"References unknown driver {d.driver!r}")
                )

        if book is not None:
            is_open = sym in open_syms
            if is_open and card.position != "held":
                problems.append(
                    CardProblem(sym, "error", "position_mismatch", f"Ledger holds {sym}, but card says position={card.position!r}")
                )
            if not is_open and card.position == "held":
                problems.append(
                    CardProblem(sym, "error", "position_mismatch", f"Card says held, but ledger has 0 shares of {sym}")
                )

        if flag_untagged_holdings and (card.position == "held" or sym in open_syms):
            if not card.is_human_confirmed:
                problems.append(
                    CardProblem(
                        sym,
                        "warn",
                        "unconfirmed_thesis",
                        f"Held without confirmed human thesis (status={card.thesis_status}, by={card.thesis_by})",
                    )
                )
            if not card.sell_if:
                problems.append(
                    CardProblem(sym, "warn", "missing_invalidation", "Held without explicit 'Sell if' invalidation criteria")
                )

    # Flag any open ledger position that has no card at all
    if book is not None:
        for sym in sorted(open_syms - set(cards.keys())):
            problems.append(
                CardProblem(sym, "warn", "missing_card", f"Held in ledger with no company card at Trader/cards/{sym}.md")
            )

    return problems


def _card_label_snapshot(card: Card) -> dict:
    return {
        "sector": card.sector,
        "playbook": card.playbook,
        "position": card.position,
        "thesis_status": card.thesis_status,
        "thesis_by": card.thesis_by,
        "thesis_kind": card.thesis_kind,
        "theses": [{"thesis": t.thesis, "weight": round(t.weight, 4)} for t in card.theses],
        "drivers": [
            {"driver": d.driver, "direction": d.direction, "weight": round(d.weight, 4)}
            for d in card.drivers
        ],
    }


def _earliest_stated_date(card: Card, fallback: str) -> str:
    dates = [
        d for d in (
            *(t.stated_on for t in card.theses),
            *(dr.stated_on for dr in card.drivers),
        )
        if d
    ]
    return min(dates) if dates else fallback


def sync_card_history(vault: VaultPaths, cards: dict[str, Card], today: str) -> int:
    """Append dated label records to `Auditor/ledger/card_history.jsonl` whenever labels change."""
    existing = read_jsonl(vault.card_history)
    latest_by_sym: dict[str, dict] = {}
    for row in existing:
        sym = row.get("symbol")
        if sym:
            latest_by_sym[sym] = row.get("labels", {})

    new_rows: list[dict] = []
    for sym, card in sorted(cards.items()):
        snap = _card_label_snapshot(card)
        if latest_by_sym.get(sym) != snap:
            # First-ever seed uses earliest explicit stated_on date on the card so historical runs respect dated convictions.
            eff_date = _earliest_stated_date(card, today) if sym not in latest_by_sym else today
            new_rows.append({"date": eff_date, "symbol": sym, "labels": snap})

    append_jsonl(vault.card_history, new_rows)
    return len(new_rows)


def labels_on(history_rows: list[dict], symbol: str, as_of: str) -> dict | None:
    """Return the labels believed for `symbol` on `as_of` (no hindsight). None = untagged on that date."""
    sym_rows = sorted(
        (r for r in history_rows if r.get("symbol") == symbol),
        key=lambda r: r.get("date", ""),
    )
    if not sym_rows:
        return None
    dates = [r["date"] for r in sym_rows]
    idx = bisect.bisect_right(dates, as_of) - 1
    if idx < 0:
        return None
    return sym_rows[idx].get("labels")
