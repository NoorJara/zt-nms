"""A stored trap explained with the MIBs loaded when it is shown: the SYNTHETIC lab module
(``lab/traps/ZT-SINTETICO-TRAPS-MIB``), written from the lab emitter, imported AFTER the trap."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete

from tests.integration.test_ai_assistant import session
from tests.integration.test_trap_rules_web import (
    BASE,
    IPS,
    TRAP,
    Sender,
    _alarms,
    _clean,  # noqa: F401 - autouse cleanup of the synthetic rows
    _form,
    _nodes,
)
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.mibdb import resolver
from ztnms.modules.mibdb.compiler import compile_modules
from ztnms.modules.mibdb.models import MibModule
from ztnms.modules.mibdb.sources import MibText
from ztnms.modules.mibdb.store import (
    ORIGIN_IMPORTED,
    builtin_sources_dir,
    bump_generation,
    save_results,
)

MODS = ["about", "snmp", "discovery", "mibdb", "cli", "topology", "alerting", "ai"]
NAME = "ZT-SINTETICO-TRAPS-MIB"
SOURCE = Path(__file__).resolve().parents[2] / "lab" / "traps" / NAME


def _forget(settings: Settings) -> None:
    async def go() -> None:
        async with session(settings) as db:
            await db.execute(delete(MibModule).where(MibModule.name == NAME))
            await bump_generation(db)
            await db.commit()

    run(go())
    resolver.clear_cache()


def _import(settings: Settings) -> None:
    results = compile_modules(
        {NAME: MibText(NAME, NAME, SOURCE.read_text(encoding="utf-8"))},
        [NAME],
        fallback_dirs=[builtin_sources_dir()],
    )
    assert results[NAME].status == "compiled", results[NAME].error

    async def go() -> None:
        async with session(settings) as db:
            await save_results(db, results.values(), origin=ORIGIN_IMPORTED)
            await db.commit()

    run(go())
    resolver.clear_cache()


@pytest.fixture(autouse=True)
def _module(settings: Settings) -> Any:
    _forget(settings)
    yield
    _forget(settings)


def test_the_same_saved_trap_before_and_after_the_mib(settings: Settings) -> None:
    _nodes(settings)
    admin = make_user(settings, UserRole.ADMIN, tag="a")
    Sender(settings).send()
    with client_for(settings, load_modules(MODS)) as client:
        login(client, admin)
        listed = client.get("/m/alerting/traps", params={"node": IPS[0]}).text
        link = re.search(r'href="(/m/alerting/traps/event\?id=\d+&amp;at=[^"]+)"', listed)
        assert link
        url = link.group(1).replace("&amp;", "&")
        before = client.get(url).text
        assert f"Notificación sin definición en las MIB: {TRAP}" in listed
        assert "SINTETICO-SW-1" in listed
        assert 'id="trap-limit"' in before
        assert "Sin definición exacta" in before
        assert "sztMacFlapping" not in before

        _import(settings)
        listed = client.get("/m/alerting/traps", params={"node": IPS[0]}).text
        after = client.get(url).text
        assert "sztMacFlapping: MAC flapping informado por el emisor sintetico" in listed
        assert "en SINTETICO-SW-1" in listed
        assert f"{NAME}::sztMacFlapping" in after
        assert 'id="trap-limit"' not in after
        assert "00:11:22:33:44:aa" in after  # read as its definition says
        assert "0x0011223344aa" in after  # and as it arrived
        assert f"{BASE}.2" in after
        note = re.search(r'href="(/m/mibdb/notifications/\d+)"', after)
        assert note
        assert "Por si sola no demuestra un bucle" in client.get(note.group(1)).text
        found = client.get("/api/v1/mibdb/resolve", params={"oid": TRAP}).json()
        assert found["label"] == f"{NAME}::sztMacFlapping"
        # a variable the module does not define keeps its limitation
        assert client.get("/api/v1/mibdb/resolve", params={"oid": f"{BASE}.9"}).json()["instance"]
        # a standard notification is named too, not only its parent
        std = client.get("/api/v1/mibdb/resolve", params={"oid": "1.3.6.1.6.3.1.1.5.3"}).json()
        assert std["label"].endswith("::linkDown")

        # from the trap, the rule: new with the MIB's names, then «open it»
        new = client.get(url.replace("/traps/event", "/trap-rules/new").replace("id=", "event="))
        assert 'value="sztVlanId"' in new.text
        assert f"{NAME}::sztMacFlapping" in new.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', new.text)
        assert csrf
        made = client.post("/m/alerting/trap-rules", data=_form(csrf.group(1), count="3"))
        rule_url = made.headers["location"].split("?")[0]
        page = client.get(url).text
        assert f'href="{rule_url}">Abrir la regla' in page
        assert "Crear otra regla desde este trap" in page


def test_why_the_alarm_opened_and_which_receptions_did_it(settings: Settings) -> None:
    _nodes(settings)
    _import(settings)
    admin = make_user(settings, UserRole.ADMIN, tag="a")
    sender = Sender(settings)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, admin)
        made = client.post("/m/alerting/trap-rules", data=_form(csrf, count="3"))
        rule_url = made.headers["location"].split("?")[0]
        client.post(f"{rule_url}/activate", data={"csrf_token": csrf})
        sender.send()
        sender.send()
        assert _alarms(settings) == []  # the second stays an event
        sender.send()
        [alarm] = _alarms(settings)
        sender.send()
        sender.send(vlan=200)  # another VLAN and another device count on their own
        sender.send(ip=IPS[1])
        [alarm] = _alarms(settings)
        assert alarm.detail["count"] == 4
        assert alarm.detail["opening"]["needed"] == 3
        assert len(alarm.detail["trigger_events"]) == 3

        page = client.get(f"/m/alerting/alert/{alarm.id}").text
        assert "pide 3 traps" in page
        assert "Se abrió con 3 recepciones" in page
        assert "4 en total" in page
        assert page.count("contó para abrirla") == 3
        assert page.count(">posterior<") == 1
        assert "sztMacFlapping en SINTETICO-SW-1" in page
        assert f'href="{rule_url}"' in page
        # editing the rule later does not rewrite why this alarm opened
        client.post(rule_url, data=_form(csrf, count="9"))
        assert "pide 3 traps" in client.get(f"/m/alerting/alert/{alarm.id}").text
