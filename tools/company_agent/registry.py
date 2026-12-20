"""Tool registry — holds all tool implementations for a run."""

from __future__ import annotations

from dataclasses import dataclass

# Shared tools
from tools.shared.identity import ResolveIssuerSecurity
from tools.shared.market_cap import GetMarketCapClassification
from tools.shared.claims import FindSourceConflicts, ValidateClaims

# Agent-specific tools
from tools.company_agent.base import (
    ExtractEvidence,
    GetValuationContext,
    RetrieveSourceRecord,
    SearchPrimarySources,
    SearchSecondarySources,
)
from tools.company_agent.llm.base import LLMProvider


@dataclass
class ToolRegistry:
    """Container for all tool implementations needed by the Company Agent.

    Note: search_secondary_sources implements BOTH SearchSecondarySources
    and GetValuationContext. Step 3A uses search(), Step 6 uses get_valuation().
    Single Yahoo Finance call, cached.
    """

    # Shared tools
    resolve_issuer_security: ResolveIssuerSecurity
    get_market_cap_classification: GetMarketCapClassification
    find_source_conflicts: FindSourceConflicts
    validate_claims: ValidateClaims

    # Agent-specific tools
    search_primary_sources: SearchPrimarySources
    retrieve_source_record: RetrieveSourceRecord
    extract_evidence: ExtractEvidence
    search_secondary_sources: SearchSecondarySources
    llm: LLMProvider

    @property
    def get_valuation_context(self) -> GetValuationContext:
        """Valuation context is provided by the secondary source aggregator."""
        return self.search_secondary_sources  # type: ignore[return-value]
