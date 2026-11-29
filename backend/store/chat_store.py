"""In-memory chat store.

Holds chats and their messages per user. A Postgres-backed variant with the
same interface lives in postgres_chat_store.py.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.models.chat import Chat, Message


class ChatStore:
    def __init__(self) -> None:
        self._chats: dict[str, Chat] = {}
        self._messages: dict[str, list[Message]] = {}

    def create_chat(self, user_id: str, mode: str, title: str, subject: str | None = None) -> Chat:
        chat = Chat(
            chat_id=uuid.uuid4().hex[:12],
            user_id=user_id,
            mode=mode,
            title=title.strip() or mode,
            subject=(subject.strip() if subject else None),
        )
        self._chats[chat.chat_id] = chat
        self._messages[chat.chat_id] = []
        return chat

    def list_chats(self, user_id: str) -> list[Chat]:
        chats = [c for c in self._chats.values() if c.user_id == user_id]
        return sorted(chats, key=lambda c: c.created_at, reverse=True)

    def get_chat(self, user_id: str, chat_id: str) -> Chat | None:
        chat = self._chats.get(chat_id)
        if not chat or chat.user_id != user_id:
            return None
        return chat

    def delete_chat(self, user_id: str, chat_id: str) -> bool:
        chat = self.get_chat(user_id, chat_id)
        if not chat:
            return False
        self._chats.pop(chat_id, None)
        self._messages.pop(chat_id, None)
        return True

    def list_messages(self, chat_id: str) -> list[Message]:
        return list(self._messages.get(chat_id, []))

    def add_message(self, chat_id: str, role: str, content: str, extra: dict | None = None) -> Message:
        message = Message(
            message_id=uuid.uuid4().hex[:12],
            chat_id=chat_id,
            role=role,
            content=content,
            extra=extra or {},
        )
        self._messages.setdefault(chat_id, []).append(message)
        return message

    def close(self) -> None:  # symmetry with Postgres store
        pass
