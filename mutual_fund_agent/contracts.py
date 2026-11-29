"""Typed request/response contracts for the Mutual Fund Agent.

Reuses the shared envelope concepts (status, claims) so the Portfolio Agent
can consume fund work products the same way it consumes company ones.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from shared.domain.claims import Claim
from shared.domain.enums import InvocationContext, ResearchDepth, WorkProductStatus


@dataclass
class FundResearchRequest:
    request_id: str
    research_question: str
    fund_candidate: str                       # fund name or scheme code
    requested_as_of: date
    caller_context: str
    research_depth: ResearchDepth = ResearchDepth.STANDARD
    invocation_context: InvocationContext = InvocationContext.STANDALONE_RESEARCH
    share_class: str | None = None
    # Optional underlying holding to pass down to the Company Agent.
    underlying_issuer: str | None = None
    underlying_security: str | None = None

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.request_id:
            errors.append("request_id is required")
        if not self.research_question.strip():
            errors.append("research_question must be a non-empty question")
        if not self.fund_candidate.strip():
            errors.append("fund_candidate is required")
        if not self.caller_context.strip():
            errors.append("caller_context is required")
        return errors


@dataclass
class FundIdentitySection:
    scheme_name: str | None = None
    scheme_code: str | None = None
    amc: str | None = None
    category: str | None = None
    confidence: str = "unresolved"
    candidates_considered: list[str] = field(default_factory=list)
    unresolved_ambiguity: str | None = None


@dataclass
class NavSection:
    nav: float | None = None
    nav_date: str | None = None
    currency: str = "INR"
    source: str | None = None


@dataclass
class HoldingsSection:
    available: bool = False
    disclosure_date: str | None = None
    holdings: list[dict] = field(default_factory=list)
    notes: str | None = None


@dataclass
class FundResearchResponse:
    request_id: str
    agent: str = "mutual_fund_agent"
    agent_version: str = "0.1.0"
    status: WorkProductStatus = WorkProductStatus.COMPLETE
    summary: str = ""
    identity: FundIdentitySection | None = None
    nav: NavSection | None = None
    holdings: HoldingsSection | None = None
    fund_overview: str | None = None
    claims: list[Claim] = field(default_factory=list)
    underlying_research: list[dict] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    trace_refs: list[str] = field(default_factory=list)
    created_at: datetime | None = None
    processing_time_seconds: float | None = None
