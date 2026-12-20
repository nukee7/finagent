"""Fund performance and risk calculations — deterministic, no network.

Inputs are NAV (or index) points as `NavPoint(date, value)` lists, oldest first.
Outputs are plain dicts so agents can turn them into numbered facts.

Functions:
  trailing_returns      1M/3M/6M absolute, 1Y/3Y/5Y/10Y CAGR, since-start CAGR
  annualised_volatility standard deviation of daily log returns x sqrt(252)
  max_drawdown          worst peak-to-trough fall, with dates and recovery date
  compare_to_benchmark  fund vs index for the same periods, plus beta and correlation
  xirr                  money-weighted return for dated cash flows (needs purchase dates)
  performance_summary   all of the above in one call

Caveats the caller must surface:
- NAV returns are only total returns for Growth options. IDCW NAVs drop at each
  payout, so their NAV returns understate what the investor earned.
- Index series from Yahoo are price indices; fund benchmarks are usually TRI
  (dividends reinvested), so "excess return" against a price index is overstated.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date

from tools.mutual_fund_agent.nav_history import NavPoint

TRADING_DAYS = 252

# Label -> months back from the latest date
PERIODS: dict[str, int] = {
    "1M": 1, "3M": 3, "6M": 6,
    "1Y": 12, "3Y": 36, "5Y": 60, "10Y": 120,
}


def _months_back(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + (d.month - 1) - months, 12)
    m += 1
    # clamp the day to the target month's length
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


def _value_on_or_before(points: list[NavPoint], d: date) -> NavPoint | None:
    """Last point dated on or before d (NAVs are not published on holidays)."""
    dates = [p.date for p in points]
    i = bisect_right(dates, d)
    return points[i - 1] if i > 0 else None


def _period_return(start: NavPoint, end: NavPoint, annualise: bool) -> float | None:
    if start.nav <= 0 or end.date <= start.date:
        return None
    growth = end.nav / start.nav
    if not annualise:
        return (growth - 1) * 100
    years = (end.date - start.date).days / 365.25
    return (growth ** (1 / years) - 1) * 100 if years > 0 else None


def trailing_returns(points: list[NavPoint], as_of: date | None = None) -> dict:
    """Trailing returns in %. Periods under 1 year are absolute; 1 year and over are CAGR.

    A period is None when the history does not reach back far enough.
    """
    if len(points) < 2:
        return {"as_of": None, "returns": {}, "note": "Not enough NAV history"}
    end = _value_on_or_before(points, as_of) if as_of else points[-1]
    if end is None:
        return {"as_of": None, "returns": {}, "note": "No NAV on or before the as-of date"}

    first = points[0]
    out: dict[str, dict | None] = {}
    for label, months in PERIODS.items():
        target = _months_back(end.date, months)
        if target < first.date:
            out[label] = None
            continue
        start = _value_on_or_before(points, target)
        r = _period_return(start, end, annualise=months >= 12) if start else None
        out[label] = None if r is None else {
            "pct": round(r, 2),
            "kind": "cagr" if months >= 12 else "absolute",
            "start_date": str(start.date), "start_nav": start.nav,
        }

    since = _period_return(first, end, annualise=(end.date - first.date).days >= 365)
    out["since_start"] = None if since is None else {
        "pct": round(since, 2),
        "kind": "cagr" if (end.date - first.date).days >= 365 else "absolute",
        "start_date": str(first.date), "start_nav": first.nav,
    }
    return {"as_of": str(end.date), "end_nav": end.nav, "returns": out}


def _window(points: list[NavPoint], years: float | None, end: NavPoint | None = None) -> list[NavPoint]:
    end = end or (points[-1] if points else None)
    if not points or end is None:
        return []
    if years is None:
        return [p for p in points if p.date <= end.date]
    start = _months_back(end.date, int(round(years * 12)))
    return [p for p in points if start <= p.date <= end.date]


def _log_returns(points: list[NavPoint]) -> list[float]:
    return [
        math.log(b.nav / a.nav)
        for a, b in zip(points, points[1:])
        if a.nav > 0 and b.nav > 0
    ]


def annualised_volatility(points: list[NavPoint], years: float = 3, min_points: int = 60) -> dict:
    """Annualised volatility (%) of daily log returns over the last `years`."""
    window = _window(points, years)
    rets = _log_returns(window)
    if len(rets) < min_points:
        return {"pct": None, "window_years": years, "observations": len(rets),
                "note": f"Needs at least {min_points} daily returns"}
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return {
        "pct": round(math.sqrt(var) * math.sqrt(TRADING_DAYS) * 100, 2),
        "window_years": years,
        "observations": len(rets),
        "from": str(window[0].date), "to": str(window[-1].date),
    }


def max_drawdown(points: list[NavPoint], years: float | None = None) -> dict:
    """Worst peak-to-trough fall (%) and whether/when the NAV recovered to the old peak."""
    window = _window(points, years)
    if len(window) < 2:
        return {"pct": None, "note": "Not enough NAV history"}

    peak = window[0]
    worst = 0.0
    worst_peak = worst_trough = window[0]
    for p in window[1:]:
        if p.nav > peak.nav:
            peak = p
        dd = (p.nav / peak.nav - 1) * 100
        if dd < worst:
            worst, worst_peak, worst_trough = dd, peak, p

    recovered = next(
        (p for p in window if p.date > worst_trough.date and p.nav >= worst_peak.nav), None
    )
    return {
        "pct": round(worst, 2),
        "peak_date": str(worst_peak.date), "peak_nav": worst_peak.nav,
        "trough_date": str(worst_trough.date), "trough_nav": worst_trough.nav,
        "recovered_on": str(recovered.date) if recovered else None,
        "window_years": years,
    }


def _aligned_returns(a: list[NavPoint], b: list[NavPoint]) -> tuple[list[float], list[float]]:
    """Daily log returns of a and b on the dates both have."""
    bmap = {p.date: p.nav for p in b}
    common = [p for p in a if p.date in bmap]
    ra, rb = [], []
    for x, y in zip(common, common[1:]):
        bx, by = bmap[x.date], bmap[y.date]
        if x.nav > 0 and y.nav > 0 and bx > 0 and by > 0:
            ra.append(math.log(y.nav / x.nav))
            rb.append(math.log(by / bx))
    return ra, rb


def compare_to_benchmark(
    fund: list[NavPoint], benchmark: list[NavPoint], years: float = 3, min_points: int = 60,
) -> dict:
    """Fund vs benchmark: trailing returns side by side, excess return, beta, correlation."""
    fr = trailing_returns(fund)["returns"]
    end = fund[-1].date if fund else None
    br = trailing_returns(benchmark, as_of=end)["returns"] if end else {}

    periods: dict[str, dict | None] = {}
    for label in PERIODS:
        f, b = fr.get(label), br.get(label)
        periods[label] = None if not f or not b else {
            "fund_pct": f["pct"], "benchmark_pct": b["pct"],
            "excess_pct": round(f["pct"] - b["pct"], 2), "kind": f["kind"],
        }

    bench_end = _value_on_or_before(benchmark, end) if end else None
    ra, rb = _aligned_returns(_window(fund, years), _window(benchmark, years, end=bench_end))
    stats: dict = {"window_years": years, "observations": len(ra)}
    if len(ra) >= min_points:
        ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
        cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / (len(ra) - 1)
        va = sum((x - ma) ** 2 for x in ra) / (len(ra) - 1)
        vb = sum((y - mb) ** 2 for y in rb) / (len(rb) - 1)
        stats["beta"] = round(cov / vb, 2) if vb > 0 else None
        stats["correlation"] = round(cov / math.sqrt(va * vb), 2) if va > 0 and vb > 0 else None
        diff = [x - y for x, y in zip(ra, rb)]
        md = sum(diff) / len(diff)
        te = math.sqrt(sum((d - md) ** 2 for d in diff) / (len(diff) - 1))
        stats["tracking_error_pct"] = round(te * math.sqrt(TRADING_DAYS) * 100, 2)
    else:
        stats["note"] = f"Needs at least {min_points} common daily returns"

    return {"periods": periods, "stats": stats}


def xirr(cash_flows: list[tuple[date, float]], guess: float = 0.1) -> float | None:
    """Money-weighted annual return (%) for dated cash flows.

    Investments are negative, the current value (or redemptions) positive, e.g.
    [(2023-01-05, -10000), (2024-01-05, -10000), (today, 23500)].
    Returns None if the flows have no sign change or do not converge.
    """
    flows = sorted((d, float(a)) for d, a in cash_flows if a)
    if len(flows) < 2 or not (any(a < 0 for _, a in flows) and any(a > 0 for _, a in flows)):
        return None
    t0 = flows[0][0]
    yrs = [((d - t0).days / 365.25, a) for d, a in flows]

    def npv(r: float) -> float:
        return sum(a / (1 + r) ** t for t, a in yrs)

    def dnpv(r: float) -> float:
        return sum(-t * a / (1 + r) ** (t + 1) for t, a in yrs)

    r = guess
    for _ in range(100):
        f, df = npv(r), dnpv(r)
        if df == 0:
            break
        nr = r - f / df
        if nr <= -0.9999:
            break
        if abs(nr - r) < 1e-10:
            return round(nr * 100, 4)
        r = nr

    # Newton did not settle: bisection on a wide bracket.
    lo, hi = -0.9999, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-7:
            break
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return round((lo + hi) / 2 * 100, 4)


def performance_summary(
    points: list[NavPoint], benchmark: list[NavPoint] | None = None, option: str | None = None,
) -> dict:
    """Everything an agent needs for "how is this fund doing", in one dict."""
    caveats: list[str] = []
    opt = (option or "").lower()
    if any(k in opt for k in ("idcw", "dividend")):
        caveats.append("IDCW option: NAV falls at each payout, so NAV returns understate total returns.")
    if benchmark:
        caveats.append("Benchmark is a price index; if the fund's official benchmark is a TRI, "
                       "excess return here is overstated by roughly the index dividend yield.")
    out = {
        "trailing": trailing_returns(points),
        "volatility_3y": annualised_volatility(points, years=3),
        "max_drawdown_5y": max_drawdown(points, years=5),
        "max_drawdown_all": max_drawdown(points),
        "history": {
            "from": str(points[0].date) if points else None,
            "to": str(points[-1].date) if points else None,
            "points": len(points),
        },
        "caveats": caveats,
    }
    if benchmark:
        out["vs_benchmark"] = compare_to_benchmark(points, benchmark)
    return out
