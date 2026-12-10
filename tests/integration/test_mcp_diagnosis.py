# ruff: noqa: E501, PT018
"""Stage 2 (ADR-096): the MCP tool ``diagnosticar_nodo`` runs the SAME executor as the chat and the alarm.

Over the real HTTP endpoint (session + CSRF) against the lab console simulator (``zt-lab-console``,
line 2001 -> C1-24-XXX behind an address that answers nothing). Needs ``make lab-up``."""

import shutil
import subprocess
from typing import Any

import pytest
from sqlalchemy import delete, select

from tests.integration import cli_lab
from tests.integration.test_console_safe import _world
from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, ConsoleLine, ConsoleServer, Node, NodeDiagnosis
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.ai import live, tools
from ztnms.modules.ai.mcp_tools import MCP_TOOLS, SERVER

MODS = load_modules(["about", "snmp", "discovery", "cli", "topology", "alerting", "ai"])
DOWN_IP = "172.31.10.104"


def rpc(method: str, params: dict[str, Any] | None = None, id_: int = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def _console_log() -> str:
    docker = shutil.which("docker") or "docker"
    cmd = [docker, "exec", "zt-lab-console", "sh", "-c", "cat /var/log/zt-lab-cli/console.log"]
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout  # noqa: S603


@pytest.fixture
def world(settings: Settings):  # type: ignore[no-untyped-def]
    async def wipe() -> None:
        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as db:
                await cli_lab.clean(db)
                await db.execute(delete(ConsoleServer).where(ConsoleServer.name.like("tc-safe%")))
                await db.execute(delete(ConsoleLine))
                await db.commit()
        finally:
            await eng.dispose()

    async def build() -> int:
        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as db:
                node = await _world(
                    db, settings, "C1-24-XXX", 2001, "ssh", trusted=True, ip=DOWN_IP
                )
                node.display_name = "C1-24-XXX"
                await db.commit()
                return node.id
        finally:
            await eng.dispose()

    run(wipe())
    node_id = run(build())
    yield node_id
    run(wipe())


def _call(client: Any, headers: dict[str, str], arguments: dict[str, Any]) -> dict[str, Any]:
    reply = client.post(
        "/api/v1/ai/mcp",
        json=rpc("tools/call", {"name": "diagnosticar_nodo", "arguments": arguments}),
        headers=headers,
    )
    assert reply.status_code == 200
    return reply.json()["result"]


def test_the_tool_is_listed_only_for_who_may_use_it_and_says_it_opens_connections(
    world: int, settings: Settings
) -> None:
    operator = make_user(settings, UserRole.OPERATOR, tag="mcpop")
    viewer = make_user(settings, UserRole.VIEWER, tag="mcpview")
    with client_for(settings, MODS) as client:
        csrf = login(client, operator)
        headers = {"X-CSRF-Token": csrf}
        listed = client.post("/api/v1/ai/mcp", json=rpc("tools/list"), headers=headers).json()[
            "result"
        ]["tools"]
        mine = next(t for t in listed if t["name"] == "diagnosticar_nodo")
        assert mine["annotations"] == {"readOnlyHint": True, "openWorldHint": True}
        assert set(mine["inputSchema"]["properties"]) == {"node", "objetivo"}
        assert mine["inputSchema"]["properties"]["objetivo"]["enum"] == ["completo", "cpu"]
        others = [t for t in listed if t["name"] != "diagnosticar_nodo"]
        assert all(t["annotations"]["openWorldHint"] is False for t in others)
        # a viewer neither sees nor can call it
        client.cookies.clear()
        csrf = login(client, viewer)
        headers = {"X-CSRF-Token": csrf}
        names = {
            t["name"]
            for t in client.post("/api/v1/ai/mcp", json=rpc("tools/list"), headers=headers).json()[
                "result"
            ]["tools"]
        }
        assert "diagnosticar_nodo" not in names
        refused = client.post(
            "/api/v1/ai/mcp",
            json=rpc(
                "tools/call", {"name": "diagnosticar_nodo", "arguments": {"node": str(world)}}
            ),
            headers=headers,
        ).json()
        assert "error" in refused and "no permitida" in refused["error"]["message"]


def test_a_client_gets_the_same_evidence_as_the_chat_and_the_alarm_and_the_call_is_audited(
    world: int, settings: Settings
) -> None:
    operator = make_user(settings, UserRole.OPERATOR, tag="mcpdx")
    with client_for(settings, MODS) as client:
        csrf = login(client, operator)
        headers = {"X-CSRF-Token": csrf}
        before = _console_log()
        result = _call(client, headers, {"node": "C1-24-XXX"})
        assert result["isError"] is False
        payload = result["structuredContent"]
        facts = payload["facts"]["diagnosis"]
        assert (
            facts["node_state"] == "operational"
            and facts["reached_by"] == "safe"
            and facts["reused"] is False
        )
        assert payload["facts"]["node"]["name"].startswith("C1-24-XXX")
        routes = {a["route"]: a["outcome"] for a in facts["attempts"]}
        assert routes["icmp"] == "timeout" and routes["safe"] == "ok"
        assert facts["checks"]["uptime"]["text"].startswith("1 day")
        assert "Solo se comprobó el equipo por la consola serie" in facts["conclusion"]
        sent = [
            ln.split(" cmd ")[1].split(" session=")[0]
            for ln in _console_log()[len(before) :].splitlines()
            if " cmd " in ln
        ]
        assert sent == [
            "'screen-length 0 temporary'",
            "'display version'",
            "'display ip interface brief'",
            "'quit'",
        ]  # only reads

        # the SAME evidence the chat and the alarm show: one function turns the saved row into it
        async def stored() -> tuple[list[str], str, list[dict[str, Any]]]:
            eng = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(eng)() as db:
                    row = await db.get(NodeDiagnosis, facts["id"])
                    node = await db.get(Node, row.node_id)  # type: ignore[union-attr]
                    from tests.integration.test_ai_assistant import make_ctx

                    ctx = await make_ctx(db, settings, modules=frozenset({"cli"}))
                    assert row is not None and node is not None
                    report = live.from_row(ctx, node, row)
                    return (
                        [e.text for e in report.evidence],
                        row.conclusion or "",
                        list(row.attempts),
                    )
            finally:
                await eng.dispose()

        chat_texts, conclusion, attempts = run(stored())
        assert [e["text"] for e in payload["evidence"]] == chat_texts
        assert facts["conclusion"] == conclusion  # what the alarm page prints
        assert facts["attempts"] == attempts
        assert len(payload["evidence"]) == len(attempts)
        assert all(
            e["tool"] == "diagnosis" and e["kind"] == "observed" for e in payload["evidence"]
        )

        # a second call within seconds returns the same diagnosis and opens nothing new
        mark = _console_log()
        again = _call(client, headers, {"node": str(world)})["structuredContent"]
        assert (
            again["facts"]["diagnosis"]["id"] == facts["id"]
            and again["facts"]["diagnosis"]["reused"] is True
        )
        assert any("no se abrió ninguna vía nueva" in m for m in again["missing"])
        assert _console_log() == mark
        # another goal is another diagnosis: a point reading of the CPU
        cpu = _call(client, headers, {"node": DOWN_IP, "objetivo": "cpu"})["structuredContent"][
            "facts"
        ]["diagnosis"]
        assert cpu["id"] != facts["id"] and cpu["goal"] == "cpu"
        assert cpu["checks"]["cpu"]["value"] == 17.0

        # errors are answers, not crashes
        for args, needle in (
            ({"node": "no-existe"}, "No existe un nodo"),
            ({"node": "C1-24-XXX", "objetivo": "memoria"}, "Argumento inválido"),
            ({"node": "C1-24-XXX", "extra": "x"}, "Argumento inválido"),
        ):
            r = _call(client, headers, args)
            assert needle in " ".join(r["structuredContent"]["missing"]), (args, r)

    async def audited() -> tuple[list[str], list[str]]:
        eng = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(eng)() as db:
                mcp = (
                    (
                        await db.execute(
                            select(AuditLog.username).where(
                                AuditLog.action == "ai.mcp", AuditLog.username == operator
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                reads = (
                    (
                        await db.execute(
                            select(AuditLog.username).where(
                                AuditLog.action == "console.read", AuditLog.object_id == str(world)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                return list(mcp), list(reads)
        finally:
            await eng.dispose()

    mcp_rows, read_rows = run(audited())
    assert len(mcp_rows) == 6  # every tools/call, whatever it answered
    assert read_rows and all(
        u == operator for u in read_rows
    )  # the console session names who asked


def test_the_model_driven_agent_is_never_offered_a_tool_that_opens_connections() -> None:
    assert MCP_TOOLS["diagnosticar_nodo"].live is True
    assert [n for n, t in SERVER.registry.items() if t.live] == ["diagnosticar_nodo"]
    ctx = tools.Ctx(
        db=None,  # type: ignore[arg-type]
        role=UserRole.OPERATOR,
        permissions={"cli.run": UserRole.OPERATOR, "core.inventory.view": UserRole.VIEWER},
        modules=frozenset({"cli"}),
    )
    assert "diagnosticar_nodo" in {t.name for t in SERVER.listed(ctx)}  # an MCP client may use it
