"""Tool-only research delegation owned by the Portfolio Agent."""

from __future__ import annotations

import logging
from datetime import date

logger = logging.getLogger(__name__)


class AgentDelegator:
    """Collects company and fund knowledge; it never delegates planning."""

    def __init__(self) -> None:
        self._company_tools: dict[str, object] = {}    # keyed by api_key
        self._nav_tool = None

    def _get_company_tools(self, api_key: str | None = None):
        """Company Agent tool registry, built once per distinct api_key."""
        cache_key = api_key or ""
        if cache_key not in self._company_tools:
            from tools.company_agent.factory import create_default_registry
            self._company_tools[cache_key] = create_default_registry(api_key=api_key)
        return self._company_tools[cache_key]

    async def collect_company_research(
        self,
        holding,
        question: str,
        period_scope: str,
        as_of_date: date | None = None,
        api_key: str | None = None,
    ) -> dict:
        """Collect sourced company research for the portfolio knowledge base."""
        from portfolio_agent.workflow.delegated_company import DelegatedCompanyWorkflow

        logger.info("Delegating company research collection: %s (%s)", holding.name, holding.ticker)
        try:
            workflow = DelegatedCompanyWorkflow(
                tools=self._get_company_tools(api_key), api_key=api_key,
            )
            return await workflow.run(
                holding=holding, question=question,
                period_scope=period_scope, as_of_date=as_of_date,
            )
        except Exception as e:
            logger.error("Company research collection failed for %s: %s", holding.ticker, e)
            return {
                "ticker": holding.ticker,
                "name": holding.name,
                "status": "error",
                "summary": f"Company research collection failed: {e}",
            }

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
        """Compatibility path for standalone company chat only.

        The portfolio pipeline never calls this method; it uses
        :meth:`collect_company_research`, which is tool-only.
        """
        try:
            from company_agent.agent import CompanyAgent
            from company_agent.contracts.request import AuthorizedSources, CompanyResearchRequest
            from shared.domain.enums import InvocationContext, ResearchDepth

            agent = CompanyAgent(tools=self._get_company_tools(api_key))
            response = await agent.research(CompanyResearchRequest(
                request_id=f"standalone-company-{ticker}",
                invocation_context=InvocationContext(invocation_context),
                research_question=question,
                issuer_candidate=name,
                security_candidate=ticker,
                exchange_hint="BSE",
                requested_as_of=as_of_date or date.today(),
                period_scope=period_scope,
                authorized_sources=AuthorizedSources(),
                caller_context="Standalone company chat",
                research_depth=ResearchDepth.STANDARD,
                market_cap_policy_version="v1.0",
            ))
            return {
                "ticker": ticker,
                "name": name,
                "status": response.status.value,
                "summary": response.summary,
                "claims_count": len(response.claims),
                "key_claims": [f"({claim.claim_type.value}) {claim.statement}" for claim in response.claims[:5]],
                "limitations": response.limitations.evidence_gaps if response.limitations else [],
            }
        except Exception as e:
            logger.error("Standalone company research failed for %s: %s", ticker, e)
            return {"ticker": ticker, "name": name, "status": "error", "summary": str(e)}

    def _get_nav_tool(self):
        """One shared AMFI tool so the NAV file is downloaded once per hour, not per query."""
        if self._nav_tool is None:
            from tools.mutual_fund_agent import AmfiNavTool
            self._nav_tool = AmfiNavTool()
        return self._nav_tool

    async def collect_fund_research(
        self,
        holding,
        question: str,
        api_key: str | None = None,
    ) -> dict:
        """Collect AMFI and position facts for the portfolio knowledge base."""
        from portfolio_agent.workflow.delegated_fund import DelegatedFundWorkflow

        logger.info("Delegating fund research collection: %s", holding.name)
        try:
            workflow = DelegatedFundWorkflow(nav_tool=self._get_nav_tool(), api_key=api_key)
            return await workflow.run(holding=holding, question=question)
        except Exception as e:
            logger.error("Fund research collection failed for %s: %s", holding.name, e)
            return {
                "kind": "fund",
                "ticker": holding.ticker,
                "fund_name": holding.name,
                "status": "error",
                "summary": f"Fund research collection failed: {e}",
            }

    async def analyze_fund(
        self,
        fund_name: str,
        question: str,
        as_of_date: date | None = None,
        underlying_issuer: str | None = None,
        underlying_security: str | None = None,
        api_key: str | None = None,
    ) -> dict:
        """Compatibility path for standalone mutual-fund chat only.

        The portfolio pipeline never calls this method; it uses
        :meth:`collect_fund_research`, which is tool-only.
        """
        try:
            from mutual_fund_agent.agent import MutualFundAgent
            from mutual_fund_agent.contracts import FundResearchRequest
            from shared.domain.enums import InvocationContext, ResearchDepth

            response = await MutualFundAgent().research(FundResearchRequest(
                request_id=f"standalone-fund-{fund_name[:20]}",
                research_question=question,
                fund_candidate=fund_name,
                requested_as_of=as_of_date or date.today(),
                caller_context="Standalone mutual-fund chat",
                research_depth=ResearchDepth.STANDARD,
                invocation_context=InvocationContext.FUND_UNDERLYING,
                underlying_issuer=underlying_issuer,
                underlying_security=underlying_security,
            ), api_key=api_key)
            return {
                "fund_name": fund_name,
                "status": response.status.value,
                "summary": response.summary,
                "claims_count": len(response.claims),
                "key_claims": [f"({claim.claim_type.value}) {claim.statement}" for claim in response.claims[:5]],
                "limitations": list(response.limitations),
            }
        except Exception as e:
            logger.error("Standalone fund analysis failed for %s: %s", fund_name, e)
            return {"fund_name": fund_name, "status": "error", "summary": str(e)}
