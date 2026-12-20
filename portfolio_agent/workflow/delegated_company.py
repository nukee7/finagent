"""Delegated company research workflow — owned by the Portfolio Agent.

When the Portfolio Agent needs research on a held company, it gathers sourced
facts into the portfolio query's shared knowledge base. It reuses Company
Agent tools and deterministic retrieval steps, but it does not plan, infer, or
write a company-level answer. The Portfolio Agent is the sole planner and
interpreter for the complete portfolio context.

Steps:
  1. Identity resolution            (Company Agent tool step)
  2. Market cap classification      (Company Agent tool step)
  3. Plan                           (deterministic, no LLM)
  4. Retrieve primary sources       (Company Agent tool step)
  5. Secondary reporting            (Company Agent tool step)
  6. Extract evidence               (Company Agent tool step)
  7. Conflicts + valuation context  (tools)
  8. Return ranked, attributable evidence as a knowledge artifact
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date

from company_agent.contracts.request import AuthorizedSources, CompanyResearchRequest
from company_agent.workflow.context import WorkflowContext
from company_agent.workflow.steps import (
    Step1AMarketCapClassification,
    Step1IdentityResolution,
    Step2ResearchPlan,
    Step3ASecondaryReporting,
    Step3RetrieveEvidence,
    Step4ExtractEvidence,
)
from shared.domain.enums import (
    InvocationContext,
    MarketCapClassification,
    ResearchDepth,
    SourceTier,
    WorkProductStatus,
)

logger = logging.getLogger(__name__)

# Caps keep collected evidence compact for the portfolio brain.
MAX_EVIDENCE_TO_LLM = 12
MAX_EXCERPT_CHARS = 600

_PRIMARY_TIERS = (
    SourceTier.PRIMARY_FILING,
    SourceTier.PRIMARY_ISSUER,
    SourceTier.OFFICIAL_NOTICE,
)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "of", "in", "on", "for",
    "to", "and", "or", "my", "me", "i", "it", "its", "what", "how", "why", "does",
    "do", "should", "about", "tell", "with", "this", "that", "will", "can", "any",
}


@dataclass
class HoldingContext:
    """The user's position in this company, passed in by the Portfolio Agent."""

    ticker: str
    name: str
    quantity: float | None = None
    invested_value: float | None = None
    current_value: float | None = None
    pnl_pct: float | None = None
    weight_pct: float | None = None
    sector: str | None = None

    def as_text(self) -> str:
        parts = [f"{self.name} ({self.ticker})"]
        if self.weight_pct is not None:
            parts.append(f"{self.weight_pct:.1f}% of portfolio")
        if self.invested_value is not None:
            parts.append(f"invested ₹{self.invested_value:,.0f}")
        if self.current_value is not None:
            parts.append(f"current ₹{self.current_value:,.0f}")
        if self.pnl_pct is not None:
            parts.append(f"P&L {self.pnl_pct:+.1f}%")
        if self.sector:
            parts.append(f"sector {self.sector}")
        return ", ".join(parts)


def _keywords(question: str, issuer: str) -> str:
    """Question words minus stopwords and the company's own name."""
    name_words = {w.lower() for w in re.findall(r"\w+", issuer)}
    words = [
        w for w in re.findall(r"[A-Za-z0-9&]+", question)
        if w.lower() not in _STOPWORDS and w.lower() not in name_words and len(w) > 2
    ]
    return " ".join(words[:6])


def _search_queries(issuer: str, question: str) -> list[str]:
    """Templated news queries — replaces the Company Agent's LLM plan."""
    kw = _keywords(question, issuer)
    queries = [f"{issuer} {kw}".strip()] if kw else []
    queries += [f"{issuer} quarterly results outlook", f"{issuer} risks challenges"]
    return queries[:3]


def _rank_evidence(records) -> list:
    """Primary sources first, then secondary; keeps original order within a tier."""
    primary = [r for r in records if r.source.source_tier in _PRIMARY_TIERS]
    rest = [r for r in records if r.source.source_tier not in _PRIMARY_TIERS]
    return (primary + rest)[:MAX_EVIDENCE_TO_LLM]


class DelegatedCompanyWorkflow:
    """Tool-only company research collector for the Portfolio Agent."""

    def __init__(self, tools, api_key: str | None = None) -> None:
        self._tools = tools

    async def run(
        self,
        holding: HoldingContext,
        question: str,
        period_scope: str,
        as_of_date: date | None = None,
    ) -> dict:
        start = time.time()
        request = CompanyResearchRequest(
            request_id=f"portfolio-research-{holding.ticker}",
            invocation_context=InvocationContext.DIRECT_POSITION,
            research_question=question,
            issuer_candidate=holding.name,
            security_candidate=holding.ticker,
            exchange_hint="BSE",
            requested_as_of=as_of_date or date.today(),
            period_scope=period_scope,
            authorized_sources=AuthorizedSources(),
            caller_context=f"Portfolio Agent research collection for held position: {holding.as_text()}",
            research_depth=ResearchDepth.STANDARD,
            market_cap_policy_version="v1.0",
        )
        ctx = WorkflowContext(request=request, tools=self._tools)

        # --- Steps 1-2: identity + market cap (tools) ---
        await self._run_step(ctx, Step1IdentityResolution())
        await self._run_step(ctx, Step1AMarketCapClassification())

        issuer = holding.name
        if ctx.identity and ctx.identity.resolved_issuer:
            issuer = ctx.identity.resolved_issuer.name

        # --- Step 3: deterministic plan (no LLM) ---
        if not ctx.is_blocked:
            plan = Step2ResearchPlan._fallback_plan(request)
            plan.secondary_search_queries = _search_queries(issuer, question)
            plan.notes = "Deterministic plan (Portfolio Agent delegated workflow)"
            ctx.research_plan = plan
            ctx.log("plan", f"Queries: {plan.secondary_search_queries}")

        # --- Steps 4-6: retrieve + secondary + extract (tools) ---
        for step in (Step3RetrieveEvidence(), Step3ASecondaryReporting(), Step4ExtractEvidence()):
            await self._run_step(ctx, step)

        if ctx.is_blocked:
            return self._result(holding, ctx, issuer, brief=None, start=start)

        # --- Step 7: conflicts + valuation (tools) ---
        await self._conflicts(ctx, issuer)
        valuation = await self._valuation(ctx, issuer)

        # --- Step 8: return ranked evidence; no delegated LLM or synthesis ---
        evidence = _rank_evidence(ctx.evidence_records)
        if not evidence:
            ctx.add_limitation("No evidence retrieved")
            ctx.status = WorkProductStatus.PARTIAL
        out = self._result(holding, ctx, issuer, brief=None, start=start)
        out["valuation"] = valuation
        out["sources"] = sorted({r.source.title for r in evidence})[:8]
        out["evidence"] = [
            {
                "evidence_id": record.evidence_id,
                "source_title": record.source.title,
                "source_tier": record.source.source_tier.value,
                "applicable_period": record.applicable_period,
                "excerpt": (record.excerpt or "")[:MAX_EXCERPT_CHARS],
            }
            for record in evidence
        ]
        return out

    @staticmethod
    async def _run_step(ctx: WorkflowContext, step) -> None:
        if ctx.is_blocked:
            return
        try:
            await step.execute(ctx)
        except Exception as e:
            ctx.add_limitation(f"{step.name} failed: {e}")
            ctx.status = WorkProductStatus.PARTIAL

    async def _conflicts(self, ctx: WorkflowContext, issuer: str) -> None:
        if not ctx.evidence_records:
            return
        try:
            result = await ctx.tools.find_source_conflicts.find_conflicts(
                evidence_records=ctx.evidence_records, scope=issuer,
            )
            for c in result.conflicts if result.conflicts_found else []:
                ctx.add_limitation(f"Source conflict: {c.get('description', 'unknown')}")
        except Exception as e:
            ctx.log("conflicts", f"Conflict detection unavailable: {e}")

    async def _valuation(self, ctx: WorkflowContext, issuer: str) -> str | None:
        try:
            v = await ctx.tools.get_valuation_context.get_valuation(
                issuer_name=issuer, as_of_date=ctx.request.requested_as_of,
            )
            if v.get("available"):
                return str(v.get("summary") or v.get("inputs") or "") or None
        except Exception as e:
            ctx.log("valuation", f"Valuation context unavailable: {e}")
        return None

    @staticmethod
    def _result(holding: HoldingContext, ctx: WorkflowContext, issuer: str, brief, start: float) -> dict:
        mc = ctx.market_cap
        out = {
            "ticker": holding.ticker,
            "name": holding.name,
            "resolved_issuer": issuer,
            "status": ctx.status.value,
            "holding": holding.as_text(),
            "market_cap": (
                mc.classification.value
                if mc and mc.classification != MarketCapClassification.UNKNOWN else None
            ),
            "brief": brief,
            "evidence_count": len(ctx.evidence_records),
            "limitations": ctx.limitations[:8],
            "processing_time_seconds": round(time.time() - start, 3),
        }
        if ctx.blocked_reason:
            out["summary"] = ctx.blocked_reason
        elif brief and brief.get("headline"):
            out["summary"] = brief["headline"]
        else:
            out["summary"] = f"Research collection for {issuer}: {ctx.status.value}"
        return out
