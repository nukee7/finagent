"""PostgreSQL-backed chat store. Same interface as the in-memory ChatStore."""

from __future__ import annotations

import json
import uuid

from backend.models.chat import Chat, Message


class PostgresChatStore:
    def __init__(self, database_url: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL is set, but the PostgreSQL driver is unavailable. "
                "Install the project requirements (psycopg[binary])."
            ) from exc

        self._psycopg = psycopg
        self._connection = psycopg.connect(database_url, autocommit=True)
        self._create_schema()

    def _create_schema(self) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS chats (
                    chat_id VARCHAR(12) PRIMARY KEY,
                    user_id VARCHAR(12) NOT NULL,
                    mode TEXT NOT NULL,
                    title TEXT NOT NULL,
                    subject TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    message_id VARCHAR(12) PRIMARY KEY,
                    chat_id VARCHAR(12) NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    extra JSONB NOT NULL DEFAULT '{}',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(user_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, created_at)"
            )

    def create_chat(self, user_id: str, mode: str, title: str, subject: str | None = None) -> Chat:
        chat = Chat(
            chat_id=uuid.uuid4().hex[:12],
            user_id=user_id,
            mode=mode,
            title=title.strip() or mode,
            subject=(subject.strip() if subject else None),
        )
        with self._connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO chats (chat_id, user_id, mode, title, subject, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (chat.chat_id, chat.user_id, chat.mode, chat.title, chat.subject, chat.created_at),
            )
        return chat

    @staticmethod
    def _to_chat(row: tuple) -> Chat:
        return Chat(chat_id=row[0], user_id=row[1], mode=row[2], title=row[3],
                    subject=row[4], created_at=row[5])

    def list_chats(self, user_id: str) -> list[Chat]:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT chat_id, user_id, mode, title, subject, created_at"
                " FROM chats WHERE user_id = %s ORDER BY created_at DESC",
                (user_id,),
            )
            return [self._to_chat(r) for r in cursor.fetchall()]

    def get_chat(self, user_id: str, chat_id: str) -> Chat | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT chat_id, user_id, mode, title, subject, created_at"
                " FROM chats WHERE chat_id = %s AND user_id = %s",
                (chat_id, user_id),
            )
            row = cursor.fetchone()
        return self._to_chat(row) if row else None

    def delete_chat(self, user_id: str, chat_id: str) -> bool:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM chats WHERE chat_id = %s AND user_id = %s",
                (chat_id, user_id),
            )
            return cursor.rowcount > 0

    def list_messages(self, chat_id: str) -> list[Message]:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT message_id, chat_id, role, content, extra, created_at"
                " FROM messages WHERE chat_id = %s ORDER BY created_at ASC",
                (chat_id,),
            )
            rows = cursor.fetchall()
        return [
            Message(
                message_id=r[0], chat_id=r[1], role=r[2], content=r[3],
                extra=r[4] if isinstance(r[4], dict) else json.loads(r[4] or "{}"),
                created_at=r[5],
            )
            for r in rows
        ]

    def add_message(self, chat_id: str, role: str, content: str, extra: dict | None = None) -> Message:
        message = Message(
            message_id=uuid.uuid4().hex[:12],
            chat_id=chat_id, role=role, content=content, extra=extra or {},
        )
        with self._connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO messages (message_id, chat_id, role, content, extra, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (message.message_id, chat_id, role, content,
                 json.dumps(message.extra), message.created_at),
            )
        return message

    def close(self) -> None:
        self._connection.close()
