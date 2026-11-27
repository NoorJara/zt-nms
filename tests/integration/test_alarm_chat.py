"""Questions about alarms: filtered before counting, follow-ups, honest zeros and one same set."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError

from tests.integration.test_ai_assistant import seed_node, session
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import alert_query
from ztnms.core.config import Settings
from ztnms.core.models import Alert, AlertRule, CatalogItem, Node
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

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
            await db.execute(delete(Alert).where(Alert.dedup_key.like("tw_ac%")))
            await db.execute(delete(AlertRule).where(AlertRule.name.like("tw_ac%")))
            await db.commit()

    run(go())


def _seed(settings: Settings) -> dict[str, Any]:
    """Site A: 12 newer critical BGP alarms and ONE old LLDP warning (sorted after them all).
    Site B: one LLDP and one BGP alarm. Other tests' alarms are closed so totals are exact."""
    out: dict[str, Any] = {}

    async def go() -> None:
        now = datetime.now(UTC)
        async with session(settings) as db:
            await db.execute(
                text("UPDATE alert SET state='resolved', resolved_at=now() - interval '90 days' "
                     "WHERE state <> 'resolved'")
            )  # fmt: skip
            a = await seed_node(db, "aca")
            b = await seed_node(db, "acbb")

            async def item(node: Node, metric: str) -> int:
                row = CatalogItem(
                    node_id=node.id, category="protocols", metric_key=metric, instance=metric,
                    oid=f"1.3.6.1.4.1.99999.{node.id}.{len(metric)}", value_type="enum",
                    suggested_interval_s=60,
                )  # fmt: skip
                db.add(row)
                await db.flush()
                return row.id

            ids = {}
            for key, node in (("a", a), ("b", b)):
                ids[key] = (await item(node, "bgp.peer_state"), await item(node, "lldp.neighbor"))

            def alarm(key: str, node: Node, item_id: int, severity: str, hours: float,
                      title: str, state: str = "active") -> Alert:  # fmt: skip
                row = Alert(
                    dedup_key=f"tw_ac_{key}", source="rule", severity=severity, state=state,
                    title=title, node_id=node.id, item_id=item_id,
                    opened_at=now - timedelta(hours=hours),
                    resolved_at=now - timedelta(hours=1) if state == "resolved" else None,
                )  # fmt: skip
                db.add(row)
                return row

            for i in range(12):
                alarm(f"bgp{i}", a, ids["a"][0], "critical", 1 + i / 10, f"Sesión BGP caída — p{i}")
            old = alarm("lldp", a, ids["a"][1], "warning", 24 * 9, "Vecino perdido — Gi0/1")
            other = alarm("lldpb", b, ids["b"][1], "critical", 2, "Vecino perdido — Gi0/2")
            alarm("bgpb", b, ids["b"][0], "critical", 3, "Sesión BGP caída — qq")
            # text that only mentions LLDP is not an LLDP alarm
            alarm("trampa", a, ids["a"][0], "critical", 4, "Sesión BGP caída — enlace con LLDP")
            await db.commit()
            codes = {}
            for key, node in (("a", a), ("b", b)):
                codes[key] = (
                    await db.execute(
                        text("SELECT name, nemonico FROM site WHERE id = :i"), {"i": node.site_id}
                    )
                ).one()
            out.update(
                a=a.site_id, b=b.site_id, old=old.id, other=other.id, node=a.id,
                code_a=codes["a"].nemonico, code_b=codes["b"].nemonico, name_b=codes["b"].name,
            )  # fmt: skip

    run(go())
    return out


def _client(settings: Settings) -> Any:
    return client_for(settings, load_modules(MODS))


class Talk:
    """The page's conversation: each question carries the filter of the last answer."""

    def __init__(self, client: Any, csrf: str) -> None:
        self.client, self.csrf, self.last = client, csrf, None

    def ask(self, question: str, **extra: Any) -> dict[str, Any]:
        body = {"question": question, "mode": "rules", **extra}
        if self.last:
            body["previous"] = self.last
        r = self.client.post("/api/v1/ai/chat", json=body, headers={"X-CSRF-Token": self.csrf})
        assert r.status_code == 200, r.text
        data = r.json()
        if data["status"] == "answer":
            self.last = data["filter"]
        return data


def _talk(client: Any, settings: Settings) -> Talk:
    login(client, make_user(settings, UserRole.OPERATOR))
    return Talk(client, csrf_from(client.get("/m/ai/assistant").text))


def _listed(client: Any, link: str) -> tuple[int, set[int]]:
    page = client.get(link).text
    total = int(re.search(r"<strong>(\d+)</strong> alertas", page).group(1))  # type: ignore[union-attr]
    return total, {int(i) for i in re.findall(r'href="/m/alerting/alert/(\d+)"', page)}


def _cited(data: dict[str, Any]) -> set[int]:
    return {
        int(m.group(1))
        for e in data["report"]["evidence"]
        if (m := re.match(r"/m/alerting/alert/(\d+)", e["href"] or ""))
    }


def test_the_type_is_filtered_before_counting_and_every_view_agrees(settings: Settings) -> None:
    ids = _seed(settings)
    with _client(settings) as client:
        talk = _talk(client, settings)
        all_open = talk.ask("¿Qué fallas hay ahora?")
        assert all_open["report"]["summary"].startswith("16 alertas abiertas registradas en toda")
        facts = " ".join(c["text"] for c in all_open["report"]["claims"])
        assert "Sesión BGP caída: 14 (" in facts  # grouped over ALL matches, not over a page
        assert "Vecino perdido: 2 (" in facts

        lldp = talk.ask("¿Hay fallas LLDP?")  # no device, interface or router is asked for
        summary = lldp["report"]["summary"]
        assert summary.startswith("2 alertas abiertas registradas de tipo LLDP en toda la red")
        assert _cited(lldp) == {ids["old"], ids["other"]}  # the old one, far past the first rows
        assert "tipo LLDP" in lldp["filter_text"]
        told = " ".join(c["text"] for c in lldp["report"]["claims"])
        assert "BGP" not in told  # other types are counted only when asked for
        assert "Sin el filtro" not in told
        assert _listed(client, lldp["link"]) == (2, {ids["old"], ids["other"]})

        only = talk.ask("¿Pero son solo LLDP?")
        assert only["filter"]["family"] == "lldp"
        assert only["report"]["summary"] == summary
        assert "BGP" not in " ".join(c["text"] for c in only["report"]["claims"])

        there = talk.ask(f"¿Y en {ids['code_a']}?")
        assert there["filter"] == {**only["filter"], "site_id": ids["a"]}
        assert there["report"]["summary"].startswith("1 alerta abierta registrada de tipo LLDP")
        assert _cited(there) == {ids["old"]}  # the other site's alarm is excluded
        assert _listed(client, there["link"]) == (1, {ids["old"]})

        bgp = talk.ask("¿Y las de BGP?")
        assert (bgp["filter"]["family"], bgp["filter"]["site_id"]) == ("bgp", ids["a"])
        assert bgp["report"]["summary"].startswith("13 alertas abiertas registradas de tipo BGP")
        assert _listed(client, bgp["link"])[0] == 13


def test_window_verified_zero_insufficient_data_and_text_search(settings: Settings) -> None:
    ids = _seed(settings)
    with _client(settings) as client:
        talk = _talk(client, settings)
        day = talk.ask("fallas LLDP en las últimas 24 horas")["report"]["summary"]
        assert day.startswith("1 alerta de tipo LLDP con apertura o resolución en las últimas 24 h")
        assert "Además hay 1 abiertas desde antes" in day

        none = talk.ask("¿Hay alarmas LDP ahora?")  # the default LDP rule could raise them
        assert re.fullmatch(
            r"0 alertas LDP abiertas registradas en toda la red \(consulta del "
            r"\d{4}-\d\d-\d\d a las \d\d:\d\d UTC\)\.",
            none["report"]["summary"],
        )
        assert none["report"]["confidence"] != "insufficient"
        assert "Limitación de cobertura" not in str(none["report"]["claims"])

        blind = talk.ask("¿Hay alarmas de MAC flapping ahora?")  # nothing can raise them yet
        assert blind["report"]["summary"].startswith("0 alertas MAC flapping abiertas registradas")
        claims = [c["text"] for c in blind["report"]["claims"]]
        assert claims[1].startswith("Limitación de cobertura: no hay ninguna regla activa")
        assert blind["report"]["confidence"] == "insufficient"
        there = talk.ask(f"¿Y en {ids['code_b']}?")  # the follow-up keeps the type
        assert there["filter"]["family"] == "macflap"
        assert there["report"]["summary"].startswith("0 alertas MAC flapping abiertas registradas")
        assert f"en el sitio {ids['name_b']}" in there["report"]["summary"]

        words = talk.ask("¿Hay alarmas de DHCP?")
        assert any("buscó ese texto" in m for m in words["report"]["missing"])
        assert words["filter"]["text"] == "DHCP"
        assert ids["old"] not in _cited(words)


def test_a_failed_query_never_becomes_no_failures(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(settings)

    async def broken(*_a: Any, **_kw: Any) -> Any:
        raise OperationalError("select", {}, Exception("boom"))

    with _client(settings) as client:
        talk = _talk(client, settings)
        monkeypatch.setattr(alert_query, "search", broken)
        data = talk.ask("¿Hay fallas LLDP?")
        assert data["report"]["summary"].startswith("La consulta de alertas falló")
        assert "0 alertas" not in str(data["report"]["claims"])
        assert data["report"]["confidence"] == "insufficient"
