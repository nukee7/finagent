"""Delegated mutual-fund research workflow — owned by the Portfolio Agent.

When the Portfolio Agent needs research on a held fund, it runs this workflow
instead of the full Mutual Fund Agent. It gathers AMFI NAV and deterministic
position facts for the shared portfolio knowledge base. It does not plan or
synthesize a fund-level answer.

Steps:
  1. Resolve scheme + latest NAV      (Mutual Fund Agent tool, AMFI)
  2. Value the user's units at NAV    (deterministic arithmetic)
  3. Build numbered facts             (deterministic)
  4. Return numbered facts as a knowledge artifact

Position value and P&L are computed deterministically here. AMFI gives NAV
only, so holdings, sector mix, returns and expense ratio are declared gaps.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from mutual_fund_agent.agent import MutualFundAgent
from tools.mutual_fund_agent import AmfiNavTool

logger = logging.getLogger(__name__)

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


class DelegatedFundWorkflow:
    """Tool-only mutual-fund research collector for the Portfolio Agent."""

    def __init__(self, nav_tool: AmfiNavTool, api_key: str | None = None) -> None:
        self._nav = nav_tool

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

        # --- Step 4: return facts; no delegated LLM or synthesis ---
        limitations.append(NAV_ONLY_GAP)

        summary = f"{match['scheme_name']}: NAV ₹{nav} as of {match.get('nav_date')}"
        out = self._result(holding, status, summary, identity, None, limitations, start)
        out["nav"] = nav
        out["nav_date"] = match.get("nav_date")
        out["position"] = position
        out["facts"] = [{"fact_id": fact_id, "text": text} for fact_id, text in facts]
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
