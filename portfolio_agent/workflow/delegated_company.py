"""Delegated company workflow — owned by the Portfolio Agent.

When the Portfolio Agent needs research on a held company, it runs this
workflow instead of the full Company Agent pipeline. It reuses the Company
Agent's tools and tool-only steps (imported, never modified) and replaces the
two LLM calls (plan + synthesis) with ONE call that writes a brief shaped for
the Portfolio Agent's final synthesis.

Steps:
  1. Identity resolution            (Company Agent tool step)
  2. Market cap classification      (Company Agent tool step)
  3. Plan                           (deterministic, no LLM)
  4. Retrieve primary sources       (Company Agent tool step)
  5. Secondary reporting            (Company Agent tool step)
  6. Extract evidence               (Company Agent tool step)
  7. Conflicts + valuation context  (tools)
  8. Company brief                  (the ONE LLM call)
  9. Check evidence citations       (deterministic)

The brief is built around the user's holding (weight, P&L, sector) so the
Portfolio Agent can say "your largest position faces X", not just "X exists".
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import date

from openai import AsyncOpenAI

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

# Caps keep the one LLM call small and the brief compact.
MAX_EVIDENCE_TO_LLM = 12
MAX_EXCERPT_CHARS = 600
MAX_POINTS_PER_LIST = 5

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


BRIEF_SYSTEM = """You are a company research analyst writing a brief for a portfolio analyst.
The portfolio analyst will combine your brief with the investor's whole portfolio, so:
- Answer the investor's question for THIS company, using only the evidence provided.
- Relate findings to the investor's holding (weight, P&L, sector) where the evidence allows.
- Every factual point must cite evidence IDs from the EVIDENCE list. If no evidence supports a point, leave it out.
- Separate facts from your inferences. Mark inferences with "kind": "inference".
- Do NOT do arithmetic beyond what the evidence states. Do NOT invent numbers.
- Do NOT give buy/sell/hold advice.
- Keep each list to at most 5 items. Be specific and short.

Respond ONLY with valid JSON:
{
  "headline": "one sentence: the most important thing about this company for the question",
  "answer_for_question": "2-4 sentences answering the question for this company",
  "business_summary": "what the company does and how it earns revenue",
  "key_points": [
    {"point": "...", "kind": "fact|inference", "evidence_ids": ["ev_..."], "period": "FY2025"}
  ],
  "bull_case": "evidence-backed upside",
  "bear_case": "evidence-backed downside",
  "risks": ["specific risk"],
  "catalysts": ["upcoming event or trigger"],
  "position_relevance": "why this matters given the investor's holding (size, P&L, sector), no advice",
  "watch_items": ["what to monitor next"],
  "confidence": "high|medium|low",
  "limitations": ["evidence gaps for this question"]
}"""

BRIEF_USER = """INVESTOR QUESTION: "{question}"

HOLDING: {holding}

COMPANY: {issuer} ({security})
MARKET CAP: {market_cap}
PERIOD: {period}
VALUATION CONTEXT: {valuation}

EVIDENCE:
{evidence}

Write the brief."""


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


def _evidence_block(records) -> str:
    lines = []
    for r in records:
        excerpt = (r.excerpt or "").strip().replace("\n", " ")[:MAX_EXCERPT_CHARS]
        lines.append(
            f"[{r.evidence_id}] {r.source.title} | {r.source.source_tier.value} | "
            f"{r.applicable_period or 'n/a'}\n  \"{excerpt}\""
        )
    return "\n".join(lines) or "[No evidence available]"


def _check_citations(brief: dict, valid_ids: set[str]) -> list[str]:
    """Drop unknown evidence IDs; drop 'fact' points left with no valid citation."""
    issues: list[str] = []
    kept = []
    for p in brief.get("key_points") or []:
        if not isinstance(p, dict) or not p.get("point"):
            continue
        cited = [e for e in (p.get("evidence_ids") or []) if e in valid_ids]
        if len(cited) != len(p.get("evidence_ids") or []):
            issues.append("Brief cited evidence IDs that were not provided; they were removed.")
        p["evidence_ids"] = cited
        if p.get("kind", "fact") == "fact" and not cited:
            issues.append(f"Dropped uncited fact: {p['point'][:80]}")
            continue
        kept.append(p)
    brief["key_points"] = kept[:MAX_POINTS_PER_LIST]
    for key in ("risks", "catalysts", "watch_items", "limitations"):
        brief[key] = [str(x) for x in (brief.get(key) or [])][:MAX_POINTS_PER_LIST]
    return sorted(set(issues))


def _fallback_brief(records) -> dict:
    """No LLM output: hand the Portfolio Agent the top excerpts as facts."""
    return {
        "headline": "",
        "answer_for_question": "",
        "business_summary": "",
        "key_points": [
            {
                "point": (r.excerpt or "")[:300],
                "kind": "fact",
                "evidence_ids": [r.evidence_id],
                "period": r.applicable_period,
            }
            for r in records[:MAX_POINTS_PER_LIST]
        ],
        "bull_case": "", "bear_case": "",
        "risks": [], "catalysts": [], "position_relevance": "",
        "watch_items": [], "confidence": "low", "limitations": [],
    }


class DelegatedCompanyWorkflow:
    """One-LLM-call company brief for the Portfolio Agent."""

    def __init__(self, tools, api_key: str | None = None) -> None:
        self._tools = tools
        key = api_key or os.getenv("OPENAI_API_KEY", "")
        self._client = AsyncOpenAI(api_key=key) if key else None
        self._model = (
            os.getenv("LLM_MODEL_DELEGATED_COMPANY")
            or os.getenv("LLM_MODEL_HEAVY")
            or "gpt-3.5-turbo"
        )

    async def run(
        self,
        holding: HoldingContext,
        question: str,
        period_scope: str,
        as_of_date: date | None = None,
    ) -> dict:
        start = time.time()
        request = CompanyResearchRequest(
            request_id=f"portfolio-brief-{holding.ticker}",
            invocation_context=InvocationContext.DIRECT_POSITION,
            research_question=question,
            issuer_candidate=holding.name,
            security_candidate=holding.ticker,
            exchange_hint="BSE",
            requested_as_of=as_of_date or date.today(),
            period_scope=period_scope,
            authorized_sources=AuthorizedSources(),
            caller_context=f"Portfolio Agent brief for held position: {holding.as_text()}",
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

        # --- Step 8: the one LLM call ---
        evidence = _rank_evidence(ctx.evidence_records)
        brief = None
        if evidence and self._client:
            brief = await self._write_brief(ctx, holding, issuer, question, evidence, valuation)
        elif not evidence:
            ctx.add_limitation("No evidence retrieved; brief not written")
            ctx.status = WorkProductStatus.PARTIAL
        else:
            ctx.add_limitation("No OpenAI key available; brief built from raw excerpts")

        if brief is None and evidence:
            brief = _fallback_brief(evidence)
            ctx.status = WorkProductStatus.PARTIAL

        # --- Step 9: citation check (deterministic) ---
        if brief is not None:
            for issue in _check_citations(brief, {r.evidence_id for r in evidence}):
                ctx.add_limitation(issue)

        out = self._result(holding, ctx, issuer, brief=brief, start=start)
        out["valuation"] = valuation
        out["sources"] = sorted({r.source.title for r in evidence})[:8]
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

    async def _write_brief(self, ctx, holding, issuer, question, evidence, valuation) -> dict | None:
        mc = ctx.market_cap
        market_cap = (
            f"{mc.classification.value} ({mc.market_cap_value} {mc.currency})"
            if mc and mc.classification != MarketCapClassification.UNKNOWN else "unknown"
        )
        user = BRIEF_USER.format(
            question=question,
            holding=holding.as_text(),
            issuer=issuer,
            security=holding.ticker,
            market_cap=market_cap,
            period=ctx.request.period_scope,
            valuation=valuation or "not available",
            evidence=_evidence_block(evidence),
        )
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": BRIEF_SYSTEM},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            data = json.loads(resp.choices[0].message.content or "{}")
            return data if isinstance(data, dict) and data else None
        except Exception as e:
            # Never log the key; the provider message does not contain it.
            message = getattr(e, "message", None) or str(e)
            logger.error("Delegated company brief failed for %s: %s", holding.ticker, message)
            ctx.add_limitation(f"Company brief LLM call failed: {message}")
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
            out["summary"] = f"Brief for {issuer}: {ctx.status.value}"
        return out
