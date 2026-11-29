"""Delegation to specialist agents.

Calls the Company Agent directly (same process import) for company research.
Mutual Fund Agent delegation is stubbed — returns "not yet available".
"""

from __future__ import annotations

import logging
from datetime import date

logger = logging.getLogger(__name__)


class AgentDelegator:
    """Delegates research to Company Agent (and later Mutual Fund Agent)."""

    def __init__(self) -> None:
        self._company_agents: dict[str, object] = {}   # keyed by api_key
        self._fund_agent = None

    async def _get_company_agent(self, api_key: str | None = None):
        """Lazy-load a Company Agent, one per distinct api_key (incl. None)."""
        cache_key = api_key or ""
        if cache_key not in self._company_agents:
            from company_agent.agent import CompanyAgent
            from company_agent.api.dependencies import _create_default_registry
            tools = _create_default_registry(api_key=api_key)
            self._company_agents[cache_key] = CompanyAgent(tools=tools)
        return self._company_agents[cache_key]

    async def research_company(
        self,
        ticker: str,
        name: str,
        question: str,
        period_scope: str = "FY2023-FY2024",
        as_of_date: date | None = None,
        invocation_context: str = "direct_position",
        api_key: str | None = None,
    ) -> dict:
        """Delegate company research to the Company Agent.

        Returns a simplified dict with key findings, not the full work product.
        """
        logger.info("Delegating company research: %s (%s)", name, ticker)

        try:
            from company_agent.contracts.request import (
                AuthorizedSources,
                CompanyResearchRequest,
            )
            from shared.domain.enums import InvocationContext, ResearchDepth

            agent = await self._get_company_agent(api_key)

            request = CompanyResearchRequest(
                request_id=f"portfolio-delegate-{ticker}",
                invocation_context=InvocationContext(invocation_context),
                research_question=question,
                issuer_candidate=name,
                security_candidate=ticker,
                exchange_hint="BSE",
                requested_as_of=as_of_date or date.today(),
                period_scope=period_scope,
                authorized_sources=AuthorizedSources(),
                caller_context=f"Portfolio Agent delegation for direct holding: {ticker}",
                research_depth=ResearchDepth.STANDARD,
                market_cap_policy_version="v1.0",
            )

            response = await agent.research(request)

            # Extract key info for the Portfolio Agent
            result = {
                "ticker": ticker,
                "name": name,
                "status": response.status.value,
                "summary": response.summary,
                "claims_count": len(response.claims),
            }

            if response.company_overview:
                result["business_description"] = response.company_overview.business_description
                result["revenue_drivers"] = response.company_overview.revenue_drivers
                result["competitive_position"] = response.company_overview.competitive_position

            if response.thesis:
                result["hypothesis"] = response.thesis.hypothesis
                result["bull_case"] = response.thesis.bull_case
                result["bear_case"] = response.thesis.bear_case
                result["risks"] = response.thesis.risks
                result["catalysts"] = response.thesis.catalysts

            if response.market_cap_classification:
                mc = response.market_cap_classification
                result["market_cap"] = mc.classification.value
                result["market_cap_value"] = mc.market_cap_value

            if response.limitations:
                result["limitations"] = response.limitations.evidence_gaps

            # Key claims as text
            result["key_claims"] = [
                f"({c.claim_type.value}) {c.statement}"
                for c in response.claims[:5]
            ]

            logger.info(
                "Company research complete: %s → %s, %d claims",
                ticker, response.status.value, len(response.claims),
            )

            return result

        except Exception as e:
            logger.error("Company research delegation failed for %s: %s", ticker, e)
            return {
                "ticker": ticker,
                "name": name,
                "status": "error",
                "summary": f"Research delegation failed: {e}",
            }

    async def _get_fund_agent(self):
        """Lazy-load the Mutual Fund Agent to avoid import cost at startup."""
        if self._fund_agent is None:
            from mutual_fund_agent.agent import MutualFundAgent
            self._fund_agent = MutualFundAgent()
        return self._fund_agent

    async def analyze_fund(
        self,
        fund_name: str,
        question: str,
        as_of_date: date | None = None,
        underlying_issuer: str | None = None,
        underlying_security: str | None = None,
        api_key: str | None = None,
    ) -> dict:
        """Delegate fund analysis to the Mutual Fund Agent.

        Returns a simplified dict for the Portfolio Agent, not the full work product.
        """
        logger.info("Delegating fund analysis: %s", fund_name)
        try:
            from mutual_fund_agent.contracts import FundResearchRequest
            from shared.domain.enums import InvocationContext, ResearchDepth

            agent = await self._get_fund_agent()
            request = FundResearchRequest(
                request_id=f"portfolio-fund-{fund_name[:20]}",
                research_question=question,
                fund_candidate=fund_name,
                requested_as_of=as_of_date or date.today(),
                caller_context=f"Portfolio Agent delegation for fund holding: {fund_name}",
                research_depth=ResearchDepth.STANDARD,
                invocation_context=InvocationContext.FUND_UNDERLYING,
                underlying_issuer=underlying_issuer,
                underlying_security=underlying_security,
            )
            resp = await agent.research(request, api_key=api_key)

            result = {
                "fund_name": fund_name,
                "status": resp.status.value,
                "summary": resp.summary,
                "claims_count": len(resp.claims),
                "limitations": list(resp.limitations),
            }
            if resp.identity:
                result["scheme_name"] = resp.identity.scheme_name
                result["amc"] = resp.identity.amc
                result["category"] = resp.identity.category
            if resp.nav:
                result["nav"] = resp.nav.nav
                result["nav_date"] = resp.nav.nav_date
            if resp.underlying_research:
                result["underlying_research"] = resp.underlying_research
            result["key_claims"] = [
                f"({c.claim_type.value}) {c.statement}" for c in resp.claims[:5]
            ]
            return result
        except Exception as e:
            logger.error("Fund analysis delegation failed for %s: %s", fund_name, e)
            return {
                "fund_name": fund_name,
                "status": "error",
                "summary": f"Fund analysis delegation failed: {e}",
            }
