"""The operator's round: a question with its context, the anomaly screen, the shift handover and
the way back from a cited guide."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, text

from tests.integration.test_ai_assistant import (
    SourceError,
    make_ctx,
    seed_item,
    seed_node,
    session,
)
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.models import Alert, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import briefing, engine
from ztnms.web.routes.documents import return_link

MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Iterator[None]:
    async def wipe() -> None:
        async with session(settings) as db:
            await db.execute(delete(Alert).where(Alert.dedup_key.like(f"{PREFIX}round%")))
            await db.execute(
                text(
                    "DELETE FROM sample WHERE item_id IN (SELECT c.id FROM catalog_item c "
                    "JOIN node n ON n.id = c.node_id WHERE n.display_name LIKE 'tw-ai-round%')"
                )
            )
            await db.execute(delete(Node).where(Node.display_name.like("tw-ai-round%")))
            await db.execute(delete(Site).where(Site.name.like(f"{PREFIX}ai_round%")))
            await db.commit()

    run(wipe())
    yield
    run(wipe())
    cleanup(settings)


async def _node(settings: Settings, tag: str = "round") -> int:
    async with session(settings) as db:
        node = await seed_node(db, tag)
        await db.commit()
        return node.id


def test_a_transport_source_that_fails_does_not_break_the_answer_about_a_node(
    settings: Settings,
) -> None:
    node_id = run(_node(settings))

    async def down(*args: Any) -> Any:
        raise SourceError("conexión rechazada")

    async def ask() -> Any:
        async with session(settings) as db:  # the node is loaded by the engine, as on the web
            ctx = await make_ctx(db, settings)
            return (await engine.ask(ctx, engine.Scope(node_id=node_id), transport_fetch=down))[0]

    report = run(ask())
    assert "tw-ai-round" in report.summary
    assert any("Transporte sin confirmar" in m for m in report.missing)


@pytest.mark.parametrize(
    ("value", "label"),
    [
        ("/m/ai/assistant?alerta=382#home-chat", "Volver a la alerta #382"),
        ("/?falla=383&ver=abiertas#home-chat", "Volver a la alerta #383"),
        ("/m/ai/assistant?nodo=7#home-chat", "Volver a la pregunta"),
    ],
)
def test_a_cited_page_leads_back_to_the_question(value: str, label: str) -> None:
    assert return_link(value) == {"href": value, "label": label}


@pytest.mark.parametrize(
    "value",
    ["", "//evil.example/", "https://evil.example/", "javascript:alert(1)", "/\\evil.example",
     "/admin/users", "/?x=1\n"],
)  # fmt: skip
def test_a_way_back_to_anywhere_else_is_ignored(value: str) -> None:
    assert return_link(value) is None


def test_the_assistant_and_the_pages_that_open_it_keep_the_context(settings: Settings) -> None:
    async def seed() -> tuple[int, int]:
        node_id = await _node(settings)
        async with session(settings) as db:
            alert = Alert(
                dedup_key=f"{PREFIX}round_ctx", source="rule", node_id=node_id,
                severity="warning", title="tw ronda contexto", detail={},
            )  # fmt: skip
            db.add(alert)
            await db.commit()
            return node_id, alert.id

    node_id, alert_id = run(seed())
    with client_for(settings, load_modules(MODS)) as client:
        login(client, make_user(settings, UserRole.OPERATOR))
        assert (
            f"/m/ai/assistant?alerta={alert_id}" in client.get(f"/m/alerting/alert/{alert_id}").text
        )
        assert f"/m/ai/assistant?nodo={node_id}" in client.get(f"/inventory/nodes/{node_id}").text
        page = client.get(f"/m/ai/assistant?alerta={alert_id}").text
        assert f'hx-get="/m/ai/home/chat?falla={alert_id}&amp;vista=asistente"' in page
        assert 'name="item_id" min=' not in page  # a series is picked by name
        box = client.get(f"/m/ai/home/chat?nodo={node_id}").text
        assert f'data-node-id="{node_id}"' in box
        assert "Preguntas listas" not in box  # free questions only (ADR-103)
        assert 'id="chat-question"' in box
        of_alarm = client.get(f"/m/ai/home/chat?falla={alert_id}").text
        assert "chat-example" not in of_alarm
        assert 'id="context-keep-node"' in page  # the alarm brings its device
        asked = client.get(f"/m/ai/home/chat?falla={alert_id}&vista=asistente").text
        assert asked.index('id="chat-question"') < asked.index('id="chat-brief"')
        assert of_alarm.index('id="chat-brief"') < of_alarm.index('id="chat-question"')
        gone = client.get("/m/ai/assistant?alerta=2147483000").text
        assert "no existe o no puede verla" in gone


def test_anomalies_keep_network_and_internal_series_apart_and_say_what_is_missing(
    settings: Settings,
) -> None:
    async def seed() -> tuple[int, int]:
        async with session(settings) as db:
            node = await seed_node(db, "round")
            short = await seed_item(db, node, "cpu.usage", value_type="gauge")
            old = await seed_item(db, node, "mem.usage", value_type="gauge")
            now = datetime.now(UTC)
            rows = [(short.catalog_item_id, now - timedelta(seconds=30 + 60 * k)) for k in range(4)]
            rows.append((old.catalog_item_id, now - timedelta(days=3)))
            for item, at in rows:
                await db.execute(
                    text("INSERT INTO sample (time, item_id, value) VALUES (:t, :i, 5)"),
                    {"t": at, "i": item},
                )
            await db.commit()
            return short.catalog_item_id, old.catalog_item_id

    short, old = run(seed())
    with client_for(settings, load_modules(MODS)) as client:
        login(client, make_user(settings, UserRole.OPERATOR))
        network = client.get("/m/ai/").text
        assert "Uso de CPU — 4 muestras en 24 h" in network
        assert "zt-nms-self" not in network
        assert "tw-ai-round" not in client.get("/m/ai/?origen=interna").text
        few = client.get(f"/m/ai/?item={short}").text
        assert "Datos insuficientes" in few
        assert "<strong>3</strong> (mínimo 12)" in few
        stale = client.get(f"/m/ai/?item={old}").text
        assert "No hay muestras en las últimas 24 h." in stale
        assert "Última muestra:" in stale


def test_the_handover_counts_every_open_alarm_says_its_limit_and_shows_the_changes(
    settings: Settings,
) -> None:
    async def seed() -> None:
        node_id = await _node(settings)
        async with session(settings) as db:
            for n in range(briefing.MAX_DETAIL + 2):
                alert = Alert(
                    dedup_key=f"{PREFIX}round_{n}", source="rule", node_id=node_id,
                    severity="critical", title=f"tw ronda {n}", detail={},
                )  # fmt: skip
                db.add(alert)
                await db.flush()
            await db.execute(
                text(
                    "INSERT INTO alert_event (time, alert_id, node_id, kind, severity, message, "
                    "payload) VALUES (now() - interval '2 hours', :a, :n, 'opened', 'critical', "
                    "'tw_round', '{}')"
                ),
                {"a": alert.id, "n": node_id},
            )
            await db.commit()

    run(seed())
    with client_for(settings, load_modules(MODS)) as client:
        login(client, make_user(settings, UserRole.OPERATOR))
        report = client.get("/api/v1/ai/briefing?horas=8").json()
        said = [c["text"] for c in report["claims"] if c["section"] == "pending"]
        total = int(said[0].split()[0])
        assert total >= briefing.MAX_DETAIL + 2
        assert len(said) == 1 + briefing.MAX_DETAIL
        assert f"Se detallan {briefing.MAX_DETAIL} de {total} alertas abiertas" in " ".join(
            report["missing"]
        )
        changes = " ".join(c["text"] for c in report["claims"] if c["section"] == "changes")
        assert "Cambios de alarmas en las últimas 8 h" in changes
        assert "Abierta:" in changes
        everything = " ".join(c["text"] for c in report["claims"])
        assert "unmonitored" not in everything
        assert client.get("/api/v1/ai/briefing?horas=999").json()["scope"]["hours"] == 12
        page = client.get("/m/ai/briefing?horas=8").text
        assert "entrega de turno" in page
        assert "Pendiente ahora" in page
