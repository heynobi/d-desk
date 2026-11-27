"""Research layer (Goal: Signals) — drivers, open price data, price state, source sync, and money-blind universe."""
from __future__ import annotations

from .drivers import Driver, load_drivers
from .price_state import PriceState, compute_price_state, render_price_state_markdown
from .prices import close_on_or_before, get_price_history, latest_close, resolve_ticker
from .signal_test import test_signals_forward
from .sources import SourceConfig, ingest_sources, load_sources, parse_feed_xml
from .universe import build_universe

__all__ = [
    "Driver",
    "PriceState",
    "SourceConfig",
    "build_universe",
    "close_on_or_before",
    "compute_price_state",
    "get_price_history",
    "ingest_sources",
    "latest_close",
    "load_drivers",
    "load_sources",
    "parse_feed_xml",
    "render_price_state_markdown",
    "resolve_ticker",
    "test_signals_forward",
]
