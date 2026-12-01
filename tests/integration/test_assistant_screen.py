"""The assistant screen: the device search, the context an alarm brings and «how this answer was
obtained» for a pertinent guide, a guide of another model and none that applies."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import delete

from tests.integration.test_ai_assistant import seed_item, seed_node, session
from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.models import Alert, Document, DocumentPage, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import inference
from ztnms.modules.ai.inference import Reply

MODS = ["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"]
WORD = "zqxflap"  # only the documents of this test have it


@pytest.fixture(autouse=True)
def _clean(settings: Settings) -> Iterator[None]:
    async def wipe() -> None:
        async with session(settings) as db:
            await db.execute(delete(Alert).where(Alert.dedup_key.like(f"{PREFIX}screen%")))
            await db.execute(delete(Document).where(Document.title.like("tw screen%")))
            await db.execute(delete(Node).where(Node.display_name.like("tw-ai-scr%")))
            await db.execute(delete(Site).where(Site.name.like(f"{PREFIX}ai_scr%")))
            await db.commit()

    run(wipe())
    yield
    run(wipe())
    cleanup(settings)


async def _named(settings: Settings, tag: str, name: str, **kw: Any) -> tuple[int, str]:
    async with session(settings) as db:
        node = await seed_node(db, tag, **kw)
        node.display_name = name
        await db.commit()
        return node.id, str(node.mgmt_ip)


def test_a_device_is_found_by_part_of_its_name_or_address(settings: Settings) -> None:
    async def seed() -> list[tuple[int, str]]:
        return [
            await _named(settings, "scra", "tw-ai-scr-SW-1"),
            await _named(settings, "scrab", "tw-ai-scr-SW-10"),
            await _named(settings, "scrabc", "tw-ai-scr-a_b"),
        ]

    one, ten, odd = run(seed())
    with client_for(settings, load_modules(MODS)) as client:
        login(client, make_user(settings, UserRole.VIEWER))

        def find(q: str) -> dict[str, Any]:
            return client.get("/api/v1/ai/nodes", params={"q": q}).json()  # type: ignore[no-any-return]

        close = find("TW-AI-SCR-sw-1")
        assert [n["id"] for n in close["nodes"]] == [one[0], ten[0]]  # the exact name first
        assert close["total"] == 2
        assert [n["id"] for n in find("scr-sw-10")["nodes"]] == [ten[0]]
        assert one[0] in [n["id"] for n in find(one[1])["nodes"]]
        assert find(one[1])["nodes"][0]["ip"] == one[1]
        assert find("tw-ai-scr-nada") == {"nodes": [], "total": 0}
        assert find("   ") == {"nodes": [], "total": 0}
        # what the operator types is text, never a pattern
        assert [n["id"] for n in find("scr-a_b")["nodes"]] == [odd[0]]
        assert find("scr-%")["total"] == 0
        assert find("scr_SW")["total"] == 0
        assert find("zt-nms-self")["total"] == 0
        page = client.get(f"/m/ai/assistant?nodo={ten[0]}").text
        assert f"Equipo tw-ai-scr-SW-10 · {ten[1]}" in page
        assert 'id="context-clear"' in page
        assert 'role="combobox"' in page
        assert "ai-advanced" not in page
        assert 'name="item_id"' not in page
        assert 'name="nodo"' not in page  # no long list of devices
        client.app.state.zt.permissions["core.inventory.view"] = UserRole.ADMIN
        assert client.get("/api/v1/ai/nodes?q=tw").status_code == 403
        assert 'role="combobox"' not in client.get("/m/ai/assistant").text


class Orders:
    """Keeps the guide's order and remembers what it was sent."""

    name, model = "simulado", "simulado-1"

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def chat(self, messages: list[dict[str, Any]], **_: Any) -> Reply:
        self.sent.append(messages[-1]["content"])
        listed = [x.split(":")[0] for x in self.sent[-1].splitlines() if x.startswith("C")]
        order = ",".join(f'"{x}"' for x in listed if x[1:].isdigit())
        return Reply(content=f'{{"orden": [{order}], "motivo": "", "apoyo": ""}}')

    async def available(self) -> bool:
        return True


def test_an_answer_says_which_data_passage_guide_and_engine(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def seed() -> dict[str, int]:
        node, _ = await _named(
            settings, "scrdoc", "tw-ai-scr-doc", vendor="Huawei", model="NE40E-X8"
        )
        async with session(settings) as db:
            ids = {}
            found = await db.get(Node, node)
            assert found is not None
            for tag, metric in (("flap", "optic.rx_power"), ("bgp", "bgp.peer_state")):
                item = await seed_item(db, found, metric, value_type="gauge")
                alert = Alert(
                    dedup_key=f"{PREFIX}screen_{tag}", source="rule", node_id=node,
                    item_id=item.catalog_item_id, severity="warning",
                    title=f"tw pantalla {tag}", detail={},
                )  # fmt: skip
                db.add(alert)
                await db.flush()
                ids[tag] = alert.id
            await db.commit()
            return ids

    ids = run(seed())
    from ztnms.modules.ai import diagnosis

    # the guides of this test alone answer the optical alarm; nothing answers the other type
    topics = dict(diagnosis.TOPICS)
    topics["optic"] = diagnosis.Topic(f'"{WORD}"', WORD)
    topics["bgp"] = diagnosis.Topic('"zqxnothing"', "zqxnothing")
    monkeypatch.setattr(diagnosis, "TOPICS", topics)

    async def guide(model: str, vendor: str = "Huawei") -> None:
        async with session(settings) as db:
            await db.execute(delete(Document).where(Document.title.like("tw screen%")))
            doc = Document(
                title=f"tw screen {model}", filename="s.txt", content_type="text/plain",
                size_bytes=1, sha256=f"{abs(hash((model, vendor))):064d}"[:64], content=b"x",
                vendor=vendor, model=model, extract_status="done", language="es",
            )  # fmt: skip
            db.add(doc)
            await db.flush()
            db.add(
                DocumentPage(
                    document_id=doc.id, page_no=1, ts_config="ztnms_spanish",
                    text=f"{WORD}\n\n1. Revise el {WORD} del puerto, porque es una prueba.",
                )
            )  # fmt: skip
            await db.commit()

    model = Orders()
    monkeypatch.setattr(inference, "backend_from", lambda _s: model)
    with client_for(settings, load_modules(MODS)) as client:
        from tests.integration.webtools import csrf_from

        login(client, make_user(settings, UserRole.OPERATOR))
        token = csrf_from(client.get("/m/ai/assistant/detalle").text)

        def ask(alert: str, mode: str = "rules", question: str = "¿Qué reviso primero?") -> Any:
            reply = client.post(
                "/api/v1/ai/chat",
                json={"question": question, "alert_id": ids[alert], "mode": mode},
                headers={"X-CSRF-Token": token or ""},
            )
            assert reply.status_code == 200, reply.text
            return reply.json()["how"]

        run(guide("NE40E-X8"))
        same = ask("flap")
        assert same["passage"]["text"].startswith(f"Revise el {WORD}")
        assert same["passage"]["applies"] == diagnosis.APPLIES
        assert same["passage"]["href"].startswith("/documents/")
        assert same["data"]
        assert same["engine"] == {"name": "Reglas del servidor, sin modelo", "role": ""}
        why = " ".join(same["selection"])
        assert "no con las palabras de la pregunta" in why
        assert "lugar 1 de 1" in why
        assert "sent" not in same

        run(guide("NE20E"))
        other = ask("flap", "agent")
        assert "NE20E" in other["passage"]["applies"]
        assert "NE40E-X8" in other["passage"]["applies"]
        assert "simulado-1" in other["engine"]["name"]
        assert "1 comprobación(es)" in other["engine"]["role"]
        assert "NE20E" not in model.sent[-1]  # as said: the model is not told the applicability
        assert "Qué reviso" not in model.sent[-1]

        run(guide("NE40E-X8", vendor="OtroFabricante"))
        foreign = ask("flap")
        assert foreign["passage"] is None
        assert "descartada: es de otro fabricante" in " ".join(foreign["others"])

        none = ask("bgp", "agent")
        assert none["passage"] is None
        assert "Falta orientación documental" in none["passage_note"]
        assert "Coincidieron 0 página(s)" in " ".join(none["selection"])
        assert none["engine"]["name"] == "Reglas del servidor, sin modelo"  # nothing to order

        who = ask("flap", question="¿Quién la atiende?")
        assert who["passage"] is None
        assert who["passage_note"] == "Esta pregunta se respondió sin consultar las guías."
