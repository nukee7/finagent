"""Query route — calls the Portfolio Agent for research.

The backend's only job here is:
1. Get the user's portfolio from the store
2. Pass it to the Portfolio Agent with the question
3. Return the agent's response
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user
from backend.api.state import app_state

router = APIRouter()


class QueryRequest(BaseModel):
    question: str = Field(
        ..., description="Natural language question about your portfolio",
        examples=["What are my top holdings?", "Tell me about Reliance"],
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


@router.post("/query", response_model=QueryResponse, summary="Ask about your portfolio")
async def query(body: QueryRequest, user: dict = Depends(get_current_user)) -> QueryResponse:
    """Ask a natural language question. The Portfolio Agent handles all research."""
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
