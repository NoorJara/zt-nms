"""Self-check of the ``alerting`` module (see ``core.diagnostics``)."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request

from sqlalchemy import func, select

from ztnms.core.diagnostics import FAIL, OFF, OK, Check, Context, Report, not_asked
from ztnms.core.models import AlertRule, Event
from ztnms.modules.alerting import notify


def _ntfy_health(url: str) -> bool:
    """The server's public health page: no topic, no token, nothing is published."""
    req = urllib.request.Request(url.rstrip("/") + "/v1/health", method="GET")  # noqa: S310
    try:
        with notify._OPENER.open(req, timeout=4) as resp:  # scheme checked by enabled()
            return int(resp.status) == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


async def check(ctx: Context) -> Report:
    name = "servidor ntfy"
    if not notify.enabled(ctx.settings):
        ntfy = Check(name, OFF, "notificaciones externas sin configurar")
    elif not ctx.live:
        ntfy = not_asked(name)
    else:
        up = await asyncio.to_thread(_ntfy_health, ctx.settings.ntfy_url)
        ntfy = Check(name, OK if up else FAIL, "responde" if up else "no responde")
    rules = await ctx.db.scalar(
        select(func.count()).select_from(AlertRule).where(AlertRule.enabled.is_(True))
    )
    trap = await ctx.db.scalar(select(func.max(Event.at)).where(Event.kind == "trap"))
    return Report(
        smoke=Check("reglas de alerta activas", OK if rules else FAIL, f"{rules} reglas"),
        dependencies=[ntfy],
        activity="trap procesado",
        last_ok=trap,
        limits=(
            "Se comprueba que ntfy responda, no un envío (el token solo lo tiene el worker)",
            "Traps solo v2c; sin probar con equipos reales (M7b)",
        ),
    )
