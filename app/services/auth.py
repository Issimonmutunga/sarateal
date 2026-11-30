"""Phone + SMS one-time-code sign-in without a user database.

* The code challenge is a signed token handed to the client; it carries the
  member pseudonym, a nonce and an HMAC of the code, never the code itself.
* Successful verification returns a signed session token whose subject is the
  member pseudonym. The phone number is never stored or returned.
* Anti-replay and attempt counters live in memory for the challenge lifetime.
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.exceptions import ErrorDetail, ValidationError
from app.core.security import (
    AuthenticationError,
    RateLimitedError,
    SlidingWindowLimiter,
    keyed_digest,
    member_id_for_phone,
    normalize_phone,
    sign_token,
    verify_token,
)
from app.services.sms import SmsSender, build_sms_sender


OTP_PURPOSE = "otp"
SESSION_PURPOSE = "session"

_phone_limiter = SlidingWindowLimiter(limit=3, window_seconds=600)
_ip_request_limiter = SlidingWindowLimiter(limit=10, window_seconds=3600)
_ip_verify_limiter = SlidingWindowLimiter(limit=30, window_seconds=600)


class _ChallengeLedger:
    def __init__(self) -> None:
        self._attempts: dict[str, int] = {}
        self._expiry: dict[str, int] = {}
        self._used: set[str] = set()
        self._lock = threading.Lock()

    def _prune(self, now: int) -> None:
        for nonce in [n for n, exp in self._expiry.items() if exp < now]:
            self._expiry.pop(nonce, None)
            self._attempts.pop(nonce, None)
            self._used.discard(nonce)

    def register_attempt(self, nonce: str, expires_at: int, max_attempts: int) -> None:
        now = int(time.time())

        with self._lock:
            self._prune(now)

            if nonce in self._used:
                raise AuthenticationError(message="This code has already been used.")

            attempts = self._attempts.get(nonce, 0) + 1

            if attempts > max_attempts:
                raise AuthenticationError(
                    message="Too many wrong codes. Request a new code."
                )

            self._attempts[nonce] = attempts
            self._expiry[nonce] = expires_at

    def consume(self, nonce: str) -> None:
        with self._lock:
            self._used.add(nonce)

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()
            self._expiry.clear()
            self._used.clear()


_ledger = _ChallengeLedger()


@dataclass(frozen=True)
class OtpChallenge:
    challenge: str
    expires_in: int
    sent_to: str
    delivery: str
    dev_code: str | None = None


@dataclass(frozen=True)
class Session:
    token: str
    member_id: str
    expires_at: int


def _mask_phone(phone: str) -> str:
    return f"{phone[:5]}{'•' * max(len(phone) - 8, 0)}{phone[-3:]}"


def _invalid_phone(raw: str) -> ValidationError:
    return ValidationError(
        message="Enter a valid phone number, for example 0712 345 678.",
        details=[ErrorDetail(field="phone", message="Invalid phone number.", value=raw)],
    )


def request_otp(
    raw_phone: str,
    *,
    client_ip: str,
    sender: SmsSender | None = None,
) -> OtpChallenge:
    settings = get_settings()
    phone = normalize_phone(raw_phone)

    if phone is None:
        raise _invalid_phone(raw_phone)

    if not _ip_request_limiter.hit(client_ip) or not _phone_limiter.hit(phone):
        raise RateLimitedError(
            message="Too many code requests. Please wait a few minutes and try again."
        )

    sms = sender or build_sms_sender(settings)
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_urlsafe(16)
    expires_at = int(time.time()) + settings.otp_ttl_seconds

    challenge = sign_token(
        OTP_PURPOSE,
        {
            "m": member_id_for_phone(phone),
            "n": nonce,
            "c": keyed_digest("otp-code", f"{nonce}:{code}"),
            "exp": expires_at,
        },
    )

    sms.send(
        phone,
        f"Your Sarateal code is {code}. It expires in "
        f"{settings.otp_ttl_seconds // 60} minutes. Never share it with anyone.",
    )

    return OtpChallenge(
        challenge=challenge,
        expires_in=settings.otp_ttl_seconds,
        sent_to=_mask_phone(phone),
        delivery="console" if sms.is_console else "sms",
        # Only ever exposed when codes are not actually delivered by SMS.
        dev_code=code if sms.is_console and settings.is_development else None,
    )


def verify_otp(challenge: str, code: str, *, client_ip: str) -> Session:
    settings = get_settings()

    if not _ip_verify_limiter.hit(client_ip):
        raise RateLimitedError(message="Too many attempts. Please wait and try again.")

    claims = verify_token(OTP_PURPOSE, challenge)
    nonce = claims.get("n")
    member_id = claims.get("m")
    expected = claims.get("c")

    if not all(isinstance(value, str) for value in (nonce, member_id, expected)):
        raise AuthenticationError(message="Your sign-in is invalid or has expired.")

    _ledger.register_attempt(nonce, claims["exp"], settings.otp_max_attempts)

    cleaned = "".join(ch for ch in str(code) if ch.isdigit())
    provided = keyed_digest("otp-code", f"{nonce}:{cleaned}")

    if len(cleaned) != 6 or not hmac.compare_digest(provided, expected):
        raise AuthenticationError(message="That code is not correct.")

    _ledger.consume(nonce)

    return issue_session(member_id)


def issue_session(member_id: str) -> Session:
    settings = get_settings()
    now = int(time.time())
    expires_at = now + settings.session_ttl_hours * 3600
    token = sign_token(
        SESSION_PURPOSE,
        {"sub": member_id, "iat": now, "exp": expires_at},
    )

    return Session(token=token, member_id=member_id, expires_at=expires_at)


def verify_session(token: str) -> Session:
    claims = verify_token(SESSION_PURPOSE, token)
    member_id = claims.get("sub")

    if not isinstance(member_id, str) or not member_id.startswith("m_"):
        raise AuthenticationError(message="Your sign-in is invalid or has expired.")

    return Session(token=token, member_id=member_id, expires_at=claims["exp"])


def reset_auth_state() -> None:
    _phone_limiter.reset()
    _ip_request_limiter.reset()
    _ip_verify_limiter.reset()
    _ledger.reset()
