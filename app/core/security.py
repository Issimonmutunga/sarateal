"""Stateless signing primitives.

Sarateal keeps no user table. Identity is carried in HMAC-signed tokens and
members are addressed by a keyed pseudonym of their phone number, so the
server never stores (or echoes) the number itself.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import deque
from functools import lru_cache
from typing import Any

from app.core.config import get_settings
from app.core.exceptions import ErrorCode, SaratealError


logger = logging.getLogger(__name__)


class AuthenticationError(SaratealError):
    status_code = 401
    error_code = ErrorCode.UNAUTHORIZED_ACTION


class RateLimitedError(SaratealError):
    status_code = 429
    error_code = ErrorCode.BUSINESS_RULE_VIOLATION


class NotConfiguredError(SaratealError):
    status_code = 503
    error_code = ErrorCode.INTERNAL_ERROR


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


@lru_cache
def auth_secret() -> bytes:
    settings = get_settings()

    if settings.auth_secret:
        return settings.auth_secret.encode("utf-8")

    if settings.is_development:
        logger.warning(
            "AUTH_SECRET is not set; using a random development secret. "
            "Sessions will not survive a restart."
        )
        return secrets.token_bytes(32)

    raise NotConfiguredError(
        message="Sign-in is not configured on this server.",
        context={"missing": "AUTH_SECRET"},
    )


def _mac(purpose: str, message: bytes) -> bytes:
    # Domain-separate every use of the shared secret.
    key = hmac.new(auth_secret(), purpose.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(key, message, hashlib.sha256).digest()


def keyed_digest(purpose: str, value: str) -> str:
    return b64url_encode(_mac(purpose, value.encode("utf-8")))


def sign_token(purpose: str, claims: dict[str, Any]) -> str:
    body = b64url_encode(
        json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = b64url_encode(_mac(purpose, body.encode("ascii")))
    return f"{body}.{signature}"


def verify_token(purpose: str, token: str) -> dict[str, Any]:
    invalid = AuthenticationError(message="Your sign-in is invalid or has expired.")

    if not isinstance(token, str) or token.count(".") != 1 or len(token) > 4096:
        raise invalid

    body, signature = token.split(".")

    try:
        expected = _mac(purpose, body.encode("ascii"))
        provided = b64url_decode(signature)
    except (ValueError, UnicodeEncodeError):
        raise invalid from None

    if not hmac.compare_digest(expected, provided):
        raise invalid

    try:
        claims = json.loads(b64url_decode(body))
    except (ValueError, UnicodeDecodeError):
        raise invalid from None

    if not isinstance(claims, dict):
        raise invalid

    expires_at = claims.get("exp")

    if not isinstance(expires_at, int) or expires_at < int(time.time()):
        raise invalid

    return claims


_KENYA_LOCAL = re.compile(r"^0([17]\d{8})$")
_KENYA_INTL = re.compile(r"^(?:\+?254)([17]\d{8})$")
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(raw: str) -> str | None:
    """Return an E.164 number, accepting common Kenyan formats."""

    if not isinstance(raw, str):
        return None

    compact = re.sub(r"[\s().-]", "", raw)

    if match := _KENYA_LOCAL.match(compact):
        return f"+254{match.group(1)}"

    if match := _KENYA_INTL.match(compact):
        return f"+254{match.group(1)}"

    if _E164.match(compact):
        return compact

    return None


_MEMBER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def member_id_for_phone(phone: str) -> str:
    """Stable, non-reversible pseudonym for a phone number."""

    digest = _mac("member", phone.encode("utf-8"))
    number = int.from_bytes(digest[:10], "big")
    chars = []

    for _ in range(12):
        number, index = divmod(number, len(_MEMBER_ALPHABET))
        chars.append(_MEMBER_ALPHABET[index])

    return "m_" + "".join(chars)


class SlidingWindowLimiter:
    """In-memory limiter. Resets on restart, which is acceptable for a
    single-instance deployment; use a shared store if you scale out."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._buckets: dict[str, deque] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, *, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now

        with self._lock:
            bucket = self._buckets.setdefault(key, deque())

            while bucket and current - bucket[0] >= self.window:
                bucket.popleft()

            if len(bucket) >= self.limit:
                return False

            bucket.append(current)

            if len(self._buckets) > 50_000:
                self._prune(current)

            return True

    def _prune(self, current: float) -> None:
        stale = [
            key
            for key, bucket in self._buckets.items()
            if not bucket or current - bucket[-1] >= self.window
        ]

        for key in stale:
            del self._buckets[key]

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
