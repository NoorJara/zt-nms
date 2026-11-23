"""M15 read-only analysis over an isolated fixture document and sample series."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, Document, DocumentPage, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole


def test_local_assistant_reads_evidence_and_links_the_source(settings: Settings) -> None:
    async def seed() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                document = Document(
                    title="tw_manual_m15", filename="manual.txt", content_type="text/plain",
                    size_bytes=30, sha256="5"*64, content=b"fixture", extract_status="done",
                )  # fmt: skip
                site = Site(name="tw_site_m15", nemonico="M15-FIX")
                db.add_all([site, document])
                await db.flush()
                db.add(
                    DocumentPage(
                        document_id=document.id,
                        page_no=1,
                        text="policlear establece el intervalo guardado",
                    )
                )
                node = Node(mgmt_ip="198.18.215.2", site_id=site.id, role="otro")
                db.add(node)
                await db.flush()
                item = CatalogItem(
                    node_id=node.id, category="base", metric_key="fixture.m15", oid="1.3.6.1",
                    value_type="gauge", unit="s", suggested_interval_s=60,
                )  # fmt: skip
                db.add(item)
                await db.flush()
                db.add(MonitoredItem(catalog_item_id=item.id, interval_s=60, origin="manual"))
                now = datetime.now(UTC)
                await db.execute(
                    text("INSERT INTO sample(time, item_id, value) VALUES (:time, :item, :value)"),
                    [{"time": now - timedelta(seconds=60 * i), "item": item.id,
                      "value": 16. if i == 0 else 9. if i % 2 else 11.}
                     for i in range(13)],
                )  # fmt: skip
                await db.commit()
                return item.id
        finally:
            await engine.dispose()

    item_id = run(seed())
    base_modules = ["about", "snmp", "discovery"]
    try:
        with client_for(settings, load_modules(base_modules)) as client:
            login(client, make_user(settings, UserRole.VIEWER))
            assert client.get("/m/ai/").status_code == 404
        with client_for(settings, load_modules([*base_modules, "ai"])) as client:
            assert client.get("/api/v1/ai/citations", params={"q": "policlear"}).status_code in {
                303,
                401,
            }
            login(client, make_user(settings, UserRole.VIEWER))
            evidence = client.get(f"/api/v1/ai/anomaly/{item_id}")
            assert evidence.status_code == 200
            assert evidence.json()["state"] == "departure"
            assert evidence.json()["n"] == 12
            page = client.get("/m/ai/", params={"item": item_id, "q": "policlear"})
            assert page.status_code == 200
            assert "Desviación detectada" in page.text
            assert "tw_manual_m15" in page.text
            cited = client.get("/api/v1/ai/citations", params={"q": "policlear"}).json()
            assert len(cited["citations"]) == 1
            assert client.get(cited["citations"][0]["href"]).status_code == 200
            empty = client.get("/api/v1/ai/citations", params={"q": "absentsenda"}).json()
            assert empty["state"] == "insufficient"
            assert client.post(f"/api/v1/ai/anomaly/{item_id}").status_code == 405
    finally:
        cleanup(settings)
