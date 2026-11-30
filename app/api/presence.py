from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import client_ip
from app.core.exceptions import ValidationError
from app.core.security import RateLimitedError, SlidingWindowLimiter
from app.services.live import hub
from app.services.presence import presence


router = APIRouter(prefix="/presence", tags=["presence"])

# Generous on purpose: Kenyan mobile networks put many people behind one
# carrier IP (CGNAT). This only stops floods, not ordinary shared use.
PINGS_PER_IP_PER_MINUTE = 240
_ip_limiter = SlidingWindowLimiter(limit=PINGS_PER_IP_PER_MINUTE, window_seconds=60)


class Ping(BaseModel):
    id: str = Field(min_length=16, max_length=64)
    leaving: bool = False


def _counts() -> dict[str, int]:
    return {"active": presence.active(), "in_community": len(hub.members)}


@router.get("")
def read_presence():
    return _counts()


@router.post("")
def ping_presence(body: Ping, request: Request):
    if not presence.valid_id(body.id):
        raise ValidationError(message="Invalid presence id.")

    if body.leaving:
        presence.leave(body.id)
        return _counts()

    if not _ip_limiter.hit(client_ip(request)):
        raise RateLimitedError(message="Too many presence pings.")

    presence.ping(body.id)

    return _counts()


def reset_presence_state() -> None:
    presence.reset()
    _ip_limiter.reset()
