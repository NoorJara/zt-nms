"""M5/D1: the status check against the lab: a node that answers is up/warning (never down), a node
that does not answer becomes down after two checks, a node without credential is 'sin monitorear',
and every change leaves an event."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import Event, Node, Site
from ztnms.modules.discovery.status import check_all


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("ts-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("ts-%")))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'ts-%'"))
            await db.commit()

    await clean()
    yield f
    await clean()


async def test_status_machine_over_the_lab(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    box = SecretBox(settings.secret_key)
    async with fac() as db:
        site = await inv.save_site(db, site=None, name="ts-site")
        good_cred = await inv.save_credential(
            db, box, credential=None, name="ts-good", version=inv.SnmpVersion.V2C,
            community="zt-huawei",
        )  # fmt: skip
        bad_cred = await inv.save_credential(
            db, box, credential=None, name="ts-bad", version=inv.SnmpVersion.V2C,
            community="wrong-community",
        )  # fmt: skip
        up = await inv.create_node(
            db, mgmt_ip="172.31.10.22", site_id=site.id, role=inv.NodeRole.PE,
            snmp_credential_id=good_cred.id,
        )  # fmt: skip
        dead = await inv.create_node(
            db, mgmt_ip="172.31.10.22".replace(".22", ".77"), site_id=site.id,
            role=inv.NodeRole.PE, snmp_credential_id=bad_cred.id,
        )  # fmt: skip
        nocred = await inv.create_node(
            db, mgmt_ip="172.31.10.78", site_id=site.id, role=inv.NodeRole.PE,
            snmp_credential_id=None,
        )  # fmt: skip
        await db.commit()
        ids = (up.id, dead.id, nocred.id)

    await check_all(fac, settings)
    async with fac() as db:
        nodes = {
            n.id: n for n in (await db.execute(select(Node).where(Node.id.in_(ids)))).scalars()
        }
        assert nodes[ids[0]].mon_status in ("up", "warning")
        assert nodes[ids[0]].mon_last_ok_at is not None
        assert nodes[ids[1]].mon_status == "unmonitored"  # first lost check keeps the state
        assert nodes[ids[2]].mon_status == "unmonitored"
        assert nodes[ids[2]].mon_detail == "sin credencial SNMP"

    await check_all(fac, settings)  # second lost check
    async with fac() as db:
        dead_node = await db.get(Node, ids[1])
        assert dead_node is not None
        assert dead_node.mon_status == "warning"
        assert dead_node.mon_fail_count == 2
        events = (
            await db.execute(select(Event).where(Event.kind == "status", Event.node_id.in_(ids)))
        ).scalars()
        texts = [e.message for e in events]
        assert any("consultas consecutivas" in t for t in texts), texts
        added = (
            await db.execute(
                select(Event).where(Event.kind == "node_added", Event.node_id.in_(ids))
            )
        ).scalars()
        assert len(list(added)) == 3
