"""Fund holdings and fund facts — data model and source interfaces.

No implementations yet. Each AMC publishes its monthly portfolio in its own
Excel/PDF layout, so every AMC needs its own parser. A parser implements
`HoldingsSource` and returns a `HoldingsDisclosure`; everything downstream
(look-through, overlap, sector mix) only sees this model, so adding an AMC
never changes the calculations.

Fund facts (expense ratio, AUM, benchmark, managers, exit load) come from
factsheets or AMFI data; a source implements `FundFactsSource`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date


@dataclass
class FundHolding:
    """One line of a fund's disclosed portfolio."""

    name: str                          # issuer / instrument as disclosed
    weight_pct: float                  # % of the fund's net assets
    isin: str | None = None            # best key for matching across funds
    ticker: str | None = None          # if the parser can map it
    sector: str | None = None          # as disclosed (taxonomy differs by AMC)
    asset_class: str = "equity"        # equity | debt | cash | other
    market_value: float | None = None  # INR, if disclosed
    quantity: float | None = None


@dataclass
class HoldingsDisclosure:
    """A fund's portfolio as disclosed on a date."""

    scheme_code: str
    as_of: date
    holdings: list[FundHolding] = field(default_factory=list)
    scheme_name: str | None = None
    amc: str | None = None
    source: str = ""                   # e.g. "HDFC MF monthly portfolio, Nov 2026"
    source_url: str | None = None

    @property
    def disclosed_weight_pct(self) -> float:
        """Sum of disclosed weights; the rest is unlisted, cash or rounding."""
        return round(sum(h.weight_pct for h in self.holdings), 4)

    def age_days(self, today: date | None = None) -> int:
        return ((today or date.today()) - self.as_of).days


class HoldingsSource(ABC):
    """Return the latest disclosed holdings for a scheme (one implementation per AMC)."""

    @abstractmethod
    async def get_holdings(self, scheme_code: str, as_of: date | None = None) -> HoldingsDisclosure | None:
        ...


@dataclass
class FundFacts:
    scheme_code: str
    expense_ratio_pct: float | None = None
    aum_cr: float | None = None
    benchmark: str | None = None
    fund_managers: list[str] = field(default_factory=list)
    exit_load: str | None = None
    inception_date: date | None = None
    as_of: date | None = None
    source: str = ""


class FundFactsSource(ABC):
    @abstractmethod
    async def get_facts(self, scheme_code: str) -> FundFacts | None:
        ...
