"""Self-check of the ``snmp`` module (see ``core.diagnostics``)."""

from __future__ import annotations

from sqlalchemy import func, select

from ztnms.core import inventory as inv
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.diagnostics import FAIL, OFF, OK, SAMPLE, Check, Context, Report, not_asked
from ztnms.core.models import MonitoredItem, Node, SnmpCredential
from ztnms.modules.snmp.service import check_profile


async def _smoke(ctx: Context) -> Check:
    name = "descifrar una credencial guardada"
    cred = await ctx.db.scalar(select(SnmpCredential).order_by(SnmpCredential.id).limit(1))
    if cred is None:
        return Check(name, OFF, "no hay credenciales SNMP")
    try:
        inv.decrypt_profile(SecretBox(ctx.settings.secret_key), cred)
    except (CryptoError, ValueError):
        return Check(name, FAIL, "la clave de esta instalación no descifra la credencial")
    return Check(name, OK, "la clave de la instalación funciona")


async def _devices(ctx: Context) -> list[Check]:
    if not ctx.live:
        return [not_asked("equipos por SNMP")]
    nodes = await ctx.db.scalars(
        select(Node)
        .where(Node.status == "ok", Node.origin != "internal")
        .order_by(Node.last_discovery_at.desc().nulls_last())
        .limit(SAMPLE)
    )
    box = SecretBox(ctx.settings.secret_key)
    out = []
    for node in nodes:
        eff = await inv.effective_credential(
            ctx.db, node_cred_id=node.snmp_credential_id, site_id=node.site_id, role=node.role
        )
        if eff is None:
            continue
        result = await check_profile(
            str(node.mgmt_ip), inv.decrypt_profile(box, eff[0]), source=eff[1], wait_s=2.0,
            attempts=0,
        )  # fmt: skip
        detail = f"responde en {result.elapsed_ms} ms" if result.ok else (result.kind or "error")
        out.append(Check(f"SNMP {node.mgmt_ip}", OK if result.ok else FAIL, detail))
    return out or [Check("equipos por SNMP", OFF, "no hay nodos con credencial para probar")]


async def check(ctx: Context) -> Report:
    last_ok = await ctx.db.scalar(select(func.max(MonitoredItem.last_at)))
    bad = (
        await ctx.db.execute(
            select(MonitoredItem.last_polled_at, MonitoredItem.last_error)
            .where(MonitoredItem.last_error.is_not(None))
            .order_by(MonitoredItem.last_polled_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    return Report(
        smoke=await _smoke(ctx),
        dependencies=await _devices(ctx),
        activity="lectura de un ítem",
        last_ok=last_ok,
        last_failure=bad[0] if bad else None,
        failure=(bad[1] or "") if bad else "",
        limits=("Muestra de 3 equipos, no la red completa", "Probado con simuladores (BLOQUEOS)"),
    )
