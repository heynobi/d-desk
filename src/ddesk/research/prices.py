"""Open EOD price engine (Yahoo Finance public JSON + local CSV/cache fallback).

100% Python stdlib (`urllib.request`). Respects `market.ticker_suffix` and
`market.price_provider` from `desk.toml`, plus per-symbol `ticker_override`
from `Auditor/book/instruments.json`.

Row schema: `[date, close, adjclose]` (or `[date, close, adjclose, volume]` when available).
"""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ..common import VaultPaths, get_tz, read_json, today_tz, write_json
from ..config import DeskConfig
from ..ledger.actions import Instrument

START_EPOCH = 1483228800  # 2017-01-01


def resolve_ticker(
    symbol: str,
    cfg: DeskConfig,
    instruments: dict[str, Instrument] | None = None,
) -> str:
    """Resolve a vault symbol to its market data ticker."""
    s = symbol.strip()
    if instruments and s.upper() in instruments:
        override = instruments[s.upper()].ticker_override
        if override:
            return override
    # Pass through indices, futures, FX, crypto, or already-suffixed symbols
    if s.startswith("^") or "=" in s or "." in s or "-" in s:
        return s
    return f"{s}{cfg.market.ticker_suffix}"


def _cache_filename(ticker: str) -> str:
    return (
        ticker.replace("^", "_")
        .replace("=", "_")
        .replace("/", "_")
        .replace(":", "_")
        + ".json"
    )


def _fetch_yahoo(ticker: str, tz_name: str, tries: int = 3) -> dict | None:
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(ticker)}?period1={START_EPOCH}&period2={int(time.time())}&interval=1d"
    )
    tz = get_tz(tz_name)
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (d-desk)"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            res = payload["chart"]["result"][0]
            timestamps = res.get("timestamp") or []
            ind = res.get("indicators") or {}
            quote = (ind.get("quote") or [{}])[0]
            closes = quote.get("close") or []
            vols = quote.get("volume") or [None] * len(closes)
            adj = (ind.get("adjclose") or [{}])[0].get("adjclose") or closes
            rows: list[list] = []
            for ts, c, a, v in zip(timestamps, closes, adj, vols):
                if c is None or a is None:
                    continue
                d = dt.datetime.fromtimestamp(ts, tz=tz).date().isoformat()
                row = [d, round(float(c), 4), round(float(a), 4)]
                if v is not None:
                    row.append(int(v))
                rows.append(row)
            if rows:
                return {"symbol": ticker, "fetched": today_tz(tz_name), "rows": rows}
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            pass
        if attempt + 1 < tries:
            time.sleep(1.0 + attempt)
    return None


def _load_local_csv(vault: VaultPaths, symbol: str) -> list[list]:
    """Optional user-supplied CSV in `Researcher/prices/<SYMBOL>.csv` (`date,close[,adjclose,volume]`)."""
    csv_path = vault.researcher / "prices" / f"{symbol}.csv"
    if not csv_path.is_file():
        return []
    rows: list[list] = []
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        for raw in csv.DictReader(fh):
            norm = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            d = norm.get("date", "")[:10]
            if not d or not norm.get("close"):
                continue
            try:
                c = float(norm["close"])
                a = float(norm.get("adjclose") or c)
            except ValueError:
                continue
            row = [d, round(c, 4), round(a, 4)]
            if norm.get("volume"):
                try:
                    row.append(int(float(norm["volume"])))
                except ValueError:
                    pass
            rows.append(row)
    rows.sort(key=lambda r: r[0])
    return rows


def get_price_history(
    vault: VaultPaths,
    cfg: DeskConfig,
    symbol: str,
    *,
    instruments: dict[str, Instrument] | None = None,
    refresh: bool = True,
) -> list[list]:
    """Return `[[date, close, adjclose(, volume)], ...]` sorted oldest-first."""
    ticker = resolve_ticker(symbol, cfg, instruments)
    cache_path = vault.prices_dir / _cache_filename(ticker)
    cached = read_json(cache_path, None)
    today = today_tz(cfg.vault.timezone)

    # Fallback to unsuffixed cache name (useful for demo vaults or custom pre-populated caches)
    if cached is None and ticker != symbol:
        alt = vault.prices_dir / _cache_filename(symbol)
        cached = read_json(alt, None)

    if cfg.market.price_provider == "csv":
        local_rows = _load_local_csv(vault, symbol)
        if local_rows:
            return local_rows
        return (cached or {}).get("rows", [])

    if cached and (not refresh or cached.get("fetched") == today):
        return cached.get("rows", [])

    if refresh:
        fresh = _fetch_yahoo(ticker, cfg.vault.timezone)
        if fresh:
            write_json(cache_path, fresh)
            return fresh["rows"]

    local_rows = _load_local_csv(vault, symbol)
    if local_rows:
        return local_rows
    return (cached or {}).get("rows", [])


def close_on_or_before(rows: list[list], date: str, use_adj: bool = False) -> float | None:
    """Return close (or adjclose) on the latest trading day <= `date`."""
    if not rows:
        return None
    dates = [r[0] for r in rows]
    idx = bisect.bisect_right(dates, date) - 1
    if idx < 0:
        return None
    col = 2 if (use_adj and len(rows[idx]) > 2) else 1
    return float(rows[idx][col])


def latest_close(rows: list[list]) -> tuple[str | None, float | None]:
    if not rows:
        return None, None
    return str(rows[-1][0]), float(rows[-1][1])
