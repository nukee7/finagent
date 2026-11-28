"""Portfolio routes — view portfolio, manage positions, refresh prices."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.auth.dependencies import get_current_user
from backend.api.state import app_state

router = APIRouter()


# --- Schemas ---

class AddPositionRequest(BaseModel):
    ticker: str = Field(..., examples=["RELIANCE"])
    name: str = Field(..., examples=["Reliance Industries Ltd."])
    quantity: float = Field(..., gt=0, examples=[50])
    avg_buy_price: float = Field(..., gt=0, examples=[2450.0])
    position_type: str = Field(default="equity")
    exchange: str = Field(default="BSE")
    sector: str | None = Field(default=None, examples=["Oil & Gas"])
    isin: str | None = Field(default=None)
    account: str = Field(default="default")
    notes: str | None = Field(default=None)


class UpdatePositionRequest(BaseModel):
    quantity: float | None = Field(default=None, gt=0)
    avg_buy_price: float | None = Field(default=None, gt=0)
    current_price: float | None = Field(default=None, gt=0)
    sector: str | None = Field(default=None)
    notes: str | None = Field(default=None)


class PositionResponse(BaseModel):
    position_id: str
    ticker: str
    name: str
    position_type: str
    exchange: str
    quantity: float
    avg_buy_price: float
    current_price: float | None
    invested_value: float
    current_value: float | None
    sector: str | None
    account: str
    notes: str | None


class PortfolioResponse(BaseModel):
    portfolio_id: str
    user_id: str
    name: str
    base_currency: str
    position_count: int
    total_invested: float
    total_current_value: float | None
    as_of: str
    positions: list[PositionResponse]


def _pos_response(p) -> PositionResponse:
    return PositionResponse(
        position_id=p.position_id, ticker=p.ticker, name=p.name,
        position_type=p.position_type.value, exchange=p.exchange,
        quantity=p.quantity, avg_buy_price=p.avg_buy_price,
        current_price=p.current_price,
        invested_value=round(p.invested_value, 2),
        current_value=round(p.current_value, 2) if p.current_value else None,
        sector=p.sector, account=p.account, notes=p.notes,
    )


# --- Routes ---

@router.get("", response_model=PortfolioResponse, summary="View your portfolio")
async def get_portfolio(user: dict = Depends(get_current_user)) -> PortfolioResponse:
    portfolio = app_state.portfolio_store.get_or_create_portfolio(user["user_id"])
    return PortfolioResponse(
        portfolio_id=portfolio.portfolio_id, user_id=portfolio.user_id,
        name=portfolio.name, base_currency=portfolio.base_currency,
        position_count=portfolio.position_count,
        total_invested=round(portfolio.total_invested, 2),
        total_current_value=round(portfolio.total_current_value, 2) if portfolio.total_current_value else None,
        as_of=str(portfolio.as_of),
        positions=[_pos_response(p) for p in portfolio.positions],
    )


@router.get("/positions", response_model=list[PositionResponse], summary="List positions")
async def list_positions(user: dict = Depends(get_current_user)) -> list[PositionResponse]:
    portfolio = app_state.portfolio_store.get_or_create_portfolio(user["user_id"])
    return [_pos_response(p) for p in portfolio.positions]


@router.post("/positions", response_model=PositionResponse, status_code=201, summary="Add a position")
async def add_position(body: AddPositionRequest, user: dict = Depends(get_current_user)) -> PositionResponse:
    position = app_state.portfolio_store.add_position(
        user_id=user["user_id"], ticker=body.ticker, name=body.name,
        quantity=body.quantity, avg_buy_price=body.avg_buy_price,
        position_type=body.position_type, exchange=body.exchange,
        sector=body.sector, isin=body.isin, account=body.account, notes=body.notes,
    )
    return _pos_response(position)


@router.put("/positions/{position_id}", response_model=PositionResponse, summary="Update a position")
async def update_position(position_id: str, body: UpdatePositionRequest, user: dict = Depends(get_current_user)) -> PositionResponse:
    position = app_state.portfolio_store.update_position(
        user_id=user["user_id"], position_id=position_id,
        quantity=body.quantity, avg_buy_price=body.avg_buy_price,
        current_price=body.current_price, sector=body.sector, notes=body.notes,
    )
    if not position:
        raise HTTPException(status_code=404, detail="Position not found")
    return _pos_response(position)


@router.delete("/positions/{position_id}", summary="Remove a position")
async def delete_position(position_id: str, user: dict = Depends(get_current_user)) -> dict:
    removed = app_state.portfolio_store.remove_position(user["user_id"], position_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Position not found")
    return {"status": "removed", "position_id": position_id}


@router.post("/refresh-prices", summary="Refresh live prices")
async def refresh_prices(user: dict = Depends(get_current_user)) -> dict:
    portfolio = app_state.portfolio_store.get_portfolio(user["user_id"])
    if not portfolio or not portfolio.positions:
        raise HTTPException(status_code=400, detail="No positions to refresh")
    if not app_state.price_fetcher:
        raise HTTPException(status_code=503, detail="Price fetcher not available")

    tickers = [p.ticker for p in portfolio.positions]
    results = await app_state.price_fetcher.get_prices(tickers)

    updated, errors = 0, []
    for pr in results:
        if pr.current_price is not None:
            for p in portfolio.positions:
                if p.ticker.upper() == pr.ticker.upper():
                    p.current_price = pr.current_price
                    updated += 1
        elif pr.error:
            errors.append(f"{pr.ticker}: {pr.error}")

    return {
        "status": "refreshed", "positions_updated": updated,
        "total_positions": len(portfolio.positions),
        "total_invested": round(portfolio.total_invested, 2),
        "total_current_value": round(portfolio.total_current_value, 2) if portfolio.total_current_value else None,
        "errors": errors or None,
    }
