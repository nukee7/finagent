"""Mutual Fund Agent orchestrator.

Pipeline (mirrors the Company Agent's shape, kept lean for the first phase):
  1. Validate request.
  2. Resolve fund identity + latest NAV (AMFI).      [tool]
  3. Build a bounded fund overview + sourced claims.  [deterministic]
  4. Optionally delegate a named underlying holding to the Company Agent.
  5. Assemble a FundResearchResponse with explicit limitations.

Holdings composition is a declared gap: AMFI's free feed gives NAV, not a
portfolio breakdown, so we return `partial` and say so rather than inventing it.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date, datetime

from shared.domain.claims import Claim
from shared.domain.enums import ClaimStatus, ClaimType, WorkProductStatus

from mutual_fund_agent.contracts import (
    FundIdentitySection,
    FundResearchRequest,
    FundResearchResponse,
    HoldingsSection,
    NavSection,
)
from mutual_fund_agent.tools import AmfiNavTool

logger = logging.getLogger(__name__)


def _uid() -> str:
    return uuid.uuid4().hex[:12]


class MutualFundAgent:
    """Fund research specialist. Stateless across requests."""

    def __init__(self, nav_tool: AmfiNavTool | None = None) -> None:
        self._nav = nav_tool or AmfiNavTool()

    async def research(
        self, request: FundResearchRequest, api_key: str | None = None
    ) -> FundResearchResponse:
        start = time.time()
        trace: list[str] = []

        def log(msg: str) -> None:
            trace.append(msg)
            logger.info("MutualFundAgent: %s", msg)

        errors = request.validate()
        if errors:
            return FundResearchResponse(
                request_id=request.request_id,
                status=WorkProductStatus.BLOCKED,
                summary=f"Request validation failed: {'; '.join(errors)}",
                open_questions=errors,
            )

        claims: list[Claim] = []
        limitations: list[str] = []

        # --- Step 2: identity + NAV ---
        log(f"Resolving fund '{request.fund_candidate}' via AMFI")
        result = await self._nav.resolve_and_nav(request.fund_candidate)

        if result.get("error"):
            return FundResearchResponse(
                request_id=request.request_id,
                status=WorkProductStatus.BLOCKED,
                summary=result["error"],
                limitations=[result["error"]],
                trace_refs=trace,
                processing_time_seconds=round(time.time() - start, 3),
            )

        match = result.get("match")
        if not match:
            identity = FundIdentitySection(
                confidence="unresolved",
                unresolved_ambiguity=f"No AMFI scheme matched '{request.fund_candidate}'",
            )
            return FundResearchResponse(
                request_id=request.request_id,
                status=WorkProductStatus.NEEDS_REVIEW,
                summary=f"Could not identify a fund matching '{request.fund_candidate}'.",
                identity=identity,
                limitations=["Fund identity unresolved"],
                trace_refs=trace,
                processing_time_seconds=round(time.time() - start, 3),
            )

        confidence = result.get("confidence", "low")
        identity = FundIdentitySection(
            scheme_name=match["scheme_name"],
            scheme_code=match["scheme_code"],
            amc=match.get("amc"),
            category=self._infer_category(match["scheme_name"]),
            confidence=confidence,
            candidates_considered=result.get("candidates", []),
            unresolved_ambiguity=(
                f"Multiple schemes matched; showing best guess '{match['scheme_name']}'"
                if confidence == "low" else None
            ),
        )
        log(f"Resolved to {identity.scheme_name} ({identity.scheme_code}), confidence={confidence}")

        nav_val: float | None
        try:
            nav_val = float(match["nav"])
        except (TypeError, ValueError):
            nav_val = None
            limitations.append("NAV value could not be parsed from AMFI feed")

        nav = NavSection(nav=nav_val, nav_date=match.get("nav_date"), source="AMFI NAVAll")

        if nav_val is not None:
            claims.append(Claim(
                claim_id=f"claim_{_uid()}",
                claim_type=ClaimType.SOURCED_FACT,
                statement=f"NAV of {identity.scheme_name} was ₹{nav_val} as of {nav.nav_date}",
                scope=identity.scheme_name or request.fund_candidate,
                time_period=nav.nav_date,
                status=ClaimStatus.SUPPORTED,
                attribution="AMFI NAVAll daily file",
            ))

        # --- Step 3: overview + declared gaps ---
        holdings = HoldingsSection(
            available=False,
            notes="AMFI's free feed provides NAV only; portfolio holdings are not available.",
        )
        limitations.append(
            "Holdings composition, sector/geography mix, overlap and look-through "
            "exposure are not available from the current (NAV-only) data source."
        )
        if confidence == "low":
            limitations.append(identity.unresolved_ambiguity or "Fund identity is low-confidence")

        overview = (
            f"{identity.scheme_name} is a scheme managed by "
            f"{identity.amc or 'an undisclosed AMC'}"
            + (f", categorised here as {identity.category}" if identity.category else "")
            + ". This brief is NAV-based; holdings analysis is unavailable."
        )

        # --- Step 4: optional underlying delegation ---
        underlying_research: list[dict] = []
        if request.underlying_issuer:
            log(f"Delegating underlying holding '{request.underlying_issuer}' to Company Agent")
            underlying_research.append(
                await self._research_underlying(request, api_key=api_key)
            )

        status = WorkProductStatus.PARTIAL
        summary = (
            f"NAV-based brief for {identity.scheme_name}: ₹{nav_val} as of {nav.nav_date}. "
            "Holdings and composition are not yet available."
        )

        return FundResearchResponse(
            request_id=request.request_id,
            status=status,
            summary=summary,
            identity=identity,
            nav=nav,
            holdings=holdings,
            fund_overview=overview,
            claims=claims,
            underlying_research=underlying_research,
            limitations=limitations,
            trace_refs=trace,
            created_at=datetime.now(),
            processing_time_seconds=round(time.time() - start, 3),
        )

    async def _research_underlying(self, request: FundResearchRequest, api_key: str | None = None) -> dict:
        """Delegate a named underlying holding to the Company Agent.

        Passes fund_underlying context per the responsibility contract; never
        asks the Company Agent for a fund or portfolio conclusion.
        """
        try:
            from company_agent.agent import CompanyAgent
            from company_agent.api.dependencies import _create_default_registry
            from company_agent.contracts.request import (
                AuthorizedSources,
                CompanyResearchRequest,
            )
            from shared.domain.enums import InvocationContext, ResearchDepth

            agent = CompanyAgent(tools=_create_default_registry(api_key=api_key))
            year = date.today().year
            creq = CompanyResearchRequest(
                request_id=f"{request.request_id}-underlying",
                invocation_context=InvocationContext.FUND_UNDERLYING,
                research_question=request.research_question,
                issuer_candidate=request.underlying_issuer or "",
                security_candidate=request.underlying_security,
                exchange_hint="BSE",
                requested_as_of=request.requested_as_of,
                period_scope=f"FY{year - 1}-FY{year}",
                authorized_sources=AuthorizedSources(),
                caller_context=f"Mutual Fund Agent look-through for {request.fund_candidate}",
                research_depth=ResearchDepth.STANDARD,
                market_cap_policy_version="v1.0",
                fund_holding_date=request.requested_as_of,
                fund_identifier=request.fund_candidate,
            )
            resp = await agent.research(creq)
            return {
                "issuer": request.underlying_issuer,
                "status": resp.status.value,
                "summary": resp.summary,
                "claims_count": len(resp.claims),
            }
        except Exception as e:
            logger.error("Underlying delegation failed: %s", e)
            return {
                "issuer": request.underlying_issuer,
                "status": "error",
                "summary": f"Underlying research failed: {e}",
            }

    @staticmethod
    def _infer_category(name: str) -> str | None:
        """Best-effort category from the scheme name. Labelled as inference upstream."""
        n = name.lower()
        for key, label in (
            ("liquid", "Liquid"), ("overnight", "Overnight"),
            ("gilt", "Gilt"), ("debt", "Debt"), ("bond", "Debt"),
            ("elss", "ELSS"), ("index", "Index"), ("nifty", "Index"), ("sensex", "Index"),
            ("small cap", "Small Cap"), ("smallcap", "Small Cap"),
            ("mid cap", "Mid Cap"), ("midcap", "Mid Cap"),
            ("large cap", "Large Cap"), ("largecap", "Large Cap"),
            ("flexi", "Flexi Cap"), ("multi cap", "Multi Cap"),
            ("hybrid", "Hybrid"), ("balanced", "Hybrid"),
            ("equity", "Equity"),
        ):
            if key in n:
                return label
        return None
