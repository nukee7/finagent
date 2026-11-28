"""In-memory user store."""

from __future__ import annotations

import uuid

from backend.models.user import User
from backend.auth.passwords import hash_password, verify_password


class UserStore:
    def __init__(self) -> None:
        self._users: dict[str, User] = {}
        self._email_index: dict[str, str] = {}

    def sign_up(self, email: str, name: str, password: str) -> User:
        email_lower = email.lower().strip()
        if email_lower in self._email_index:
            raise ValueError(f"Email '{email_lower}' is already registered")

        user_id = uuid.uuid4().hex[:12]
        user = User(
            user_id=user_id, email=email_lower,
            name=name.strip(), password_hash=hash_password(password),
        )
        self._users[user_id] = user
        self._email_index[email_lower] = user_id
        return user

    def sign_in(self, email: str, password: str) -> User | None:
        email_lower = email.lower().strip()
        user_id = self._email_index.get(email_lower)
        if not user_id:
            return None
        user = self._users.get(user_id)
        if not user or not user.is_active:
            return None
        if not verify_password(password, user.password_hash):
            return None
        return user

    def get_user(self, user_id: str) -> User | None:
        return self._users.get(user_id)
