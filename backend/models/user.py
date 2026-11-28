"""User model for authentication."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class User:
    user_id: str
    email: str
    name: str
    password_hash: str
    created_at: datetime = field(default_factory=datetime.now)
    is_active: bool = True
