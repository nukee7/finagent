"""Portfolio and Position models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class PositionType(str, Enum):
    EQUITY = "equity"
    MUTUAL_FUND = "mutual_fund"


@dataclass
class Position:
    position_id: str
    ticker: str
    name: str
    position_type: PositionType = PositionType.EQUITY
    exchange: str = "BSE"
    quantity: float = 0.0
    avg_buy_price: float = 0.0
    current_price: float | None = None
    sector: str | None = None
    isin: str | None = None
    account: str = "default"
    added_at: datetime = field(default_factory=datetime.now)
    notes: str | None = None

    @property
    def invested_value(self) -> float:
        return self.quantity * self.avg_buy_price

    @property
    def current_value(self) -> float | None:
        if self.current_price is not None:
            return self.quantity * self.current_price
        return None


@dataclass
class Portfolio:
    portfolio_id: str
    user_id: str
    name: str = "My Portfolio"
    base_currency: str = "INR"
    positions: list[Position] = field(default_factory=list)
    as_of: datetime = field(default_factory=datetime.now)
    investment_horizon: str | None = None
    risk_tolerance: str | None = None
    objectives: str | None = None

    @property
    def total_invested(self) -> float:
        return sum(p.invested_value for p in self.positions)

    @property
    def total_current_value(self) -> float | None:
        values = [p.current_value for p in self.positions if p.current_value is not None]
        return sum(values) if values else None

    @property
    def position_count(self) -> int:
        return len(self.positions)

    def get_position(self, position_id: str) -> Position | None:
        for p in self.positions:
            if p.position_id == position_id:
                return p
        return None

    def get_positions_by_ticker(self, ticker: str) -> list[Position]:
        return [p for p in self.positions if p.ticker.upper() == ticker.upper()]
