"""Universal immutable CSV fill reader (`Auditor/fills/*.csv`).

Required columns: date, symbol, side, qty, price
Optional columns: time, charges, exchange, playbook_tag, plan_id, trade_id, notes
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from ..common import stable_hash

VALID_SIDES = ("buy", "sell")
VALID_PLAYBOOK_TAGS = ("hold", "swing")


@dataclass(frozen=True)
class Fill:
    date: str
    time: str
    symbol: str
    side: str  # "buy" | "sell"
    qty: float
    price: float
    charges: float = 0.0
    exchange: str = ""
    playbook_tag: str = "hold"
    plan_id: str = ""
    trade_id: str = ""
    notes: str = ""
    source_file: str = ""

    @property
    def sort_key(self) -> tuple[str, str, int, str]:
        # Buys sort before sells on identical date+time to avoid false intraday oversold gaps.
        return (self.date, self.time, 0 if self.side == "buy" else 1, self.trade_id)


def _norm_row(row: dict) -> dict[str, str]:
    return {
        str(k).strip().lower().replace(" ", "_"): (v or "").strip()
        for k, v in row.items()
        if k is not None
    }


def _parse_fill(row: dict[str, str], source_name: str, row_num: int) -> tuple[Fill | None, str | None]:
    date = row.get("date", "")[:10]
    symbol = row.get("symbol", "").upper()
    side = row.get("side", "").lower()

    if not date or len(date) != 10 or date[4] != "-" or date[7] != "-":
        return None, f"{source_name}:{row_num}: invalid or missing date {date!r} (expected YYYY-MM-DD)"
    if not symbol:
        return None, f"{source_name}:{row_num}: missing symbol"
    if side not in VALID_SIDES:
        return None, f"{source_name}:{row_num}: side must be 'buy' or 'sell', got {side!r}"

    try:
        qty = float(row["qty"])
        price = float(row["price"])
    except (KeyError, ValueError):
        return None, f"{source_name}:{row_num}: invalid numeric qty/price"

    if qty <= 0 or price < 0:
        return None, f"{source_name}:{row_num}: qty must be > 0 and price >= 0"

    charges_raw = row.get("charges", "")
    try:
        charges = float(charges_raw) if charges_raw else 0.0
    except ValueError:
        return None, f"{source_name}:{row_num}: invalid charges {charges_raw!r}"

    time_str = row.get("time", "")
    exchange = row.get("exchange", "").upper()
    playbook_tag = (row.get("playbook_tag") or "hold").lower()
    if playbook_tag not in VALID_PLAYBOOK_TAGS:
        return None, f"{source_name}:{row_num}: invalid playbook_tag {playbook_tag!r}"

    plan_id = row.get("plan_id", "")
    notes = row.get("notes", "")
    trade_id = row.get("trade_id", "")
    if trade_id.endswith(".0"):
        trade_id = trade_id[:-2]
    if not trade_id:
        trade_id = "auto-" + stable_hash(
            date, time_str, symbol, side, f"{qty:.6f}", f"{price:.6f}", source_name, str(row_num)
        )

    return (
        Fill(
            date=date,
            time=time_str,
            symbol=symbol,
            side=side,
            qty=qty,
            price=price,
            charges=charges,
            exchange=exchange,
            playbook_tag=playbook_tag,
            plan_id=plan_id,
            trade_id=trade_id,
            notes=notes,
            source_file=source_name,
        ),
        None,
    )


def load_fills(fills_dir: Path) -> tuple[list[Fill], list[str]]:
    """Read and deduplicate all CSV files in `fills_dir`.

    Returns `(fills, errors)`. Later files with the same `trade_id` do not overwrite earlier ones
    unless they carry non-zero charges when the earlier copy had zero charges.
    """
    if not fills_dir.is_dir():
        return [], []

    by_id: dict[str, Fill] = {}
    errors: list[str] = []

    for csv_path in sorted(fills_dir.glob("*.csv")):
        with csv_path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row_num, raw in enumerate(reader, start=2):
                norm = _norm_row(raw)
                if not any(norm.values()):
                    continue
                fill, err = _parse_fill(norm, csv_path.name, row_num)
                if err:
                    errors.append(err)
                    continue
                assert fill is not None
                existing = by_id.get(fill.trade_id)
                if existing is None or (existing.charges == 0.0 and fill.charges > 0.0):
                    by_id[fill.trade_id] = fill

    fills = sorted(by_id.values(), key=lambda f: f.sort_key)
    return fills, errors
