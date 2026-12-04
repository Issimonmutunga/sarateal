from fastapi import Request

from app.core.security import AuthenticationError, RateLimitedError, SlidingWindowLimiter
from app.services.auth import Session, verify_session


def client_ip(request: Request) -> str:
    # Render terminates TLS in front of the app and appends the caller to
    # X-Forwarded-For; the last hop is the one its proxy observed.
    forwarded = request.headers.get("x-forwarded-for")

    if forwarded:
        return forwarded.split(",")[-1].strip()

    return request.client.host if request.client else "unknown"


# Weather lookups cost an upstream call. The app caches each place for hours,
# so this is far above honest use, even for many people behind one mobile
# carrier address, and only stops the API being used as a free relay.
WEATHER_REQUESTS_PER_IP_PER_MINUTE = 120
_weather_limiter = SlidingWindowLimiter(
    limit=WEATHER_REQUESTS_PER_IP_PER_MINUTE, window_seconds=60
)


def weather_rate_limit(request: Request) -> None:
    if not _weather_limiter.hit(client_ip(request)):
        raise RateLimitedError(
            message="Too many weather requests. Try again in a minute."
        )


def reset_weather_rate_limit() -> None:
    _weather_limiter.reset()


def require_session(request: Request) -> Session:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")

    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError(message="Please sign in first.")

    return verify_session(token.strip())
