"""Health endpoints (no authentication): liveness and readiness."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from ztnms.core.logging import get_logger
from ztnms.core.migrations import migration_status
from ztnms.web.deps import get_state

router = APIRouter(tags=["health"])
log = get_logger("ztnms.health")


@router.get("/health")
async def health(request: Request) -> dict[str, str]:
    return {"status": "ok", "version": get_state(request).version}


@router.get("/health/ready")
async def ready(request: Request) -> JSONResponse:
    state = get_state(request)
    checks: dict[str, str] = {}
    try:
        async with state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
        status = await migration_status(state.engine, state.settings, state.modules)
        checks["migrations"] = "ok" if status.up_to_date else f"pending: {','.join(status.pending)}"
    except Exception as exc:
        log.warning("readiness_failed", error=type(exc).__name__)
        checks.setdefault("database", f"error: {type(exc).__name__}")
    ok = all(v == "ok" for v in checks.values()) and len(checks) == 2
    body = {
        "status": "ok" if ok else "unavailable",
        "version": state.version,
        "checks": checks,
        "modules": list(state.modules.names),
    }
    return JSONResponse(body, status_code=200 if ok else 503)
