"""REST of the ``selfhealth`` module: ``GET /api/v1/system/health`` (M9, ADR-042)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from ztnms.core import auth
from ztnms.modules.selfhealth import health
from ztnms.web.deps import DB, require_permission

api = APIRouter()
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("selfhealth.view"))]


@api.get("/health")
async def system_health(db: DB, _info: Viewer) -> JSONResponse:
    """The system's own health by subsystem (poller, db, trapd, discovery).

    200 when everything is ``ok`` (or there is no data yet), 503 when any component is degraded."""
    body: dict[str, Any] = await health.report(db)
    return JSONResponse(body, status_code=503 if body["status"] == "degraded" else 200)
