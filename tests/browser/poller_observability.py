"""Exercise the SNMP availability and cache panels using the ordinary NOC browser harness."""

import sys


async def seed() -> None:
    from sqlalchemy import select

    from ztnms.core import inventory as inv
    from ztnms.core.config import Settings
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.models import CatalogItem, MonitoredItem, SnmpCredential

    settings = Settings()
    assert settings.db_name.startswith("ztnms_noc_browser_")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            cred = await db.scalar(
                select(SnmpCredential).where(SnmpCredential.name == "lab-huawei")
            )
            assert cred is not None
            site = await inv.save_site(db, site=None, name="Laboratorio de cadencia")
            node = await inv.create_node(
                db,
                mgmt_ip="172.31.10.110",
                site_id=site.id,
                role=inv.NodeRole.PE,
                snmp_credential_id=cred.id,
                display_name="Nodo de prueba de cadencia",
            )
            item = CatalogItem(
                node_id=node.id,
                metric_key="sys.uptime",
                instance="",
                category="base",
                value_type="gauge",
                suggested_interval_s=5,
                oid="1.3.6.1.2.1.1.3.0",
            )
            db.add(item)
            await db.flush()
            db.add(MonitoredItem(catalog_item_id=item.id, interval_s=5, origin="manual"))
            await db.commit()
    finally:
        await engine.dispose()


def browser() -> None:
    from playwright.sync_api import expect, sync_playwright

    base, username, password = sys.argv[1:]
    with sync_playwright() as playwright:
        page = playwright.chromium.launch().new_page(viewport={"width": 1440, "height": 980})
        page.goto(f"{base}/login")
        page.locator('[name="username"]').fill(username)
        page.locator('[name="password"]').fill(password)
        page.locator('main button[type="submit"]').click()
        page.locator("nav.nav").get_by_text("Inventario", exact=True).click()
        page.locator("nav.nav").get_by_role("link", name="Nodos", exact=True).click()
        page.get_by_role("link", name="Nodo de prueba de cadencia", exact=True).click()
        status = page.locator("#node-status")
        expect(status).to_contain_text("Disponibilidad SNMP")
        expect(status).to_contain_text("Próxima recolección SNMP elegible según política")
        expect(status).to_contain_text("Última comprobación", timeout=40000)
        page.screenshot(path="/shots/m16-disponibilidad.png", full_page=True)
        page.goto(f"{base}/m/selfhealth/#cupos-recolector")
        expect(page.get_by_text("Caché SNMPv2c", exact=False)).to_be_visible(timeout=15000)
        expect(page.get_by_text("descartes por fallo", exact=False)).to_be_visible()
        page.screenshot(path="/shots/m16-cache.png", full_page=True)
        print("PASS disponibilidad, próxima recolección y límites de caché visibles")


if sys.argv[1:] == ["seed"]:
    import asyncio

    asyncio.run(seed())
else:
    browser()
