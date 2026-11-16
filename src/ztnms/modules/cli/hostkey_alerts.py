"""The internal alert of a changed SSH key (audit #1, ADR-050), one per node and SSH target.

It lives in this module (not in ``core``) because it needs the ``alerting`` service; the alerting
module is optional, so everything here degrades to «no alert» when it is not installed."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import ssh_hostkeys


async def open_alerts(
    factory: async_sessionmaker[AsyncSession], wanted: list[ssh_hostkeys.AlertRequest]
) -> None:
    if not wanted:
        return
    try:
        from ztnms.modules.alerting import service
    except ImportError:  # the alerting module is not installed
        return
    async with factory() as db:
        for w in wanted:
            await service.open_alert(
                db,
                dedup_key=ssh_hostkeys.dedup_key(w.node_id, w.target),
                source="system",
                severity="critical",
                title=w.title,
                node_id=w.node_id,
                rule_key="ssh.hostkey.changed",
                detail={"target": w.target, "fingerprint": w.fingerprint},
            )
        await db.commit()


async def close_alert(db: AsyncSession, node_id: int, host: str, port: int, by: str) -> None:
    """A verified key replaced the one that changed: the alert is over."""
    try:
        from ztnms.modules.alerting import service
    except ImportError:
        return
    alert = await service.get_open(db, ssh_hostkeys.dedup_key(node_id, f"{host}:{port}"))
    if alert is not None:
        await service.resolve(db, alert, by=by, reason="una administración aprobó la nueva clave")
