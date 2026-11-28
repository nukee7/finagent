"""Hybrid query router — rule-based first, LLM fallback for ambiguous queries.

Routes user queries to the correct agent:
  - "portfolio" → Portfolio Agent (portfolio questions, exposure, allocation)
  - "company"   → Company Agent directly (pure company research)
  - "mutual_fund" → Mutual Fund Agent (fund analysis — future)

Step 1: Rule-based keyword matching + portfolio context → high/low confidence
Step 2: If low confidence → one cheap LLM call to classify

Most queries (~70%) are obvious and route instantly. The LLM only fires
for edge cases.
"""

from __future__ import annotations

import json
import logging
import os
import re

logger = logging.getLogger(__name__)


# --- Route result ---

class RouteDecision:
    def __init__(self, agent: str, confidence: str, reason: str):
        self.agent = agent          # "portfolio", "company", "mutual_fund"
        self.confidence = confidence  # "high", "medium", "low"
        self.reason = reason         # Why this route was chosen


# --- Keywords ---

PORTFOLIO_KEYWORDS = [
    "my portfolio", "my holdings", "my positions", "my stocks",
    "my exposure", "my allocation", "i own", "i hold", "i have",
    "my investment", "my returns", "my p&l", "my pnl", "my profit",
    "my loss", "am i", "do i have", "how much do i",
    "top holdings", "concentrated", "diversified",
    "portfolio overview", "portfolio summary",
]

FUND_KEYWORDS = [
    "mutual fund", "mf ", " mf", "nav ", " nav",
    "sip", "amc", "scheme", "folio",
    "fund house", "fund manager", "expense ratio",
    "nfo", "elss", "index fund", "debt fund", "equity fund",
]

COMPANY_SIGNAL_WORDS = [
    "revenue", "profit", "earnings", "quarterly results",
    "annual report", "balance sheet", "cash flow",
    "management", "board", "dividend",
    "competitor", "market share", "business model",
    "bull case", "bear case", "thesis", "risk factors",
    "valuation", "pe ratio", "p/e",
]

# Common Indian company names/tickers for quick detection
KNOWN_COMPANIES = [
    "reliance", "tcs", "infosys", "infy", "hdfc", "icici",
    "sbi", "wipro", "hcl", "bharti", "airtel", "itc",
    "kotak", "axis", "bajaj", "maruti", "tata", "adani",
    "asian paints", "sun pharma", "ultratech", "nestle",
    "hindustan unilever", "hul", "titan", "l&t", "larsen",
    "ntpc", "power grid", "ongc", "coal india",
]


# --- Rule-based router ---

def _rule_based_route(question: str, portfolio_tickers: list[str]) -> RouteDecision:
    """Try to route using keywords and portfolio context.

    Returns a RouteDecision with confidence level.
    """
    q = question.lower().strip()

    # Check for portfolio keywords — strong signal
    for kw in PORTFOLIO_KEYWORDS:
        if kw in q:
            return RouteDecision("portfolio", "high", f"Matched portfolio keyword: '{kw}'")

    # Check for fund keywords — strong signal
    for kw in FUND_KEYWORDS:
        if kw in q:
            return RouteDecision("mutual_fund", "high", f"Matched fund keyword: '{kw}'")

    # Check if a specific company is mentioned
    mentioned_company = None
    for company in KNOWN_COMPANIES:
        if company in q:
            mentioned_company = company
            break

    # Also check if any portfolio ticker is mentioned
    mentioned_portfolio_ticker = None
    for ticker in portfolio_tickers:
        if ticker.lower() in q:
            mentioned_portfolio_ticker = ticker
            break

    # Company mentioned + company-specific question words → company research
    has_company_signal = any(w in q for w in COMPANY_SIGNAL_WORDS)

    if mentioned_company and has_company_signal and not mentioned_portfolio_ticker:
        return RouteDecision("company", "high", f"Company '{mentioned_company}' + research signal words")

    # Company mentioned, in portfolio, no specific direction → ambiguous
    if mentioned_company and mentioned_portfolio_ticker:
        return RouteDecision("portfolio", "medium", f"'{mentioned_company}' is in portfolio — could be either")

    # Company mentioned, NOT in portfolio → company research
    if mentioned_company and not mentioned_portfolio_ticker and portfolio_tickers:
        return RouteDecision("company", "medium", f"'{mentioned_company}' not in portfolio")

    # Company mentioned, no portfolio exists → company research
    if mentioned_company and not portfolio_tickers:
        return RouteDecision("company", "high", f"Company '{mentioned_company}', no portfolio")

    # Pure company signal words without "my" → company
    if has_company_signal and not any(w in q for w in ["my ", "i "]):
        return RouteDecision("company", "medium", "Company research signals, no portfolio reference")

    # If user has portfolio and question is vague → probably portfolio
    if portfolio_tickers and len(q.split()) <= 5:
        return RouteDecision("portfolio", "low", "Short query with portfolio — ambiguous")

    # Default → low confidence, needs LLM
    return RouteDecision("portfolio", "low", "No clear signals — defaulting to portfolio")


# --- LLM classifier ---

async def _llm_classify(question: str, has_portfolio: bool, api_key: str | None) -> RouteDecision:
    """Use a cheap LLM call to classify the query."""
    if not api_key:
        # No LLM available — default to portfolio if they have one, else company
        if has_portfolio:
            return RouteDecision("portfolio", "medium", "No LLM, defaulting to portfolio (user has portfolio)")
        return RouteDecision("company", "medium", "No LLM, defaulting to company (no portfolio)")

    try:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=api_key)

        model = os.getenv("LLM_MODEL_LIGHT", "gpt-3.5-turbo")

        response = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Classify this user question into exactly one category. "
                        "Respond with ONLY valid JSON: {\"route\": \"portfolio\" or \"company\" or \"mutual_fund\", \"reason\": \"one sentence why\"}\n\n"
                        "portfolio = about the user's holdings, allocation, exposure, returns, concentration\n"
                        "company = about a specific company's business, financials, risks, thesis\n"
                        "mutual_fund = about a specific fund's NAV, holdings, strategy, comparison"
                    ),
                },
                {"role": "user", "content": question},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=50,
        )

        content = response.choices[0].message.content or "{}"
        data = json.loads(content)
        route = data.get("route", "portfolio")
        reason = data.get("reason", "LLM classified")

        logger.info("LLM router: '%s' → %s (%s)", question[:50], route, reason)
        return RouteDecision(route, "high", f"LLM: {reason}")

    except Exception as e:
        logger.warning("LLM classification failed: %s", e)
        if has_portfolio:
            return RouteDecision("portfolio", "medium", f"LLM failed ({e}), defaulting to portfolio")
        return RouteDecision("company", "medium", f"LLM failed ({e}), defaulting to company")


# --- Hybrid router ---

class QueryRouter:
    """Hybrid query router — rules first, LLM for ambiguous cases.

    Usage:
        router = QueryRouter(api_key=os.getenv("OPENAI_API_KEY"))
        decision = await router.route("Tell me about Reliance", portfolio_tickers=["RELIANCE", "TCS"])
        # decision.agent = "portfolio" or "company" or "mutual_fund"
    """

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key

    async def route(
        self,
        question: str,
        portfolio_tickers: list[str] | None = None,
    ) -> RouteDecision:
        """Route a query to the right agent.

        Args:
            question: The user's natural language query.
            portfolio_tickers: List of tickers in the user's portfolio (for context).

        Returns:
            RouteDecision with agent, confidence, and reason.
        """
        tickers = portfolio_tickers or []

        # Step 1: Try rules
        decision = _rule_based_route(question, tickers)
        logger.info(
            "Rule router: '%s' → %s (confidence=%s, reason=%s)",
            question[:50], decision.agent, decision.confidence, decision.reason,
        )

        # Step 2: If confident, return immediately
        if decision.confidence == "high":
            return decision

        # Step 3: Ambiguous — ask LLM
        logger.info("Low confidence — calling LLM classifier")
        llm_decision = await _llm_classify(
            question=question,
            has_portfolio=bool(tickers),
            api_key=self._api_key,
        )

        return llm_decision
