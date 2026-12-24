"""REST of the ``selfhealth`` module: ``GET /api/v1/system/health`` (M9, ADR-042)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ztnms.core import auth, diagnostics
from ztnms.core.models import AppSetting
from ztnms.core.roles import UserRole
from ztnms.i18n import translate_text as _t
from ztnms.modules.selfhealth import health, sparkline, work
from ztnms.web.app import render
from ztnms.web.deps import CSRF, DB, get_state, require_permission

api = APIRouter()
pages = APIRouter()
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("selfhealth.view"))]


@api.get("/health")
async def system_health(request: Request, db: DB, _info: Viewer) -> JSONResponse:
    """The system's own health by subsystem (poller, db, trapd, discovery).

    200 when everything is ``ok`` (or there is no data yet), 503 when any component is degraded."""
    body = await health.report(db, get_state(request).settings)
    return JSONResponse(body, status_code=503 if body["status"] == "degraded" else 200)


# --- what each module says about itself (ADR-108) ------------------------------------------------

Prober = Annotated[auth.SessionInfo, Depends(require_permission("selfhealth.probe"))]
LIVE_REUSE_S = 30.0  # a second «Probar ahora» within this time asks nothing again


async def _modules(request: Request, *, live: bool) -> tuple[list[dict[str, Any]], datetime]:
    state = get_state(request)
    kept = getattr(request.app.state, "selfcheck_live", None)
    if live and kept is not None and time.monotonic() - kept[0] < LIVE_REUSE_S:
        return kept[1], kept[2]
    rows = await diagnostics.run_all(
        state.modules, state.session_factory, state.settings, live=live
    )
    at = datetime.now(UTC)
    if live:
        request.app.state.selfcheck_live = (time.monotonic(), rows, at)
    return rows, at


HIDDEN_DETAIL = "detalle visible para operadores"


def _may_probe(request: Request, info: auth.SessionInfo) -> bool:
    needed = get_state(request).permissions["selfhealth.probe"]
    return UserRole(info.user.role).at_least(needed)


def _for_reader(
    request: Request, info: auth.SessionInfo, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The recorded failure text names addresses and commands: not for a read-only user."""
    if _may_probe(request, info):
        return rows
    return [{**r, "failure": HIDDEN_DETAIL if r["failure"] else ""} for r in rows]


async def _modules_json(request: Request, info: auth.SessionInfo, *, live: bool) -> JSONResponse:
    rows, at = await _modules(request, live=live)
    rows = _for_reader(request, info, rows)
    failing = any(r["status"] == diagnostics.FAIL for r in rows)
    return JSONResponse(
        {"checked_at": at.isoformat(), "live": live, "modules": rows},
        status_code=503 if failing else 200,
    )


@api.get("/health/modules")
async def modules_health(request: Request, info: Viewer) -> JSONResponse:
    """Every active module from what is already recorded: opens no outside connection."""
    return await _modules_json(request, info, live=False)


@api.post("/health/modules", dependencies=[CSRF])
async def modules_probe(request: Request, info: Prober) -> JSONResponse:
    """The same, asking now: dependencies and a sample of devices (no device login)."""
    return await _modules_json(request, info, live=True)


async def _modules_page(request: Request, info: auth.SessionInfo, *, live: bool) -> Response:
    rows, at = await _modules(request, live=live)
    return render(
        request, "selfhealth/modules.html", info, rows=_for_reader(request, info, rows),
        checked_at=at, live=live, can_probe=_may_probe(request, info),
    )  # fmt: skip


@pages.get("/modules")
async def modules_page(request: Request, info: Viewer) -> Response:
    return await _modules_page(request, info, live=False)


@pages.post("/modules", dependencies=[CSRF])
async def modules_page_probe(request: Request, info: Prober) -> Response:
    return await _modules_page(request, info, live=True)


# --- the "Sistema" tab ---------------------------------------------------------------------------

# the metric each card draws as its sparkline, and its unit
SPARKS = {
    "poller": ("system.poller.avg_cycle_ms", " ms", _t("Tiempo por ciclo")),
    "db": ("system.db.samples_per_min", "/min", _t("Muestras por minuto")),
    "trapd": ("system.trapd.received_per_min", "/min", _t("Traps por minuto")),
}


async def _panel_ctx(request: Request, db: DB) -> dict[str, Any]:
    report = await health.report(db, get_state(request).settings)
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
        "when": work.at_words,
        "sparks": sparks,
        "now": datetime.now(UTC),
        "last_discovery": datetime.fromtimestamp(last_ts, UTC) if last_ts > 1e9 else None,
    }


@pages.get("/")
async def system_page(request: Request, db: DB, info: Viewer) -> Response:
    return render(request, "selfhealth/index.html", info, **await _panel_ctx(request, db))


@pages.get("/panels")
async def system_panels(request: Request, db: DB, info: Viewer) -> Response:
    """HTMX fragment: the cards, refreshed by the page every 30 s."""
    return render(request, "selfhealth/_panels.html", info, **await _panel_ctx(request, db))
