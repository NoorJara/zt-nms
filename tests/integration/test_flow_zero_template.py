# ruff: noqa: E501  (long literal SQL strings)
"""M6 end to end, with the lab (snmpsim) and the REAL SNMP reader, no templates anywhere:

add a node from the web with only its v2c community -> automatic fingerprint -> directed discovery
-> catalog with the recommended items activated -> the poller collects -> the data pages show it."""

import asyncio

from sqlalchemy import delete, select, text

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    drain,
    login,
    make_user,
    mnemo,
    nemo_of,
    run,
)
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, PollerCycle, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.poller.worker import Poller

MODULES = load_modules(["about", "snmp", "discovery", "poller"])
IP = "172.31.10.22"  # lab Huawei ATN (snmpsim)
COMMUNITY = "zt-huawei"


async def _cleanup(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sql = (
                "DELETE FROM {t} WHERE item_id IN (SELECT id FROM catalog_item WHERE node_id IN "
                "(SELECT id FROM node WHERE mgmt_ip = :ip))"
            )
            for t in ("sample", "sample_status"):
                await db.execute(text(sql.format(t=t)), {"ip": IP})
            await db.execute(delete(Node).where(Node.mgmt_ip == IP))
            await db.execute(
                text("DELETE FROM snmp_credential WHERE name = :n"), {"n": f"v2c-{IP}"}
            )
            await db.execute(delete(PollerCycle))
            await db.commit()
    finally:
        await engine.dispose()


def test_add_node_with_a_community_and_see_data(settings: Settings) -> None:
    run(_cleanup(settings))
    admin = make_user(settings, UserRole.ADMIN, tag="flow")
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, admin)
            # 1. the operator adds a node: IP + community, nothing else
            r = client.post(
                "/inventory/pops",
                data={
                    "name": f"{PREFIX}flowsite",
                    "nemonico": mnemo(f"{PREFIX}flowsite"),
                    "csrf_token": csrf_from(client.get("/inventory/pops").text),
                },
            )
            assert r.status_code == 303

            async def site_id() -> int:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        return (
                            await db.execute(
                                select(Site.id).where(Site.name == f"{PREFIX}flowsite")
                            )
                        ).scalar_one()
                finally:
                    await engine.dispose()

            r = client.post(
                "/m/discovery/nodes/new",
                data={
                    "mgmt_ip": IP,
                    "pop": nemo_of(run(site_id())),
                    "role": "acceso",
                    "community": COMMUNITY,
                    "monitoring": "inherited",  # this flow checks data without a manual choice
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 303, r.text
            location = r.headers["location"]
            node_id = int(location.split("/inventory/nodes/")[1].split("/")[0])

            # 2-3. the worker runs the pipeline on its own: identify -> discover -> catalog
            drain(settings, modules=("snmp", "discovery"))
            page = client.get(f"/inventory/nodes/{node_id}")
            assert "Huawei" in page.text  # fingerprint, no profile chosen by the operator
            assert "Diagnóstico del discovery" in page.text  # which tables the device answered

            # 4. the catalog exists and the recommended items were activated (mode automatic)
            async def counts() -> tuple[int, int]:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        total = (
                            (
                                await db.execute(
                                    select(CatalogItem).where(
                                        CatalogItem.node_id == node_id,
                                        CatalogItem.gone_at.is_(None),
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        active = (
                            (
                                await db.execute(
                                    select(MonitoredItem)
                                    .join(CatalogItem)
                                    .where(
                                        CatalogItem.node_id == node_id,
                                        MonitoredItem.enabled.is_(True),
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        return len(total), len(active)
                finally:
                    await engine.dispose()

            total, active = run(counts())
            assert total > 20
            assert active > 0
            assert active <= total

            # 5. the poller collects (real SNMP against the lab), twice so counters get a rate
            async def poll() -> None:
                engine = create_engine(settings, pool_size=3)
                try:
                    fac = create_session_factory(engine)
                    p = Poller(fac, settings)
                    for _ in range(2):
                        async with fac() as db:
                            await db.execute(
                                text(
                                    "UPDATE monitored_item SET poll_slot_at = NULL, last_polled_at = now() - interval '1 hour'"
                                )
                            )
                            await db.commit()
                        await p.tick()
                        await p.drain()
                        await asyncio.sleep(1.1)
                    await p.flush_stats()
                finally:
                    await engine.dispose()

            run(poll())

            async def samples() -> int:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        n = (
                            await db.execute(
                                text(
                                    "SELECT (SELECT count(*) FROM sample s JOIN catalog_item c ON c.id = s.item_id "
                                    " WHERE c.node_id = :n) + (SELECT count(*) FROM sample_status s "
                                    " JOIN catalog_item c ON c.id = s.item_id WHERE c.node_id = :n)"
                                ),
                                {"n": node_id},
                            )
                        ).scalar_one()
                        return int(n)
                finally:
                    await engine.dispose()

            assert run(samples()) > 0

            # 6. the operator sees the data
            data = client.get(f"/inventory/nodes/{node_id}/data")
            assert data.status_code == 200
            assert "Todavía no hay nada activado" not in data.text
            assert "<svg" in data.text or "Gráficos" in data.text
            catalog = client.get(f"/inventory/nodes/{node_id}/catalog")
            assert catalog.status_code == 200
            assert "última lectura" in catalog.text  # last values next to the items
            home = client.get("/ui/home/panels")
            assert "activo" in home.text  # the poller reports itself
            n = client.get(f"/inventory/nodes/{node_id}")
            assert "Ver datos recolectados" in n.text
    finally:
        run(_cleanup(settings))
        cleanup(settings)
