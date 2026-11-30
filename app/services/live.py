"""Ephemeral, presence-only community rooms and private messages.

Design rules:

* You can only talk to members who are online at the same time.
* Nothing is persisted. Messages pass through memory and are forwarded to
  whoever is connected right now; when you disconnect, it is gone.
* Only signed-in (phone-verified) members can connect. They appear under a
  chosen name plus a short tag derived from their pseudonym, never a number.
* Private messages are end-to-end encrypted in the browser (ECDH P-256 +
  AES-GCM). The server only relays ciphertext it cannot read.
* Public rooms hide phone numbers, rate-limit posting and let members mute
  abusers together: enough distinct reports mute someone in that room.
"""

from __future__ import annotations

import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from app.core.security import SlidingWindowLimiter
from app.dataset import COUNTIES, PRODUCTS


MAX_TEXT_CHARS = 500
MAX_CIPHERTEXT_CHARS = 12_000
MAX_ROOMS_PER_MEMBER = 6
MUTE_SECONDS = 30 * 60
REPORT_THRESHOLD = 3

_COUNTY_BY_CODE = {county.code: county.name for county in COUNTIES}
_PRODUCT_BY_ID = {str(product.id): product.name for product in PRODUCTS}

_HANDLE = re.compile(r"^[A-Za-z][A-Za-z0-9 _.\-]{1,19}$")
_PHONE_LIKE = re.compile(r"(?<!\w)\+?\d(?:[\s.\-]?\d){8,}(?!\w)")
_B64 = re.compile(r"^[A-Za-z0-9_\-+/=]+$")


class Socket(Protocol):
    async def send_json(self, data: Any) -> None: ...

    async def close(self, code: int = 1000) -> None: ...


def room_label(room_id: str) -> str | None:
    if room_id == "general":
        return "All of Kenya"

    kind, _, key = room_id.partition(":")

    if kind == "county" and key in _COUNTY_BY_CODE:
        return f"{_COUNTY_BY_CODE[key]} County"

    if kind == "product" and key in _PRODUCT_BY_ID:
        return f"{_PRODUCT_BY_ID[key]} growers & buyers"

    return None


def clean_handle(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None

    handle = " ".join(unicodedata.normalize("NFKC", raw).split())

    return handle if _HANDLE.match(handle) else None


def clean_text(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None

    text = "".join(
        ch for ch in unicodedata.normalize("NFKC", raw)
        if ch in "\n\t" or unicodedata.category(ch)[0] != "C"
    ).strip()

    if not text or len(text) > MAX_TEXT_CHARS:
        return None

    return _PHONE_LIKE.sub("[number hidden: share it in a private message]", text)


def clean_public_key(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None

    if raw.get("kty") != "EC" or raw.get("crv") != "P-256":
        return None

    x, y = raw.get("x"), raw.get("y")

    if not all(isinstance(v, str) and 30 <= len(v) <= 64 and _B64.match(v) for v in (x, y)):
        return None

    return {"kty": "EC", "crv": "P-256", "x": x, "y": y}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(eq=False)
class Member:
    id: str
    handle: str
    public_key: dict[str, str]
    socket: Socket
    rooms: set[str] = field(default_factory=set)
    blocked: set[str] = field(default_factory=set)

    @property
    def display(self) -> str:
        return f"{self.handle}#{self.id[-4:]}"

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.display, "key": self.public_key}


class LiveHub:
    def __init__(self) -> None:
        self.members: dict[str, Member] = {}
        self.rooms: dict[str, set[str]] = {}
        self._reports: dict[tuple[str, str], set[str]] = {}
        self._mutes: dict[tuple[str, str], float] = {}
        self._limiter = SlidingWindowLimiter(limit=6, window_seconds=10)

    # Connection lifecycle -------------------------------------------------

    async def connect(self, member: Member) -> None:
        previous = self.members.get(member.id)

        if previous is not None:
            await self._send(previous, {"type": "replaced"})
            await self.disconnect(previous)

            try:
                await previous.socket.close(code=4001)
            except Exception:
                pass

        self.members[member.id] = member
        await self._send(
            member,
            {
                "type": "welcome",
                "you": member.public(),
                "rooms": self.room_summary(),
            },
        )

    async def disconnect(self, member: Member) -> None:
        if self.members.get(member.id) is not member:
            return

        for room_id in list(member.rooms):
            await self._leave(member, room_id, announce_rooms=False)

        del self.members[member.id]
        await self._broadcast_rooms()

    # Message handling -----------------------------------------------------

    async def handle(self, member: Member, message: Any) -> None:
        if not isinstance(message, dict):
            await self._error(member, "bad-message", "Messages must be JSON objects.")
            return

        kind = message.get("type")

        if kind == "ping":
            await self._send(member, {"type": "pong"})
        elif kind == "join":
            await self._join(member, message.get("room"))
        elif kind == "leave":
            room_id = message.get("room")

            if isinstance(room_id, str) and room_id in member.rooms:
                await self._leave(member, room_id)
        elif kind == "say":
            await self._say(member, message.get("room"), message.get("text"))
        elif kind == "dm":
            await self._dm(member, message)
        elif kind == "report":
            await self._report(member, message.get("room"), message.get("member"))
        elif kind == "block":
            target = message.get("member")

            if isinstance(target, str) and target != member.id and len(member.blocked) < 500:
                member.blocked.add(target)
        else:
            await self._error(member, "unknown-type", "Unknown message type.")

    async def _join(self, member: Member, room_id: Any) -> None:
        if not isinstance(room_id, str) or room_label(room_id) is None:
            await self._error(member, "unknown-room", "That room doesn't exist.")
            return

        if room_id in member.rooms:
            return

        if len(member.rooms) >= MAX_ROOMS_PER_MEMBER:
            await self._error(
                member, "too-many-rooms", f"You can be in {MAX_ROOMS_PER_MEMBER} rooms at once."
            )
            return

        occupants = self.rooms.setdefault(room_id, set())
        others = [self.members[mid] for mid in occupants if mid in self.members]

        occupants.add(member.id)
        member.rooms.add(room_id)

        await self._send(
            member,
            {
                "type": "presence",
                "room": room_id,
                "label": room_label(room_id),
                "members": [other.public() for other in others],
            },
        )

        for other in others:
            await self._send(other, {"type": "joined", "room": room_id, "member": member.public()})

        await self._broadcast_rooms()

    async def _leave(self, member: Member, room_id: str, *, announce_rooms: bool = True) -> None:
        member.rooms.discard(room_id)
        occupants = self.rooms.get(room_id, set())
        occupants.discard(member.id)

        if not occupants:
            self.rooms.pop(room_id, None)
            self._forget_room(room_id)

        for other_id in list(occupants):
            other = self.members.get(other_id)

            if other is not None:
                await self._send(other, {"type": "left", "room": room_id, "member": member.id})

        if announce_rooms:
            await self._broadcast_rooms()

    async def _say(self, member: Member, room_id: Any, raw_text: Any) -> None:
        if not isinstance(room_id, str) or room_id not in member.rooms:
            await self._error(member, "not-in-room", "Join the room before posting.")
            return

        if self._muted_until(room_id, member.id) > time.monotonic():
            await self._error(
                member, "muted", "Members in this room have muted you for a while."
            )
            return

        text = clean_text(raw_text)

        if text is None:
            await self._error(
                member, "bad-text", f"Messages must be 1–{MAX_TEXT_CHARS} characters."
            )
            return

        if not self._limiter.hit(member.id):
            await self._error(member, "slow-down", "You're posting too fast. Wait a moment.")
            return

        payload = {
            "type": "message",
            "room": room_id,
            "id": secrets.token_hex(6),
            "from": {"id": member.id, "name": member.display},
            "text": text,
            "at": _now_iso(),
        }

        for other_id in list(self.rooms.get(room_id, ())):
            other = self.members.get(other_id)

            if other is not None and member.id not in other.blocked:
                await self._send(other, payload)

    async def _dm(self, member: Member, message: dict[str, Any]) -> None:
        target_id = message.get("to")
        iv, ciphertext = message.get("iv"), message.get("ct")

        if not (
            isinstance(iv, str) and 8 <= len(iv) <= 32 and _B64.match(iv)
            and isinstance(ciphertext, str) and 0 < len(ciphertext) <= MAX_CIPHERTEXT_CHARS
            and _B64.match(ciphertext)
        ):
            await self._error(member, "bad-dm", "Encrypted message is malformed.")
            return

        target = self.members.get(target_id) if isinstance(target_id, str) else None

        if target is None or target.id == member.id:
            await self._error(member, "offline", "That person is no longer online.")
            return

        if member.id in target.blocked:
            # Don't reveal the block; it looks the same as going offline.
            await self._error(member, "offline", "That person is no longer online.")
            return

        if not self._limiter.hit(member.id):
            await self._error(member, "slow-down", "You're sending too fast. Wait a moment.")
            return

        await self._send(
            target,
            {
                "type": "dm",
                "id": secrets.token_hex(6),
                "from": member.public(),
                "iv": iv,
                "ct": ciphertext,
                "at": _now_iso(),
            },
        )
        await self._send(member, {"type": "dm-sent", "to": target.id, "ref": message.get("ref")})

    async def _report(self, member: Member, room_id: Any, target_id: Any) -> None:
        if (
            not isinstance(room_id, str)
            or not isinstance(target_id, str)
            or room_id not in member.rooms
            or target_id == member.id
            or target_id not in self.rooms.get(room_id, ())
        ):
            return

        reporters = self._reports.setdefault((room_id, target_id), set())
        reporters.add(member.id)
        member.blocked.add(target_id)

        room_size = len(self.rooms.get(room_id, ()))
        threshold = min(REPORT_THRESHOLD, max(2, room_size // 2))

        if len(reporters) >= threshold:
            self._mutes[(room_id, target_id)] = time.monotonic() + MUTE_SECONDS
            self._reports.pop((room_id, target_id), None)
            target = self.members.get(target_id)
            name = target.display if target else "A member"

            for other_id in list(self.rooms.get(room_id, ())):
                other = self.members.get(other_id)

                if other is not None:
                    await self._send(
                        other,
                        {
                            "type": "notice",
                            "room": room_id,
                            "text": f"{name} was muted here for 30 minutes after reports from members.",
                        },
                    )

    # Helpers --------------------------------------------------------------

    def _muted_until(self, room_id: str, member_id: str) -> float:
        until = self._mutes.get((room_id, member_id), 0.0)

        if until and until <= time.monotonic():
            self._mutes.pop((room_id, member_id), None)
            return 0.0

        return until

    def _forget_room(self, room_id: str) -> None:
        for key in [key for key in self._reports if key[0] == room_id]:
            self._reports.pop(key, None)

    def room_summary(self) -> list[dict[str, Any]]:
        summary = {"general": 0}
        summary.update({room_id: len(ids) for room_id, ids in self.rooms.items()})

        return [
            {"id": room_id, "label": room_label(room_id), "online": count}
            for room_id, count in sorted(summary.items(), key=lambda item: (-item[1], item[0]))
        ]

    async def _broadcast_rooms(self) -> None:
        payload = {"type": "rooms", "rooms": self.room_summary(), "online": len(self.members)}

        for member in list(self.members.values()):
            await self._send(member, payload)

    async def _error(self, member: Member, code: str, text: str) -> None:
        await self._send(member, {"type": "error", "code": code, "message": text})

    async def _send(self, member: Member, payload: dict[str, Any]) -> None:
        try:
            await member.socket.send_json(payload)
        except Exception:
            # A dead socket is cleaned up by its own receive loop.
            pass

    def reset(self) -> None:
        self.members.clear()
        self.rooms.clear()
        self._reports.clear()
        self._mutes.clear()
        self._limiter.reset()


hub = LiveHub()
