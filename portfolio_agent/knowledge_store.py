"""Persistent research context for the Portfolio Agent.

The query-scoped ``PortfolioKnowledgeBase`` is assembled from this store. The
store keeps source-backed company and fund artifacts by portfolio and
instrument so collectors run only when relevant context is missing or stale.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol


class PortfolioKnowledgeStore(Protocol):
    """Storage boundary for reusable portfolio research context."""

    def get_fresh_artifact(
        self, portfolio_id: str, kind: str, instrument_key: str,
    ) -> dict | None:
        """Return an artifact only while its explicit freshness deadline holds."""

    def save_artifact(
        self,
        portfolio_id: str,
        kind: str,
        instrument_key: str,
        artifact: dict,
        expires_at: datetime,
    ) -> None:
        """Upsert a source-backed research artifact and its provenance metadata."""

    def close(self) -> None:
        """Release storage resources if applicable."""


class InMemoryPortfolioKnowledgeStore:
    """Process-local fallback for development without a configured database."""

    def __init__(self) -> None:
        self._artifacts: dict[tuple[str, str, str], dict] = {}

    def get_fresh_artifact(
        self, portfolio_id: str, kind: str, instrument_key: str,
    ) -> dict | None:
        record = self._artifacts.get((portfolio_id, kind, instrument_key.upper()))
        if not record or record["expires_at"] <= datetime.now(UTC):
            return None
        return dict(record["artifact"])

    def save_artifact(
        self,
        portfolio_id: str,
        kind: str,
        instrument_key: str,
        artifact: dict,
        expires_at: datetime,
    ) -> None:
        stored = dict(artifact)
        stored["knowledge"] = {
            "storage": "memory",
            "cached_at": datetime.now(UTC).isoformat(),
            "expires_at": expires_at.isoformat(),
        }
        self._artifacts[(portfolio_id, kind, instrument_key.upper())] = {
            "artifact": stored,
            "expires_at": expires_at,
        }

    def close(self) -> None:
        pass


def artifact_expiry(kind: str, now: datetime | None = None) -> datetime:
    """Default freshness policy for reusable research artifacts.

    Company evidence/news is refreshed daily. AMFI NAV is published daily, so
    fund context is also refreshed daily. This policy is intentionally kept at
    the storage boundary for later per-source freshness rules.
    """
    now = now or datetime.now(UTC)
    ttl = timedelta(days=1) if kind in {"company", "fund"} else timedelta(hours=1)
    return now + ttl