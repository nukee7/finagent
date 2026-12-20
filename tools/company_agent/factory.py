"""Builds the Company Agent's tool registry.

One place that wires real tool implementations, used by every caller:
the independent Company Agent (company_agent/api/dependencies.py), the
Portfolio Agent's delegated company workflow, and the Mutual Fund Agent's
underlying-holding delegation.

Real BSE India primary tools, Google News + Yahoo secondary tools and the
shared identity / market cap / conflict / claim tools need no API key.
The OpenAI LLM provider is used when an api_key is supplied (preferred) or
OPENAI_API_KEY is set; otherwise the stub LLM is used. Anything that fails
to initialise falls back to its stub.
"""

from __future__ import annotations

import logging
import os

from tools.company_agent.registry import ToolRegistry

logger = logging.getLogger(__name__)


def create_default_registry(api_key: str | None = None) -> ToolRegistry:
    """Create a ToolRegistry, auto-detecting available providers."""
    from test.company_agent.stubs import create_stub_registry

    registry = create_stub_registry()

    # Upgrade shared tools to real implementations (free, no API key)
    try:
        from tools.shared.implementations.bse_identity import BseIdentityResolver
        registry.resolve_issuer_security = BseIdentityResolver()
        logger.info("Using real BSE identity resolver")
    except Exception as e:
        logger.warning("Failed to init identity resolver: %s", e)

    try:
        from tools.shared.implementations.yahoo_market_cap import YahooMarketCapClassifier
        registry.get_market_cap_classification = YahooMarketCapClassifier()
        logger.info("Using real Yahoo Finance market cap classifier")
    except Exception as e:
        logger.warning("Failed to init market cap classifier: %s", e)

    try:
        from tools.shared.implementations.conflict_detector import RealConflictDetector
        registry.find_source_conflicts = RealConflictDetector()
        logger.info("Using real conflict detector")
    except Exception as e:
        logger.warning("Failed to init conflict detector: %s", e)

    try:
        from tools.shared.implementations.claim_validator import RealClaimValidator
        registry.validate_claims = RealClaimValidator()
        logger.info("Using real claim validator")
    except Exception as e:
        logger.warning("Failed to init claim validator: %s", e)

    # Real primary tools — BSE India (free, no API key)
    try:
        from tools.company_agent.primary.text_store import FilingTextStore
        from tools.company_agent.primary.search import PrimarySearchSources
        from tools.company_agent.primary.retrieve import PrimaryRetrieveSource
        from tools.company_agent.primary.extract import PrimaryExtractEvidence

        text_store = FilingTextStore()
        registry.search_primary_sources = PrimarySearchSources()
        registry.retrieve_source_record = PrimaryRetrieveSource(text_store=text_store)
        registry.extract_evidence = PrimaryExtractEvidence(text_store=text_store)
        logger.info("Using real BSE India primary tools for search, retrieval, and extraction")
    except Exception as e:
        logger.warning("Failed to initialize primary tools, using stubs: %s", e)

    # Real secondary reporting + valuation tool (free, no API key).
    # SecondarySourceAggregator implements BOTH search() and get_valuation().
    try:
        from tools.company_agent.secondary.aggregator import SecondarySourceAggregator
        registry.search_secondary_sources = SecondarySourceAggregator()
        logger.info("Using real secondary tool (Google News India + Yahoo Finance)")
    except Exception as e:
        logger.warning("Failed to initialize secondary reporting tool, using stubs: %s", e)

    # Real OpenAI LLM if a key is available (per-user key wins).
    api_key = api_key or os.getenv("OPENAI_API_KEY", "")
    if api_key:
        try:
            from tools.company_agent.llm.openai_provider import OpenAILLMProvider
            registry.llm = OpenAILLMProvider(api_key=api_key)
            logger.info(
                "Using OpenAI LLM provider (light=%s, heavy=%s)",
                os.getenv("LLM_MODEL_LIGHT", "gpt-3.5-turbo"),
                os.getenv("LLM_MODEL_HEAVY", "gpt-3.5-turbo"),
            )
        except Exception as e:
            logger.warning("Failed to initialize OpenAI provider, using stubs: %s", e)
    else:
        logger.info("No OPENAI_API_KEY set — using stub LLM provider")

    return registry
