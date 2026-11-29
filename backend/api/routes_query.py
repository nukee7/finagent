"""Query route — calls the Portfolio Agent for research.

The backend's only job here is:
1. Get the user's portfolio from the store
2. Pass it to the Portfolio Agent with the question
3. Return the agent's response
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user
from backend.api.state import app_state
from backend.services.agents import run_mode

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


@router.post("/query", response_model=QueryResponse, summary="Ask a question in the selected mode")
async def query(body: QueryRequest, user: dict = Depends(get_current_user)) -> QueryResponse:
    """Stateless one-shot query. Chats use /chats/{id}/messages instead."""
    subject = (body.company or "").strip() or None
    answer = await run_mode(
        mode=body.mode, question=body.question,
        user_id=user["user_id"], subject=subject,
    )
    return QueryResponse(question=body.question, timestamp=datetime.now().isoformat(), **answer)


@router.get("/health", summary="Health check")
async def health() -> dict:
    return {
        "status": "ok",
        "service": "backend",
        "timestamp": datetime.now().isoformat(),
        "portfolio_agent": app_state.portfolio_agent is not None,
        "price_fetcher": app_state.price_fetcher is not None,
    }
