"""Request body size cap, enforced before the app parses anything.

Pydantic's per-field limits only apply after the whole body is read and parsed, so a client
could still make the server buffer hundreds of megabytes first. This ASGI middleware refuses
oversized bodies in two ways:

* ``Content-Length`` over the limit is answered with 413 immediately, reading nothing;
* a body with no/forged length (chunked) is counted as it streams and aborted with 413 the
  moment it passes the limit.

Pure ASGI (not ``BaseHTTPMiddleware``) so it never buffers or breaks streaming responses.
"""

from __future__ import annotations

from collections.abc import Callable

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LimitForPath = Callable[[str], int]

_TOO_LARGE = "Request body too large"


class MaxBodySizeMiddleware:
    def __init__(self, app: ASGIApp, *, limit_for_path: LimitForPath) -> None:
        self.app = app
        self._limit_for_path = limit_for_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit_for_path(scope["path"])
        declared = _declared_length(scope)
        if declared is not None and declared > limit:
            await self._reject(scope, receive, send, limit)
            return

        received = 0

        async def counting_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # An HTTPException is what FastAPI's body parsing re-raises untouched,
                    # so it reaches the exception handler as a real 413.
                    raise HTTPException(status_code=413, detail=_TOO_LARGE)
            return message

        await self.app(scope, counting_receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        response = JSONResponse(
            status_code=413,
            content={"detail": f"{_TOO_LARGE} (limit {limit} bytes)"},
            headers={"Connection": "close"},
        )
        await response(scope, receive, send)


def _declared_length(scope: Scope) -> int | None:
    for name, value in scope["headers"]:
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None
