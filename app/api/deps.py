from fastapi import Request

from app.core.security import AuthenticationError
from app.services.auth import Session, verify_session


def client_ip(request: Request) -> str:
    # Render terminates TLS in front of the app and appends the caller to
    # X-Forwarded-For; the last hop is the one its proxy observed.
    forwarded = request.headers.get("x-forwarded-for")

    if forwarded:
        return forwarded.split(",")[-1].strip()

    return request.client.host if request.client else "unknown"


def require_session(request: Request) -> Session:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")

    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError(message="Please sign in first.")

    return verify_session(token.strip())
