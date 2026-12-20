"""PostgreSQL implementation of reusable portfolio research storage."""

from __future__ import annotations

import json
from datetime import UTC, datetime


class PostgresPortfolioKnowledgeStore:
    """Persist current source-backed artifacts by portfolio and instrument."""

    def __init__(self, database_url: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("DATABASE_URL is set, but psycopg is unavailable.") from exc
        self._connection = psycopg.connect(database_url, autocommit=True)
        self._create_schema()

    def _create_schema(self) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS portfolio_knowledge_artifacts (
                    portfolio_id VARCHAR(12) NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    instrument_key TEXT NOT NULL,
                    artifact JSONB NOT NULL,
                    collected_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMPTZ NOT NULL,
                    PRIMARY KEY (portfolio_id, kind, instrument_key)
                )
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_portfolio_knowledge_freshness
                ON portfolio_knowledge_artifacts (portfolio_id, expires_at)
                """
            )

    def get_fresh_artifact(
        self, portfolio_id: str, kind: str, instrument_key: str,
    ) -> dict | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT artifact, collected_at, expires_at
                FROM portfolio_knowledge_artifacts
                WHERE portfolio_id = %s AND kind = %s AND instrument_key = %s
                  AND expires_at > CURRENT_TIMESTAMP
                """,
                (portfolio_id, kind, instrument_key.upper()),
            )
            row = cursor.fetchone()
        if not row:
            return None
        artifact = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        artifact["knowledge"] = {
            "storage": "postgres",
            "cached_at": row[1].astimezone(UTC).isoformat(),
            "expires_at": row[2].astimezone(UTC).isoformat(),
        }
        return artifact

    def save_artifact(
        self,
        portfolio_id: str,
        kind: str,
        instrument_key: str,
        artifact: dict,
        expires_at: datetime,
    ) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO portfolio_knowledge_artifacts
                    (portfolio_id, kind, instrument_key, artifact, collected_at, expires_at)
                VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, %s)
                ON CONFLICT (portfolio_id, kind, instrument_key) DO UPDATE SET
                    artifact = EXCLUDED.artifact,
                    collected_at = CURRENT_TIMESTAMP,
                    expires_at = EXCLUDED.expires_at
                """,
                (portfolio_id, kind, instrument_key.upper(), json.dumps(artifact), expires_at),
            )

    def close(self) -> None:
        self._connection.close()