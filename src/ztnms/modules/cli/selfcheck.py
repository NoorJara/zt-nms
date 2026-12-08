"""Self-check of the ``cli`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from sqlalchemy import select

from ztnms.core.diagnostics import FAIL, OFF, OK, SAMPLE, Check, Context, Report, not_asked, tcp
from ztnms.core.models import AuditLog, Node, Site
from ztnms.modules.cli.access import CliNotConfiguredError, access_endpoint
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog


def _commands() -> Check:
    name = "lista de comandos permitidos"
    try:
        catalog = load_catalog(default_profiles_dir())
    except Exception as exc:
        return Check(name, FAIL, type(exc).__name__)
    count = sum(len(p.cli.allowed) for p in catalog.profiles if p.cli)
    return Check(name, OK if count else FAIL, f"{count} comandos de solo lectura en los perfiles")


async def _devices(ctx: Context) -> list[Check]:
    if not ctx.live:
        return [not_asked("puerto SSH/Telnet de los equipos")]
    nodes = await ctx.db.scalars(
        select(Node)
        .where(Node.status == "ok", Node.origin != "internal")
        .order_by(Node.last_discovery_at.desc().nulls_last())
        .limit(50)
    )
    out: list[Check] = []
    for node in nodes:
        if len(out) >= SAMPLE:
            break
        site = await ctx.db.get(Site, node.site_id) if node.site_id else None
        try:
            _method, port, *_ = await access_endpoint(ctx.db, site, node.cli_method, node.cli_port)
        except CliNotConfiguredError:
            continue
        if port is not None:
            out.append(await tcp(f"CLI {node.mgmt_ip}", str(node.mgmt_ip), port))
    return out or [Check("puerto SSH/Telnet de los equipos", OFF, "ningún nodo tiene acceso CLI")]


async def check(ctx: Context) -> Report:
    rows = list(
        await ctx.db.scalars(
            select(AuditLog)
            .where(AuditLog.action.in_(("cli.run", "console.read")))
            .order_by(AuditLog.id.desc())
            .limit(200)
        )
    )
    ok = next((r.at for r in rows if (r.after or {}).get("ok") is True), None)
    bad = next((r for r in rows if (r.after or {}).get("ok") is False), None)
    return Report(
        smoke=_commands(),
        dependencies=await _devices(ctx),
        activity="comando por CLI o consola SAFE",
        last_ok=ok,
        last_failure=bad.at if bad else None,
        failure=bad.summary if bad else "",
        limits=(
            "Se comprueba el puerto, no el inicio de sesión",
            "Parsers de Raisecom sintéticos y Ericsson sin parser (CLAUDE.md)",
        ),
    )
