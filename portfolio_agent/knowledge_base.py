"""Query-scoped shared knowledge base for the Portfolio Agent.

The portfolio agent owns planning and final synthesis. Delegated workflows only
add sourced research artifacts here; they never interpret or plan independently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class PortfolioKnowledgeBase:
    """Common context assembled during one portfolio-agent query.

    This intentionally keeps raw, attributable research separate from the
    portfolio agent's final interpretation. A persistent store can later reuse
    the same schema without changing delegated workflow contracts.
    """

    portfolio_snapshot: dict[str, Any] = field(default_factory=dict)
    calculations: dict[str, Any] = field(default_factory=dict)
    research_artifacts: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def set_portfolio_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.portfolio_snapshot = snapshot

    def add_calculation(self, name: str, result: dict[str, Any]) -> None:
        self.calculations[name] = result

    def add_research_artifact(self, artifact: dict[str, Any]) -> None:
        """Add a tool-produced artifact with a stable source and status."""
        self.research_artifacts.append(artifact)

    def as_dict(self) -> dict[str, Any]:
        """Return only JSON-safe context for the portfolio brain."""
        return {
            "created_at": self.created_at.isoformat(),
            "portfolio_snapshot": self.portfolio_snapshot,
            "calculations": self.calculations,
            "research_artifacts": self.research_artifacts,
        }
