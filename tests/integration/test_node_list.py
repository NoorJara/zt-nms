"""M8/D4: the node list is paginated and filterable (there can be 6,500 nodes)."""

import re

from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core import pops
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
N = 75  # nodes 198.18.78.1 .. 75 (synthetic range) split over two POPs


async def _seed(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            a = await inv.save_site(db, site=None, name="tnl-a")
            await pops.apply_fields(db, a, nemonico="TNLA")
            b = await inv.save_site(db, site=None, name="tnl-b")
            await pops.apply_fields(db, b, nemonico="TNLB")
            for i in range(1, N + 1):
                node = await inv.create_node(
                    db,
                    mgmt_ip=f"198.18.78.{i}",
                    site_id=a.id if i <= 60 else b.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                node.sys_name = f"tnl-node-{i:03d}"
            await db.commit()
    finally:
        await engine.dispose()


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name.like("tnl-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tnl-%")))
            await db.execute(text("DELETE FROM event WHERE message LIKE '%198.18.78.%'"))
            await db.commit()
    finally:
        await engine.dispose()


def _ips(html: str) -> list[str]:
    # the IP is the second line of the node cell (the name is the first, ADR-068)
    return re.findall(r'class="node-ip">(198\.18\.78\.\d+)<', html)


def test_node_list_pagination_and_filters(settings: Settings) -> None:
    run(_wipe(settings))
    run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="nl")
    try:
        with client_for(settings, MODULES) as c:
            login(c, viewer)
            p1 = c.get("/inventory/nodes", params={"q": "tnl-node", "per_page": 50})
            assert p1.status_code == 200
            assert len(_ips(p1.text)) == 50
            assert "75 nodos" in p1.text
            assert "página 1 de 2" in p1.text
            p2 = c.get("/inventory/nodes", params={"q": "tnl-node", "per_page": 50, "page": 2})
            assert len(_ips(p2.text)) == 25
            assert not set(_ips(p1.text)) & set(_ips(p2.text))  # pages never overlap
            assert len(set(_ips(p1.text)) | set(_ips(p2.text))) == N  # nothing is skipped
            beyond = c.get("/inventory/nodes", params={"q": "tnl-node", "page": 99})
            assert beyond.status_code == 200  # a page past the end is just empty
            assert _ips(beyond.text) == []
            # filters: by mnemonic (case-insensitive), free text, combined
            only_b = c.get("/inventory/nodes", params={"pop": "tnlb"})
            assert len(_ips(only_b.text)) == 15
            assert all(int(ip.rsplit(".", 1)[1]) > 60 for ip in _ips(only_b.text))
            assert _ips(c.get("/inventory/nodes", params={"pop": "NOEXISTE"}).text) == []
            one = c.get("/inventory/nodes", params={"q": "198.18.78.7", "pop": "TNLA"})
            assert "198.18.78.7" in _ips(one.text)
            assert (
                c.get("/inventory/nodes", params={"q": "tnl-node-070"}).text.count("198.18.78.70")
                >= 1
            )
            # links keep the filters; the page size is bounded
            assert (
                "pop=TNLA" in c.get("/inventory/nodes", params={"pop": "TNLA", "per_page": 10}).text
            )
            huge = c.get("/inventory/nodes", params={"q": "tnl-node", "per_page": 100000})
            assert len(_ips(huge.text)) <= 500
            # the old ?site=<id> link still works
            site_id = run(_site_id(settings))
            assert len(_ips(c.get("/inventory/nodes", params={"site": site_id}).text)) == 50
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _site_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int((await db.execute(select(Site.id).where(Site.name == "tnl-a"))).scalar_one())
    finally:
        await engine.dispose()
