"""Portfolio Agent — pure research orchestrator.

Takes a question + portfolio, returns a structured answer.
No HTTP, no auth, no storage. Just research.

Usage:
    agent = PortfolioAgent(api_key="sk-...")
    result = await agent.query(question="What are my top holdings?", portfolio=portfolio)
"""

from __future__ import annotations

import logging

from portfolio_agent.orchestration.llm import PortfolioLLM
from portfolio_agent.orchestration.delegator import AgentDelegator
from portfolio_agent.workflow.pipeline import run_portfolio_query

logger = logging.getLogger(__name__)


class PortfolioAgent:
    """Portfolio research orchestrator.

    Responsibilities:
    - Understand user questions about their portfolio
    - Run deterministic calculations (allocation, concentration)
    - Delegate company research to the Company Agent
    - Synthesize everything into a clear answer

    NOT responsible for:
    - HTTP/API serving
    - Authentication
    - Portfolio storage/CRUD
    - Price fetching (receives prices already on the portfolio)
    """

    def __init__(self, api_key: str | None = None, knowledge_store=None) -> None:
        self._llm = PortfolioLLM(api_key=api_key)
        self._delegator = AgentDelegator()
        self._knowledge_store = knowledge_store

        logger.info(
            "PortfolioAgent initialized (LLM available: %s)",
            self._llm.is_available,
        )

    @property
    def llm_available(self) -> bool:
        return self._llm.is_available

    async def query(
        self,
        question: str,
        portfolio,
        price_fetcher=None,
        api_key: str | None = None,
    ) -> dict:
        """Run a portfolio research query.

        Args:
            question: Natural language question from the user.
            portfolio: Portfolio object with positions (from backend store).
            price_fetcher: Optional — auto-refreshes prices before analysis.

        Returns:
            Dict with: answer, key_findings, calculations, research,
            risks_and_limitations, follow_up_questions, trace, etc.
        """
        logger.info(
            "PortfolioAgent.query: question='%s', positions=%d",
            question[:80],
            getattr(portfolio, 'position_count', 0),
        )

        # A per-user key (when supplied) overrides the agent's default LLM.
        llm = PortfolioLLM(api_key=api_key) if api_key else self._llm

        result = await run_portfolio_query(
            question=question,
            portfolio=portfolio,
            llm=llm,
            delegator=self._delegator,
            price_fetcher=price_fetcher,
            api_key=api_key,
            knowledge_store=self._knowledge_store,
        )

        logger.info(
            "PortfolioAgent.query complete: intent=%s, time=%.2fs",
            result.get("intent", "unknown"),
            result.get("processing_time_seconds", 0),
        )

        return result
