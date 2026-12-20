"""Shared application state — initialized at startup."""

from __future__ import annotations

import logging
import os

from backend.store.user_store import UserStore
from backend.store.portfolio_store import PortfolioStore
from portfolio_agent.knowledge_store import InMemoryPortfolioKnowledgeStore

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.user_store: UserStore | None = None
        self.portfolio_store: PortfolioStore | None = None
        self.chat_store = None        # ChatStore or PostgresChatStore
        self.portfolio_agent = None   # PortfolioAgent instance
        self.company_agent = None     # CompanyAgent instance (for direct routing)
        self.price_fetcher = None     # GetCurrentPrice instance
        self.knowledge_store = None   # Reusable portfolio research context

    def initialize(self) -> None:
        database_url = os.getenv("DATABASE_URL", "").strip()
        if database_url:
            from backend.store.postgres_user_store import PostgresUserStore

            self.user_store = PostgresUserStore(database_url)
            from backend.store.postgres_chat_store import PostgresChatStore
            self.chat_store = PostgresChatStore(database_url)
            from backend.store.postgres_portfolio_store import PostgresPortfolioStore
            self.portfolio_store = PostgresPortfolioStore(database_url)
            from backend.store.postgres_portfolio_knowledge_store import PostgresPortfolioKnowledgeStore
            self.knowledge_store = PostgresPortfolioKnowledgeStore(database_url)
            logger.info("Using PostgreSQL user, chat, portfolio + knowledge stores")
        else:
            self.user_store = UserStore()
            from backend.store.chat_store import ChatStore
            self.chat_store = ChatStore()
            self.knowledge_store = InMemoryPortfolioKnowledgeStore()
            logger.warning("DATABASE_URL is not set; user and chat data will not persist after restart")
        if self.portfolio_store is None:
            self.portfolio_store = PortfolioStore()

        api_key = os.getenv("OPENAI_API_KEY")

        # Initialize Portfolio Agent (pure orchestration)
        try:
            from portfolio_agent.agent import PortfolioAgent
            self.portfolio_agent = PortfolioAgent(
                api_key=api_key, knowledge_store=self.knowledge_store,
            )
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
            from tools.shared.implementations.yahoo_pricing import YahooPriceFetcher
            self.price_fetcher = YahooPriceFetcher()
            logger.info("Using Yahoo Finance price fetcher")
        except Exception as e:
            logger.warning("Price fetcher unavailable: %s", e)

    def get_user_api_key(self, user_id: str) -> str | None:
        """Return the user's decrypted OpenAI key, or None if not set."""
        if not self.user_store:
            return None
        encrypted = self.user_store.get_api_key(user_id)
        if not encrypted:
            return None
        from backend.auth.secrets import decrypt_secret
        return decrypt_secret(encrypted)

    def shutdown(self) -> None:
        """Close database resources created at application startup."""
        for store in (self.user_store, self.chat_store, self.portfolio_store, self.knowledge_store):
            if store and hasattr(store, "close"):
                store.close()


app_state = AppState()
