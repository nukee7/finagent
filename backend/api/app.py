"""FastAPI backend server.

Serves:
- Auth routes (/auth/signup, /auth/signin)
- Portfolio CRUD (/portfolio, /portfolio/positions)
- Query route (/query) — delegates to Portfolio Agent
- Health check (/health)

Run with:
    python -m backend
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.routes_auth import router as auth_router
from backend.api.routes_portfolio import router as portfolio_router
from backend.api.routes_query import router as query_router
from backend.api.routes_chat import router as chat_router
from backend.api.routes_settings import router as settings_router
from backend.api.state import app_state

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Starting Backend API")
    app_state.initialize()
    logger.info("Backend initialized")
    yield
    app_state.shutdown()
    logger.info("Backend shut down")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Portfolio Research System",
        description="Manage your portfolio and get evidence-based investment research.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router, prefix="/auth", tags=["Authentication"])
    app.include_router(portfolio_router, prefix="/portfolio", tags=["Portfolio"])
    app.include_router(query_router, tags=["Research"])
    app.include_router(chat_router)
    app.include_router(settings_router)

    return app
