from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import client_ip
from app.core.exceptions import ValidationError
from app.core.security import RateLimitedError, SlidingWindowLimiter
from app.services.live import hub
from app.services.presence import CELL_FINE_ZOOM, CELL_MIN_PEOPLE, presence


router = APIRouter(prefix="/presence", tags=["presence"])

# Generous on purpose: Kenyan mobile networks put many people behind one
# carrier IP (CGNAT). This only stops floods, not ordinary shared use.
PINGS_PER_IP_PER_MINUTE = 240
_ip_limiter = SlidingWindowLimiter(limit=PINGS_PER_IP_PER_MINUTE, window_seconds=60)


class Ping(BaseModel):
    id: str = Field(min_length=16, max_length=64)
    leaving: bool = False
    # A coarse map square chosen on the device, sent only by people who opted
    # in to appear on the map. Never a coordinate.
    cell: str | None = Field(default=None, max_length=32)
    # Ask for the people-per-square list along with the counts.
    want_cells: bool = False


def _counts(with_cells: bool = False) -> dict[str, object]:
    body: dict[str, object] = {"active": presence.active(), "in_community": len(hub.members)}

    if with_cells:
        body["cells"] = [[cell, count] for cell, count in presence.cells()]
        body["cell_zoom"] = CELL_FINE_ZOOM
        body["min_people"] = CELL_MIN_PEOPLE

    return body


@router.get("")
def read_presence():
    return _counts()


@router.post("")
def ping_presence(body: Ping, request: Request):
    if not presence.valid_id(body.id):
        raise ValidationError(message="Invalid presence id.")

    if body.cell is not None and not presence.valid_cell(body.cell):
        raise ValidationError(message="Invalid map cell.")

    if body.leaving:
        presence.leave(body.id)
        return _counts()

    if not _ip_limiter.hit(client_ip(request)):
        raise RateLimitedError(message="Too many presence pings.")

    presence.ping(body.id, cell=body.cell)

    return _counts(body.want_cells)


def reset_presence_state() -> None:
    presence.reset()
    _ip_limiter.reset()
