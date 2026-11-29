"""User settings — per-user OpenAI API key.

The raw key is never stored in plaintext, never logged, and never returned.
GET reports only whether a key is set and a masked hint.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.state import app_state
from backend.auth.dependencies import get_current_user
from backend.auth.secrets import decrypt_secret, encrypt_secret, mask_key

router = APIRouter(prefix="/settings", tags=["Settings"])


class ApiKeyBody(BaseModel):
    api_key: str = Field(..., min_length=10, description="Your OpenAI API key (sk-...)")


class ApiKeyStatus(BaseModel):
    configured: bool
    masked: str | None = None


def _users():
    store = app_state.user_store
    if store is None:
        raise HTTPException(status_code=503, detail="User store not available")
    return store


@router.put("/openai-key", response_model=ApiKeyStatus, summary="Save your OpenAI key")
async def set_openai_key(body: ApiKeyBody, user: dict = Depends(get_current_user)) -> ApiKeyStatus:
    key = body.api_key.strip()
    if not key:
        raise HTTPException(status_code=422, detail="API key cannot be empty")
    _users().set_api_key(user["user_id"], encrypt_secret(key))
    return ApiKeyStatus(configured=True, masked=mask_key(key))


@router.get("/openai-key", response_model=ApiKeyStatus, summary="Whether a key is set")
async def get_openai_key(user: dict = Depends(get_current_user)) -> ApiKeyStatus:
    encrypted = _users().get_api_key(user["user_id"])
    if not encrypted:
        return ApiKeyStatus(configured=False)
    plain = decrypt_secret(encrypted)
    return ApiKeyStatus(configured=bool(plain), masked=mask_key(plain) if plain else None)


@router.delete("/openai-key", summary="Remove your saved key")
async def delete_openai_key(user: dict = Depends(get_current_user)) -> dict:
    _users().clear_api_key(user["user_id"])
    return {"status": "cleared"}
