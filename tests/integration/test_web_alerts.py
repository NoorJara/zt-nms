# ruff: noqa: E501
"""M7: the alerts web: list with filters, detail with timeline, ack/label/resolve with roles and CSRF,
trap log, rules (admin only), API, and the home panel counts."""

import html
import re

from sqlalchemy import delete, select, text

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    login,
    make_user,
    run,
)
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AlertRule, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.alerting import service

MODULES = load_modules(["about", "snmp", "discovery", "alerting"])


async def _seed(settings: Settings) -> tuple[int, int, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name=f"{PREFIX}alertsite")
            node = await inv.create_node(
                db,
                mgmt_ip="172.31.10.245",
                site_id=site.id,
                role=inv.NodeRole.PE,
                snmp_credential_id=None,
            )
            node.sys_name = "pe-alertas"
            crit = await service.open_alert(
                db,
                dedup_key="wa:crit",
                source="rule",
                severity="critical",
                title="Interfaz caída — pe-alertas Gi0/0/1",
                node_id=node.id,
                detail={"metric": "if.oper_status", "state": "down", "trigger": None},
            )
            warn = await service.open_alert(
                db,
                dedup_key="wa:warn",
                source="rule",
                severity="warning",
                title="CPU alta — pe-alertas",
                node_id=node.id,
                value=91.0,
                detail={"metric": "cpu.usage", "unit": "%", "trigger": 85, "recover": 75},
            )
            old = await service.open_alert(
                db,
                dedup_key="wa:old",
                source="rule",
                severity="info",
                title="Vieja",
                node_id=node.id,
            )
            assert crit is not None
            assert warn is not None
            assert old is not None
            await service.resolve(db, old, by="auto", reason="volvió a su rango normal")
            await service.log_event(
                db,
                "trap",
                "linkDown desde pe-alertas",
                node_id=node.id,
                severity="warning",
                payload={
                    "source": "172.31.10.245",
                    "varbinds": [
                        {
                            "oid": "1.3.6.1.2.1.2.2.1.8.3",
                            "name": "IF-MIB::ifOperStatus.3",
                            "value": "2",
                        }
                    ],
                },
            )
            await service.log_event(
                db,
                "trap_rejected",
                "Trap rechazado (community no aceptada) desde 10.9.9.9",
                severity="info",
                payload={"reason": "invalid_community", "source": "10.9.9.9"},
            )
            await db.commit()
            return node.id, crit.id, warn.id
    finally:
        await engine.dispose()


async def _clean(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(text("DELETE FROM alert WHERE dedup_key LIKE 'wa:%'"))
            await db.execute(
                text(
                    "DELETE FROM alert_event WHERE kind IN ('trap', 'trap_rejected') OR node_id IN (SELECT id FROM node WHERE mgmt_ip = '172.31.10.245')"
                )
            )
            await db.execute(delete(AlertRule).where(AlertRule.name.like(f"{PREFIX}%")))
            await db.execute(
                delete(Node).where(
                    Node.site_id.in_(select(Site.id).where(Site.name.like(f"{PREFIX}%")))
                )
            )
            await db.execute(delete(Site).where(Site.name.like(f"{PREFIX}%")))
            await db.commit()
    finally:
        await engine.dispose()


def test_alerts_pages_actions_roles_and_api(settings: Settings) -> None:
    run(_clean(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="alview")
    operator = make_user(settings, UserRole.OPERATOR, tag="alop")
    admin = make_user(settings, UserRole.ADMIN, tag="aladm")
    node_id, crit_id, warn_id = run(_seed(settings))
    try:
        with client_for(settings, MODULES) as client:
            # --- a viewer reads, cannot act
            csrf_v = login(client, viewer)
            page = client.get("/m/alerting/")
            assert page.status_code == 200
            assert "Interfaz caída" in page.text
            assert "Vieja" not in page.text  # resolved ones are history
            assert page.text.index("Interfaz caída") < page.text.index("CPU alta")  # critical first
            assert "Reconocer" not in page.text
            only = client.get("/m/alerting/", params={"severity": "warning"})
            assert "CPU alta" in only.text
            assert "Interfaz caída" not in only.text
            assert "CPU alta" in client.get("/m/alerting/", params={"node": "pe-alertas"}).text
            assert "CPU alta" not in client.get("/m/alerting/", params={"node": "otro-nodo"}).text
            history = client.get("/m/alerting/", params={"view": "history"}).text
            assert "Vieja" in history
            closed = re.findall(r'/m/alerting/alert/(\d+)"[^>]*>\s*Vieja', history)
            assert closed
            record = html.unescape(client.get(f"/m/alerting/alert/{closed[0]}").text)
            assert "Motivo del cierre" in record
            # a record written before the reasons were told apart claims no recovery
            assert "«volvió a su rango normal»" in record
            assert "no consta una recuperación confirmada por sondeo" in record
            assert client.get(f"/m/alerting/alert/{crit_id}").status_code == 200
            assert client.get("/m/alerting/alert/99999999").status_code == 404
            denied = client.post(f"/m/alerting/alert/{crit_id}/ack", data={"csrf_token": csrf_v})
            assert denied.status_code == 403
            api = client.get("/api/v1/alerting/alerts").json()
            assert api["counts"]["critical"] >= 1
            assert {a["title"] for a in api["alerts"]} >= {
                "Interfaz caída — pe-alertas Gi0/0/1",
                "CPU alta — pe-alertas",
            }
            traps = client.get("/m/alerting/traps")
            assert "linkDown desde pe-alertas" in traps.text
            assert "ifOperStatus" in traps.text  # decoded names
            assert "community no aceptada" in traps.text
            assert (
                "rechazado"
                in client.get("/m/alerting/traps", params={"kind": "trap_rejected"}).text
            )
            assert (
                "linkDown desde"
                not in client.get("/m/alerting/traps", params={"kind": "trap_rejected"}).text
            )
            assert client.get("/api/v1/alerting/traps").json()["traps"]
            rules = client.get("/m/alerting/rules")
            assert rules.status_code == 200
            assert "cpu.usage" in rules.text
            assert "Nueva regla" not in rules.text  # only admins edit

            # --- an operator acknowledges (CSRF required)
            client.cookies.clear()
            csrf_o = login(client, operator)
            assert (
                client.post(f"/m/alerting/alert/{crit_id}/ack", data={}).status_code == 403
            )  # no token
            r = client.post(
                f"/m/alerting/alert/{crit_id}/ack", data={"csrf_token": csrf_o, "note": "lo reviso"}
            )
            assert r.status_code == 303
            detail = client.get(f"/m/alerting/alert/{crit_id}")
            assert "reconocida por" in detail.text
            again = client.post(f"/m/alerting/alert/{crit_id}/ack", data={"csrf_token": csrf_o})
            assert "ya est" in client.get(again.headers["location"]).text  # "ya está reconocida"
            client.post(
                f"/m/alerting/alert/{warn_id}/label",
                data={
                    "csrf_token": csrf_o,
                    "kind": "root_cause",
                    "value": "carga de backup nocturno",
                },
            )
            assert "carga de backup nocturno" in client.get(f"/m/alerting/alert/{warn_id}").text
            assert (
                "carga de backup nocturno" in client.get("/m/alerting/").text
            )  # causa on the list
            assert "Línea de tiempo" in detail.text
            assert "acked" in detail.text
            assert (
                client.post(
                    f"/m/alerting/alert/{warn_id}/resolve", data={"csrf_token": csrf_o}
                ).status_code
                == 303
            )
            assert "CPU alta" not in client.get("/m/alerting/").text
            assert "resuelta a mano" in client.get(f"/m/alerting/alert/{warn_id}").text
            # operators cannot edit rules
            assert (
                client.post(
                    "/m/alerting/rules",
                    data={
                        "csrf_token": csrf_o,
                        "name": f"{PREFIX}x",
                        "metric": "cpu.usage",
                        "op": "gt",
                        "trigger": "50",
                        "severity": "warning",
                    },
                ).status_code
                == 403
            )

            # --- an admin edits rules
            client.cookies.clear()
            csrf_a = login(client, admin)
            ok = client.post(
                "/m/alerting/rules",
                data={
                    "csrf_token": csrf_a,
                    "name": f"{PREFIX}cpu nodo",
                    "metric": "cpu.usage",
                    "op": "gt",
                    "trigger": "50",
                    "recover": "40",
                    "for_s": "0",
                    "severity": "warning",
                    "scope": "node",
                    "scope_id": str(node_id),
                },
            )
            assert ok.status_code == 303
            assert f"{PREFIX}cpu nodo" in client.get("/m/alerting/rules").text
            bad = client.post(
                "/m/alerting/rules",
                data={
                    "csrf_token": csrf_a,
                    "name": f"{PREFIX}malo",
                    "metric": "cpu.usage",
                    "op": "gt",
                    "trigger": "50",
                    "recover": "90",
                    "severity": "warning",
                },
            )
            assert (
                "recover" in client.get(bad.headers["location"]).text
            )  # incoherent hysteresis is refused
            scoped = client.post(
                "/m/alerting/rules",
                data={
                    "csrf_token": csrf_a,
                    "name": f"{PREFIX}sin id",
                    "metric": "cpu.usage",
                    "op": "gt",
                    "trigger": "50",
                    "severity": "warning",
                    "scope": "node",
                },
            )
            assert "Ámbito inválido" in client.get(scoped.headers["location"]).text

            async def rule_id() -> int:
                engine = create_engine(settings, pool_size=1)
                try:
                    async with create_session_factory(engine)() as db:
                        return (
                            await db.execute(
                                select(AlertRule.id).where(AlertRule.name == f"{PREFIX}cpu nodo")
                            )
                        ).scalar_one()
                finally:
                    await engine.dispose()

            rid = run(rule_id())
            assert (
                client.post(
                    f"/m/alerting/rules/{rid}/delete", data={"csrf_token": csrf_a}
                ).status_code
                == 303
            )
            assert f"{PREFIX}cpu nodo" not in client.get("/m/alerting/rules").text
            assert ">Alertas<" in client.get("/").text  # the tab

            # --- the home panel counts
            home = client.get("/ui/home/panels")
            assert "Alertas activas" in home.text
            assert "Críticas" in home.text
    finally:
        run(_clean(settings))
        cleanup(settings)

    async def audited() -> list[str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    text(
                        "SELECT action FROM audit_log WHERE action LIKE 'alert%' ORDER BY id DESC LIMIT 20"
                    )
                )
                return [r for (r,) in rows.all()]
        finally:
            await engine.dispose()

    actions = run(audited())
    assert {
        "alert.ack",
        "alert.label",
        "alert.resolve",
        "alert_rule.create",
        "alert_rule.delete",
    } <= set(actions)
