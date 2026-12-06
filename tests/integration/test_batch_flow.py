# ruff: noqa: F811
"""The batch flow Importar → Descubrir → Elegir qué monitorear → Verificar muestras, against the
temporary lab nodes of ``test_web_bulk`` (172.31.10.30-79, snmpsim) and synthetic rows."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.test_excel_import import _drain_jobs
from tests.integration.test_node_update import _confirm, _flow
from tests.integration.test_web_bulk import (  # noqa: F401 - fixtures
    COMMUNITY,
    _ip,
    _queue_discovery,
    fifty_nodes,
    web,
)
from tests.integration.test_web_discovery import create_credential, create_site
from tests.integration.webtools import PREFIX, drain, login, make_user, run
from ztnms.core import monitor_choice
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


async def _ids_by_ip(settings: Settings, ips: list[str]) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (
                await db.execute(
                    select(func.host(Node.mgmt_ip), Node.id).where(func.host(Node.mgmt_ip).in_(ips))
                )
            ).all()
            return {ip: int(i) for ip, i in rows}
    finally:
        await engine.dispose()


async def _tick_poller(settings: Settings) -> int:
    from ztnms.modules.poller.worker import Poller

    engine = create_engine(settings, pool_size=5)
    try:
        poller = Poller(create_session_factory(engine), settings)
        started = await poller.tick()
        await poller.drain()
        return started
    finally:
        await engine.dispose()


def test_mixed_batch_choose_by_capability_and_verify_first_samples(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> None:
    """Real discovery of a mixed batch (complete, partial, failed; one node with SSH to verify),
    the choice by capability over the saved catalog, an activation repeated without duplicates and
    the first real samples from the lab (snmpsim)."""
    token = login(web, make_user(settings, UserRole.ADMIN))
    for i in range(3):  # the lab node 10 + i answers to the community with its own index
        create_credential(
            web, token, f"{PREFIX}mx-{i:02d}", version="v2c", community=f"{COMMUNITY}-{10 + i:02d}"
        )
    create_credential(web, token, f"{PREFIX}mx-03", version="v2c", community="not-the-community")
    site = f"{PREFIX}Sitio mixto"
    site_id = create_site(web, token, site)
    lines = ["ip,nombre,sitio,rol,vendor,modelo,perfil"]
    for i in range(4):
        lines.append(f"{_ip(10 + i)},mx-{i:02d},{site},acceso,,,{PREFIX}mx-{i:02d}")
    r = web.post(
        "/m/discovery/bulk", data={"csrf_token": token, "role": "otro", "list": "\n".join(lines)}
    )
    url = r.headers["location"].split("?")[0]
    batch = url.rsplit("/", 1)[-1]
    assert (
        web.post(f"{url}/confirm", data={"csrf_token": token, "action": "review"}).status_code
        == 303
    )
    assert run(_drain_jobs(settings)) == ["done"]
    ids = run(_ids_by_ip(settings, [_ip(10 + i) for i in range(4)]))
    # node 2: a tiny discovery budget -> a PARTIAL discovery; node 0 uses SSH (key not verified)
    pol = web.post(
        f"/inventory/policies/node/{ids[_ip(12)]}",
        data={"csrf_token": token, "catalog_mode": "auto", "discovery_max_pdus": "10"},
    )
    assert pol.status_code == 303, pol.text
    web.post(f"/m/cli/nodes/{ids[_ip(10)]}/access", data={"csrf_token": token, "cli_method": "ssh"})
    run(_set_ssh(settings, ids[_ip(10)]))
    run(_queue_discovery(settings, site_id))
    drain(settings)

    review = f"/m/discovery/bulk/{batch}/review"
    page = web.get(review).text
    assert "completo: 2" in page, page[page.index("Resultado del discovery") :][:600]
    assert "parcial: 1" in page
    assert "falló: 1" in page  # the wrong community: said as failed, not hidden
    assert "CLI pendiente de verificar" in page  # node 0: SNMP fine, SSH identity not verified
    held = run(_counts(settings, [_ip(10 + i) for i in range(4)]))
    assert held["monitored"] == 0  # review mode: the catalog is saved, nothing is active
    assert held["catalog"] > 0
    # capabilities: CPU/uptime found where they exist; the failed node can only be «pendiente»
    base = {"cap_base__uptime": "1", "cap_interfaces__estado": "1"}
    pre = web.get(review, params=base).text
    m = re.search(
        r"se activarían <strong>(\d+)</strong> ítems en <strong>(\d+)</strong> nodos", pre
    )
    assert m
    assert int(m.group(1)) > 0
    would = int(m.group(1))
    # activate over the saved catalog; the SNMP node that waits for SSH is activated like the rest
    nodes_seen = m.group(2)
    ap = web.post(
        f"{review}/apply",
        data={"csrf_token": token, **base, "expect_items": str(would), "expect_nodes": nodes_seen},
    )
    assert ap.status_code == 303
    assert run(_counts(settings, [_ip(10 + i) for i in range(4)]))["monitored"] == would
    again_page = web.get(review, params=base).text
    m2 = re.search(
        r'name="expect_items" value="(\d+)"><input type="hidden" name="expect_nodes" value="(\d+)"',
        again_page,
    )
    assert m2
    web.post(  # repeated: nothing twice
        f"{review}/apply",
        data={
            "csrf_token": token,
            **base,
            "expect_items": m2.group(1),
            "expect_nodes": m2.group(2),
        },
    )
    assert run(_counts(settings, [_ip(10 + i) for i in range(4)]))["monitored"] == would
    assert "<strong>0</strong> ítems" in web.get(review, params=base).text
    # verify: before the poller everything waits for its first sample; then the lab answers
    res = f"/m/discovery/bulk/{batch}/results"
    first = web.get(res).text
    assert (
        f'<span class="tile-n">{would}</span><span class="tile-l">esperando primera muestra'
        in first
    )
    assert run(_tick_poller(settings)) >= 1
    after = web.get(res).text
    n_measuring = int(
        re.search(r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', after).group(1)
    )  # type: ignore[union-attr]
    n_error = int(
        re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">error de lectura', after
        ).group(1)
    )  # type: ignore[union-attr]
    n_wait = int(
        re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">esperando primera muestra',
            after,
        ).group(1)
    )  # type: ignore[union-attr]
    assert n_measuring + n_error + n_wait == would
    assert n_measuring > 0  # the first valid samples from the lab devices
    opened = web.get(res, params={"show": "measuring"}).text
    assert "última muestra válida" in opened


async def _set_ssh(settings: Settings, node_id: int) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            node.cli_method = "ssh"
            await db.commit()
    finally:
        await engine.dispose()


async def _per_node(settings: Settings, ips: list[str]) -> dict[str, tuple[str | None, bool, int]]:
    """ip -> (inventory name, operator decides, enabled items)."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            out = {}
            for node in await db.scalars(select(Node).where(func.host(Node.mgmt_ip).in_(ips))):
                n = await db.scalar(
                    select(func.count())
                    .select_from(MonitoredItem)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == node.id, MonitoredItem.enabled)
                )
                out[str(node.mgmt_ip)] = (
                    node.display_name,
                    monitor_choice.is_manual(node.attrs),
                    int(n or 0),
                )
            return out
    finally:
        await engine.dispose()


def test_mixed_batch_with_a_node_left_out_repeat_and_rediscovery(
    web: TestClient, settings: Settings, fifty_nodes: None
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    for i in range(4, 6):
        create_credential(
            web, token, f"{PREFIX}rv-{i:02d}", version="v2c", community=f"{COMMUNITY}-{i:02d}"
        )
    site = f"{PREFIX}Sitio mixto"
    create_site(web, token, site)
    batch = _import(web, token, settings, [4, 5], site, "review").split("|")[0]
    ips = [_ip(4), _ip(5)]
    run(_queue_discovery(settings, run(_site_of(settings, ips))))
    drain(settings)
    before = run(_per_node(settings, ips))
    assert before == {ips[0]: ("rv-04", True, 0), ips[1]: ("rv-05", True, 0)}

    base = f"/m/discovery/bulk/{batch}/review"
    page = web.get(base).text
    ids = [int(i) for i in re.findall(r'name="skip_(\d+)"', page)]
    assert len(ids) == 2
    assert 'name="cap_interfaces__estado"' in page
    chosen = {"cap_interfaces__estado": "1", f"skip_{ids[1]}": "1"}
    preview = web.get(base, params=chosen).text
    expected = re.search(r'name="expect_items" value="(\d+)"', preview)
    assert expected
    assert int(expected.group(1)) > 0
    assert 'name="expect_nodes" value="1"' in preview
    assert f"Activar monitoreo de {expected.group(1)} ítem" in preview
    form = {"csrf_token": token, **chosen, "expect_items": expected.group(1), "expect_nodes": "1"}
    assert web.post(f"{base}/apply", data=form).status_code == 303
    after = run(_per_node(settings, ips))
    assert after[ips[0]][2] == int(expected.group(1))
    assert after[ips[1]][2] == 0
    web.post(f"{base}/apply", data=form)  # the same confirmation again: nothing is duplicated
    assert run(_per_node(settings, ips)) == after

    web.post(f"{base}/close", data={"csrf_token": token})
    run(_queue_discovery(settings, run(_site_of(settings, ips))))
    drain(settings)
    assert run(_per_node(settings, ips)) == after  # names and choices survive, nothing new

    # «Actualizar nodos existentes»: a new name keeps what was chosen
    update, preview = _flow(web, token, f"ip_gestion,nodo_nuevo\n{ips[0]},rv-renombrado", ["name"])
    assert update, preview
    assert _confirm(web, update, preview).status_code == 303
    run(_drain_jobs(settings))
    drain(settings)
    renamed = run(_per_node(settings, ips))[ips[0]]
    assert renamed == ("rv-renombrado", True, after[ips[0]][2])
