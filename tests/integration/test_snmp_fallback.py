"""Discovery tries the backup SNMP credential before calling a node unreachable; the one that
answers becomes the primary (lab node 172.31.10.22, community zt-huawei)."""

from sqlalchemy import delete, select

from tests.integration.webtools import PREFIX, cleanup, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Event, Node, Site
from ztnms.modules.discovery.service import identify_node

LAB_IP = "172.31.10.22"


async def _scenario(settings: Settings, primary: str, backup: str | None) -> dict[str, object]:
    box = SecretBox(settings.secret_key)
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(Node.mgmt_ip == LAB_IP))
            site = await inv.save_site(db, site=None, name=f"{PREFIX}fallback")
            p = await inv.save_credential(
                db,
                box,
                credential=None,
                name=f"{PREFIX}fb-primary",
                version=inv.SnmpVersion.V2C,
                community=primary,
            )
            b = (
                await inv.save_credential(
                    db,
                    box,
                    credential=None,
                    name=f"{PREFIX}fb-backup",
                    version=inv.SnmpVersion.V2C,
                    community=backup,
                )
                if backup
                else None
            )
            node = await inv.create_node(
                db, mgmt_ip=LAB_IP, site_id=site.id, role=inv.NodeRole.ACCESS,
                snmp_credential_id=p.id, snmp_credential_alt_id=b.id if b else None,
            )  # fmt: skip
            await db.commit()
            await identify_node(db, box, node, wait_s=1.0, attempts=0)
            await db.commit()
            events = (
                await db.execute(select(Event.kind, Event.message).where(Event.node_id == node.id))
            ).all()
            return {
                "status": node.status,
                "primary": node.snmp_credential_id,
                "alt": node.snmp_credential_alt_id,
                "p": p.id,
                "b": b.id if b else None,
                "error": node.last_error,
                "vendor": node.vendor,
                "events": [(k, m) for k, m in events if k == "snmp_credential_swap"],
            }
    finally:
        await engine.dispose()


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(Node.mgmt_ip == LAB_IP))
            await db.execute(delete(Site).where(Site.name == f"{PREFIX}fallback"))
            await db.commit()
    finally:
        await engine.dispose()


def test_the_backup_credential_answers_and_becomes_the_primary(settings: Settings) -> None:
    run(_wipe(settings))
    cleanup(settings)
    try:
        got = run(_scenario(settings, primary="zt-wrong", backup="zt-huawei"))
        assert got["status"] == "ok"  # not «unreachable»: the backup was tried first
        assert got["vendor"]
        assert got["primary"] == got["b"]  # the one that answered is now the primary...
        assert got["alt"] == got["p"]  # ...and the one that did not is kept as the backup
        assert len(got["events"]) == 1  # type: ignore[arg-type]
        assert "pasa a ser la principal" in got["events"][0][1]  # type: ignore[index]
    finally:
        run(_wipe(settings))
        cleanup(settings)


def test_a_working_primary_is_left_alone_and_a_node_with_both_failing_is_unreachable(
    settings: Settings,
) -> None:
    run(_wipe(settings))
    cleanup(settings)
    try:
        ok = run(_scenario(settings, primary="zt-huawei", backup="zt-wrong"))
        assert ok["status"] == "ok"
        assert ok["primary"] == ok["p"]  # nothing swapped
        assert not ok["events"]
        run(_wipe(settings))
        cleanup(settings)
        both = run(_scenario(settings, primary="zt-wrong", backup="zt-wrong-too"))
        assert both["status"] == "unreachable"
        assert "respaldo" in str(both["error"])  # both were tried and the message says so
        assert both["primary"] == both["p"]  # no swap when nothing answered
        run(_wipe(settings))
        cleanup(settings)
        only = run(_scenario(settings, primary="zt-wrong", backup=None))
        assert only["status"] == "unreachable"
        assert "respaldo" not in str(only["error"])  # no backup configured: the old behaviour
    finally:
        run(_wipe(settings))
        cleanup(settings)
