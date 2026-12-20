"""Mutual Fund Agent tools.

    amfi_nav     AmfiNavTool: identity, plan/option, official category, latest NAV (AMFI)
    nav_history  MfApiNavHistory: full NAV history by scheme code (mfapi.in)
    benchmark    YahooIndexHistory: index history for benchmark comparison
    performance  returns, volatility, drawdown, benchmark stats, XIRR (pure functions)
    holdings     holdings and fund-facts data model + source interfaces (parsers later)

Portfolio-level look-through and overlap live in tools/shared/exposure.py.
"""

from tools.mutual_fund_agent.amfi_nav import AMFI_NAV_URL, AmfiNavTool, parse_nav_file
from tools.mutual_fund_agent.benchmark import (
    IndexHistory,
    IndexHistorySource,
    YahooIndexHistory,
    index_symbol_for,
)
from tools.mutual_fund_agent.holdings import (
    FundFacts,
    FundFactsSource,
    FundHolding,
    HoldingsDisclosure,
    HoldingsSource,
)
from tools.mutual_fund_agent.nav_history import (
    MfApiNavHistory,
    NavHistory,
    NavHistorySource,
    NavPoint,
)
from tools.mutual_fund_agent.performance import (
    annualised_volatility,
    compare_to_benchmark,
    max_drawdown,
    performance_summary,
    trailing_returns,
    xirr,
)

__all__ = [
    "AMFI_NAV_URL", "AmfiNavTool", "parse_nav_file",
    "MfApiNavHistory", "NavHistory", "NavHistorySource", "NavPoint",
    "IndexHistory", "IndexHistorySource", "YahooIndexHistory", "index_symbol_for",
    "FundFacts", "FundFactsSource", "FundHolding", "HoldingsDisclosure", "HoldingsSource",
    "annualised_volatility", "compare_to_benchmark", "max_drawdown",
    "performance_summary", "trailing_returns", "xirr",
]
