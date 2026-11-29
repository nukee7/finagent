"""Chat and message models.

A chat has a fixed mode chosen at creation. Messages belong to a chat.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# Allowed chat modes. Kept here so both store and routes share one source.
CHAT_MODES = ("portfolio", "company", "mutual_fund")


@dataclass
class Message:
    message_id: str
    chat_id: str
    role: str                      # "user" or "assistant"
    content: str
    extra: dict = field(default_factory=dict)   # findings, research, etc. (assistant only)
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class Chat:
    chat_id: str
    user_id: str
    mode: str                      # one of CHAT_MODES, fixed for the chat's life
    title: str
    subject: str | None = None     # company/fund name for non-portfolio modes
    created_at: datetime = field(default_factory=datetime.now)
