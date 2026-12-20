"""Portfolio Agent pipeline.

Steps:
  1. Create shared portfolio knowledge base + refresh prices
  2. Understand + Plan (LLM call #1)
  3. Run calculations (deterministic)
  4. Delegate tool-only research collection
  5. Synthesize answer (LLM call #2, with fallback)
  6. Build response

2 LLM calls total. Calculations and delegation are tool/engine work.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date

from portfolio_agent.knowledge_base import PortfolioKnowledgeBase
from portfolio_agent.knowledge_store import artifact_expiry
from portfolio_agent.models.portfolio import Portfolio, PositionType
from portfolio_agent.orchestration.calculations import (
    calculate_allocation,
    calculate_concentration,
)
from portfolio_agent.orchestration.delegator import AgentDelegator
from portfolio_agent.orchestration.llm import PortfolioLLM
from portfolio_agent.workflow.delegated_company import HoldingContext
from portfolio_agent.workflow.delegated_fund import FundHoldingContext

logger = logging.getLogger(__name__)

MAX_COMPANY_TARGETS = 2
MAX_FUND_TARGETS = 2


def _find_holding(portfolio: Portfolio, target: dict) -> list:
    """Positions matching a target by ticker, else by exact name (case-insensitive)."""
    ticker = (target.get("ticker") or "").strip()
    matches = portfolio.get_positions_by_ticker(ticker) if ticker else []
    if not matches:
        name = (target.get("name") or "").strip().lower()
        matches = [p for p in portfolio.positions if name and p.name.lower() == name]
    return matches


def _route_targets(portfolio: Portfolio, companies: list[dict], funds: list[dict]):
    """Route each target by the holding's stored type, not by the planner's guess."""
    out_c, out_f, seen = [], [], set()
    for target in list(companies) + list(funds):
        matches = _find_holding(portfolio, target)
        key = (matches[0].ticker.upper() if matches else (target.get("ticker") or target.get("name") or "")).upper()
        if not key or key in seen:
            continue
        seen.add(key)
        is_fund = (
            matches[0].position_type == PositionType.MUTUAL_FUND if matches
            else target in funds
        )
        (out_f if is_fund else out_c).append(target)
    return out_c, out_f


def _cap(targets: list[dict], limit: int, kind: str, log) -> list[dict]:
    if len(targets) > limit:
        skipped = [t.get("ticker") or t.get("name") or "?" for t in targets[limit:]]
        log("step_4", f"Capped {kind} delegation at {limit}; skipped {skipped}")
    return targets[:limit]


def _fund_holding_context(portfolio: Portfolio, target: dict) -> FundHoldingContext:
    """Attach the user's fund position (units, invested, weight) to a target."""
    matches = _find_holding(portfolio, target)
    if not matches:
        return FundHoldingContext(
            ticker=target.get("ticker") or "",
            name=target.get("name") or target.get("ticker") or "",
        )
    total_value = sum((p.current_value or p.invested_value) for p in portfolio.positions)
    units = sum(p.quantity for p in matches)
    invested = sum(p.invested_value for p in matches)
    value = sum((p.current_value or p.invested_value) for p in matches)
    return FundHoldingContext(
        ticker=matches[0].ticker,
        name=matches[0].name,
        units=units,
        avg_buy_nav=(invested / units) if units else None,
        invested_value=invested,
        weight_pct=(value / total_value * 100) if total_value > 0 else None,
    )


def _holding_context(portfolio: Portfolio, target: dict) -> HoldingContext:
    """Attach the user's position (weight, P&L, sector) to a research target."""
    ticker = target.get("ticker", "")
    name = target.get("name") or ticker
    matches = portfolio.get_positions_by_ticker(ticker) if ticker else []
    if not matches:
        return HoldingContext(ticker=ticker, name=name)

    total_value = sum((p.current_value or p.invested_value) for p in portfolio.positions)
    invested = sum(p.invested_value for p in matches)
    values = [p.current_value for p in matches]
    current = sum(values) if all(v is not None for v in values) else None
    value = current if current is not None else invested
    return HoldingContext(
        ticker=matches[0].ticker,
        name=matches[0].name or name,
        quantity=sum(p.quantity for p in matches),
        invested_value=invested,
        current_value=current,
        pnl_pct=((current - invested) / invested * 100) if current is not None and invested > 0 else None,
        weight_pct=(value / total_value * 100) if total_value > 0 else None,
        sector=matches[0].sector,
    )


def _portfolio_summary(portfolio: Portfolio) -> str:
    """Build a rich text summary of the portfolio for LLM prompts.

    Includes current prices and P&L when available.
    """
    if not portfolio.positions:
        return "No positions in portfolio."

    lines: list[str] = []
    total_invested = portfolio.total_invested
    total_current = portfolio.total_current_value

    # Header
    lines.append(f"Total invested: ₹{total_invested:,.0f}")
    if total_current:
        pnl = total_current - total_invested
        pnl_pct = (pnl / total_invested * 100) if total_invested > 0 else 0
        lines.append(f"Current value: ₹{total_current:,.0f} (P&L: ₹{pnl:,.0f}, {pnl_pct:+.1f}%)")
    lines.append("")

    # Positions (weights relative to total market value so they sum to 100%)
    total_value = sum((p.current_value or p.invested_value) for p in portfolio.positions)
    for p in portfolio.positions:
        value = p.current_value or p.invested_value
        weight = (value / total_value * 100) if total_value > 0 else 0
        line = f"  {p.ticker} ({p.name}) — {p.position_type.value}, qty: {p.quantity}"
        line += f", invested: ₹{p.invested_value:,.0f}"
        if p.current_price:
            pnl = (p.current_value or 0) - p.invested_value
            pnl_pct = (pnl / p.invested_value * 100) if p.invested_value > 0 else 0
            line += f", current: ₹{p.current_value:,.0f} ({pnl_pct:+.1f}%)"
        line += f", weight: {weight:.1f}%, sector: {p.sector or 'Unknown'}"
        lines.append(line)

    return "\n".join(lines)


def _build_fallback_answer(question: str, portfolio: Portfolio, calc_results: dict) -> dict:
    """Build a useful answer from calculations alone when LLM is unavailable.

    Instead of saying 'check your API key', actually use the data we have.
    """
    alloc = calc_results.get("allocation", {})
    conc = calc_results.get("concentration", {})

    parts: list[str] = []

    # Portfolio overview
    total_inv = alloc.get("total_invested", 0)
    total_cur = alloc.get("total_current_value")
    parts.append(f"Your portfolio has {alloc.get('position_count', 0)} positions with ₹{total_inv:,.0f} invested.")
    if total_cur:
        pnl = alloc.get("total_pnl", 0)
        pnl_pct = alloc.get("total_pnl_pct", 0)
        parts.append(f"Current value: ₹{total_cur:,.0f} (P&L: ₹{pnl:,.0f}, {pnl_pct:+.1f}%).")

    # Top holdings
    positions = alloc.get("positions", [])
    if positions:
        parts.append("\nTop holdings by weight:")
        for pos in positions[:5]:
            line = f"  {pos['ticker']} ({pos['name']}) — {pos['weight_pct']:.1f}%"
            if pos.get("current_price"):
                line += f", ₹{pos['current_value']:,.0f}"
                if pos['pnl'] != 0:
                    line += f" ({pos['pnl_pct']:+.1f}%)"
            parts.append(line)

    # Sector breakdown
    sectors = alloc.get("by_sector", {})
    if sectors:
        parts.append("\nSector allocation:")
        for sector, pct in list(sectors.items())[:5]:
            parts.append(f"  {sector}: {pct:.1f}%")

    # Concentration
    if conc:
        parts.append(f"\nConcentration: {conc.get('concentration_level', 'unknown')}")
        for w in conc.get("warnings", []):
            parts.append(f"  ⚠ {w}")

    parts.append("\n(Note: LLM synthesis unavailable — showing raw calculation results)")

    key_findings = []
    if positions:
        key_findings.append(f"Largest holding: {positions[0]['ticker']} at {positions[0]['weight_pct']:.1f}%")
    if sectors:
        top_sector = list(sectors.keys())[0]
        key_findings.append(f"Largest sector: {top_sector} at {sectors[top_sector]:.1f}%")
    if conc and conc.get("warnings"):
        key_findings.append(conc["warnings"][0])

    return {
        "answer": "\n".join(parts),
        "key_findings": key_findings,
        "risks_and_limitations": ["LLM synthesis unavailable — showing calculation data only"],
        "follow_up_questions": [
            "What are my sector exposures?",
            "Am I too concentrated?",
            "Tell me about my top holding",
        ],
    }


async def _refresh_prices(portfolio: Portfolio, price_fetcher) -> int:
    """Auto-refresh prices if a fetcher is available. Returns count of updated positions."""
    if not price_fetcher or not portfolio.positions:
        return 0

    tickers = [p.ticker for p in portfolio.positions]
    try:
        results = await price_fetcher.get_prices(tickers)
        updated = 0
        for pr in results:
            if pr.current_price is not None:
                for p in portfolio.positions:
                    if p.ticker.upper() == pr.ticker.upper():
                        p.current_price = pr.current_price
                        updated += 1
        return updated
    except Exception as e:
        logger.warning("Auto price refresh failed: %s", e)
        return 0


async def run_portfolio_query(
    question: str,
    portfolio: Portfolio,
    llm: PortfolioLLM,
    delegator: AgentDelegator,
    price_fetcher=None,
    api_key: str | None = None,
    knowledge_store=None,
) -> dict:
    """Execute the full portfolio query pipeline."""
    start = time.time()
    trace: list[str] = []

    def log(step: str, msg: str):
        entry = f"[{step}] {msg}"
        trace.append(entry)
        logger.info(entry)

    # --- Step 1: Load the shared portfolio knowledge base + refresh prices ---
    knowledge_base = PortfolioKnowledgeBase()
    log("step_1", f"Portfolio loaded: {portfolio.position_count} positions, ₹{portfolio.total_invested:,.0f} invested")

    if price_fetcher:
        updated = await _refresh_prices(portfolio, price_fetcher)
        if updated > 0:
            log("step_1", f"Refreshed prices for {updated} positions")
            if portfolio.total_current_value:
                log("step_1", f"Current value: ₹{portfolio.total_current_value:,.0f}")

    summary_text = _portfolio_summary(portfolio)
    knowledge_base.set_portfolio_snapshot({
        "summary": summary_text,
        "position_count": portfolio.position_count,
        "total_invested": portfolio.total_invested,
        "total_current_value": portfolio.total_current_value,
        "as_of": str(portfolio.as_of),
    })

    # --- Step 2: Understand + Plan (LLM #1) ---
    log("step_2", "Understanding query and planning execution")

    plan = await llm.understand_and_plan(
        question=question,
        portfolio_summary=summary_text,
        position_count=portfolio.position_count,
        total_invested=portfolio.total_invested,
    )

    intent = plan.get("intent", "general_question")
    log("step_2", f"Intent: {intent}. Summary: {plan.get('summary', question)}")

    needs_calc = plan.get("needs_calculation", False)
    needs_research = plan.get("needs_company_research", False)
    research_targets = plan.get("company_research_targets", [])

    log("step_2", f"Plan: calc={needs_calc}, research={needs_research}, targets={len(research_targets)}")

    # --- Step 3: Run calculations (deterministic) ---
    calc_results: dict = {}

    # Always run allocation — it's cheap and the synthesis always benefits from it
    calc_results["allocation"] = calculate_allocation(portfolio)
    knowledge_base.add_calculation("allocation", calc_results["allocation"])
    log("step_3", f"Allocation calculated: {calc_results['allocation']['position_count']} positions")

    if needs_calc:
        calc_types = plan.get("calculation_types", [])
        if "concentration" in calc_types:
            calc_results["concentration"] = calculate_concentration(portfolio)
            knowledge_base.add_calculation("concentration", calc_results["concentration"])
            log("step_3", f"Concentration: {calc_results['concentration']['concentration_level']}")
    else:
        log("step_3", "Only allocation calculated (always-on)")

    # --- Step 4: Reuse fresh context, then collect only missing/stale research ---
    research_results: list[dict] = []

    fund_targets = plan.get("fund_analysis_targets", []) if plan.get("needs_fund_analysis") else []
    company_targets = research_targets if needs_research else []
    company_targets, fund_targets = _route_targets(portfolio, company_targets, fund_targets)

    company_targets = _cap(company_targets, MAX_COMPANY_TARGETS, "company", log)
    fund_targets = _cap(fund_targets, MAX_FUND_TARGETS, "fund", log)

    if company_targets or fund_targets:
        current_year = date.today().year
        period_scope = f"FY{current_year - 1}-FY{current_year}"

        tasks, labels = [], []
        for target in company_targets:
            holding = _holding_context(portfolio, target)
            cached = knowledge_store.get_fresh_artifact(
                portfolio.portfolio_id, "company", holding.ticker,
            ) if knowledge_store else None
            if cached:
                cached["kind"] = "company"
                research_results.append(cached)
                knowledge_base.add_research_artifact(cached)
                log("step_4", f"Reused fresh company context: {holding.ticker}")
            else:
                log("step_4", f"Collecting company research: {holding.ticker} ({holding.name})")
                tasks.append(delegator.collect_company_research(
                    holding=holding,
                    question=target.get("question") or question,
                    period_scope=period_scope,
                    api_key=api_key,
                ))
                labels.append(("company", holding.ticker))
        for target in fund_targets:
            holding = _fund_holding_context(portfolio, target)
            cached = knowledge_store.get_fresh_artifact(
                portfolio.portfolio_id, "fund", holding.ticker,
            ) if knowledge_store else None
            if cached:
                cached["kind"] = "fund"
                research_results.append(cached)
                knowledge_base.add_research_artifact(cached)
                log("step_4", f"Reused fresh fund context: {holding.ticker}")
            else:
                log("step_4", f"Collecting fund research: {holding.name}")
                tasks.append(delegator.collect_fund_research(
                    holding=holding,
                    question=target.get("question") or question,
                    api_key=api_key,
                ))
                labels.append(("fund", holding.ticker))

        # Concurrent: one slow or failing target does not block the others.
        results = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
        for (kind, ticker), result in zip(labels, results):
            if isinstance(result, BaseException):
                result = {
                    "kind": kind,
                    "ticker": ticker,
                    "status": "error",
                    "summary": f"{kind.title()} research collection failed: {result}",
                }
            result.setdefault("kind", kind)
            research_results.append(result)
            knowledge_base.add_research_artifact(result)
            if knowledge_store and result.get("status") != "error":
                knowledge_store.save_artifact(
                    portfolio.portfolio_id, kind, ticker, result, artifact_expiry(kind),
                )
            log("step_4", f"{kind.title()} research collection for {ticker}: {result.get('status', 'unknown')}")
    else:
        log("step_4", "No delegation needed")

    # --- Step 5: Synthesize answer (LLM #2 with fallback) ---
    log("step_5", "Synthesizing answer")

    shared_context = json.dumps(knowledge_base.as_dict(), ensure_ascii=False, default=str)

    if llm.is_available:
        synthesis = await llm.synthesize_answer(
            question=question,
            portfolio_summary=summary_text,
            knowledge_base=shared_context,
        )
        if not synthesis.get("answer"):
            synthesis = _build_fallback_answer(question, portfolio, calc_results)
            log("step_5", "LLM returned empty — using fallback")
    else:
        synthesis = _build_fallback_answer(question, portfolio, calc_results)
        log("step_5", "No LLM — using calculation-based fallback")

    log("step_5", "Synthesis complete")

    # --- Step 6: Build response ---
    elapsed = time.time() - start
    log("step_6", f"Pipeline complete in {elapsed:.2f}s")

    return {
        "question": question,
        "intent": intent,
        "plan_summary": plan.get("summary", question),
        "answer": synthesis.get("answer", "Unable to generate answer."),
        "key_findings": synthesis.get("key_findings", []),
        "risks_and_limitations": synthesis.get("risks_and_limitations", []),
        "follow_up_questions": synthesis.get("follow_up_questions", []),
        "calculations": calc_results,
        "research": research_results,
        "knowledge_base": knowledge_base.as_dict(),
        "portfolio_snapshot": {
            "position_count": portfolio.position_count,
            "total_invested": portfolio.total_invested,
            "total_current_value": portfolio.total_current_value,
            "as_of": str(portfolio.as_of),
        },
        "trace": trace,
        "processing_time_seconds": round(elapsed, 3),
    }
