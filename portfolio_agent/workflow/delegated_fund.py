"""Delegated mutual fund workflow — owned by the Portfolio Agent.

When the Portfolio Agent needs research on a held fund, it runs this workflow
instead of the full Mutual Fund Agent. It reuses the Mutual Fund Agent's AMFI
NAV tool and category inference (imported, never modified) and adds ONE LLM
call that writes a brief shaped for the Portfolio Agent's final synthesis.

Steps:
  1. Resolve scheme + latest NAV      (Mutual Fund Agent tool, AMFI)
  2. Value the user's units at NAV    (deterministic arithmetic)
  3. Build numbered facts             (deterministic)
  4. Fund brief                       (the ONE LLM call)
  5. Check fact citations             (deterministic)

The LLM never does arithmetic: position value and P&L are computed here.
AMFI gives NAV only, so holdings, sector mix, returns and expense ratio are
declared gaps; the prompt forbids inventing them.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass

from openai import AsyncOpenAI

from mutual_fund_agent.agent import MutualFundAgent
from mutual_fund_agent.tools import AmfiNavTool

logger = logging.getLogger(__name__)

MAX_POINTS_PER_LIST = 5

NAV_ONLY_GAP = (
    "AMFI's free feed gives NAV only: holdings, sector mix, returns history, "
    "expense ratio and overlap with other holdings are not available."
)


@dataclass
class FundHoldingContext:
    """The user's position in this fund, passed in by the Portfolio Agent."""

    ticker: str                       # scheme code or short name as stored
    name: str                         # scheme name as stored
    units: float | None = None
    avg_buy_nav: float | None = None
    invested_value: float | None = None
    weight_pct: float | None = None   # of the whole portfolio, at stored prices

    def as_text(self) -> str:
        parts = [f"{self.name} ({self.ticker})"]
        if self.units is not None:
            parts.append(f"{self.units:g} units")
        if self.avg_buy_nav:
            parts.append(f"avg buy NAV ₹{self.avg_buy_nav:,.2f}")
        if self.invested_value is not None:
            parts.append(f"invested ₹{self.invested_value:,.0f}")
        if self.weight_pct is not None:
            parts.append(f"{self.weight_pct:.1f}% of portfolio")
        return ", ".join(parts)


BRIEF_SYSTEM = """You are a mutual fund analyst writing a brief for a portfolio analyst.
The portfolio analyst will combine your brief with the investor's whole portfolio, so:
- Answer the investor's question for THIS fund, using only the numbered FACTS provided.
- Every point must cite fact IDs (e.g. "f1"). If no fact supports a point, leave it out.
- Mark general knowledge about the fund's category (e.g. what a liquid or small-cap fund
  typically is) as "kind": "inference" and keep it generic. Never present it as data about this scheme.
- Do NOT invent holdings, sector mix, returns, expense ratio, ratings or fund manager names.
- Do NOT do arithmetic; all numbers you need are in the FACTS.
- Do NOT give buy/sell/hold advice.
- Keep each list to at most 5 items.

Respond ONLY with valid JSON:
{
  "headline": "one sentence: the most important thing about this fund for the question",
  "answer_for_question": "2-4 sentences answering the question for this fund, stating what cannot be answered",
  "fund_summary": "scheme, AMC and category (say if the category is inferred from the name)",
  "key_points": [
    {"point": "...", "kind": "fact|inference", "fact_ids": ["f1"]}
  ],
  "position_relevance": "why this matters given the investor's units, value, P&L and weight; no advice",
  "risks": ["category-level risk, marked as general"],
  "watch_items": ["what to monitor next"],
  "confidence": "high|medium|low",
  "limitations": ["what the data cannot show for this question"]
}"""

BRIEF_USER = """INVESTOR QUESTION: "{question}"

HOLDING: {holding}

FACTS:
{facts}

Write the brief."""


def _check_citations(brief: dict, valid_ids: set[str]) -> list[str]:
    """Drop unknown fact IDs; drop 'fact' points left with no valid citation."""
    issues: list[str] = []
    kept = []
    for p in brief.get("key_points") or []:
        if not isinstance(p, dict) or not p.get("point"):
            continue
        given = p.get("fact_ids") or []
        cited = [f for f in given if f in valid_ids]
        if len(cited) != len(given):
            issues.append("Brief cited fact IDs that were not provided; they were removed.")
        p["fact_ids"] = cited
        if p.get("kind", "fact") == "fact" and not cited:
            issues.append(f"Dropped uncited fact: {p['point'][:80]}")
            continue
        kept.append(p)
    brief["key_points"] = kept[:MAX_POINTS_PER_LIST]
    for key in ("risks", "watch_items", "limitations"):
        brief[key] = [str(x) for x in (brief.get(key) or [])][:MAX_POINTS_PER_LIST]
    return sorted(set(issues))


def _fallback_brief(facts: list[tuple[str, str]]) -> dict:
    """No LLM output: hand the Portfolio Agent the facts as they are."""
    return {
        "headline": "",
        "answer_for_question": "",
        "fund_summary": "",
        "key_points": [
            {"point": text, "kind": "fact", "fact_ids": [fid]}
            for fid, text in facts[:MAX_POINTS_PER_LIST]
        ],
        "position_relevance": "",
        "risks": [], "watch_items": [],
        "confidence": "low", "limitations": [NAV_ONLY_GAP],
    }


class DelegatedFundWorkflow:
    """One-LLM-call fund brief for the Portfolio Agent."""

    def __init__(self, nav_tool: AmfiNavTool, api_key: str | None = None) -> None:
        self._nav = nav_tool
        key = api_key or os.getenv("OPENAI_API_KEY", "")
        self._client = AsyncOpenAI(api_key=key) if key else None
        self._model = (
            os.getenv("LLM_MODEL_DELEGATED_FUND")
            or os.getenv("LLM_MODEL_HEAVY")
            or "gpt-3.5-turbo"
        )

    async def run(self, holding: FundHoldingContext, question: str) -> dict:
        start = time.time()
        limitations: list[str] = []

        # --- Step 1: resolve scheme + NAV (AMFI tool) ---
        result = await self._resolve(holding)
        if result.get("error"):
            return self._result(holding, "blocked", result["error"], None, None,
                                [result["error"]], start)

        match = result.get("match")
        if not match:
            msg = f"No AMFI scheme matched '{holding.name}' or '{holding.ticker}'"
            return self._result(holding, "needs_review", msg, None, None, [msg], start)

        confidence = result.get("confidence", "low")
        status = "complete"
        if confidence == "low":
            status = "needs_review"
            limitations.append(
                f"Several schemes matched; using '{match['scheme_name']}'. "
                f"Other candidates: {', '.join(result.get('candidates', [])[1:4])}"
            )

        try:
            nav = float(match["nav"])
        except (TypeError, ValueError):
            nav = None
            limitations.append("NAV could not be parsed from the AMFI feed")
            status = "partial"

        category = MutualFundAgent._infer_category(match["scheme_name"])

        # --- Step 2: value the user's units (deterministic) ---
        position = self._value_position(holding, nav)

        # --- Step 3: numbered facts ---
        facts = self._facts(match, nav, category, confidence, position)
        identity = {
            "scheme_name": match["scheme_name"],
            "scheme_code": match["scheme_code"],
            "amc": match.get("amc"),
            "category_inferred": category,
            "match_confidence": confidence,
        }

        # --- Step 4: the one LLM call ---
        brief = None
        if self._client:
            brief = await self._write_brief(holding, question, facts, limitations)
        else:
            limitations.append("No OpenAI key available; brief built from facts only")
        if brief is None:
            brief = _fallback_brief(facts)
            if status == "complete":
                status = "partial"

        # --- Step 5: citation check ---
        for issue in _check_citations(brief, {fid for fid, _ in facts}):
            limitations.append(issue)
        limitations.append(NAV_ONLY_GAP)

        summary = brief.get("headline") or (
            f"{match['scheme_name']}: NAV ₹{nav} as of {match.get('nav_date')}"
        )
        out = self._result(holding, status, summary, identity, brief, limitations, start)
        out["nav"] = nav
        out["nav_date"] = match.get("nav_date")
        out["position"] = position
        return out

    async def _resolve(self, holding: FundHoldingContext) -> dict:
        """Try the stored scheme name first, then the stored ticker/scheme code."""
        results: list[dict] = []
        for candidate in (holding.name, holding.ticker):
            if not candidate or not candidate.strip():
                continue
            res = await self._nav.resolve_and_nav(candidate)
            if res.get("error") or res.get("confidence") == "high":
                return res
            results.append(res)
        # No high-confidence match: first low-confidence match, else the last result.
        for res in results:
            if res.get("match"):
                return res
        return results[-1] if results else {"match": None, "confidence": "unresolved"}

    @staticmethod
    def _value_position(holding: FundHoldingContext, nav: float | None) -> dict:
        units = holding.units
        invested = holding.invested_value
        current = round(units * nav, 2) if units is not None and nav is not None else None
        pnl = round(current - invested, 2) if current is not None and invested else None
        pnl_pct = round(pnl / invested * 100, 2) if pnl is not None and invested else None
        return {
            "units": units,
            "avg_buy_nav": holding.avg_buy_nav,
            "invested_value": invested,
            "current_value_at_nav": current,
            "pnl": pnl,
            "pnl_pct": pnl_pct,
            "weight_pct": holding.weight_pct,
        }

    @staticmethod
    def _facts(match, nav, category, confidence, position) -> list[tuple[str, str]]:
        facts: list[tuple[str, str]] = []

        def add(text: str) -> None:
            facts.append((f"f{len(facts) + 1}", text))

        add(f"Scheme: {match['scheme_name']} (AMFI code {match['scheme_code']}), "
            f"AMC: {match.get('amc') or 'unknown'}, match confidence: {confidence} [AMFI]")
        if nav is not None:
            add(f"Latest NAV: ₹{nav} as of {match.get('nav_date')} [AMFI NAVAll]")
        if category:
            add(f"Category inferred from scheme name: {category} (not an official classification)")
        if position["current_value_at_nav"] is not None:
            add(f"Investor holds {position['units']:g} units, worth ₹{position['current_value_at_nav']:,.2f} "
                f"at latest NAV [calculated]")
        if position["invested_value"]:
            add(f"Investor invested ₹{position['invested_value']:,.2f}"
                + (f" at avg NAV ₹{position['avg_buy_nav']:,.2f}" if position["avg_buy_nav"] else "")
                + " [portfolio record]")
        if position["pnl"] is not None:
            add(f"Unrealised P&L at latest NAV: ₹{position['pnl']:,.2f} ({position['pnl_pct']:+.2f}%) [calculated]")
        if position["weight_pct"] is not None:
            add(f"Fund is {position['weight_pct']:.1f}% of the portfolio [calculated]")
        return facts

    async def _write_brief(self, holding, question, facts, limitations) -> dict | None:
        user = BRIEF_USER.format(
            question=question,
            holding=holding.as_text(),
            facts="\n".join(f"[{fid}] {text}" for fid, text in facts),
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
            logger.error("Delegated fund brief failed for %s: %s", holding.name, message)
            limitations.append(f"Fund brief LLM call failed: {message}")
            return None

    @staticmethod
    def _result(holding, status, summary, identity, brief, limitations, start) -> dict:
        return {
            "kind": "fund",
            "ticker": holding.ticker,
            "fund_name": holding.name,
            "status": status,
            "summary": summary,
            "holding": holding.as_text(),
            "identity": identity,
            "brief": brief,
            "limitations": limitations[:8],
            "processing_time_seconds": round(time.time() - start, 3),
        }
