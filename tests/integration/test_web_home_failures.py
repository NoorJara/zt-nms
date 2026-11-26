"""Home page: the failures block, the question to the AI and the menu that stays open."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from tests.integration.test_ai_agent import Scripted, claim, done, final
from tests.integration.test_ai_assistant import seed_node, session
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import alert_query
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
    import re

    return [int(i) for i in re.findall(r'data-failure="(\d+)"', page)]


def test_failures_come_first_with_attention_state_owner_and_filters(settings: Settings) -> None:
    ids = _seed(settings)
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        page = client.get("/", params={"sitio": ids["site"]})
        assert page.status_code == 200
        text = page.text
        order = [
            text.index(mark)
            for mark in ('id="home-panels"', "Servidor zt-nms", 'id="resumen-asistente"',
                         'id="home-summary"', 'id="home-failures"', 'id="home-chat"')
        ]  # fmt: skip
        assert order == sorted(order)  # indicators first, one panel at the end
        assert text.count('<section class="card home-assistant"') == 1
        assert "Resumen de red y asistente" in text
        # both are labelled: what the counts say and what the list shows
        assert "2 abiertas</strong>" not in text  # this site: one open alert
        assert "<strong>1 abiertas</strong>" in text
        assert "resueltas: 1 en 24 h, 2 en 7 días" in text
        assert "abiertas y resueltas en 24 h</strong> · 2 de 2 alarmas" in text
        # pending and recently resolved of this site; the old one only under «Resueltas»
        assert _shown(text) == [ids["pendiente"], ids["reciente"]]
        assert "tw_hf falla pendiente &lt;b&gt;" in text  # data, never markup
        assert "Sin reconocer" in text
        assert "automática" in text
        assert "Reconocimiento</th><th>Resolución" in text
        only = client.get("/", params={"sitio": ids["site"], "ver": "abiertas"}).text
        assert _shown(only) == [ids["pendiente"]]
        assert "solo abiertas (pendientes y reconocidas)</strong> · 1 de 1 alarmas" in only
        picked = client.get("/", params={"falla": ids["vieja"]}).text
        assert _shown(picked) == [ids["vieja"]]  # listed whatever its state or age
        assert f"alarma #{ids['vieja']}:" in picked
        assert "Quitar la alarma seleccionada" in picked
        assert f"/m/ai/home/summary?falla={ids['vieja']}" in picked
        assert f"/m/ai/home/chat?falla={ids['vieja']}" in picked
        assert f"/ui/home/failures?ver=recientes&amp;sitio={ids['site']}" in text
        done = client.get("/", params={"sitio": ids["site"], "ver": "resueltas"}).text
        assert _shown(done) == [ids["reciente"], ids["vieja"]]
        assert "luis" in done
        acked = client.get("/", params={"sitio": ids["other_site"], "ver": "reconocidas"}).text
        assert _shown(acked) == [ids["reconocida"]]
        assert "Reconocida" in acked
        assert ">ana<" in acked.replace("\n", "").replace("  ", "")
        assert (
            _shown(client.get("/", params={"ver": "pendientes"}).text).count(ids["reconocida"]) == 0
        )
        assert client.get("/", params={"ver": "inventado", "sitio": "x"}).status_code == 200
        fragment = client.get("/ui/home/failures", params={"sitio": ids["site"]})
        assert "<html" not in fragment.text
        assert _shown(fragment.text) == _shown(text)
        assert "chat-form" not in fragment.text  # the refresh never touches the conversation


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
        assert fault["scope"].startswith(f"Alarma #{ids['pendiente']}: ")
        first = fault["report"]["claims"][0]
        assert first["text"].startswith(f"Alarma seleccionada #{ids['pendiente']}")
        hrefs = {e["id"]: e["href"] for e in fault["report"]["evidence"]}
        assert hrefs[first["refs"][0]] == f"/m/alerting/alert/{ids['pendiente']}"

        device = _ask(client, csrf, question="¿cómo está este equipo?").json()
        assert device["status"] == "needs"
        assert device["needs"][0]["field"] == "node_id"
        again = _ask(client, csrf, question="¿cómo está este equipo?", node_id=ids["node"]).json()
        assert again["status"] == "answer"
        assert "equipo" in again["scope"]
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
        summary = client.get("/m/ai/home/summary", params={"sitio": ids["site"]}).text
        assert "calculado el" in summary
        assert "1 alerta abierta registrada en el sitio " in summary
        assert "Ver registro de alertas" in summary
        assert "Asistente" not in summary  # the engine is not a finding about the network
        chosen = client.get("/m/ai/home/summary", params={"falla": ids["reconocida"]}).text
        assert f"Alarma seleccionada #{ids['reconocida']}" in chosen
        assert "reconocida por ana" in chosen

    async def audited() -> int:
        async with session(settings) as db:
            rows = await db.execute(
                select(AuditLog).where(AuditLog.username == user, AuditLog.action == "ai.ask")
            )
            return len(rows.scalars().all())

    assert run(audited()) == 5  # answers only: a request for data consults nothing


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
        for path in ("/", "/ui/home/failures", "/m/ai/home/chat", "/m/ai/home/summary"):
            assert client.get(path).status_code == 200, path
        assert 'value="agent"' in client.get("/m/ai/home/chat").text


def test_the_menu_arrives_with_the_active_group_open_and_ai_grouped(settings: Settings) -> None:
    import re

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


def test_one_panel_lists_each_alarm_once_with_history_and_the_events_apart(
    settings: Settings,
) -> None:
    ids = _seed(settings)

    async def history() -> tuple[int, int]:
        async with session(settings) as db:
            now = datetime.now(UTC)
            await alerting.log_event(
                db, "opened", "tw_hf apertura registrada", alert_id=ids["pendiente"],
                node_id=ids["node"], at=now - timedelta(hours=2),
            )  # fmt: skip
            proof = await alerting.log_event(
                db, "trap", "tw_hf trap que sustenta la alarma", node_id=ids["node"], at=now
            )
            await alerting.log_event(
                db, "trap", "tw_hf trap sin alarma", node_id=ids["node"], at=now
            )
            row = await db.get(Alert, ids["pendiente"])
            row.detail = {"events": [proof], "count": 3}
            db.add(Event(kind="discovery", severity="info", message="tw_hf descubrimiento",
                         node_id=ids["node"]))  # fmt: skip
            own = Site(name="tw_ai_solo_nms", nemonico="TWNMS")
            db.add(own)
            await db.flush()
            db.add(Node(mgmt_ip="198.18.251.9", site_id=own.id, role="otro", origin="internal",
                        display_name="tw-ai-zt-nms-self"))  # fmt: skip
            empty = Site(name="tw_ai_vacio", nemonico="TWVAC")
            db.add(empty)
            await db.commit()
            return own.id, empty.id

    own_site, empty_site = run(history())
    user = make_user(settings, UserRole.VIEWER)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, user)
        page = client.get("/", params={"sitio": ids["site"]}).text
        panel = page[page.index('id="resumen-asistente"') :]
        assert page.count('<section class="card home-assistant"') == 1
        assert "Eventos sin alarma asociada" not in page[: page.index('id="resumen-asistente"')]
        assert panel.count(f'data-failure="{ids["pendiente"]}"') == 1
        row = panel[panel.index(f'data-failure="{ids["pendiente"]}"') :]
        row = row[: row.index("</tr>")]
        assert "tw_hf apertura registrada" in row  # its history
        assert "tw_hf trap que sustenta la alarma" in row  # its original trap
        assert "3 ocurrencias" in row
        assert "Sin reconocer" in row
        assert "Abierta" in row
        events = panel[panel.index('id="home-events"') :]
        assert "tw_hf trap sin alarma" in events
        assert "tw_hf descubrimiento" in events
        assert "tw_hf trap que sustenta la alarma" not in events  # it belongs to its alarm
        assert "Volver a toda la red" in panel
        assert f'<option value="{own_site}"' not in page  # the NMS itself is not a place
        assert f'<option value="{empty_site}"' in page
        void = client.get("/", params={"sitio": empty_site}).text
        assert "home-failures-scroll" not in void
        assert "home-list-caption" not in void
        summary = client.get("/m/ai/home/summary", params={"sitio": empty_site}).text
        assert summary.count("<li>") == 1
        assert "No hay equipos registrados ni alarmas en el sitio tw_ai_vacio" in summary
        full = client.get("/m/ai/home/summary", params={"sitio": ids["site"]}).text
        assert "Frescura de los datos:" in full
