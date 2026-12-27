"""A8-03: deleting a POP with its nodes removes exactly the nodes the administrator confirmed."""

import asyncio
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import deletion
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole

NAME = "tpd-race"


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    run(_clean(settings))
    with client_for(settings, LoadedModules(())) as c:
        yield c
    run(_clean(settings))
    cleanup(settings)


async def _clean(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name.like(f"{NAME}%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like(f"{NAME}%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=NAME)
            for i in (1, 2):
                await inv.create_node(
                    db,
                    mgmt_ip=f"198.18.211.{i}",
                    site_id=site.id,
                    role=inv.NodeRole.ACCESS,
                    snmp_credential_id=None,
                )
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


async def _count(settings: Settings) -> tuple[int, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            n = (
                await db.execute(
                    select(func.count())
                    .select_from(Node)
                    .where(Node.mgmt_ip.in_(["198.18.211.1", "198.18.211.2", "198.18.211.3"]))
                )
            ).scalar_one()
            s = (
                await db.execute(select(func.count()).select_from(Site).where(Site.name == NAME))
            ).scalar_one()
            return n, s
    finally:
        await engine.dispose()


def test_a_node_added_after_the_confirmation_is_not_deleted_with_the_pop(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    site_id = run(_seed(settings))
    admin = make_user(settings, UserRole.ADMIN)
    token = login(client, admin)
    real = deletion.delete_pop

    async def late_node_then_delete(db, site, **kw):  # type: ignore[no-untyped-def]
        engine = create_engine(settings, pool_size=1)  # another request moves a node in
        try:
            async with create_session_factory(engine)() as other:
                await inv.create_node(
                    other,
                    mgmt_ip="198.18.211.3",
                    site_id=site.id,
                    role=inv.NodeRole.ACCESS,
                    snmp_credential_id=None,
                )
                await other.commit()
        finally:
            await engine.dispose()
        await asyncio.sleep(0)
        return await real(db, site, **kw)

    monkeypatch.setattr(deletion, "delete_pop", late_node_then_delete)
    page = client.get(f"/inventory/pops/{site_id}/delete")
    csrf = csrf_from(page.text) if page.status_code == 200 else token
    shown = re.findall(r'name="node_ids" value="(\d+)"', page.text)
    res = client.post(
        f"/inventory/pops/{site_id}/delete",
        data={"csrf_token": csrf, "mode": "delete", "confirm": "2", "node_ids": shown},
    )
    nodes, sites = run(_count(settings))
    assert res.status_code == 409, res.text[:300]
    assert (nodes, sites) == (3, 1), "something was deleted that nobody confirmed or audited"


def test_a_form_opened_before_a_node_moved_in_or_out_is_refused(
    client: TestClient, settings: Settings
) -> None:
    """The confirmation page lists the nodes; the post must be for exactly those."""
    site_id = run(_seed(settings))
    admin = make_user(settings, UserRole.ADMIN)
    login(client, admin)
    page = client.get(f"/inventory/pops/{site_id}/delete")
    assert page.status_code == 200
    csrf = csrf_from(page.text)
    shown = re.findall(r'name="node_ids" value="(\d+)"', page.text)
    assert len(shown) == 2

    async def one_leaves_one_arrives() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                other = await inv.save_site(db, site=None, name=f"{NAME}-otro")
                gone = (await db.execute(select(Node).where(Node.id == int(shown[0])))).scalar_one()
                gone.site_id = other.id
                await inv.create_node(
                    db,
                    mgmt_ip="198.18.211.3",
                    site_id=site_id,
                    role=inv.NodeRole.ACCESS,
                    snmp_credential_id=None,
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(one_leaves_one_arrives())
    res = client.post(
        f"/inventory/pops/{site_id}/delete",
        data={"csrf_token": csrf, "mode": "delete", "confirm": "2", "node_ids": shown},
    )
    assert res.status_code == 409, res.text[:200]
    nodes, sites = run(_count(settings))
    assert (nodes, sites) == (3, 1)
