"""Append-only Strategy & Ladder Backtest Registry (`Trader/journal/backtest_runs.jsonl`).

Every backtest run (from any engine: Python, VectorBT, TradingView Pine, Excel,
or custom scripts) is logged here — never deleted — so the Auditor can count
trials (overfitting guard) and compare live fills against backtested expectations.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..common import VaultPaths, append_jsonl, read_jsonl, today_tz

VALID_BACKTEST_KINDS = ("strategy", "ladder", "signal")
VALID_BACKTEST_STATUSES = ("champion", "challenger", "bench", "rejected")


@dataclass(frozen=True)
class BacktestRun:
    id: str
    date: str
    name: str
    kind: str  # strategy | ladder | signal
    status: str  # champion | challenger | bench | rejected
    period: str
    trades: int
    win_rate: float
    avg_r: float | None = None
    expectancy: float | None = None
    max_dd: float | None = None
    vs_benchmark: float | None = None
    engine: str = "custom"
    notes: str = ""


def backtest_log_path(vault: VaultPaths):
    return vault.trader / "journal" / "backtest_runs.jsonl"


def load_backtests(vault: VaultPaths) -> list[dict]:
    rows = read_jsonl(backtest_log_path(vault))
    rows.sort(key=lambda r: (r.get("date", ""), r.get("id", "")), reverse=True)
    return rows


def log_backtest(
    vault: VaultPaths,
    *,
    name: str,
    kind: str = "strategy",
    status: str = "challenger",
    period: str = "",
    trades: int = 0,
    win_rate: float = 0.0,
    avg_r: float | None = None,
    expectancy: float | None = None,
    max_dd: float | None = None,
    vs_benchmark: float | None = None,
    engine: str = "custom",
    notes: str = "",
    date: str | None = None,
    tz_name: str = "UTC",
) -> dict:
    k = kind.strip().lower()
    st = status.strip().lower()
    if k not in VALID_BACKTEST_KINDS:
        raise ValueError(f"Invalid backtest kind {kind!r}; expected {VALID_BACKTEST_KINDS}")
    if st not in VALID_BACKTEST_STATUSES:
        raise ValueError(f"Invalid backtest status {status!r}; expected {VALID_BACKTEST_STATUSES}")
    if trades < 0:
        raise ValueError("trades must be >= 0")
    if not (0.0 <= win_rate <= 1.0):
        raise ValueError("win_rate must be a decimal in [0.0, 1.0] (e.g. 0.58 for 58%)")

    d = date or today_tz(tz_name)
    existing = load_backtests(vault)
    run_id = f"BT-{d.replace('-', '')}-{len(existing) + 1:02d}"
    rec = BacktestRun(
        id=run_id,
        date=d,
        name=name.strip(),
        kind=k,
        status=st,
        period=period.strip(),
        trades=int(trades),
        win_rate=round(float(win_rate), 4),
        avg_r=round(float(avg_r), 3) if avg_r is not None else None,
        expectancy=round(float(expectancy), 4) if expectancy is not None else None,
        max_dd=round(float(max_dd), 4) if max_dd is not None else None,
        vs_benchmark=round(float(vs_benchmark), 4) if vs_benchmark is not None else None,
        engine=engine.strip() or "custom",
        notes=notes.strip(),
    )
    row = asdict(rec)
    append_jsonl(backtest_log_path(vault), [row])
    return row
