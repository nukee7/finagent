"""NAV history for a mutual fund scheme.

NavHistorySource
    Interface: anything that can return a scheme's NAV history by AMFI scheme code.

MfApiNavHistory
    Reads https://api.mfapi.in/mf/{scheme_code}, a free, unofficial service built
    on AMFI data. It returns {"meta": {...}, "data": [{"date": "dd-mm-YYYY",
    "nav": "12.34"}, ...]} with the newest row first. No API key.

    Because it is third-party, failures are returned as `NavHistory.error`
    (never raised, never invented), so callers can say "history unavailable".
    An AMFI-based source can implement the same interface later.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime

logger = logging.getLogger(__name__)

MFAPI_URL = "https://api.mfapi.in/mf/{code}"


@dataclass
class NavPoint:
    date: date
    nav: float


@dataclass
class NavHistory:
    scheme_code: str
    points: list[NavPoint] = field(default_factory=list)   # oldest first
    scheme_name: str | None = None
    fund_house: str | None = None
    scheme_type: str | None = None
    scheme_category: str | None = None
    source: str = ""
    fetched_at: datetime | None = None
    error: str | None = None


class NavHistorySource(ABC):
    """Return the NAV history of one scheme."""

    @abstractmethod
    async def get_history(self, scheme_code: str) -> NavHistory:
        ...


def parse_mfapi_payload(scheme_code: str, payload: dict) -> NavHistory:
    """Turn an mfapi.in JSON payload into a NavHistory (oldest first, bad rows skipped)."""
    meta = payload.get("meta") or {}
    points: list[NavPoint] = []
    for row in payload.get("data") or []:
        try:
            d = datetime.strptime(str(row["date"]).strip(), "%d-%m-%Y").date()
            nav = float(row["nav"])
        except (KeyError, ValueError, TypeError):
            continue
        if nav > 0:
            points.append(NavPoint(d, nav))
    points.sort(key=lambda p: p.date)
    return NavHistory(
        scheme_code=scheme_code,
        points=points,
        scheme_name=meta.get("scheme_name"),
        fund_house=meta.get("fund_house"),
        scheme_type=meta.get("scheme_type"),
        scheme_category=meta.get("scheme_category"),
        source="mfapi.in (AMFI data)",
        fetched_at=datetime.now(),
    )


class MfApiNavHistory(NavHistorySource):
    """NAV history from mfapi.in, cached in-process."""

    def __init__(self, cache_ttl_seconds: int = 6 * 3600) -> None:
        self._ttl = cache_ttl_seconds
        self._cache: dict[str, tuple[float, NavHistory]] = {}

    async def get_history(self, scheme_code: str) -> NavHistory:
        code = str(scheme_code).strip()
        if not code.isdigit():
            return NavHistory(scheme_code=code, error="NAV history needs a numeric AMFI scheme code")

        cached = self._cache.get(code)
        if cached and (time.time() - cached[0]) < self._ttl:
            return cached[1]

        try:
            import httpx

            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                resp = await client.get(MFAPI_URL.format(code=code))
                resp.raise_for_status()
                payload = resp.json()
        except Exception as e:
            logger.warning("NAV history unavailable for %s: %s", code, e)
            return NavHistory(scheme_code=code, source="mfapi.in", error=f"NAV history unavailable: {e}")

        history = parse_mfapi_payload(code, payload if isinstance(payload, dict) else {})
        if not history.points:
            history.error = "NAV history source returned no usable NAV rows"
            return history

        self._cache[code] = (time.time(), history)
        logger.info("Loaded %d NAV points for scheme %s", len(history.points), code)
        return history
