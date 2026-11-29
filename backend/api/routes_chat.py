"""Chat routes.

A chat is created with a fixed mode. All questions in that chat are answered
in that mode. The mode cannot change after creation.

  POST   /chats                      create a chat (mode fixed here)
  GET    /chats                      list the user's chats
  DELETE /chats/{chat_id}            delete a chat
  GET    /chats/{chat_id}/messages   message history
  POST   /chats/{chat_id}/messages   ask a question, get an answer
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.state import app_state
from backend.auth.dependencies import get_current_user
from backend.models.chat import CHAT_MODES
from backend.services.agents import run_mode

router = APIRouter(prefix="/chats", tags=["Chat"])


# --- Schemas ---

class CreateChatRequest(BaseModel):
    mode: Literal["portfolio", "company", "mutual_fund"]
    title: str | None = Field(default=None, max_length=120)
    subject: str | None = Field(
        default=None,
        description="Company/fund name. Required for company and mutual_fund modes.",
    )


class ChatResponse(BaseModel):
    chat_id: str
    mode: str
    title: str
    subject: str | None
    created_at: str


class MessageResponse(BaseModel):
    message_id: str
    role: str
    content: str
    extra: dict = {}
    created_at: str


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1)


class AskResponse(BaseModel):
    user_message: MessageResponse
    assistant_message: MessageResponse


def _chat_out(chat) -> ChatResponse:
    return ChatResponse(
        chat_id=chat.chat_id, mode=chat.mode, title=chat.title,
        subject=chat.subject, created_at=str(chat.created_at),
    )


def _msg_out(msg) -> MessageResponse:
    return MessageResponse(
        message_id=msg.message_id, role=msg.role, content=msg.content,
        extra=msg.extra, created_at=str(msg.created_at),
    )


def _store():
    store = app_state.chat_store
    if store is None:
        raise HTTPException(status_code=503, detail="Chat store not available")
    return store


# --- Routes ---

@router.post("", response_model=ChatResponse, status_code=201, summary="Create a chat")
async def create_chat(body: CreateChatRequest, user: dict = Depends(get_current_user)) -> ChatResponse:
    if body.mode not in CHAT_MODES:
        raise HTTPException(status_code=422, detail="Unknown mode")

    subject = (body.subject or "").strip() or None
    if body.mode in ("company", "mutual_fund") and not subject:
        noun = "fund" if body.mode == "mutual_fund" else "company"
        raise HTTPException(status_code=422, detail=f"A {noun} is required for this mode.")

    default_title = subject or {"portfolio": "My portfolio"}.get(body.mode, body.mode)
    chat = _store().create_chat(
        user_id=user["user_id"], mode=body.mode,
        title=(body.title or default_title), subject=subject,
    )
    return _chat_out(chat)


@router.get("", response_model=list[ChatResponse], summary="List chats")
async def list_chats(user: dict = Depends(get_current_user)) -> list[ChatResponse]:
    return [_chat_out(c) for c in _store().list_chats(user["user_id"])]


@router.delete("/{chat_id}", summary="Delete a chat")
async def delete_chat(chat_id: str, user: dict = Depends(get_current_user)) -> dict:
    if not _store().delete_chat(user["user_id"], chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"status": "deleted", "chat_id": chat_id}


@router.get("/{chat_id}/messages", response_model=list[MessageResponse], summary="Message history")
async def get_messages(chat_id: str, user: dict = Depends(get_current_user)) -> list[MessageResponse]:
    store = _store()
    if not store.get_chat(user["user_id"], chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    return [_msg_out(m) for m in store.list_messages(chat_id)]


@router.post("/{chat_id}/messages", response_model=AskResponse, summary="Ask in this chat")
async def ask(chat_id: str, body: AskRequest, user: dict = Depends(get_current_user)) -> AskResponse:
    store = _store()
    chat = store.get_chat(user["user_id"], chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    # Mode comes from the chat, never from the client.
    answer = await run_mode(
        mode=chat.mode, question=body.question,
        user_id=user["user_id"], subject=chat.subject,
    )

    user_msg = store.add_message(chat_id, "user", body.question)
    extra = {
        "key_findings": answer.get("key_findings", []),
        "risks_and_limitations": answer.get("risks_and_limitations", []),
        "follow_up_questions": answer.get("follow_up_questions", []),
        "intent": answer.get("intent"),
    }
    assistant_msg = store.add_message(chat_id, "assistant", answer.get("answer", ""), extra)
    return AskResponse(user_message=_msg_out(user_msg), assistant_message=_msg_out(assistant_msg))
