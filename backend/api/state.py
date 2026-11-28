"""Shared application state — initialized at startup."""

from __future__ import annotations

import logging
import os

from backend.store.user_store import UserStore
from backend.store.portfolio_store import PortfolioStore

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.user_store: UserStore | None = None
        self.portfolio_store: PortfolioStore | None = None
        self.portfolio_agent = None   # PortfolioAgent instance
        self.company_agent = None     # CompanyAgent instance (for direct routing)
        self.router = None            # QueryRouter instance
        self.price_fetcher = None     # GetCurrentPrice instance

    def initialize(self) -> None:
        self.user_store = UserStore()
        self.portfolio_store = PortfolioStore()

        api_key = os.getenv("OPENAI_API_KEY")

        # Initialize router
        try:
            from backend.router.query_router import QueryRouter
            self.router = QueryRouter(api_key=api_key)
            logger.info("Query router initialized")
        except Exception as e:
            logger.error("Failed to initialize router: %s", e)

        # Initialize Portfolio Agent (pure orchestration)
        try:
            from portfolio_agent.agent import PortfolioAgent
            self.portfolio_agent = PortfolioAgent(api_key=api_key)
            logger.info("Portfolio Agent initialized")
        except Exception as e:
            logger.error("Failed to initialize Portfolio Agent: %s", e)

        # Initialize Company Agent (for direct company research)
        try:
            from company_agent.agent import CompanyAgent
            from company_agent.api.dependencies import _create_default_registry
            tools = _create_default_registry()
            self.company_agent = CompanyAgent(tools=tools)
            logger.info("Company Agent initialized")
        except Exception as e:
            logger.error("Failed to initialize Company Agent: %s", e)

        # Initialize price fetcher
        try:
            from shared.tools.implementations.yahoo_pricing import YahooPriceFetcher
            self.price_fetcher = YahooPriceFetcher()
            logger.info("Using Yahoo Finance price fetcher")
        except Exception as e:
            logger.warning("Price fetcher unavailable: %s", e)


app_state = AppState()
