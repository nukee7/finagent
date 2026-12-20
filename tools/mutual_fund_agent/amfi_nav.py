"""AMFI NAV tool for the Mutual Fund Agent.

AmfiNavTool
    Resolves a fund by name/scheme code and returns its latest NAV using
    AMFI's free daily NAV file. No API key required.

    https://portal.amfiindia.com/spages/NAVAll.txt

    Current layout (a header line names the columns):
        Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;
        Scheme Name;Plan;Option;Net Asset Value;Date
    Older layout (no Plan/Option columns) is still read.

    Between the data rows there are single-text lines:
        Open Ended Schemes(Debt Scheme - Banking and PSU Fund)   -> category
        Axis Mutual Fund                                          -> AMC
    Both apply to the scheme rows that follow them.
"""

from __future__ import annotations

import logging
import re
import time

logger = logging.getLogger(__name__)

AMFI_NAV_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"

# "Open Ended Schemes(Debt Scheme - Banking and PSU Fund)"
_CATEGORY_RE = re.compile(r"^(?P<type>[^()]+?)\s*\((?P<category>.+)\)\s*$")


def _isin(value: str) -> str | None:
    value = value.strip()
    return None if value in ("", "-") else value


def parse_nav_file(text: str) -> list[dict]:
    """Parse AMFI's NAV text file into one dict per scheme row.

    Each row has: scheme_code, scheme_name (display: "name - plan - option"),
    base_name, plan, option, nav, nav_date, amc, category (official, from the
    category line above the row), scheme_type, isin_growth, isin_reinvest.
    """
    rows: list[dict] = []
    current_amc: str | None = None
    current_type: str | None = None
    current_category: str | None = None
    has_plan_option = False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(";")]

        if parts[0].lower().startswith("scheme code"):
            header = [h.lower() for h in parts]
            has_plan_option = "plan" in header and "option" in header
            continue

        if len(parts) >= 6 and parts[0].isdigit():
            # Names can contain ';', so read the fixed columns from both ends.
            if has_plan_option and len(parts) >= 8:
                base_name = ";".join(parts[3:-4]).strip()
                plan, option = parts[-4] or None, parts[-3] or None
            else:
                base_name = ";".join(parts[3:-2]).strip()
                plan = option = None
            display = " - ".join(x for x in (base_name, plan, option) if x)
            rows.append({
                "scheme_code": parts[0],
                "scheme_name": display,
                "base_name": base_name,
                "plan": plan,
                "option": option,
                "nav": parts[-2],
                "nav_date": parts[-1],
                "amc": current_amc,
                "category": current_category,
                "scheme_type": current_type,
                "isin_growth": _isin(parts[1]),
                "isin_reinvest": _isin(parts[2]),
            })
        elif len(parts) == 1:
            if "Mutual Fund" in line:
                current_amc = line
            else:
                m = _CATEGORY_RE.match(line)
                if m and "scheme" in m.group("type").lower():
                    current_type = m.group("type").strip()
                    current_category = m.group("category").strip()

    return rows


def _narrow(matches: list[dict], needle: str) -> list[dict]:
    """Use plan/option words in the query ("direct", "growth", ...) to cut down matches.

    Only narrows when it leaves at least one match, so a wrong hint never hides a fund.
    """
    words = set(re.findall(r"[a-z]+", needle))
    out = matches
    if "direct" in words and "regular" not in words:
        out = [r for r in out if "direct" in (r.get("plan") or "").lower()] or out
    elif "regular" in words and "direct" not in words:
        out = [r for r in out if "regular" in (r.get("plan") or "").lower()] or out
    if "growth" in words and not words & {"idcw", "dividend"}:
        out = [r for r in out if "growth" in (r.get("option") or "").lower()] or out
    elif words & {"idcw", "dividend"} and "growth" not in words:
        out = [
            r for r in out
            if any(k in (r.get("option") or "").lower() for k in ("idcw", "dividend"))
        ] or out
    return out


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

        self._rows = parse_nav_file(text)
        self._loaded_at = time.time()
        logger.info("Loaded %d AMFI scheme rows", len(self._rows))
        return self._rows

    async def resolve_and_nav(self, fund_candidate: str) -> dict:
        """Return {match, candidates, confidence} for the best scheme match.

        Matching is deliberately simple and transparent:
        - exact scheme code, else
        - exact scheme name, else
        - case-insensitive substring, else all-words match (order independent),
        then plan/option words in the query ("direct", "growth") narrow the result.
        Ambiguity (many matches) is reported with scheme codes, never silently resolved.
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
        if len(exact_name) == 1:
            return {"match": exact_name[0], "candidates": [], "confidence": "high"}

        matches = exact_name or [r for r in rows if needle in r["scheme_name"].lower()]
        if not matches:
            tokens = [t for t in needle.split() if t]
            matches = [
                r for r in rows
                if tokens and all(t in r["scheme_name"].lower() for t in tokens)
            ]
        if not matches:
            return {"match": None, "candidates": [], "confidence": "unresolved"}

        matches = _narrow(matches, needle)

        if len(matches) == 1:
            return {"match": matches[0], "candidates": [], "confidence": "high"}

        return {
            "match": matches[0],
            "candidates": [f"{r['scheme_name']} ({r['scheme_code']})" for r in matches[:8]],
            "confidence": "low",
        }
