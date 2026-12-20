"""PostgreSQL portfolio store with one portfolio per user."""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.models.portfolio import Portfolio, Position, PositionType


class PostgresPortfolioStore:
    """Persist portfolios and positions while matching ``PortfolioStore``'s API."""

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
                CREATE TABLE IF NOT EXISTS portfolios (
                    portfolio_id VARCHAR(12) PRIMARY KEY,
                    user_id VARCHAR(12) NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,
                    name TEXT NOT NULL DEFAULT 'My Portfolio',
                    base_currency VARCHAR(3) NOT NULL DEFAULT 'INR',
                    investment_horizon TEXT,
                    risk_tolerance TEXT,
                    objectives TEXT,
                    as_of TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    position_id VARCHAR(12) PRIMARY KEY,
                    portfolio_id VARCHAR(12) NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
                    ticker TEXT NOT NULL,
                    name TEXT NOT NULL,
                    position_type TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT 'BSE',
                    quantity DOUBLE PRECISION NOT NULL,
                    avg_buy_price DOUBLE PRECISION NOT NULL,
                    current_price DOUBLE PRECISION,
                    sector TEXT,
                    isin TEXT,
                    account TEXT NOT NULL DEFAULT 'default',
                    added_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    notes TEXT
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_positions_portfolio ON positions(portfolio_id)"
            )

    @staticmethod
    def _portfolio_from_row(row: tuple, positions: list[Position]) -> Portfolio:
        return Portfolio(
            portfolio_id=row[0], user_id=row[1], name=row[2], base_currency=row[3],
            investment_horizon=row[4], risk_tolerance=row[5], objectives=row[6],
            as_of=row[7], positions=positions,
        )

    @staticmethod
    def _position_from_row(row: tuple) -> Position:
        return Position(
            position_id=row[0], ticker=row[1], name=row[2],
            position_type=PositionType(row[3]), exchange=row[4], quantity=row[5],
            avg_buy_price=row[6], current_price=row[7], sector=row[8], isin=row[9],
            account=row[10], added_at=row[11], notes=row[12],
        )

    def get_or_create_portfolio(self, user_id: str) -> Portfolio:
        portfolio = self.get_portfolio(user_id)
        if portfolio:
            return portfolio
        portfolio_id = uuid.uuid4().hex[:12]
        with self._connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO portfolios (portfolio_id, user_id) VALUES (%s, %s)",
                (portfolio_id, user_id),
            )
        return self.get_portfolio(user_id)  # type: ignore[return-value]

    def get_portfolio(self, user_id: str) -> Portfolio | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT portfolio_id, user_id, name, base_currency, investment_horizon,
                       risk_tolerance, objectives, as_of
                FROM portfolios WHERE user_id = %s
                """,
                (user_id,),
            )
            portfolio_row = cursor.fetchone()
            if not portfolio_row:
                return None
            cursor.execute(
                """
                SELECT position_id, ticker, name, position_type, exchange, quantity,
                       avg_buy_price, current_price, sector, isin, account, added_at, notes
                FROM positions WHERE portfolio_id = %s ORDER BY added_at
                """,
                (portfolio_row[0],),
            )
            positions = [self._position_from_row(row) for row in cursor.fetchall()]
        return self._portfolio_from_row(portfolio_row, positions)

    def add_position(self, user_id: str, ticker: str, name: str, quantity: float,
                     avg_buy_price: float, position_type: str = "equity",
                     exchange: str = "BSE", sector: str | None = None,
                     isin: str | None = None, account: str = "default",
                     notes: str | None = None) -> Position:
        portfolio = self.get_or_create_portfolio(user_id)
        position = Position(
            position_id=uuid.uuid4().hex[:12], ticker=ticker.upper().strip(), name=name.strip(),
            position_type=PositionType(position_type), exchange=exchange.upper().strip(),
            quantity=quantity, avg_buy_price=avg_buy_price, sector=sector, isin=isin,
            account=account, notes=notes,
        )
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO positions (position_id, portfolio_id, ticker, name, position_type,
                    exchange, quantity, avg_buy_price, current_price, sector, isin, account, added_at, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (position.position_id, portfolio.portfolio_id, position.ticker, position.name,
                 position.position_type.value, position.exchange, position.quantity, position.avg_buy_price,
                 position.current_price, position.sector, position.isin, position.account,
                 position.added_at, position.notes),
            )
            cursor.execute(
                "UPDATE portfolios SET as_of = %s, updated_at = %s WHERE portfolio_id = %s",
                (datetime.now(), datetime.now(), portfolio.portfolio_id),
            )
        return position

    def remove_position(self, user_id: str, position_id: str) -> bool:
        portfolio = self.get_portfolio(user_id)
        if not portfolio:
            return False
        with self._connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM positions WHERE position_id = %s AND portfolio_id = %s",
                (position_id, portfolio.portfolio_id),
            )
            removed = cursor.rowcount > 0
            if removed:
                cursor.execute(
                    "UPDATE portfolios SET as_of = %s, updated_at = %s WHERE portfolio_id = %s",
                    (datetime.now(), datetime.now(), portfolio.portfolio_id),
                )
        return removed

    def update_position(self, user_id: str, position_id: str,
                        quantity: float | None = None, avg_buy_price: float | None = None,
                        current_price: float | None = None, sector: str | None = None,
                        notes: str | None = None) -> Position | None:
        portfolio = self.get_portfolio(user_id)
        if not portfolio:
            return None
        position = portfolio.get_position(position_id)
        if not position:
            return None
        if quantity is not None:
            position.quantity = quantity
        if avg_buy_price is not None:
            position.avg_buy_price = avg_buy_price
        if current_price is not None:
            position.current_price = current_price
        if sector is not None:
            position.sector = sector
        if notes is not None:
            position.notes = notes
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE positions SET quantity = %s, avg_buy_price = %s, current_price = %s,
                    sector = %s, notes = %s WHERE position_id = %s AND portfolio_id = %s
                """,
                (position.quantity, position.avg_buy_price, position.current_price,
                 position.sector, position.notes, position_id, portfolio.portfolio_id),
            )
            cursor.execute(
                "UPDATE portfolios SET as_of = %s, updated_at = %s WHERE portfolio_id = %s",
                (datetime.now(), datetime.now(), portfolio.portfolio_id),
            )
        return position

    def close(self) -> None:
        self._connection.close()