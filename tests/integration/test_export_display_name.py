"""Exports: "Nombre" is the operator's name (else the sysName); "sysName" stays as a reference.
Synthetic IPs only (198.18.86.0/24)."""

import csv
import io

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, NodeComponent, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "tex-a")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "tex-a"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tex-a")
            for ip, display, sysname in (
                ("198.18.86.1", "Mi nombre", "sys-uno"),
                ("198.18.86.2", None, "sys-dos"),
                ("198.18.86.3", None, None),
                ("198.18.86.4", "=SUM(A1)", "sys-cuatro"),  # spreadsheet formula injection
            ):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                node.display_name, node.sys_name = display, sysname
                db.add(NodeComponent(node_id=node.id, kind="interface", key="Gi1", attrs={}))
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


def test_exports_use_the_display_name_and_keep_the_sysname(settings: Settings) -> None:
    run(_wipe(settings))
    site_id = run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="exvw")
    try:
        with client_for(settings, MODULES) as c:
            login(c, viewer)
            body = c.get(f"/inventory/export.csv?what=nodes&site={site_id}").content
            rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
            head = rows[0]
            assert head[:3] == ["IP", "Nombre", "sysName"]
            by_ip = {r[0]: (r[head.index("Nombre")], r[head.index("sysName")]) for r in rows[1:]}
            assert by_ip["198.18.86.1"] == ("Mi nombre", "sys-uno")  # operator's name wins
            assert by_ip["198.18.86.2"] == ("sys-dos", "sys-dos")  # empty: the sysName
            assert by_ip["198.18.86.3"] == ("", "")  # nothing at all: empty, not the IP
            assert by_ip["198.18.86.4"][0] == "'=SUM(A1)"  # formulas are neutralised
            assert by_ip["198.18.86.4"][1] == "sys-cuatro"
            # the interface and component sheets name the node the same way
            ifs = list(
                csv.reader(
                    io.StringIO(
                        c.get(
                            f"/inventory/export.csv?what=interfaces&site={site_id}"
                        ).content.decode("utf-8-sig")
                    )
                )
            )
            name_col = {r[0]: r[1] for r in ifs[1:]}
            assert name_col["198.18.86.1"] == "Mi nombre"
            assert name_col["198.18.86.2"] == "sys-dos"
    finally:
        cleanup(settings)
        run(_wipe(settings))
