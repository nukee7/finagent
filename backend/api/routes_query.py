"""Query route — calls the Portfolio Agent for research.

The backend's only job here is:
1. Get the user's portfolio from the store
2. Pass it to the Portfolio Agent with the question
3. Return the agent's response
"""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user
from backend.api.state import app_state

router = APIRouter()


class QueryRequest(BaseModel):
    question: str = Field(
        ..., min_length=1,
        description="Natural language question",
        examples=["What are my top holdings?", "What drives its revenue?"],
    )
    mode: Literal["portfolio", "company", "mutual_fund"] = Field(
        default="portfolio",
        description="Which agent to talk to. Chosen explicitly by the user.",
    )
    company: str | None = Field(
        default=None,
        description="Company name or ticker. Required when mode is 'company'.",
        examples=["RELIANCE", "Infosys"],
    )


class QueryResponse(BaseModel):
    question: str
    intent: str
    answer: str
    key_findings: list[str] = []
    risks_and_limitations: list[str] = []
    follow_up_questions: list[str] = []
    portfolio_snapshot: dict = {}
    calculations: dict = {}
    research: list[dict] = []
    trace: list[str] = []
    processing_time_seconds: float = 0.0
    timestamp: str = ""


_delegator = None


def _get_delegator():
    """One shared delegator so the Company Agent's tools are built only once."""
    global _delegator
    if _delegator is None:
        from portfolio_agent.orchestration.delegator import AgentDelegator
        _delegator = AgentDelegator()
    return _delegator


def _find_position(portfolio, text: str):
    """Match free text to a held position by exact ticker or name (case-insensitive)."""
    if not portfolio:
        return None
    needle = text.strip().lower()
    for p in portfolio.positions:
        if p.ticker.lower() == needle or p.name.lower() == needle:
            return p
    return None


def _company_response(question: str, research: dict, elapsed: float) -> QueryResponse:
    """Shape a Company Agent result into the common QueryResponse."""
    parts: list[str] = []
    if research.get("summary"):
        parts.append(research["summary"])
    if research.get("business_description"):
        parts.append(research["business_description"])
    if research.get("hypothesis"):
        parts.append(f"Thesis: {research['hypothesis']}")
    if research.get("bull_case"):
        parts.append(f"Bull case: {research['bull_case']}")
    if research.get("bear_case"):
        parts.append(f"Bear case: {research['bear_case']}")
    if research.get("market_cap"):
        parts.append(f"Market cap class: {research['market_cap']}")

    limitations = list(research.get("limitations") or [])
    return QueryResponse(
        question=question,
        intent="company_research",
        answer="\n\n".join(parts) or "No research could be produced for this company.",
        key_findings=list(research.get("key_claims") or []),
        risks_and_limitations=list(research.get("risks") or []) + limitations,
        follow_up_questions=[],
        research=[research],
        processing_time_seconds=round(elapsed, 3),
        timestamp=datetime.now().isoformat(),
    )


def _fund_response(question: str, research: dict, elapsed: float) -> QueryResponse:
    """Shape a Mutual Fund Agent result into the common QueryResponse."""
    parts: list[str] = []
    if research.get("summary"):
        parts.append(research["summary"])
    if research.get("nav") is not None:
        parts.append(f"Latest NAV: ₹{research['nav']} (as of {research.get('nav_date', 'n/a')})")
    if research.get("category"):
        parts.append(f"Category (inferred): {research['category']}")

    return QueryResponse(
        question=question,
        intent="fund_analysis",
        answer="\n\n".join(parts) or "No fund research could be produced.",
        key_findings=list(research.get("key_claims") or []),
        risks_and_limitations=list(research.get("limitations") or []),
        follow_up_questions=[],
        research=[research],
        processing_time_seconds=round(elapsed, 3),
        timestamp=datetime.now().isoformat(),
    )


@router.post("/query", response_model=QueryResponse, summary="Ask a question in the selected mode")
async def query(body: QueryRequest, user: dict = Depends(get_current_user)) -> QueryResponse:
    """Answer a question using the agent the user selected (no guessing)."""
    if body.mode == "mutual_fund":
        fund = (body.company or "").strip()
        if not fund:
            raise HTTPException(status_code=422, detail="Enter a fund name or scheme code.")
        started = time.time()
        research = await _get_delegator().analyze_fund(
            fund_name=fund,
            question=body.question,
            as_of_date=date.today(),
        )
        return _fund_response(body.question, research, time.time() - started)

    if body.mode == "company":
        company = (body.company or "").strip()
        if not company:
            raise HTTPException(status_code=422, detail="Choose or enter a company for company research.")
        if not app_state.company_agent:
            raise HTTPException(status_code=503, detail="Company Agent not available")

        portfolio = app_state.portfolio_store.get_portfolio(user["user_id"])
        held = _find_position(portfolio, company)
        started = time.time()

        research = await _get_delegator().research_company(
            ticker=held.ticker if held else company,
            name=held.name if held else company,
            question=body.question,
            period_scope=f"FY{date.today().year - 1}-FY{date.today().year}",
            invocation_context="direct_position" if held else "standalone_research",
        )
        return _company_response(body.question, research, time.time() - started)

    portfolio = app_state.portfolio_store.get_portfolio(user["user_id"])
    if not portfolio or not portfolio.positions:
        raise HTTPException(
            status_code=400,
            detail="No portfolio found. Add positions first via POST /portfolio/positions",
        )

    if not app_state.portfolio_agent:
        raise HTTPException(status_code=503, detail="Portfolio Agent not available")

    # Call the Portfolio Agent — it's a pure function: question + portfolio → answer
    result = await app_state.portfolio_agent.query(
        question=body.question,
        portfolio=portfolio,
        price_fetcher=app_state.price_fetcher,
    )

    return QueryResponse(
        question=result["question"],
        intent=result.get("intent", "unknown"),
        answer=result["answer"],
        key_findings=result.get("key_findings", []),
        risks_and_limitations=result.get("risks_and_limitations", []),
        follow_up_questions=result.get("follow_up_questions", []),
        portfolio_snapshot=result.get("portfolio_snapshot", {}),
        calculations=result.get("calculations", {}),
        research=result.get("research", []),
        trace=result.get("trace", []),
        processing_time_seconds=result.get("processing_time_seconds", 0.0),
        timestamp=datetime.now().isoformat(),
    )


@router.get("/health", summary="Health check")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "backend",
        "timestamp": datetime.now().isoformat(),
        "portfolio_agent": app_state.portfolio_agent is not None,
        "price_fetcher": app_state.price_fetcher is not None,
    }
