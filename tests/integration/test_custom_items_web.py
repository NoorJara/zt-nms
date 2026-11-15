"""Import (commit 5): coverage table and OID items on the preview, and how a batch item is applied.
Synthetic data only (198.18.241.0/24, POP TXE01)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import custom_items as ci
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AlertRule, BatchCustomItem, CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "alerting"])
OID = "1.3.6.1.2.1.25.3.3.1.2"


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TXE01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXE01"))
            await db.execute(delete(BatchCustomItem).where(BatchCustomItem.batch.like("ztt-%")))
            await db.execute(delete(AlertRule).where(AlertRule.scope_kind == "lote"))
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    run(_wipe(settings))
    cleanup(settings)
    with client_for(settings, MODULES) as c:
        yield c
    run(_wipe(settings))
    cleanup(settings)


def _preview(web: TestClient, token: str) -> tuple[str, str]:
    r = web.post(
        "/m/discovery/bulk",
        data={"csrf_token": token, "list": "198.18.241.1,,TXE01,n1,atn", "role": "otro"},
    )
    assert r.status_code == 303, r.text
    base = r.headers["location"].split("?")[0]
    return base, web.get(r.headers["location"]).text


def test_preview_shows_coverage_and_items_are_saved_and_removed(
    web: TestClient, settings: Settings
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    base, page = _preview(web, token)
    assert "Qué se puede monitorear" in page
    assert "Procesos" in page
    assert "agregar ítem" in page
    form = {"csrf_token": csrf_from(page), "name": "Carga CPU", "oid": OID, "value_type": "gauge",
            "unit": "%", "interval_s": "60", "gap": "procesos"}  # fmt: skip
    bad = web.post(f"{base}/items", data={**form, "oid": "nope"})
    assert bad.status_code == 303
    assert "item_error" in bad.headers["location"]
    probe = web.post(f"{base}/items/test", data={**form, "sample": "198.18.241.99"})
    assert probe.status_code == 200
    assert "Elija un nodo del lote" in probe.text
    saved = web.post(f"{base}/items", data=form)
    assert saved.status_code == 303
    assert "item_saved=1" in saved.headers["location"]
    page = web.get(saved.headers["location"]).text
    assert "Carga CPU" in page
    assert "no verificado" in page
    dup = web.post(f"{base}/items", data=form)
    assert "item_error" in dup.headers["location"]  # the name is taken in this batch
    batch = base.rsplit("/", 1)[1]

    async def items() -> list[BatchCustomItem]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                return list(
                    (
                        await db.execute(
                            select(BatchCustomItem).where(BatchCustomItem.batch == batch)
                        )
                    ).scalars()
                )
        finally:
            await engine.dispose()

    (row,) = run(items())
    assert row.verified is False
    assert row.gap_category == "procesos"
    gone = web.post(f"{base}/items/{row.id}/delete", data={"csrf_token": csrf_from(page)})
    assert gone.status_code == 303
    assert run(items()) == []
    web.post(f"{base}/items", data=form)
    web.post(f"{base}/discard", data={"csrf_token": csrf_from(page)})
    assert run(items()) == []  # discarding the batch drops its items


async def _apply(settings: Settings) -> tuple[int, int, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="x", nemonico="TXE01", tipo="POP")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.241.7", role="otro", site_id=site.id,
                        attrs={"import_batch": "ztt-1"})  # fmt: skip
            db.add(node)
            await db.flush()
            db.add(CatalogItem(node_id=node.id, category="optics", metric_key="optic.rx",
                               instance="1", oid="1.3.6.1.2.1.1.3", value_type="gauge",
                               suggested_interval_s=300))  # fmt: skip
            db.add_all(
                [
                    BatchCustomItem(batch="ztt-1", name="Procesos", oid=OID, value_type="gauge",
                                    interval_s=60, gap_category="procesos"),
                    BatchCustomItem(batch="ztt-1", name="Rx extra", oid=OID + ".1",
                                    value_type="gauge", interval_s=60, gap_category="optics"),
                ]
            )  # fmt: skip
            await db.flush()
            first = await ci.apply_batch_items(db, node)
            again = await ci.apply_batch_items(db, node)  # idempotent
            monitored = (
                await db.execute(
                    select(MonitoredItem)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == node.id, CatalogItem.origin == "custom")
                )
            ).scalars()
            count = len(list(monitored))
            await db.rollback()
            return first, again, count
    finally:
        await engine.dispose()


def test_a_batch_item_is_applied_only_where_the_category_is_missing(settings: Settings) -> None:
    run(_wipe(settings))
    # «procesos» has no profile: created; «optics» is already discovered on the node: skipped
    assert run(_apply(settings)) == (1, 0, 1)


def test_sample_probe_picks_one_node_per_type_and_never_blocks(
    web: TestClient, settings: Settings
) -> None:
    import re

    token = login(web, make_user(settings, UserRole.ADMIN))
    lines = "\n".join(
        [
            "ip_gestion,sitio,tipo_nodo",
            "198.18.241.11,TXE01,atn",
            "198.18.241.12,TXE01,atn",  # same type: not sampled twice
            "198.18.241.13,TXE01,r6k",
        ]
    )
    r = web.post("/m/discovery/bulk", data={"csrf_token": token, "list": lines, "role": "otro"})
    assert r.status_code == 303, r.text
    base = r.headers["location"].split("?")[0]
    page = web.get(r.headers["location"]).text
    assert "Verificar una muestra" in page
    started = web.post(f"{base}/probe", data={"csrf_token": csrf_from(page)})
    assert started.status_code == 200
    ids = re.findall(r"/probe/(\d+)", started.text)
    assert len(ids) == 2  # one ATN and one R6K
    one = web.post(f"{base}/probe/{ids[0]}", data={"csrf_token": csrf_from(page)})
    assert one.status_code == 200
    assert "sin respuesta" in one.text  # synthetic address (or no credential): said, not hidden
    assert web.post(f"{base}/probe/999999", data={"csrf_token": csrf_from(page)}).status_code == 404
    # the batch is still confirmable afterwards
    assert web.get(r.headers["location"]).text.count("Importar") >= 1


def test_batch_threshold_is_saved_shown_and_removed(web: TestClient, settings: Settings) -> None:
    from ztnms.core.models import AlertRule

    token = login(web, make_user(settings, UserRole.ADMIN))
    base, page = _preview(web, token)
    batch = base.rsplit("/", 1)[1]
    assert "Umbrales de alerta de este lote" in page
    assert "Importación del" in page
    form = {"csrf_token": csrf_from(page), "metric": "cpu.usage", "op": "gt", "trigger": "70",
            "for_s": "60", "severity": "warning", "enabled": "1"}  # fmt: skip
    bad = web.post(f"/m/alerting/batch/{batch}/rules", data={**form, "metric": "no.such"})
    assert "alert_error" in bad.headers["location"]
    ok = web.post(f"/m/alerting/batch/{batch}/rules", data=form)
    assert ok.status_code == 303
    assert "alert_saved=1" in ok.headers["location"]
    page = web.get(ok.headers["location"]).text
    assert "cpu.usage" in page
    assert "&gt; 70" in page

    async def rules() -> list[AlertRule]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                found = await db.execute(select(AlertRule).where(AlertRule.scope_value == batch))
                return list(found.scalars())
        finally:
            await engine.dispose()

    (rule,) = run(rules())
    assert (rule.scope_kind, rule.metric_key, rule.trigger) == ("lote", "cpu.usage", 70.0)
    other = web.post(
        f"/m/alerting/batch/otro/rules/{rule.id}/delete", data={"csrf_token": csrf_from(page)}
    )
    assert other.status_code == 404  # only from its own batch
    gone = web.post(
        f"/m/alerting/batch/{batch}/rules/{rule.id}/delete", data={"csrf_token": csrf_from(page)}
    )
    assert gone.status_code == 303
    assert run(rules()) == []

    async def audited() -> int:
        from sqlalchemy import text

        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                got = await db.execute(
                    text("SELECT count(*) FROM audit_log WHERE summary LIKE 'Umbral del lote%'")
                )
                return int(got.scalar_one())
        finally:
            await engine.dispose()

    assert run(audited()) >= 2  # created and removed, both audited
    assert web.post("/m/alerting/batch/nope/rules", data=form).status_code == 404
