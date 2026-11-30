"""Home page: the failures block, the question to the AI and the menu that stays open."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError

from tests.integration.test_ai_agent import Scripted, claim, done, final
from tests.integration.test_ai_assistant import seed_node, session
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import alert_closure, alert_query
from ztnms.core.config import Settings
from ztnms.core.models import Alert, AuditLog, Event, Node, NodeComponent, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import chat, tools
from ztnms.modules.ai.inference import Reply, ToolCall
from ztnms.modules.ai.mcp_tools import EventArgs
from ztnms.modules.alerting import service as alerting
from ztnms.web.app import CORE_PERMISSIONS

MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    _drop(settings)
    cleanup(settings)
    yield
    _drop(settings)
    cleanup(settings)


def _drop(settings: Settings) -> None:
    async def go() -> None:
        async with session(settings) as db:
            await db.execute(delete(Alert).where(Alert.dedup_key.like("tw_hf%")))
            # «recent activity» is global: nothing of this test may stay as the newest thing
            await db.execute(text("DELETE FROM alert_event WHERE message LIKE 'tw_hf%'"))
            await db.execute(delete(Event).where(Event.message.like("tw_hf%")))
            await db.commit()

    run(go())


def _seed(settings: Settings) -> dict[str, int]:
    out: dict[str, int] = {}

    async def go() -> None:
        now = datetime.now(UTC)
        async with session(settings) as db:
            down = await seed_node(db, "hfa", status="down")
            other = await seed_node(db, "hfbb", status="up")
            out.update(node=down.id, other=other.id, site=down.site_id, other_site=other.site_id)
            db.add(NodeComponent(node_id=down.id, kind="interface", key="GigabitEthernet0/0/9"))

            def alert(key: str, node: Node, state: str, **kw: Any) -> Alert:
                row = Alert(
                    dedup_key=f"tw_hf_{key}",
                    source="rule",
                    severity=kw.pop("severity", "critical"),
                    state=state,
                    title=f"tw_hf falla {key} <b>",
                    node_id=node.id,
                    opened_at=kw.pop("opened_at", now - timedelta(hours=2)),
                    **kw,
                )
                db.add(row)
                return row

            rows = {
                "pendiente": alert("pendiente", down, "active"),
                "reconocida": alert(
                    "reconocida", other, "acknowledged", severity="warning",
                    acked_by="ana", acked_at=now,
                ),
                "reciente": alert(
                    "reciente", down, "resolved", resolved_by="auto",
                    resolved_at=now - timedelta(hours=1),
                ),
                "vieja": alert(
                    "vieja", down, "resolved", resolved_by="luis",
                    opened_at=now - timedelta(days=5), resolved_at=now - timedelta(days=3),
                ),
            }  # fmt: skip
            await db.commit()
            out.update({k: v.id for k, v in rows.items()})

    run(go())
    return out


def _shown(page: str) -> list[int]:
    return [int(i) for i in re.findall(r'data-failure="(\d+)"', page)]


def test_one_header_five_rows_and_open_failures_however_old(settings: Settings) -> None:
    ids = _seed(settings)

    async def more() -> None:
        now = datetime.now(UTC)
        async with session(settings) as db:
            old = await db.get(Alert, ids["pendiente"])
            old.opened_at = now - timedelta(days=40)
            for i in range(6):
                db.add(Alert(dedup_key=f"tw_hf_extra{i}", source="rule", severity="warning",
                             state="active", title=f"tw_hf extra {i}", node_id=ids["node"],
                             opened_at=now - timedelta(minutes=i)))  # fmt: skip
            await db.commit()

    run(more())
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        text = client.get("/", params={"sitio": ids["site"]}).text
        order = [
            text.index(mark)
            for mark in ('id="home-panels"', "Servidor zt-nms", 'id="resumen-asistente"',
                         'id="home-head"', "<table class=\"home-rows\"", 'id="home-chat"')
        ]  # fmt: skip
        assert order == sorted(order)  # indicators first, one panel: header, table, chat
        assert text.count('<section class="card home-assistant"') == 1
        panel = text[text.index('id="resumen-asistente"') :]
        header = ("Alcance:", "nodos disponibles", "alertas abiertas</span>", "pendientes</span>")
        for once in (*header, "Actualizado"):
            assert panel.count(once) == 1, once
        flat = " ".join(panel.split())
        assert "<strong>0 de 1</strong> nodos disponibles" in flat
        assert "<strong>7</strong> alertas abiertas" in flat
        assert "home-failures-scroll" not in panel
        assert "Seleccionar" not in panel
        assert 'id="home-summary"' not in panel
        # five rows, critical first although it is forty days old; the rest is in the history
        assert len(_shown(text)) == 5
        assert _shown(text)[0] == ids["pendiente"]
        assert "hace 40 d" in panel
        assert "5 de 7 fallas abiertas" in panel
        assert "tw_hf falla pendiente &lt;b&gt;" in text  # data, never markup
        assert "Preguntar a la IA" in panel
        assert f"/m/alerting/?ventana=abiertas&amp;sitio_id={ids['site']}" in panel
        every = client.get("/m/alerting/", params={"ventana": "abiertas", "sitio_id": ids["site"]})
        assert "<strong>7</strong> alertas" in every.text
        acked = client.get("/", params={"sitio": ids["other_site"]}).text
        assert _shown(acked) == [ids["reconocida"]]
        assert 'Reconocida</span> <span class="hr-who">ana<' in acked
        # choosing an alarm sets the chat context; the table is not narrowed by it
        picked = client.get("/", params={"sitio": ids["site"], "falla": ids["vieja"]}).text
        assert _shown(picked) == _shown(text)
        assert f"/m/ai/home/chat?sitio={ids['site']}&amp;falla={ids['vieja']}" in picked
        assert f"ver=abiertas&amp;sitio={ids['site']}&amp;falla={ids['vieja']}" in picked
        assert client.get("/", params={"ver": "inventado", "sitio": "x"}).status_code == 200
        fragment = client.get("/ui/home/failures", params={"sitio": ids["site"]})
        assert "<html" not in fragment.text
        assert _shown(fragment.text) == _shown(text)
        assert "chat-form" not in fragment.text  # the refresh never touches the conversation


def test_recent_activity_names_each_thing_by_its_stored_type(settings: Settings) -> None:
    ids = _seed(settings)

    async def happen() -> None:
        now = datetime.now(UTC) - timedelta(minutes=1)
        async with session(settings) as db:
            for n, (kind, message, alert, payload) in enumerate(
                [
                    (
                        "resolved",
                        "tw_hf se recuperó",
                        ids["reciente"],
                        {"by": "auto", "reason": alert_closure.RECOVERED},
                    ),
                    ("resolved", "tw_hf cerrada por luis", ids["vieja"], {"by": "luis"}),
                    ("trap", "tw_hf trap recibido", None, {}),
                    ("label", "tw_hf etiqueta", ids["pendiente"], {}),
                ]
            ):
                await alerting.log_event(
                    db, kind, message, alert_id=alert, node_id=ids["node"], payload=payload,
                    at=now + timedelta(seconds=n),
                )  # fmt: skip
            db.add(Event(kind="status", severity="info", message="tw_hf vuelve a UP",
                         node_id=ids["node"], at=now + timedelta(seconds=10),
                         data={"from": "down", "to": "up"}))  # fmt: skip
            db.add(Event(kind="discovery", severity="info", message="tw_hf descubrimiento",
                         node_id=ids["node"], at=now + timedelta(seconds=9)))  # fmt: skip
            await db.commit()

    run(happen())
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        page = client.get("/", params={"sitio": ids["site"], "ver": "actividad"}).text
        panel = page[page.index('id="resumen-asistente"') :]
        rows = panel[panel.index("<tbody>") : panel.index("</tbody>")].split("<tr")[1:]
        assert len(rows) == 5
        seen = [
            (kind, next(m for m in ("vuelve a UP", "descubrimiento", "trap recibido",
                                    "cerrada por luis", "se recuperó") if m in row))
            for row in rows
            for kind in (
                "Recuperación", "Recuperación confirmada", "Discovery", "Trap", "Cierre manual"
            )
            if f'<span class="hr-type">{kind}</span>' in row
        ]  # fmt: skip
        assert seen == [
            ("Recuperación", "vuelve a UP"),
            ("Discovery", "descubrimiento"),
            ("Trap", "trap recibido"),
            ("Cierre manual", "cerrada por luis"),
            ("Recuperación confirmada", "se recuperó"),
        ]
        assert "tw_hf etiqueta" not in panel
        assert "hace " in rows[0]
        assert "Ver todos los eventos" in panel
        assert 'class="active" aria-current="page">Actividad reciente' in panel


def test_the_full_history_has_dates_pages_and_filters(settings: Settings) -> None:
    ids = _seed(settings)
    user = make_user(settings, UserRole.VIEWER)
    today = datetime.now(UTC).date()
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)

        def total(**params: Any) -> str:
            page = client.get("/m/alerting/", params={"sitio_id": ids["site"], **params})
            assert page.status_code == 200, page.text
            return re.search(r"<strong>(\d+)</strong> alertas", page.text).group(1)  # type: ignore[union-attr]

        assert total() == "1"
        assert total(view="history") == "2"  # resolved, however old
        assert total(ventana="todas") == "3"
        old = str(today - timedelta(days=4))
        assert total(ventana="todas", hasta=old) == "1"
        assert total(ventana="todas", desde=old) == "2"
        assert total(ventana="todas", node="no-existe") == "0"
        second = client.get("/m/alerting/", params={"ventana": "todas", "pagina": 2})
        assert second.status_code == 200
        form = client.get("/m/alerting/").text
        for field in ('name="desde"', 'name="hasta"', 'name="sitio_id"', 'name="tipo"',
                      'name="ventana"'):  # fmt: skip
            assert field in form, field
        assert client.get("/m/alerting/", params={"site": "no-existe"}).text.count(
            "<strong>0</strong> alertas"
        )


def test_failures_without_the_alerting_or_ai_modules(settings: Settings) -> None:
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as client:
        login(client, user)
        page = client.get("/").text
        assert "El módulo de alertas está desactivado." in page
        assert 'id="home-chat"' not in page
        assert "home_chat.js" not in page


def _ask(client: Any, csrf: str, **body: Any) -> Any:
    return client.post("/api/v1/ai/chat", json=body, headers={"X-CSRF-Token": csrf})


def test_chat_scope_asks_only_for_what_is_missing_and_cites(settings: Settings) -> None:
    ids = _seed(settings)
    user = make_user(settings, UserRole.OPERATOR)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, user)
        box = client.get("/m/ai/home/chat", params={"sitio": ids["site"]})
        assert "Pregúntale a la IA sobre tu red" in box.text
        assert f'data-site-id="{ids["site"]}"' in box.text
        picked = client.get("/m/ai/home/chat", params={"falla": ids["pendiente"]})
        assert f'data-alert-id="{ids["pendiente"]}"' in picked.text
        csrf = csrf_from(client.get("/m/ai/assistant").text) or csrf

        whole = _ask(client, csrf, question="¿Qué fallas hay ahora?").json()
        assert whole["status"] == "answer"
        assert whole["scope"] == "Toda la red"
        report = whole["report"]
        assert report["provider"] == "rules"
        assert report["evidence"]
        assert "alertas abiertas registradas en toda la red" in report["summary"]
        assert all(e["source_label"] and e["href"] and e["text"] for e in report["evidence"])
        assert not any("documentación" in m.lower() for m in report["missing"])

        site = _ask(client, csrf, question="fallas", site_id=ids["site"]).json()
        assert site["scope"].startswith("Sitio ")
        text = " ".join(c["text"] for c in site["report"]["claims"])
        assert "falla pendiente" in text
        assert "falla reconocida" not in text
        assert site["report"]["summary"].startswith("1 alerta abierta registrada en el sitio ")

        fault = _ask(client, csrf, question="¿qué pasó?", alert_id=ids["pendiente"]).json()
        assert fault["scope"].startswith(f"Alerta #{ids['pendiente']} · tw_hf falla pendiente")
        since = _ask(
            client, csrf, question="¿desde cuándo y qué evidencia hay?", alert_id=ids["pendiente"]
        ).json()
        assert since["alert_id"] == ids["pendiente"]
        assert since["link"] == f"/m/alerting/alert/{ids['pendiente']}"
        first = since["report"]["claims"][0]
        assert first["text"].startswith(f"Alerta #{ids['pendiente']} «tw_hf falla pendiente")
        assert "abierta desde el " in first["text"]
        assert "pendiente, sin responsable" in first["text"]
        hrefs = {e["id"]: e["href"] for e in since["report"]["evidence"]}
        assert hrefs[first["refs"][0]] == f"/m/alerting/alert/{ids['pendiente']}"
        about = " ".join(c["text"] for c in since["report"]["claims"])
        assert "falla reconocida" not in about  # only the chosen alarm
        context = client.get(
            "/m/ai/home/chat", params={"sitio": ids["site"], "falla": ids["pendiente"]}
        ).text
        assert "Preguntando por" in context
        assert f'href="/?sitio={ids["site"]}#home-chat" id="chat-unpick"' in context
        assert 'href="/?#home-chat" id="chat-whole"' in context

        device = _ask(client, csrf, question="¿cómo está este equipo?").json()
        assert device["status"] == "needs"
        assert device["needs"][0]["field"] == "node_id"
        again = _ask(client, csrf, question="¿cómo está este equipo?", node_id=ids["node"]).json()
        assert again["status"] == "answer"
        assert again["scope"].startswith("Equipo tw-ai-")  # the picked device, by name
        port = _ask(client, csrf, question="revisa esta interfaz", node_id=ids["node"]).json()
        assert port["needs"][0]["field"] == "interface"
        assert port["needs"][0]["options"][0]["value"] == "GigabitEthernet0/0/9"
        route = _ask(client, csrf, question="¿qué ruta OSPF usa?").json()
        assert route["status"] == "needs"
        assert route["needs"][0]["field"] == "ospf"
        given = _ask(client, csrf, question="ruta OSPF entre 10.0.0.1 y 10.0.0.9").json()
        assert given["status"] == "answer"
        assert _ask(client, csrf, question="hola", alert_id=2147483000).status_code == 404
        assert _ask(client, csrf, question="x").status_code == 422
        assert client.post("/api/v1/ai/chat", json={"question": "hola"}).status_code == 403

    async def audited() -> int:
        async with session(settings) as db:
            rows = await db.execute(
                select(AuditLog).where(AuditLog.username == user, AuditLog.action == "ai.ask")
            )
            return len(rows.scalars().all())

    assert run(audited()) == 6  # answers only: a request for data consults nothing


def test_loading_the_home_never_calls_a_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ztnms.modules.ai import agent

    async def forbidden(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("the model must only run for an explicit question")

    monkeypatch.setattr(agent, "run_agent", forbidden)
    with_model = settings.model_copy(
        update={"ai_enabled": True, "ai_backend": "ollama",
                "ai_ollama_url": "http://127.0.0.1:9", "ai_model": "m"}
    )  # fmt: skip
    user = make_user(settings, UserRole.VIEWER)
    with client_for(with_model, load_modules(MODS)) as client:
        login(client, user)
        for path in ("/", "/ui/home/failures", "/m/ai/home/chat"):
            assert client.get(path).status_code == 200, path
        assert 'value="agent"' in client.get("/m/ai/home/chat").text


def test_the_menu_arrives_with_the_active_group_open_and_ai_grouped(settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN, tag="adm")
    viewer = make_user(settings, UserRole.VIEWER, tag="view")

    def groups(page: str) -> dict[str, tuple[bool, str]]:
        found = re.findall(r"<details name=\"app-nav-groups\"([^>]*)>(.*?)</details>", page, re.S)
        out = {}
        for attrs, body in found:
            label = re.search(r'<span class="nav-label">([^<]+)</span>', body).group(1)  # type: ignore[union-attr]
            out[label] = (" open" in attrs, body)
        return out

    with client_for(settings, load_modules(MODS)) as client:
        login(client, admin)
        menu = groups(client.get("/admin/users").text)
        opened = [name for name, (is_open, _) in menu.items() if is_open]
        assert opened == ["Sistema"]
        body = menu["Sistema"][1]
        assert 'href="/admin/users" class="active" aria-current="page"' in body
        assert 'href="/admin/audit"' in body
        assert 'href="/admin/backups"' in body
        ai = menu["IA / ML"][1]
        for href in ("/m/ai/assistant", "/m/ai/", "/documents", "/m/ai/settings"):
            assert f'href="{href}"' in ai, href
        assert "Documentos (RAG)" in ai
        assert "Anomalías" in ai
        assert "/documents" not in menu["Operación"][1] if "Operación" in menu else True
    with client_for(settings, load_modules(MODS)) as client:
        login(client, viewer)
        ai = groups(client.get("/").text)["IA / ML"][1]
        assert 'href="/m/ai/settings"' not in ai
        assert 'href="/m/ai/assistant"' in ai
    with client_for(settings, load_modules(["about", "snmp", "discovery"])) as client:
        login(client, viewer)
        menu = groups(client.get("/").text)
        assert "IA / ML" not in menu
        assert 'href="/documents"' in menu["Operación"][1]


def test_site_names_are_listed_for_the_filter(settings: Settings) -> None:
    ids = _seed(settings)

    async def name() -> str:
        async with session(settings) as db:
            return str((await db.get(Site, ids["site"])).name)  # type: ignore[union-attr]

    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        assert f'<option value="{ids["site"]}">{run(name())}</option>' in client.get("/").text


# --- «¿Qué fallas hay ahora?» -------------------------------------------------------------------

NOW = "¿Qué fallas hay ahora?"


def _ctx(db: Any, settings: Settings, role: UserRole = UserRole.ADMIN) -> tools.Ctx:
    modules = load_modules(MODS)
    return tools.Ctx(
        db=db, role=role, permissions={**CORE_PERMISSIONS, **modules.permissions},
        modules=frozenset(modules.names), settings=settings,
    )  # fmt: skip


def _answer(
    settings: Settings, question: str = NOW, *, backend: Any = None, site: int | None = None,
    prepare: Any = None,
) -> Any:  # fmt: skip
    async def go() -> Any:
        async with session(settings) as db:
            if prepare is not None:
                await prepare(db)
            ctx = _ctx(db, settings)
            ask = chat.ChatAsk(
                question=question, site_id=site, mode="agent" if backend else "rules"
            )
            choice, needs = await chat.choose(ctx, ask)
            assert needs == []
            return await chat.answer(ctx, backend, choice, ask)

    return run(go())


def test_now_counts_what_is_open_however_old(settings: Settings) -> None:
    ids = _seed(settings)

    async def age(db: Any) -> None:
        row = await db.get(Alert, ids["pendiente"])
        row.opened_at = datetime.now(UTC) - timedelta(days=40)
        await db.commit()

    report = _answer(settings, site=ids["site"], prepare=age)
    assert report.summary.startswith("1 alerta abierta registrada en el sitio ")
    assert "1 pendientes y 0 reconocidas" in report.summary
    assert report.tools == ["alerts_search"]
    assert not any(e.tool == "docs" for e in report.evidence)
    assert any(f"Alerta #{ids['pendiente']} " in c.text for c in report.claims)
    done = _answer(settings, "¿Qué fallas se resolvieron?", site=ids["site"])
    assert done.summary.startswith("2 alertas resueltas en los últimos 7 días")
    recent = _answer(settings, "fallas recientes", site=ids["site"])
    assert "Resueltas en las últimas 24 h: 1." in recent.summary


def test_zero_rows_say_zero_and_coverage_is_apart(settings: Settings) -> None:
    ids = _seed(settings)

    async def quiet(db: Any) -> None:
        await db.execute(delete(Alert).where(Alert.dedup_key.like("tw_hf%")))
        node = await db.get(Node, ids["node"])
        node.mon_status = "unmonitored"
        await db.commit()

    report = _answer(settings, site=ids["site"], prepare=quiet)
    assert report.summary.startswith("0 alertas abiertas registradas en el sitio ")
    assert report.confidence != "insufficient"
    assert any("sin monitorear" in m for m in report.missing)


def test_a_failed_query_is_reported_and_claims_nothing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_a: Any, **_kw: Any) -> Any:
        raise OperationalError("select", {}, Exception("boom"))

    monkeypatch.setattr(alert_query, "search", broken)
    report = _answer(settings)
    assert report.summary.startswith("La consulta de alertas falló (OperationalError)")
    assert "0 alertas" not in report.summary
    assert report.confidence == "insufficient"


def test_with_a_model_the_server_count_stays_and_only_the_alerts_tool_is_offered(
    settings: Settings,
) -> None:
    ids = _seed(settings)
    model = Scripted(
        # the calls the real model made: a window it invented and «hours» it does not need
        lambda m: Reply("", (ToolCall("alerts_search", {"window": "ahora", "hours": ""}),)),
        done,
        final(lambda found: [claim("No hay alertas abiertas.", found[:1])]),
    )
    report = _answer(settings, backend=model, site=ids["site"])
    assert report.provider == "llm:scripted-1"
    assert report.summary.startswith("1 alerta abierta registrada")
    assert {t["function"]["name"] for t in model.tool_defs or []} == {"alerts_search"}
    assert any("Contradice el recuento" in r for r in report.rejected)
    assert not any(c.text == "No hay alertas abiertas." for c in report.claims)
    texts = [e.text for e in report.evidence]
    assert len(texts) == len(set(texts)), texts  # the model's reading adds no duplicate


def test_event_search_accepts_the_hours_a_model_sends() -> None:
    for sent, used in ((None, 24), ("", 24), (0, 24), (-3, 24), ("abc", 24), (720, 168),
                       ("48", 48), (1.5, 1)):  # fmt: skip
        assert EventArgs.model_validate({"hours": sent}).hours == used, sent
    assert EventArgs.model_validate({}).hours == 24


def test_the_nms_is_not_a_place_and_an_empty_site_says_so_once(settings: Settings) -> None:
    _seed(settings)

    async def places() -> tuple[int, int]:
        async with session(settings) as db:
            own = Site(name="tw_ai_solo_nms", nemonico="TWNMS")
            db.add(own)
            await db.flush()
            db.add(Node(mgmt_ip="198.18.251.9", site_id=own.id, role="otro", origin="internal",
                        display_name="tw-ai-zt-nms-self"))  # fmt: skip
            empty = Site(name="tw_ai_vacio", nemonico="TWVAC")
            db.add(empty)
            await db.commit()
            return own.id, empty.id

    own_site, empty_site = run(places())
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        page = client.get("/").text
        assert f'<option value="{own_site}"' not in page
        assert f'<option value="{empty_site}"' in page
        void = client.get("/", params={"sitio": empty_site}).text
        assert void.count('id="home-empty"') == 1
        assert "No hay fallas abiertas registradas en sitio tw_ai_vacio" in void
        assert "<strong>0 de 0</strong> nodos disponibles" in " ".join(void.split())
