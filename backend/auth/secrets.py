"""Symmetric encryption for user secrets (e.g. their OpenAI API key).

Keys are never stored in plaintext. We encrypt with Fernet using a key
derived from APP_SECRET_KEY (falls back to JWT_SECRET). Rotating that env
value invalidates stored secrets, which is the intended safe behaviour.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    seed = os.getenv("APP_SECRET_KEY") or os.getenv("JWT_SECRET", "dev-secret-change-in-production")
    # Derive a 32-byte urlsafe key deterministically from the seed.
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def mask_key(plaintext: str) -> str:
    """Show only enough to recognise the key, never the body."""
    if not plaintext:
        return ""
    tail = plaintext[-4:]
    return f"sk-…{tail}"
