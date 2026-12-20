"""Benchmark index history for comparing a fund.

IndexHistorySource
    Interface: return daily closes for an index symbol.

YahooIndexHistory
    Uses yfinance (already a project dependency). yfinance is synchronous, so the
    download runs in a worker thread to keep the event loop free.

Notes:
- Yahoo serves price indices. Most Indian fund benchmarks are TRI (total return),
  so comparisons against these series overstate a fund's excess return.
- Only a few well-known symbols are mapped below. Add others after checking the
  symbol on Yahoo Finance; never guess one.
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from tools.mutual_fund_agent.nav_history import NavPoint

logger = logging.getLogger(__name__)

KNOWN_INDEX_SYMBOLS: dict[str, str] = {
    "nifty 50": "^NSEI",
    "sensex": "^BSESN",
    "nifty bank": "^NSEBANK",
}


def index_symbol_for(benchmark_name: str | None) -> str | None:
    """Map a benchmark name to a known Yahoo symbol, or None if not mapped."""
    if not benchmark_name:
        return None
    n = benchmark_name.lower().replace("tri", "").replace("total return", "")
    n = " ".join(n.replace("index", "").split())
    return KNOWN_INDEX_SYMBOLS.get(n)


@dataclass
class IndexHistory:
    symbol: str
    points: list[NavPoint] = field(default_factory=list)   # oldest first
    source: str = ""
    is_total_return: bool = False
    fetched_at: datetime | None = None
    error: str | None = None


class IndexHistorySource(ABC):
    @abstractmethod
    async def get_history(self, symbol: str, period: str = "10y") -> IndexHistory:
        ...


class YahooIndexHistory(IndexHistorySource):
    """Daily index closes from Yahoo Finance, cached in-process."""

    def __init__(self, cache_ttl_seconds: int = 6 * 3600) -> None:
        self._ttl = cache_ttl_seconds
        self._cache: dict[tuple[str, str], tuple[float, IndexHistory]] = {}

    async def get_history(self, symbol: str, period: str = "10y") -> IndexHistory:
        key = (symbol, period)
        cached = self._cache.get(key)
        if cached and (time.time() - cached[0]) < self._ttl:
            return cached[1]

        try:
            points = await asyncio.to_thread(self._download, symbol, period)
        except Exception as e:
            logger.warning("Index history unavailable for %s: %s", symbol, e)
            return IndexHistory(symbol=symbol, source="Yahoo Finance", error=f"Index history unavailable: {e}")

        if not points:
            return IndexHistory(symbol=symbol, source="Yahoo Finance", error=f"No index data for {symbol}")

        hist = IndexHistory(symbol=symbol, points=points, source="Yahoo Finance (price index)",
                            fetched_at=datetime.now())
        self._cache[key] = (time.time(), hist)
        return hist

    @staticmethod
    def _download(symbol: str, period: str) -> list[NavPoint]:
        import yfinance as yf

        df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
        points: list[NavPoint] = []
        for ts, close in df["Close"].items():
            try:
                value = float(close)
            except (TypeError, ValueError):
                continue
            if value > 0:
                points.append(NavPoint(ts.date(), value))
        points.sort(key=lambda p: p.date)
        return points
