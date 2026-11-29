"""PostgreSQL-backed user storage for the backend."""

from __future__ import annotations

import uuid
from datetime import datetime

from backend.auth.passwords import hash_password, verify_password
from backend.models.user import User


class PostgresUserStore:
    """Persist users in PostgreSQL while matching ``UserStore``'s interface."""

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
                CREATE TABLE IF NOT EXISTS users (
                    user_id VARCHAR(12) PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    is_active BOOLEAN NOT NULL DEFAULT TRUE,
                    openai_key_encrypted TEXT
                )
                """
            )
            # Add the column for pre-existing tables (no-op if already present).
            cursor.execute(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS openai_key_encrypted TEXT"
            )

    @staticmethod
    def _to_user(row: tuple) -> User:
        return User(
            user_id=row[0],
            email=row[1],
            name=row[2],
            password_hash=row[3],
            created_at=row[4],
            is_active=row[5],
        )

    def sign_up(self, email: str, name: str, password: str) -> User:
        """Register a user, rejecting duplicate email addresses."""
        email_lower = email.lower().strip()
        user = User(
            user_id=uuid.uuid4().hex[:12],
            email=email_lower,
            name=name.strip(),
            password_hash=hash_password(password),
        )
        try:
            with self._connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users (user_id, email, name, password_hash, created_at, is_active)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user.user_id,
                        user.email,
                        user.name,
                        user.password_hash,
                        user.created_at,
                        user.is_active,
                    ),
                )
        except self._psycopg.errors.UniqueViolation as exc:
            raise ValueError(f"Email '{email_lower}' is already registered") from exc
        return user

    def sign_in(self, email: str, password: str) -> User | None:
        """Authenticate an active user by email and password."""
        user = self.get_by_email(email)
        if not user or not user.is_active or not verify_password(password, user.password_hash):
            return None
        return user

    def get_user(self, user_id: str) -> User | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, email, name, password_hash, created_at, is_active
                FROM users WHERE user_id = %s
                """,
                (user_id,),
            )
            row = cursor.fetchone()
        return self._to_user(row) if row else None

    def get_by_email(self, email: str) -> User | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, email, name, password_hash, created_at, is_active
                FROM users WHERE email = %s
                """,
                (email.lower().strip(),),
            )
            row = cursor.fetchone()
        return self._to_user(row) if row else None

    # --- per-user OpenAI key (stored encrypted) ---

    def set_api_key(self, user_id: str, encrypted_key: str) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "UPDATE users SET openai_key_encrypted = %s WHERE user_id = %s",
                (encrypted_key, user_id),
            )

    def get_api_key(self, user_id: str) -> str | None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT openai_key_encrypted FROM users WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
        return row[0] if row and row[0] else None

    def clear_api_key(self, user_id: str) -> None:
        with self._connection.cursor() as cursor:
            cursor.execute(
                "UPDATE users SET openai_key_encrypted = NULL WHERE user_id = %s",
                (user_id,),
            )

    def close(self) -> None:
        self._connection.close()
