"""The proactive briefing: login trigger, role filter, citations, audit."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.test_ai_assistant import seed_node, session
from tests.integration.webtools import (
    PASSWORD,
    cleanup,
    client_for,
    csrf_from,
    make_user,
    run,
)
from ztnms.core.config import Settings
from ztnms.core.models import Alert, AuditLog
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    cleanup(settings)
    yield
    cleanup(settings)


def sign_in(client: TestClient, username: str) -> Any:
    page = client.get("/login")
    return client.post(
        "/login",
        data={
            "username": username,
            "password": PASSWORD,
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )


def test_login_opens_the_network_state_unless_the_briefing_is_asked_for(
    settings: Settings,
) -> None:
    user = make_user(settings, UserRole.VIEWER)
    assert Settings.model_fields["ai_briefing_on_login"].default is False
    default = settings.model_copy(update={"ai_briefing_on_login": False})
    with client_for(default, load_modules(MODS)) as client:
        assert sign_in(client, user).headers["location"] == "/"
    on = settings.model_copy(update={"ai_briefing_on_login": True})
    with client_for(on, load_modules(MODS)) as client:
        assert sign_in(client, user).headers["location"] == "/m/ai/briefing?login=1"
    with client_for(on, load_modules(["about", "snmp", "discovery"])) as client:
        assert sign_in(client, user).headers["location"] == "/"  # no ai module: unchanged
    with client_for(on, load_modules(MODS)) as client:
        page = client.get("/login")
        explicit = client.post(
            "/login",
            data={
                "username": user,
                "password": PASSWORD,
                "login_csrf": csrf_from(page.text),
                "next": "/m/alerting/",
            },
        )
        assert explicit.headers["location"] == "/m/alerting/"  # a deep link is respected


def test_the_briefing_cites_nodes_and_alerts_and_is_audited(settings: Settings) -> None:
    async def seed() -> None:
        async with session(settings) as db:
            node = await seed_node(db, "brf", status="down")
            db.add(
                Alert(
                    dedup_key="tw_brief_1",
                    source="rule",
                    severity="critical",
                    state="active",
                    title="tw_brief alerta de prueba",
                    node_id=node.id,
                )
            )
            await db.commit()

    run(seed())
    user = make_user(settings, UserRole.OPERATOR)
    try:
        with client_for(settings, load_modules(MODS)) as client:
            sign_in(client, user)
            page = client.get("/m/ai/briefing?login=1")
            assert page.status_code == 200
            assert "nodos" in page.text
            assert "tw_brief alerta de prueba" in page.text
            assert "Continuar a Inicio" in page.text
            assert 'id="ev-E1"' in page.text  # every line cites its source
            api = client.get("/api/v1/ai/briefing").json()
            assert api["claims"]
            assert {r for c in api["claims"] for r in c["refs"]} <= {
                e["id"] for e in api["evidence"]
            }
            assert all(c["kind"] != "confirmed" for c in api["claims"])

        async def audited() -> list[AuditLog]:
            async with session(settings) as db:
                rows = await db.execute(
                    select(AuditLog).where(
                        AuditLog.username == user, AuditLog.action == "ai.briefing"
                    )
                )
                return list(rows.scalars())

        entries = run(audited())
        assert entries
        assert entries[0].after["from_login"] is True
    finally:

        async def wipe() -> None:
            from sqlalchemy import delete

            async with session(settings) as db:
                await db.execute(delete(Alert).where(Alert.dedup_key == "tw_brief_1"))
                await db.commit()

        run(wipe())


def test_the_briefing_shows_each_role_only_its_own_sections(settings: Settings) -> None:
    mods = load_modules(MODS)
    with client_for(settings, mods) as client:
        sign_in(client, make_user(settings, UserRole.VIEWER))
        viewer = client.get("/api/v1/ai/briefing").json()
    with client_for(settings, mods) as client:
        sign_in(client, make_user(settings, UserRole.ADMIN))
        admin = client.get("/api/v1/ai/briefing").json()
    assert not any("Asistente" in c["text"] for c in viewer["claims"])
    assert any("Asistente" in c["text"] for c in admin["claims"])  # only administrators see it


def test_anomalies_come_from_network_nodes_and_never_from_the_internal_node(
    settings: Settings,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import text

    from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site

    async def seed() -> tuple[int, int]:
        async with session(settings) as db:
            site = Site(name="tw_brief_anom", nemonico="BRFANOM")
            db.add(site)
            await db.flush()
            ids = []
            for ip, origin in (("198.18.241.1", "manual"), ("198.18.241.2", "internal")):
                node = Node(mgmt_ip=ip, site_id=site.id, role="otro", origin=origin)
                db.add(node)
                await db.flush()
                item = CatalogItem(
                    node_id=node.id, category="base", metric_key=f"tw.brief.{origin}",
                    oid="1.3.6.1", value_type="gauge", unit="%", suggested_interval_s=60,
                )  # fmt: skip
                db.add(item)
                await db.flush()
                now = datetime.now(UTC)
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=60,
                        origin="manual",
                        last_at=now,
                        last_value=95.0,
                    )
                )
                await db.execute(
                    text("INSERT INTO sample(time, item_id, value) VALUES (:t, :i, :v)"),
                    [
                        {"t": now - timedelta(seconds=60 * k), "i": item.id,
                         "v": 95.0 if k == 0 else 20.0 + (k % 3) * 0.3}
                        for k in range(20)
                    ],
                )  # fmt: skip
                ids.append(item.id)
            await db.commit()
            return ids[0], ids[1]

    run(seed())
    with client_for(settings, load_modules(MODS)) as client:
        sign_in(client, make_user(settings, UserRole.OPERATOR))
        text_ = " ".join(c["text"] for c in client.get("/api/v1/ai/briefing").json()["claims"])
    assert "tw.brief.manual" in text_  # a real node's departure is reported
    assert "tw.brief.internal" not in text_  # the NMS's own series are not
