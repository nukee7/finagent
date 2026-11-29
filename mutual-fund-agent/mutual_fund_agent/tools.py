"""Tools for the Mutual Fund Agent.

AmfiNavTool
    Resolves a fund by name/scheme code and returns its latest NAV using
    AMFI's free daily NAV file. No API key required.

    AMFI publishes the full NAV list as a ';'-delimited text file:
        https://www.amfiindia.com/spages/NAVAll.txt

    Format per data line:
        Scheme Code;ISIN Div Payout;ISIN Reinvest;Scheme Name;NAV;Date
    AMC names appear on their own line above their schemes.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

AMFI_NAV_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"


class AmfiNavTool:
    """Fund identity + latest NAV from AMFI's daily file (cached in-process)."""

    def __init__(self, cache_ttl_seconds: int = 3600) -> None:
        self._cache_ttl = cache_ttl_seconds
        self._rows: list[dict] = []
        self._loaded_at: float = 0.0

    async def _load(self) -> list[dict]:
        if self._rows and (time.time() - self._loaded_at) < self._cache_ttl:
            return self._rows

        import httpx

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(AMFI_NAV_URL)
            resp.raise_for_status()
            text = resp.text

        rows: list[dict] = []
        current_amc = None
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(";")
            # Data rows have >=6 ';'-fields with a numeric scheme code.
            # Scheme names can themselves contain ';', so parse from both ends:
            # [0]=code, [1]=ISIN, [2]=ISIN, ...name..., [-2]=NAV, [-1]=date.
            if len(parts) >= 6 and parts[0].strip().isdigit():
                name = ";".join(p.strip() for p in parts[3:-2]).strip()
                rows.append({
                    "scheme_code": parts[0].strip(),
                    "scheme_name": name,
                    "nav": parts[-2].strip(),
                    "nav_date": parts[-1].strip(),
                    "amc": current_amc,
                })
            elif len(parts) == 1 and "Mutual Fund" in line:
                current_amc = line

        self._rows = rows
        self._loaded_at = time.time()
        logger.info("Loaded %d AMFI scheme rows", len(rows))
        return rows

    async def resolve_and_nav(self, fund_candidate: str) -> dict:
        """Return {identity, nav, candidates} for the best scheme match.

        Matching is deliberately simple and transparent:
        - exact scheme code, else
        - case-insensitive substring match on scheme name.
        Ambiguity (many matches) is reported, never silently resolved.
        """
        try:
            rows = await self._load()
        except Exception as e:
            return {"error": f"AMFI NAV source unavailable: {e}"}

        needle = fund_candidate.strip().lower()

        if needle.isdigit():
            exact = [r for r in rows if r["scheme_code"] == needle]
            if exact:
                return {"match": exact[0], "candidates": [], "confidence": "high"}

        exact_name = [r for r in rows if r["scheme_name"].lower() == needle]
        if exact_name:
            return {"match": exact_name[0], "candidates": [], "confidence": "high"}

        # Substring match, then fall back to all-token match (word order independent).
        matches = [r for r in rows if needle in r["scheme_name"].lower()]
        if not matches:
            tokens = [t for t in needle.split() if t]
            matches = [
                r for r in rows
                if all(t in r["scheme_name"].lower() for t in tokens)
            ]
        if not matches:
            return {"match": None, "candidates": [], "confidence": "unresolved"}

        if len(matches) == 1:
            return {"match": matches[0], "candidates": [], "confidence": "high"}

        return {
            "match": matches[0],
            "candidates": [r["scheme_name"] for r in matches[:8]],
            "confidence": "low",
        }
