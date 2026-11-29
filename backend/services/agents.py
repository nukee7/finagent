"""Agent dispatch — turns a (mode, question, subject) into an answer dict.

One place that knows how to call each agent and shape its result. Both the
legacy /query route and the chat routes use this, so routing stays consistent.

No guessing: the caller passes the mode explicitly (it comes from the chat).
"""

from __future__ import annotations

import time
from datetime import date

from fastapi import HTTPException

from backend.api.state import app_state
from portfolio_agent.orchestration.llm import LLMError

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


def _empty() -> dict:
    return {
        "intent": "unknown", "answer": "", "key_findings": [],
        "risks_and_limitations": [], "follow_up_questions": [],
        "portfolio_snapshot": {}, "calculations": {}, "research": [],
        "trace": [], "processing_time_seconds": 0.0,
    }


def _company_answer(question: str, research: dict, elapsed: float) -> dict:
    parts: list[str] = []
    for key, prefix in (
        ("summary", ""), ("business_description", ""),
        ("hypothesis", "Thesis: "), ("bull_case", "Bull case: "),
        ("bear_case", "Bear case: "), ("market_cap", "Market cap class: "),
    ):
        if research.get(key):
            parts.append(f"{prefix}{research[key]}")

    out = _empty()
    out.update(
        intent="company_research",
        answer="\n\n".join(parts) or "No research could be produced for this company.",
        key_findings=list(research.get("key_claims") or []),
        risks_and_limitations=list(research.get("risks") or []) + list(research.get("limitations") or []),
        research=[research],
        processing_time_seconds=round(elapsed, 3),
    )
    return out


def _fund_answer(question: str, research: dict, elapsed: float) -> dict:
    parts: list[str] = []
    if research.get("summary"):
        parts.append(research["summary"])
    if research.get("nav") is not None:
        parts.append(f"Latest NAV: \u20b9{research['nav']} (as of {research.get('nav_date', 'n/a')})")
    if research.get("category"):
        parts.append(f"Category (inferred): {research['category']}")

    out = _empty()
    out.update(
        intent="fund_analysis",
        answer="\n\n".join(parts) or "No fund research could be produced.",
        key_findings=list(research.get("key_claims") or []),
        risks_and_limitations=list(research.get("limitations") or []),
        research=[research],
        processing_time_seconds=round(elapsed, 3),
    )
    return out


def _llm_http_error(err: LLMError) -> HTTPException:
    """Surface the provider's own message without triggering the frontend's
    401 -> "session ended" logout (OpenAI uses 401 for a bad key)."""
    status = err.status_code
    if status is None or status in (401, 403):
        code = 400
    elif status == 429:
        code = 429
    else:
        code = 502
    return HTTPException(status_code=code, detail=f"OpenAI error: {err.message}")


async def run_mode(mode: str, question: str, user_id: str, subject: str | None = None) -> dict:
    """Dispatch a question to the agent for `mode` and return a normalized dict.

    Provider errors (bad key, quota, ...) are returned as the provider's message.
    """
    try:
        return await _run_mode(mode, question, user_id, subject)
    except LLMError as err:
        raise _llm_http_error(err) from err


async def _run_mode(mode: str, question: str, user_id: str, subject: str | None = None) -> dict:
    """Dispatch a question to the agent for `mode` and return a normalized dict.

    mode == "portfolio"    -> Portfolio Agent (needs an existing portfolio)
    mode == "company"      -> Company Agent (subject = company, portfolio optional)
    mode == "mutual_fund"  -> Mutual Fund Agent (subject = fund, no portfolio needed)
    """
    api_key = app_state.get_user_api_key(user_id)
    # Portfolio and company modes use the LLM; fund mode only reads AMFI NAV data.
    if mode in ("portfolio", "company") and not api_key:
        raise HTTPException(
            status_code=400,
            detail="No OpenAI API key saved. Add your key under 'API key' first.",
        )

    if mode == "mutual_fund":
        fund = (subject or "").strip()
        if not fund:
            raise HTTPException(status_code=422, detail="This chat needs a fund name or scheme code.")
        started = time.time()
        research = await _get_delegator().analyze_fund(
            fund_name=fund, question=question, as_of_date=date.today(), api_key=api_key,
        )
        return _fund_answer(question, research, time.time() - started)

    if mode == "company":
        company = (subject or "").strip()
        if not company:
            raise HTTPException(status_code=422, detail="This chat needs a company name or ticker.")
        if not app_state.company_agent:
            raise HTTPException(status_code=503, detail="Company Agent not available")
        portfolio = app_state.portfolio_store.get_portfolio(user_id)
        held = _find_position(portfolio, company)
        started = time.time()
        research = await _get_delegator().research_company(
            ticker=held.ticker if held else company,
            name=held.name if held else company,
            question=question,
            period_scope=f"FY{date.today().year - 1}-FY{date.today().year}",
            invocation_context="direct_position" if held else "standalone_research",
            api_key=api_key,
        )
        return _company_answer(question, research, time.time() - started)

    # portfolio mode
    portfolio = app_state.portfolio_store.get_portfolio(user_id)
    if not portfolio or not portfolio.positions:
        raise HTTPException(
            status_code=400,
            detail="No portfolio found. Add positions first via POST /portfolio/positions",
        )
    if not app_state.portfolio_agent:
        raise HTTPException(status_code=503, detail="Portfolio Agent not available")

    result = await app_state.portfolio_agent.query(
        question=question, portfolio=portfolio,
        price_fetcher=app_state.price_fetcher, api_key=api_key,
    )
    out = _empty()
    out.update(
        intent=result.get("intent", "unknown"),
        answer=result.get("answer", "Unable to generate answer."),
        key_findings=result.get("key_findings", []),
        risks_and_limitations=result.get("risks_and_limitations", []),
        follow_up_questions=result.get("follow_up_questions", []),
        portfolio_snapshot=result.get("portfolio_snapshot", {}),
        calculations=result.get("calculations", {}),
        research=result.get("research", []),
        trace=result.get("trace", []),
        processing_time_seconds=result.get("processing_time_seconds", 0.0),
    )
    return out
