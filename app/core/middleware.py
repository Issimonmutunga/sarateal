"""Small ASGI middlewares: response headers and a request-size ceiling.

Written against the raw ASGI interface (not ``BaseHTTPMiddleware``) so they
add no buffering and leave WebSocket connections untouched.
"""

from __future__ import annotations

import json

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


# The largest honest request is a batch of 50 receipt payloads of 4 KiB each.
MAX_BODY_BYTES = 512 * 1024

# Reference data only changes with a release; let browsers and CDNs keep it.
_CACHEABLE_PREFIXES = ("/counties", "/products", "/markets")
_REFERENCE_CACHE = "public, max-age=3600, stale-while-revalidate=86400"


class ResponseHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool = True) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope["path"]
        method: str = scope["method"]

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")

                if self.hsts:
                    headers.setdefault(
                        "Strict-Transport-Security",
                        "max-age=63072000; includeSubDomains",
                    )

                if "cache-control" not in headers:
                    cacheable = (
                        method == "GET"
                        and message["status"] == 200
                        and path.startswith(_CACHEABLE_PREFIXES)
                    )
                    headers["Cache-Control"] = (
                        _REFERENCE_CACHE if cacheable else "no-store"
                    )

            await send(message)

        await self.app(scope, receive, send_with_headers)


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, *, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = dict(scope["headers"]).get(b"content-length")

        if declared is not None and (
            not declared.isdigit() or int(declared) > self.max_bytes
        ):
            await self._reject(send)
            return

        received = 0
        too_large = False
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received, too_large
            message = await receive()

            if message["type"] == "http.request":
                received += len(message.get("body", b""))

                # No Content-Length (chunked upload): count as it arrives and
                # stop reading the moment the ceiling is crossed.
                if received > self.max_bytes:
                    too_large = True
                    raise _BodyTooLarge

            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started

            # The framework may turn the aborted read into its own error
            # response; ours replaces it.
            if too_large and not response_started:
                return

            if message["type"] == "http.response.start":
                response_started = True

            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            pass

        if too_large and not response_started:
            await self._reject(send)

    async def _reject(self, send: Send) -> None:
        body = json.dumps(
            {
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request body is too large.",
                    "details": [],
                    "context": {"max_bytes": self.max_bytes},
                }
            }
        ).encode("utf-8")

        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
