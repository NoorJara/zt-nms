# ruff: noqa: F811
"""The batch flow Importar → Descubrir → Elegir qué monitorear → Verificar muestras, against the
temporary lab nodes of ``test_web_bulk`` (172.31.10.30-79, snmpsim) and synthetic rows."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_web_bulk import (  # noqa: F401 - fixtures
    COMMUNITY,
    _ip,
    _queue_discovery,
    fifty_nodes,
    web,
)
from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import PREFIX, drain, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node
from ztnms.core.roles import UserRole


def _csv(indexes: list[int], site: str) -> str:
    lines = ["ip,nombre,sitio,rol,vendor,modelo,perfil"]
    for i in indexes:
        lines.append(f"{_ip(i)},rv-{i:02d},{site},acceso,,,{PREFIX}rv-{i:02d}")
    return "\n".join(lines)


def _import(web: TestClient, token: str, settings: Settings, indexes: list[int], site: str,
            action: str, **extra: str) -> str:  # fmt: skip
    """Upload, confirm with the chosen action, run the import job and queue the discovery."""
    r = web.post(
        "/m/discovery/bulk",
        data={"csrf_token": token, "role": "otro", "list": _csv(indexes, site), **extra},
    )
    assert r.status_code == 303, r.text
    url = r.headers["location"]
    page = web.get(url).text
    batch = url.split("?")[0].rsplit("/", 1)[-1]
    c = web.post(f"{url.split('?')[0]}/confirm", data={"csrf_token": token, "action": action})
    assert c.status_code == 303, c.text
    assert run(_drain_jobs(settings)) == ["done"]
    return (
        batch + "|" + ("has_policy" if "Descubrir y aplicar esta política" in page else "no_policy")
    )


async def _counts(settings: Settings, ips: list[str]) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(ips))
            cat = (
                await db.execute(
                    select(func.count())
                    .select_from(CatalogItem)
                    .where(CatalogItem.node_id.in_(nodes))
                )
            ).scalar_one()
            mon = (await db.execute(
                select(func.count()).select_from(MonitoredItem)
                .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                .where(CatalogItem.node_id.in_(nodes))
            )).scalar_one()  # fmt: skip
            held = (await db.execute(select(func.count()).select_from(Node).where(
                func.host(Node.mgmt_ip).in_(ips), Node.attrs["import_review"].astext == "true"
            ))).scalar_one()  # fmt: skip
            return {"catalog": int(cat), "monitored": int(mon), "held": int(held)}
    finally:
        await engine.dispose()


def test_discover_and_review_saves_the_catalog_and_activates_nothing(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    for i in range(4):
        create_credential(
            web, token, f"{PREFIX}rv-{i:02d}", version="v2c", community=f"{COMMUNITY}-{i:02d}"
        )
    site = f"{PREFIX}Sitio revisión"
    create_site(web, token, site)

    # «Importar y descubrir»: the default action holds every automatic activation back
    info = _import(web, token, settings, [0, 1], site, "review")
    assert info.endswith("no_policy")  # no saved selection chosen: the policy button is not offered
    ips = [_ip(0), _ip(1)]
    run(_queue_discovery(settings, run(_site_of(settings, ips))))
    drain(settings)
    got = run(_counts(settings, ips))
    assert got["catalog"] > 0  # the discovery saved what the nodes expose...
    assert got["monitored"] == 0  # ...and NOTHING new is active until the operator chooses
    assert got["held"] == 2

    # items that were already monitored stay, and a new discovery adds nothing by itself
    async def activate_one() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                item = (
                    await db.execute(
                        select(CatalogItem)
                        .join(Node, Node.id == CatalogItem.node_id)
                        .where(func.host(Node.mgmt_ip) == ips[0])
                        .limit(1)
                    )
                ).scalar_one()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id, interval_s=60, enabled=True, origin="manual"
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(activate_one())
    run(_queue_discovery(settings, run(_site_of(settings, ips))))
    drain(settings)
    assert run(_counts(settings, ips))["monitored"] == 1

    # «Descubrir y aplicar esta política automáticamente»: only offered with a saved selection
    info2 = _import(web, token, settings, [2, 3], site, "policy", use_base="1", select_base="all")
    assert info2.endswith("has_policy")
    ips2 = [_ip(2), _ip(3)]
    run(_queue_discovery(settings, run(_site_of(settings, ips2))))
    drain(settings)
    auto = run(_counts(settings, ips2))
    assert auto["monitored"] > 0  # the policy applied by itself
    assert auto["held"] == 0


async def _site_of(settings: Settings, ips: list[str]) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(select(Node.site_id).where(func.host(Node.mgmt_ip) == ips[0]))
                ).scalar_one()
            )
    finally:
        await engine.dispose()


_ = re  # (re is used by the tests added with the review screen)
