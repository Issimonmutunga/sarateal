import asyncio
import json
import re

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import get_settings
from app.core.exceptions import SaratealError
from app.services.auth import verify_session
from app.services.live import Member, clean_handle, clean_public_key, hub


router = APIRouter(tags=["live"])

HELLO_TIMEOUT_SECONDS = 10
MAX_FRAME_CHARS = 16_000


def origin_allowed(origin: str | None) -> bool:
    # Non-browser clients send no Origin; they still need a valid token.
    if origin is None:
        return True

    settings = get_settings()

    if origin in settings.cors_origins:
        return True

    return bool(settings.cors_origin_regex and re.fullmatch(settings.cors_origin_regex, origin))


@router.get("/live/rooms")
def read_live_rooms():
    return {"rooms": hub.room_summary(), "online": len(hub.members)}


@router.websocket("/live")
async def live_socket(websocket: WebSocket):
    if not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=4003)
        return

    await websocket.accept()

    try:
        raw = await asyncio.wait_for(websocket.receive_text(), HELLO_TIMEOUT_SECONDS)
        hello = json.loads(raw) if len(raw) <= MAX_FRAME_CHARS else None
    except (asyncio.TimeoutError, ValueError, WebSocketDisconnect):
        await _close(websocket, 4000)
        return

    if not isinstance(hello, dict) or hello.get("type") != "hello":
        await _reject(websocket, "bad-hello", "Say hello first.")
        return

    try:
        session = verify_session(hello.get("token") or "")
    except SaratealError as error:
        await _reject(websocket, "unauthorized", error.message, close_code=4401)
        return

    handle = clean_handle(hello.get("name"))
    public_key = clean_public_key(hello.get("key"))

    if handle is None:
        await _reject(
            websocket,
            "bad-name",
            "Names are 2–20 letters, numbers, spaces, dots, dashes or underscores.",
        )
        return

    if public_key is None:
        await _reject(websocket, "bad-key", "Your browser didn't send a valid encryption key.")
        return

    member = Member(
        id=session.member_id,
        handle=handle,
        public_key=public_key,
        socket=websocket,
    )
    await hub.connect(member)

    try:
        while True:
            raw = await websocket.receive_text()

            if len(raw) > MAX_FRAME_CHARS:
                await _close(websocket, 1009)
                break

            try:
                message = json.loads(raw)
            except ValueError:
                message = None

            await hub.handle(member, message)
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(member)


async def _reject(
    websocket: WebSocket, reason: str, message: str, *, close_code: int = 4000
) -> None:
    try:
        await websocket.send_json({"type": "error", "code": reason, "message": message})
    except Exception:
        pass

    await _close(websocket, close_code)


async def _close(websocket: WebSocket, code: int) -> None:
    try:
        await websocket.close(code=code)
    except Exception:
        pass
