"""Household link tokens: 128 random bits, stored only as a SHA-256 hash."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

# token_urlsafe(16) gives 22 characters of base64url.
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")


def new_token() -> str:
    return secrets.token_urlsafe(16)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def well_formed(token: str) -> bool:
    return bool(TOKEN_RE.fullmatch(token))


def form_key(secret: bytes, token: str) -> str:
    """A per-household value the guest form must echo back, so a POST needs the page first."""
    return hmac.new(secret, b"form:" + token_hash(token), hashlib.sha256).hexdigest()


def form_key_ok(secret: bytes, token: str, value: str) -> bool:
    return hmac.compare_digest(form_key(secret, token), value or "")
