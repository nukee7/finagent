"""Portfolio exposure calculations — deterministic, no network.

look_through_exposure
    Combine direct stock positions with each fund's disclosed holdings
    (fund value x holding weight) into the investor's real exposure per
    company and per sector, with the direct and indirect parts kept apart.

fund_overlap
    How much two funds own in common: sum over shared holdings of
    min(weight in A, weight in B). 0% = nothing shared, 100% = identical.

overlap_matrix
    fund_overlap for every pair of funds.

Holdings are matched by ISIN when both sides have one, else by a normalised
name ("Reliance Industries Ltd." == "RELIANCE INDUSTRIES LIMITED").
Name matching can miss or merge issuers; results report which key was used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import combinations

from tools.mutual_fund_agent.holdings import FundHolding, HoldingsDisclosure

_SUFFIXES = re.compile(
    r"\b(limited|ltd|pvt|private|plc|inc|corp|corporation|company|co)\b\.?", re.IGNORECASE
)


def normalise_name(name: str) -> str:
    n = _SUFFIXES.sub(" ", name.lower())
    n = re.sub(r"[^a-z0-9& ]+", " ", n)
    return " ".join(n.split())


def holding_key(isin: str | None, name: str) -> str:
    return f"isin:{isin.strip().upper()}" if isin and isin.strip() else f"name:{normalise_name(name)}"


@dataclass
class DirectPosition:
    """A stock held directly, valued in INR."""

    name: str
    value: float
    isin: str | None = None
    ticker: str | None = None
    sector: str | None = None


@dataclass
class FundPosition:
    """A fund held by the investor, valued in INR, with its latest disclosure (if any)."""

    name: str
    value: float
    disclosure: HoldingsDisclosure | None = None


@dataclass
class _Line:
    name: str
    sector: str | None = None
    direct_value: float = 0.0
    indirect_value: float = 0.0
    via: dict[str, float] = field(default_factory=dict)   # fund name -> INR


def look_through_exposure(
    direct: list[DirectPosition],
    funds: list[FundPosition],
    top_n: int = 25,
) -> dict:
    """Real exposure per company and sector across direct stocks and funds.

    Fund value not covered by disclosed equity holdings (cash, debt, unlisted,
    or funds without a disclosure) is reported as `not_looked_through`, never
    spread over companies.
    """
    lines: dict[str, _Line] = {}
    not_through: dict[str, float] = {}
    by_asset_class: dict[str, float] = {}
    disclosure_dates: dict[str, str] = {}

    total = sum(max(p.value, 0) for p in direct) + sum(max(f.value, 0) for f in funds)
    if total <= 0:
        return {"total_value": 0.0, "companies": [], "sectors": {}, "note": "Portfolio value is zero"}

    for p in direct:
        line = lines.setdefault(holding_key(p.isin, p.name), _Line(name=p.name, sector=p.sector))
        line.direct_value += p.value
        line.sector = line.sector or p.sector
        by_asset_class["equity"] = by_asset_class.get("equity", 0.0) + p.value

    for f in funds:
        if not f.disclosure or not f.disclosure.holdings:
            not_through[f.name] = not_through.get(f.name, 0.0) + f.value
            continue
        disclosure_dates[f.name] = str(f.disclosure.as_of)
        covered = 0.0
        for h in f.disclosure.holdings:
            v = f.value * h.weight_pct / 100
            ac = (h.asset_class or "other").lower()
            by_asset_class[ac] = by_asset_class.get(ac, 0.0) + v
            covered += v
            if ac != "equity":
                continue
            line = lines.setdefault(holding_key(h.isin, h.name), _Line(name=h.name, sector=h.sector))
            line.indirect_value += v
            line.sector = line.sector or h.sector
            line.via[f.name] = line.via.get(f.name, 0.0) + v
        rest = f.value - covered
        if rest > 0.005 * f.value:
            not_through[f.name] = not_through.get(f.name, 0.0) + rest
            by_asset_class["unclassified"] = by_asset_class.get("unclassified", 0.0) + rest

    companies = []
    for key, ln in lines.items():
        value = ln.direct_value + ln.indirect_value
        companies.append({
            "name": ln.name,
            "match_key": key.split(":", 1)[0],          # "isin" or "name"
            "sector": ln.sector,
            "value": round(value, 2),
            "pct_of_portfolio": round(value / total * 100, 2),
            "direct_value": round(ln.direct_value, 2),
            "indirect_value": round(ln.indirect_value, 2),
            "via_funds": {k: round(v, 2) for k, v in sorted(ln.via.items(), key=lambda x: -x[1])},
        })
    companies.sort(key=lambda c: -c["value"])

    sectors: dict[str, float] = {}
    for c in companies:
        s = c["sector"] or "Unknown"
        sectors[s] = sectors.get(s, 0.0) + c["value"]

    nt_total = sum(not_through.values())
    return {
        "total_value": round(total, 2),
        "companies": companies[:top_n],
        "company_count": len(companies),
        "sectors": {s: round(v / total * 100, 2) for s, v in sorted(sectors.items(), key=lambda x: -x[1])},
        "asset_classes": {a: round(v / total * 100, 2) for a, v in sorted(by_asset_class.items(), key=lambda x: -x[1])},
        "not_looked_through": {
            "value": round(nt_total, 2),
            "pct_of_portfolio": round(nt_total / total * 100, 2),
            "by_fund": {k: round(v, 2) for k, v in not_through.items()},
        },
        "disclosure_dates": disclosure_dates,
        "caveats": [
            "Fund holdings are as of each disclosure date, not today.",
            "Sector names come from each source and may use different taxonomies.",
        ],
    }


def _weights(holdings: list[FundHolding]) -> dict[str, tuple[str, float]]:
    out: dict[str, tuple[str, float]] = {}
    for h in holdings:
        k = holding_key(h.isin, h.name)
        name, w = out.get(k, (h.name, 0.0))
        out[k] = (name, w + h.weight_pct)
    return out


def fund_overlap(a: HoldingsDisclosure, b: HoldingsDisclosure, top_n: int = 10) -> dict:
    """Weight overlap between two funds (sum of min weights over common holdings)."""
    wa, wb = _weights(a.holdings), _weights(b.holdings)
    common = []
    for k in wa.keys() & wb.keys():
        name, x = wa[k]
        _, y = wb[k]
        common.append({"name": name, "weight_a": round(x, 2), "weight_b": round(y, 2),
                       "overlap": round(min(x, y), 2), "match_key": k.split(":", 1)[0]})
    common.sort(key=lambda c: -c["overlap"])
    return {
        "fund_a": a.scheme_name or a.scheme_code,
        "fund_b": b.scheme_name or b.scheme_code,
        "overlap_pct": round(sum(c["overlap"] for c in common), 2),
        "common_count": len(common),
        "count_a": len(wa), "count_b": len(wb),
        "top_common": common[:top_n],
        "as_of": {"a": str(a.as_of), "b": str(b.as_of)},
    }


def overlap_matrix(disclosures: list[HoldingsDisclosure]) -> list[dict]:
    """fund_overlap for every pair, highest overlap first."""
    pairs = [fund_overlap(x, y, top_n=5) for x, y in combinations(disclosures, 2)]
    return sorted(pairs, key=lambda p: -p["overlap_pct"])
