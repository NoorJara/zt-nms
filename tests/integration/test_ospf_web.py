"""The OSPF comparison uses a fixture and a simulated authoritative transport source."""

import json
from pathlib import Path

import pytest
from sqlalchemy import delete

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import DataSource
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.datasources import transport
from ztnms.modules.datasources.cache import Answer

FIXTURE = Path(__file__).resolve().parents[2] / "lab/import/ospf-m13.json"
NAME = "tw_ospf_m13"


def test_ospf_compares_saved_directions_and_shows_transport_freshness(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def source() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(delete(DataSource).where(DataSource.name == NAME))
                row = DataSource(name=NAME, type="neo4j", uri="bolt://127.0.0.1:1")
                db.add(row)
                await db.commit()
                return row.id
        finally:
            await engine.dispose()

    calls: list[tuple[str, str]] = []

    async def fixture_path(
        _db: object, _secret: SecretBox, _source: DataSource, a: str, b: str
    ) -> Answer:
        calls.append((a, b))
        if b == "ZL004":
            return Answer("unavailable", None)
        return Answer("stale", {"found": True, "hosts": [], "links": [
            {"from_host": "radio-a", "to_host": "radio-b", "techs": ["FO"]}
        ]}, age_s=80)  # fmt: skip

    monkeypatch.setattr(transport, "site_path", fixture_path)
    sid = run(source())
    draft = FIXTURE.read_text()
    api = "/api/v1/topology/ospf"
    web = "/m/topology/ospf"
    modules = load_modules(["about", "snmp", "discovery", "cli", "topology", "datasources"])
    try:
        with client_for(settings, modules) as client:
            assert client.get(web).status_code in {303, 401}
            token = login(client, make_user(settings, UserRole.VIEWER))
            assert 'href="/m/topology/ospf"' in client.get("/m/topology/").text
            assert client.post(api, json=json.loads(draft)).status_code == 403
            headers = {"X-CSRF-Token": token}
            answer = client.post(api, json=json.loads(draft), headers=headers)
            assert answer.status_code == 200
            assert not calls
            page = client.post(
                web, data={"csrf_token": token, "snapshot_json": draft, "source_id": str(sid)}
            )
            assert page.status_code == 200
            assert "coste 20" in page.text
            assert "coste 30" in page.text
            assert "80 s de antigüedad" in page.text
            assert "radio-a" in page.text
            assert "Fuente sin respuesta" in page.text
            assert calls == [
                ("ZL001", "ZL002"),
                ("ZL002", "ZL004"),
                ("ZL001", "ZL003"),
                ("ZL003", "ZL004"),
            ]
            invalid = client.post(web, data={"csrf_token": token, "snapshot_json": "[fixture]"})
            assert 'role="alert"' in invalid.text
            assert "[fixture]" in invalid.text
            invalid_source = client.post(
                api, json={**json.loads(draft), "source_id": 123456789}, headers=headers
            )
            assert invalid_source.status_code == 422
    finally:
        cleanup(settings)
