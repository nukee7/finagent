"""Tool interfaces and registry for the Company Agent."""

# Shared tools (re-exported for convenience)
from tools.shared.identity import ResolveIssuerSecurity
from tools.shared.market_cap import GetMarketCapClassification
from tools.shared.claims import FindSourceConflicts, ValidateClaims

# Agent-specific tools
from tools.company_agent.base import (
    SearchPrimarySources,
    RetrieveSourceRecord,
    ExtractEvidence,
    GetValuationContext,
    SourceSearchResult,
)
from tools.company_agent.registry import ToolRegistry

__all__ = [
    "ResolveIssuerSecurity",
    "GetMarketCapClassification",
    "FindSourceConflicts",
    "ValidateClaims",
    "SearchPrimarySources",
    "RetrieveSourceRecord",
    "ExtractEvidence",
    "GetValuationContext",
    "SourceSearchResult",
    "ToolRegistry",
]
