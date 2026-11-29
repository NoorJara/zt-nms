"""«Preguntar a la IA»: the chat of the picked alarm starts with what happened, from saved data,
with the model unreachable and nothing asked."""

from __future__ import annotations

import html
import re
from typing import Any

import pytest

from tests.integration.test_trap_rules_web import (
    BACK,
    Sender,
    _alarms,
    _clean,  # noqa: F401 - autouse cleanup of the synthetic rows
    _form,
    _nodes,
)
from tests.integration.webtools import client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import backend_config

MODS = ["about", "snmp", "discovery", "mibdb", "cli", "topology", "alerting", "ai"]


class Down:
    """A configured model that is switched off: any use of it fails the test."""

    name = "ollama"
    model = "apagado"

    def __init__(self) -> None:
        self.used = 0

    async def chat(self, *_: Any, **__: Any) -> Any:
        self.used += 1
        raise AssertionError("the answer that comes with the alarm asked the model")

    async def available(self) -> bool:
        self.used += 1
        return False


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Down:
    down = Down()

    async def resolve(*_: Any, **__: Any) -> Down:
        return down

    monkeypatch.setattr(backend_config, "resolve", resolve)
    return down


def _brief(client: Any, alert: int) -> tuple[dict[str, str], str]:
    page = client.get("/m/ai/home/chat", params={"falla": alert}).text
    assert page.count('id="chat-brief"') == 1
    assert f'data-alert="{alert}"' in page
    lines = {
        key: html.unescape(said)
        for key, said in re.findall(r'data-line="(\w+)"><dt>[^<]*</dt><dd>(.*?)</dd>', page)
    }
    return lines, page


def test_each_trap_alarm_says_its_own_data(settings: Settings, model: Down) -> None:
    _nodes(settings)
    sender = Sender(settings)
    with client_for(settings, load_modules(MODS)) as client:
        csrf = login(client, make_user(settings, UserRole.ADMIN, tag="a"))
        made = client.post("/m/alerting/trap-rules", data=_form(csrf, count="3"))
        rule_url = made.headers["location"].split("?")[0]
        client.post(f"{rule_url}/activate", data={"csrf_token": csrf})
        for vlan, mac in ((100, "0011223344aa"), (300, "0011223344cc")):
            for _ in range(4):
                sender.send(vlan=vlan, mac=mac)
        first, second = _alarms(settings)

        lines, page = _brief(client, second.id)
        assert "SINTETICO-SW-1" in lines["what"]
        assert "VLAN 300, MAC 00:11:22:33:44:cc" in lines["what"]
        assert "pide 3 traps en 5 min" in lines["opened"]
        assert "Se abrió con 3 traps" in lines["opened"]
        last = second.detail["last_at"][:19].replace("T", " ")
        assert lines["last"].startswith(f"{last} UTC")
        assert "4 recepciones" in lines["last"]
        assert "pendiente, sin responsable" in lines["care"]
        assert "No se puede asegurar" in lines["now"]  # just received: still not a proof
        proof = page.split('class="chat-proof"')[1]
        assert '<details class="chat-proof">' in page  # folded
        assert "se sumó 1 más" in proof
        assert page.index('id="chat-brief"') < page.index('id="chat-question"')

        other, _ = _brief(client, first.id)
        assert "VLAN 100, MAC 00:11:22:33:44:aa" in other["what"]
        assert "300" not in other["what"]

        client.post(f"{rule_url}/deactivate", data={"csrf_token": csrf})
        assert "desactivada" in _brief(client, first.id)[0]["now"]
        client.post(f"{rule_url}/activate", data={"csrf_token": csrf})
        sender.send(oid=BACK, vlan=100)
        closed, _ = _brief(client, first.id)
        assert closed["care"].startswith("Alarma resuelta automáticamente")
        assert closed["now"].startswith("El equipo notificó la recuperación")
        assert "Ninguna lectura de zt-nms lo confirma" in closed["now"]
    assert model.used == 0
