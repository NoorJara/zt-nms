"""Operator trap rules end to end with a SYNTHETIC fixture (invented enterprise OIDs, loopback
addresses): from a received trap to a rule, its preview, its alarm on the home page and the chat."""

from __future__ import annotations

import re
import time
from typing import Any

import pytest
from pysnmp.proto.api import v2c as pmod
from sqlalchemy import select, text

from tests.integration.test_ai_assistant import session
from tests.integration.test_trapd import COMMUNITY, gen
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, AuditLog, TrapRule, TrapRuleHit
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.alerting.trapd import Datagram, TrapPipeline

MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]
BASE = "1.3.6.1.4.1.99999.7"  # SYNTHETIC
TRAP, BACK = f"{BASE}.0.1", f"{BASE}.0.2"
VLAN, MAC = f"{BASE}.1", f"{BASE}.2"
SITE = "tw_trap_sintetico"
IPS = ("127.0.0.21", "127.0.0.22")


def _wipe(settings: Settings) -> None:
    async def go() -> None:
        async with session(settings) as db:
            for sql in (
                "DELETE FROM alert WHERE rule_key LIKE 'traprule:%'",
                "DELETE FROM trap_rule",
                "DELETE FROM alert_event WHERE kind LIKE 'trap%' AND node_id IN "
                "(SELECT n.id FROM node n JOIN site s ON s.id = n.site_id WHERE s.name = :s)",
                "DELETE FROM node WHERE site_id IN (SELECT id FROM site WHERE name = :s)",
                "DELETE FROM site WHERE name = :s",
                "DELETE FROM snmp_credential WHERE name = 'tw-trap-synth'",
            ):
                await db.execute(text(sql), {"s": SITE} if ":s" in sql else {})
            await db.commit()

    run(go())


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Any:
    _wipe(settings)
    cleanup(settings)
    yield
    _wipe(settings)
    cleanup(settings)


def _nodes(settings: Settings) -> list[int]:
    out: list[int] = []

    async def go() -> None:
        async with session(settings) as db:
            site = await inv.save_site(db, site=None, name=SITE)
            cred = await inv.save_credential(
                db, SecretBox(settings.secret_key), credential=None, name="tw-trap-synth",
                version=inv.SnmpVersion.V2C, community=COMMUNITY, use_for_traps=True,
            )  # fmt: skip
            for i, ip in enumerate(IPS, 1):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.PE,
                    snmp_credential_id=cred.id,
                )
                node.display_name = f"SINTETICO-SW-{i}"
                out.append(node.id)
            await db.commit()

    run(go())
    return out


class Sender:
    """The real receiver pipeline fed with built datagrams."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.pipe: TrapPipeline | None = None
        self.n = 1000

    def send(
        self, *, ip: str = IPS[0], vlan: int | None = 100, mac: str = "0011223344aa",
        oid: str = TRAP, request_id: int | None = None, uptime: int | None = None,
    ) -> bytes:  # fmt: skip
        self.n += 1
        extra: list[tuple[str, object]] = [(MAC, pmod.OctetString(hexValue=mac))]
        if vlan is not None:
            extra.append((VLAN, pmod.Integer(vlan)))
        data = gen.build_v2c(
            COMMUNITY, oid, extra, uptime=uptime if uptime is not None else self.n,
            request_id=request_id if request_id is not None else self.n,
        )  # fmt: skip
        self.raw(data, ip)
        return data

    def raw(self, data: bytes, ip: str = IPS[0]) -> None:
        async def go() -> None:
            engine = create_engine(self.settings, pool_size=2)
            try:
                if self.pipe is None:
                    self.pipe = TrapPipeline(create_session_factory(engine), self.settings)
                self.pipe.factory = create_session_factory(engine)
                await self.pipe.process([Datagram(data, ip, 40000, time.time())])
            finally:
                await engine.dispose()

        run(go())


def _alarms(settings: Settings) -> list[Alert]:
    async def go() -> list[Alert]:
        async with session(settings) as db:
            rows = await db.scalars(
                select(Alert).where(Alert.rule_key.like("traprule:%")).order_by(Alert.id)
            )
            return list(rows)

    return run(go())


def _form(csrf: str, **changes: str) -> dict[str, str]:
    base = {
        "csrf_token": csrf, "name": "MAC flapping recurrente", "family": "MAC flapping",
        "severity": "warning", "trap_oid": TRAP, "scope_kind": "global", "mode": "count",
        "count": "3", "window_min": "5",
        "row_0_oid": VLAN, "row_0_kind": "number", "row_0_group": "1", "row_0_label": "VLAN",
        "row_1_oid": MAC, "row_1_kind": "mac", "row_1_group": "1", "row_1_label": "MAC",
        "recovery_oid": BACK,
    }  # fmt: skip
    return {**base, **changes}


def _ask(client: Any, csrf: str, question: str) -> dict[str, Any]:
    r = client.post(
        "/api/v1/ai/chat", json={"question": question, "mode": "rules"},
        headers={"X-CSRF-Token": csrf},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()["report"]


def test_from_a_received_trap_to_an_alarm_with_its_evidence(settings: Settings) -> None:
    nodes = _nodes(settings)
    sender = Sender(settings)
    sender.send()  # one trap received before any rule exists
    admin = make_user(settings, UserRole.ADMIN)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, admin)
        listing = client.get("/m/alerting/traps", params={"oid": BASE})
        assert "Eventos y reglas de traps" in listing.text
        assert "Loops L2</a>" not in listing.text.split("</nav>")[1]
        link = re.search(r'data-open-trap="\d+" href="([^"]+)"', listing.text).group(1)  # type: ignore[union-attr]
        link = link.replace("&amp;", "&")
        detail = client.get(link).text
        for shown in (TRAP, VLAN, MAC, "OctetString", "Integer", "SINTETICO-SW-1", SITE, IPS[0]):
            assert shown in detail, shown
        assert "Ninguna regla de trap activa lo consideró" in detail
        start = re.search(r'id="rule-from-trap" href="([^"]+)"', detail).group(1)  # type: ignore[union-attr]
        editor = client.get(start.replace("&amp;", "&")).text
        assert f'value="{TRAP}"' in editor
        assert f'value="{MAC}"' in editor
        assert 'value="00:11:22:33:44:aa"' in editor
        assert not _alarms(settings)

        bad = client.post("/m/alerting/trap-rules/preview",
                          data=_form(csrf, row_1_op="gt", row_1_value="5"))  # fmt: skip
        assert bad.status_code == 422
        assert "no sirve para un dato de tipo dirección MAC" in bad.text

        sender.send()  # two saved traps now
        preview = client.post("/m/alerting/trap-rules/preview", data=_form(csrf))
        assert preview.status_code == 200
        assert "no alcanzan el umbral" in preview.text
        assert "3 veces en 5 min" in preview.text
        assert "equipo + VLAN + MAC" in preview.text
        unknown = _form(csrf, trap_oid=f"{BASE}.0.77", recovery_oid="")
        nothing = client.post("/m/alerting/trap-rules/preview", data=unknown)
        assert "Ningún trap guardado coincide" in nothing.text
        assert not _alarms(settings)  # a preview creates nothing

        saved = client.post("/m/alerting/trap-rules", data=_form(csrf))
        assert saved.status_code == 303
        rule_url = saved.headers["location"].split("?")[0]
        rule_id = int(rule_url.rsplit("/", 1)[1])
        sender.send()  # a third one, but the rule is still inactive
        assert not _alarms(settings)
        assert client.post(f"{rule_url}/activate", data={"csrf_token": csrf}).status_code == 303

        sender.pipe = None  # a fresh receiver, as after activation
        first = sender.send()
        sender.send()
        assert not _alarms(settings)  # two receptions: below the threshold
        two = _ask(client, csrf, "¿Llegaron traps de MAC flapping en la última hora?")
        # five receptions, three records: identical repeats that arrived while no active rule
        # watched them were grouped by the receiver (its de-duplication), as the preview warns
        assert two["summary"].startswith("3 traps recibidos de MAC flapping en la última hora")
        told = " ".join(c["text"] for c in two["claims"])
        assert "ninguna incidencia alcanzó el umbral" in told or "alarmas abiertas: 0" in told
        sender.send()
        [alarm] = _alarms(settings)
        assert (alarm.state, alarm.detail["count"], alarm.node_id) == ("active", 3, nodes[0])
        assert alarm.detail["group"] == {"VLAN": "100", "MAC": "00:11:22:33:44:aa"}
        sender.send()
        [alarm] = _alarms(settings)
        assert alarm.detail["count"] == 4  # the same alarm
        sender.raw(first)  # the same datagram again: a retransmission
        run(_replay(settings, rule_id))  # and the same stored record applied again
        assert _alarms(settings)[0].detail["count"] == 4

        sender.send(ip=IPS[1])  # other equipment
        sender.send(vlan=200)  # other VLAN
        sender.send(vlan=None)  # a required field is missing
        assert len(_alarms(settings)) == 1
        for _ in range(2):
            sender.send(vlan=200)
        assert len(_alarms(settings)) == 2

        home = client.get("/").text
        assert f'data-failure="{alarm.id}"' in home
        assert "MAC flapping recurrente — SINTETICO-SW-1 · VLAN 100, MAC 00:11:22:33:44:aa" in home
        page = client.get(f"/m/alerting/alert/{alarm.id}").text
        assert 'id="trap-count">4<' in page
        proof = re.findall(r'href="(/m/alerting/traps/event\?id=\d+&amp;at=[^"]+)"', page)
        assert len(proof) == 4
        assert TRAP in client.get(proof[0].replace("&amp;", "&")).text

        since = client.post(
            "/api/v1/ai/chat",
            json={"question": "¿Desde cuándo y qué evidencia hay?", "alert_id": alarm.id},
            headers={"X-CSRF-Token": csrf},
        ).json()
        assert since["alert_id"] == alarm.id
        told = " ".join(c["text"] for c in since["report"]["claims"])
        assert "abierta desde el" in since["report"]["summary"]
        assert told.count("Trap original ") == 4

        now = _ask(client, csrf, "¿Hay alarmas de MAC flapping ahora?")
        assert now["summary"].startswith("2 alertas abiertas registradas de tipo MAC flapping")
        recent = _ask(client, csrf, "¿Llegaron traps de MAC flapping en la última hora?")
        assert "traps recibidos" in recent["summary"]
        assert any("alarmas abiertas: 2" in c["text"] for c in recent["claims"])

        sender.send(oid=BACK)  # recovery of VLAN 100 only
        states = {a.detail["group"]["VLAN"]: a.state for a in _alarms(settings)}
        assert states == {"100": "resolved", "200": "active"}
        other = next(a for a in _alarms(settings) if a.state == "active")
        closed = client.post(f"/m/alerting/alert/{other.id}/resolve", data={"csrf_token": csrf})
        assert closed.status_code == 303
        assert all(a.state == "resolved" for a in _alarms(settings))
        assert client.get("/m/alerting/loops").status_code == 200  # M17 stays
        edit = client.post(rule_url, data=_form(csrf, count="4"))
        assert edit.status_code == 303

    async def final() -> tuple[bool, set[str]]:
        async with session(settings) as db:
            rule = await db.get(TrapRule, rule_id)
            rows = await db.execute(select(AuditLog.action).where(AuditLog.username == admin))
            return rule.enabled, {r for (r,) in rows}  # type: ignore[union-attr]

    enabled, actions = run(final())
    assert enabled is False  # an edit never leaves a changed rule active
    assert {
        "trap_rule.create",
        "trap_rule.activate",
        "trap_rule.update",
        "alert.resolve",
    } <= actions


async def _replay(settings: Settings, rule_id: int) -> None:
    """Apply the engine again to a record it already counted."""
    from ztnms.modules.alerting import trap_engine

    async with session(settings) as db:
        hit = await db.scalar(
            select(TrapRuleHit)
            .where(TrapRuleHit.rule_id == rule_id, TrapRuleHit.alert_id.is_not(None))
            .limit(1)
        )
        events, _ = await trap_engine.saved_traps(db, [TRAP], since_hours=24)
        event = next(e for e in events if e.id == hit.event_id)  # type: ignore[union-attr]
        assert await trap_engine.apply(db, event) == []
        await db.commit()


def test_who_may_view_create_activate_and_close(settings: Settings) -> None:
    _nodes(settings)
    viewer = make_user(settings, UserRole.VIEWER, tag="v")
    operator = make_user(settings, UserRole.OPERATOR, tag="o")
    admin = make_user(settings, UserRole.ADMIN, tag="a")
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, admin)
        made = client.post("/m/alerting/trap-rules", data=_form(csrf))
        url = made.headers["location"].split("?")[0]
        assert client.post(f"{url}/activate", data={}).status_code == 403  # no CSRF token
    for user in (viewer, operator):
        with client_for(settings, load_modules(MODS)) as client:
            login(client, user)
            csrf = csrf_from(client.get("/m/alerting/trap-rules").text)
            assert client.get(url).status_code == 200  # may read the rule
            assert 'id="rule-new"' not in client.get("/m/alerting/trap-rules").text
            assert client.get("/m/alerting/trap-rules/new").status_code == 403
            for path, data in (
                ("/m/alerting/trap-rules", _form(csrf)),
                ("/m/alerting/trap-rules/preview", _form(csrf)),
                (url, _form(csrf)),
                (f"{url}/activate", {"csrf_token": csrf}),
                (f"{url}/delete", {"csrf_token": csrf}),
            ):
                assert client.post(path, data=data).status_code == 403, path
    sender = Sender(settings)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, admin)
        client.post(f"{url}/activate", data={"csrf_token": csrf})
        assert client.post(f"{url}/delete", data={"csrf_token": csrf}).status_code == 409
    for _ in range(3):
        sender.send()
    [alarm] = _alarms(settings)
    with client_for(settings, load_modules(MODS)) as client:
        login(client, viewer)
        token = csrf_from(client.get(f"/m/alerting/alert/{alarm.id}").text)
        r = client.post(f"/m/alerting/alert/{alarm.id}/resolve", data={"csrf_token": token})
        assert r.status_code == 403
    with client_for(settings, load_modules(MODS)) as client:
        login(client, operator)
        token = csrf_from(client.get(f"/m/alerting/alert/{alarm.id}").text)
        r = client.post(f"/m/alerting/alert/{alarm.id}/resolve", data={"csrf_token": token})
        assert r.status_code == 303
