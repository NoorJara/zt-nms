"""Offline preview and existing create-only workflow against scratch PostgreSQL."""

import json
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import import_jobs
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ImportJob, Node, NodeStage, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

FIXTURES = Path(__file__).parents[2] / "lab/import"


def test_offline_preview_detects_conflicts_and_reuses_idempotent_import(settings: Settings) -> None:
    async def seed() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = Site(name="tw_m14_site", nemonico="M14-FIX")
                db.add(site)
                await db.flush()
                db.add(
                    Node(
                        site_id=site.id,
                        role="otro",
                        display_name="Guardado",
                        mgmt_ip="198.18.210.11",
                    )
                )
                await db.commit()
        finally:
            await engine.dispose()

    async def process(batch: str) -> None:
        engine = create_engine(settings, pool_size=1)
        sessions = create_session_factory(engine)
        try:
            async with sessions() as db:
                job_id = await db.scalar(select(ImportJob.id).where(ImportJob.batch == batch))
                assert job_id is not None
            assert await import_jobs.claim(sessions) == job_id
            await import_jobs.run_job(sessions, job_id, [], concurrency=1, poll_s=0.01)
            async with sessions() as db:
                node = await db.scalar(select(Node).where(Node.display_name == "Zabbix A"))
                assert node is not None
                assert (
                    await db.scalar(select(NodeStage.node_id).where(NodeStage.node_id == node.id))
                    is None
                )
        finally:
            await engine.dispose()

    run(seed())
    modules = load_modules(["about", "snmp", "discovery"])
    api = "/api/v1/discovery/legacy-preview"
    web = "/m/discovery/legacy"
    zabbix = json.loads((FIXTURES / "zabbix-m14.json").read_text())
    prtg = json.loads((FIXTURES / "prtg-m14.json").read_text())
    secret_marker = "fixture-password-never-return"
    zabbix["zabbix_export"]["hosts"][0]["macros"] = [{"macro": "secret", "value": secret_marker}]
    try:
        with client_for(settings, modules) as client:
            login(client, make_user(settings, UserRole.VIEWER))
            assert client.get(web).status_code == 403
        with client_for(settings, modules) as client:
            token = login(client, make_user(settings, UserRole.OPERATOR))
            headers = {"X-CSRF-Token": token}
            answer = client.post(
                api, headers=headers, json={"source": "prtg", "site": "M14-FIX", "export": prtg}
            )
            assert answer.status_code == 200
            assert [x["status"] for x in answer.json()["rows"]] == ["ready", "conflict"]
            plan = {"source": "zabbix", "site": "M14-FIX", "export": zabbix}
            page = client.post(
                web,
                data={"csrf_token": token, "source": "zabbix", "site": "M14-FIX"},
                files={"file": ("fixture.json", json.dumps(zabbix), "application/json")},
            )
            assert page.status_code == 200
            assert "Continuar a la vista previa de inventario" in page.text
            assert secret_marker not in page.text
            ready = client.post(api, headers=headers, json=plan)
            assert ready.status_code == 200
            assert [x["status"] for x in ready.json()["rows"]] == ["ready", "rejected"]
            batch_response = client.post(
                "/m/discovery/bulk",
                data={"csrf_token": token, "extract": "0", "list": ready.json()["csv"]},
            )
            assert batch_response.status_code == 303
            batch_path = urlsplit(batch_response.headers["location"]).path
            assert "Zabbix A" in client.get(batch_response.headers["location"]).text
            confirmation = client.post(
                f"{batch_path}/confirm", data={"csrf_token": token, "action": "create"}
            )
            assert confirmation.status_code == 303
            run(process(batch_path.rsplit("/", 1)[1]))
            assert "Terminada" in client.get(confirmation.headers["location"]).text
            repeated = client.post(api, headers=headers, json=plan)
            assert [x["status"] for x in repeated.json()["rows"]] == ["duplicate", "rejected"]
            assert not repeated.json()["csv"]
    finally:
        cleanup(settings)


def test_the_import_screens_offer_zabbix_by_file_or_connection(settings: Settings) -> None:
    modules = load_modules(["about", "snmp", "discovery"])
    try:
        with client_for(settings, modules) as client:
            login(client, make_user(settings, UserRole.ADMIN))
            bulk = client.get("/m/discovery/bulk").text
            assert 'href="/m/discovery/legacy"' in bulk
            assert "archivo JSON exportado" in bulk
            assert "conexión a su API" in bulk
            assert "Neo4j o desde bases SQL no se dan de alta nodos" in bulk
            assert 'name="file"' in bulk  # the CSV / Excel flow is on the page itself
            update = client.get("/m/discovery/bulk?mode=update").text
            page = client.get("/m/discovery/legacy").text
            assert "<h1>Importar desde Zabbix</h1>" in page
            assert "zabbix_export.hosts" in page
            assert "Conexión a la API de Zabbix" in page
            assert page.count('name="source" value="zabbix"') == 2
            for screen in (bulk, update, page):
                assert "prtg" not in screen.lower()
    finally:
        cleanup(settings)
