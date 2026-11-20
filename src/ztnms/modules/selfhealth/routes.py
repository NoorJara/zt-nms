"""REST of the ``selfhealth`` module: ``GET /api/v1/system/health`` (M9, ADR-042)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ztnms.core import auth, coverage
from ztnms.core.models import AppSetting
from ztnms.modules.selfhealth import health, sparkline
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

api = APIRouter()
pages = APIRouter()
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("selfhealth.view"))]


def _reason(dead: list[int], never: list[int]) -> str:
    text = f"recolector(es) {', '.join(str(d) for d in dead)} sin reportar ciclos"
    if never:
        text += f" (sin primer reporte: {', '.join(str(d) for d in never)})"
    return text + ": sus nodos no se están leyendo"


@api.get("/health")
async def system_health(request: Request, db: DB, _info: Viewer) -> JSONResponse:
    """The system's own health by subsystem (poller, db, trapd, discovery).

    200 when everything is ``ok`` (or there is no data yet), 503 when any component is degraded."""
    body: dict[str, Any] = await health.report(db)
    # a shard that fell is visible from outside the stack: its nodes are no longer being read
    cov = await coverage.summary(db, get_state(request).settings.poller_shards_total)
    body["coverage"] = cov
    shards = cov["shards"]
    dead = shards["dead"] if isinstance(shards, dict) else None
    never = shards["never_reported"] if isinstance(shards, dict) else []
    if dead:
        body["status"] = "degraded"
        body["subsystems"]["coverage"] = {
            "status": "degraded",
            "reasons": [_reason(dead, never)],
            "metrics": cov["nodes"],
        }  # fmt: skip
    return JSONResponse(body, status_code=503 if body["status"] == "degraded" else 200)


# --- the "Sistema" tab ---------------------------------------------------------------------------

# the metric each card draws as its sparkline, and its unit
SPARKS = {
    "poller": ("system.poller.avg_cycle_ms", " ms", "Tiempo por ciclo"),
    "db": ("system.db.samples_per_min", "/min", "Muestras por minuto"),
    "trapd": ("system.trapd.received_per_min", "/min", "Traps por minuto"),
}


async def _panel_ctx(db: DB) -> dict[str, Any]:
    report = await health.report(db)
    sparks = {}
    for name, (key, unit, label) in SPARKS.items():
        sparks[name] = sparkline.svg(await sparkline.last_points(db, key), label=label, unit=unit)
    last_ts = report["subsystems"]["discovery"]["metrics"].get("last_completed_ts") or 0
    now = datetime.now(UTC)
    load = await db.scalars(
        select(AppSetting)
        .where(
            AppSetting.key.startswith("poller.load."),
            AppSetting.updated_at >= now - timedelta(minutes=3),
        )
        .order_by(AppSetting.key)
    )
    return {
        "poller_load": [
            (row.key.removeprefix("poller.load."), row.value, row.updated_at) for row in load
        ],
        "report": report,
        "sparks": sparks,
        "now": datetime.now(UTC),
        "last_discovery": datetime.fromtimestamp(last_ts, UTC) if last_ts > 1e9 else None,
    }


@pages.get("/")
async def system_page(request: Request, db: DB, info: Viewer) -> Response:
    return render(request, "selfhealth/index.html", info, **await _panel_ctx(db))


@pages.get("/panels")
async def system_panels(request: Request, db: DB, info: Viewer) -> Response:
    """HTMX fragment: the cards, refreshed by the page every 30 s."""
    return render(request, "selfhealth/_panels.html", info, **await _panel_ctx(db))
