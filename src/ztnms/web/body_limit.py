"""Ceiling on request bodies.

FastAPI reads a form completely before the route checks the session, so without a ceiling anyone
who reaches the port can fill memory and ``/tmp``. Without a session only the sign-in form fits.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ztnms.core import auth
from ztnms.web.deps import SESSION_COOKIE
from ztnms.web.state import WebState

ANONYMOUS_MAX = 64 * 1024
FLOOR_MB = 32  # selections of a whole catalog, imports
OVERHEAD = 4 * 1024 * 1024  # multipart framing and the other fields
TOO_LARGE = "La petición es demasiado grande."


async def _ceiling(scope: Scope) -> int:
    request = Request(scope)
    state: WebState = request.app.state.zt
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return ANONYMOUS_MAX
    async with state.session_factory() as db:
        info = await auth.resolve_session(
            db, token, idle_timeout=timedelta(minutes=state.settings.session_idle_min)
        )
        await db.commit()
    if info is None:
        return ANONYMOUS_MAX
    s = state.settings
    biggest = max(FLOOR_MB, s.docs_max_mb, s.import_max_mb)
    if "mibdb" in state.modules.names:
        from ztnms.modules.mibdb.imports import MibdbSettings

        biggest = max(biggest, MibdbSettings().max_upload_mb)
    return biggest * 1024 * 1024 + OVERHEAD


class BodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length", b"")
        limit: int | None = None
        if declared.isdigit() and int(declared) > ANONYMOUS_MAX:
            limit = await _ceiling(scope)
            if int(declared) > limit:
                await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
                return
        total = 0

        async def counted() -> Message:  # a chunked or lying request is counted as it arrives
            nonlocal total, limit
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > ANONYMOUS_MAX:
                    if limit is None:
                        limit = await _ceiling(scope)
                    if total > limit:
                        raise HTTPException(413, TOO_LARGE)
            return message

        await self.app(scope, counted, send)
