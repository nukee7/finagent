"""Standalone FastAPI app for the Mutual Fund Agent.

Lets the agent run independently (like the Company Agent) in addition to
being called in-process by the Portfolio Agent.

Run with:
    python -m mutual_fund_agent
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator
from datetime import date, datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from shared.domain.enums import InvocationContext, ResearchDepth
from mutual_fund_agent.agent import MutualFundAgent
from mutual_fund_agent.contracts import FundResearchRequest

logger = logging.getLogger(__name__)

_agent: MutualFundAgent | None = None


class FundRequestBody(BaseModel):
    request_id: str = Field(default_factory=lambda: f"mf-{datetime.now():%Y%m%d%H%M%S}")
    research_question: str = Field(..., examples=["What is the latest NAV and category?"])
    fund_candidate: str = Field(..., examples=["HDFC Flexi Cap", "118989"])
    requested_as_of: date = Field(default_factory=date.today)
    caller_context: str = Field(default="Standalone fund research request.")
    research_depth: ResearchDepth = ResearchDepth.STANDARD
    invocation_context: InvocationContext = InvocationContext.STANDALONE_RESEARCH
    share_class: str | None = None
    underlying_issuer: str | None = None
    underlying_security: str | None = None

    def to_domain(self) -> FundResearchRequest:
        return FundResearchRequest(
            request_id=self.request_id,
            research_question=self.research_question,
            fund_candidate=self.fund_candidate,
            requested_as_of=self.requested_as_of,
            caller_context=self.caller_context,
            research_depth=self.research_depth,
            invocation_context=self.invocation_context,
            share_class=self.share_class,
            underlying_issuer=self.underlying_issuer,
            underlying_security=self.underlying_security,
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global _agent
    logger.info("Starting Mutual Fund Agent API")
    _agent = MutualFundAgent()
    yield
    _agent = None
    logger.info("Mutual Fund Agent API shut down")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Mutual Fund Agent API",
        description="NAV-based mutual fund research specialist (India / AMFI).",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "service": "mutual-fund-agent",
            "timestamp": datetime.now().isoformat(),
        }

    @app.post("/research", summary="Submit a fund research request")
    async def research(body: FundRequestBody) -> dict:
        assert _agent is not None
        resp = await _agent.research(body.to_domain())
        return {
            "request_id": resp.request_id,
            "agent": resp.agent,
            "status": resp.status.value,
            "summary": resp.summary,
            "identity": resp.identity.__dict__ if resp.identity else None,
            "nav": resp.nav.__dict__ if resp.nav else None,
            "holdings": resp.holdings.__dict__ if resp.holdings else None,
            "fund_overview": resp.fund_overview,
            "claims": [
                {"type": c.claim_type.value, "statement": c.statement, "status": c.status.value}
                for c in resp.claims
            ],
            "underlying_research": resp.underlying_research,
            "limitations": resp.limitations,
            "trace_refs": resp.trace_refs,
            "processing_time_seconds": resp.processing_time_seconds,
        }

    return app
