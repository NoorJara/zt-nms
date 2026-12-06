"""ADR-101: a line is (server address, port) whatever record names it; consoles when a node is
added by hand or imported; conflicts shown and resolved; loads belong to who made them."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from tests.integration.test_console_assign_web import (
    CRED,
    HEADER,
    NEM,
    NET,
    OTHER,
    SERVER,
    _confirm,
    _db,
    _lines,
    _seed,
    _text,
    _upload,
    _wipe,
)
from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import candidates
from ztnms.core import console as console_inv
from ztnms.core.config import Settings
from ztnms.core.models import ConsoleServer, Node, NodeCandidate
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODS = load_modules(["about", "snmp", "discovery", "cli"])
ALIAS = f"{OTHER}-alias"
NEW_HOST = "198.18.0.77"


async def _clean(db: Any) -> None:
    await _wipe(db)
    await db.execute(
        delete(ConsoleServer).where(
            (ConsoleServer.name == ALIAS) | (ConsoleServer.host == NEW_HOST)
        )
    )


async def _node(db: Any, last: int) -> Node:
    return (await db.execute(select(Node).where(Node.mgmt_ip == f"{NET}{last}"))).scalar_one()


async def _server(db: Any, name: str) -> ConsoleServer:
    return (await db.execute(select(ConsoleServer).where(ConsoleServer.name == name))).scalar_one()


async def _setup(db: Any) -> None:
    await _seed(db)
    db.add(ConsoleServer(name=ALIAS, host="198.18.0.20", method="telnet"))  # same address as SERVER


def test_one_line_per_address_even_when_saved_at_once(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:

        async def save(last: int, name: str) -> str:
            async def work(db: Any) -> None:
                node = await _node(db, last)
                await console_inv.assign(db, node, (await _server(db, name)).id, 2050)

            try:
                await _db(settings, work)
            except console_inv.ConsoleError as exc:
                return str(exc)
            return "ok"

        async def both() -> list[str]:
            return list(await asyncio.gather(save(1, SERVER), save(2, ALIAS)))

        got = run(both())
        assert got.count("ok") == 1
        assert any("ya está asignada" in g for g in got)

        async def force(db: Any) -> None:  # around the application: the database refuses too
            server = await _server(db, ALIAS)
            await db.execute(
                text("UPDATE node SET console_server_id = :s, console_port = 2050 "
                     "WHERE host(mgmt_ip) = :ip"),
                {"s": server.id, "ip": f"{NET}3"},
            )  # fmt: skip

        with pytest.raises(IntegrityError):
            run(_db(settings, force))
    finally:
        run(_db(settings, _clean))


async def _old_conflict(db: Any) -> None:
    """The state a database could already be in before migration 0043."""
    await db.execute(text("ALTER TABLE node DISABLE TRIGGER node_console_line_unique"))
    for last, name in ((1, SERVER), (2, ALIAS)):
        node = await _node(db, last)
        node.console_server_id, node.console_port = (await _server(db, name)).id, 2060
    await db.flush()
    await db.execute(text("ALTER TABLE node ENABLE TRIGGER node_console_line_unique"))


def test_an_existing_conflict_is_shown_and_resolved_by_hand(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        run(_db(settings, _old_conflict))
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, user)
            first = run(_db(settings, lambda db: _node(db, 1))).id
            page = c.get(f"/inventory/nodes/{first}").text
            assert 'id="consola-conflicto"' in page
            assert "K-DOS" in page
            assert 'id="console-conflicts"' in c.get("/m/cli/consoles").text
            _, preview = _upload(c, token, f"{HEADER}\n{NET}1,,{SERVER},2060,,", ["console"])
            assert "resuélvalo en la ficha" in _text(preview)
            res = c.post(
                f"/m/cli/nodes/{first}/console",
                data={"csrf_token": token, "console_server_id": "", "console_port": ""},
            )
            assert res.status_code == 303
            second = run(_db(settings, lambda db: _node(db, 2))).id
            assert 'id="consola-conflicto"' not in c.get(f"/inventory/nodes/{second}").text
            bad = c.post(
                f"/m/cli/nodes/{second}/console",
                data={"csrf_token": token, "console_server_id": "x1", "console_port": "1"},
            )
            assert bad.status_code == 400
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_empty_console_cells_do_not_block_another_row(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        user = make_user(settings, UserRole.OPERATOR)
        other = make_user(settings, UserRole.OPERATOR, tag="other")
        with client_for(settings, MODS) as c:
            token = login(c, user)
            csv = "\n".join([HEADER, f"{NET}1,,{SERVER},2070,,", f"{NET}1,,,,,"])
            batch, page = _upload(c, token, csv, ["console"])
            assert "Asignación nueva" in page
            assert "consolas distintas" not in page
            _, wrong = _upload(c, token, f"{HEADER}\n,k-uno,{SERVER},2071,,", ["console"])
            assert "no hay un nodo llamado «k-uno»" in _text(wrong)
            _, unknown = _upload(c, token, f"{HEADER}\n{NET}2,,nadie,2072,,", ["console"])
            assert "nadie (sin identificar) · línea 2072" in _text(unknown)
            with client_for(settings, MODS) as c2:
                token2 = login(c2, other)
                url = f"/m/discovery/bulk/{batch}"
                assert c2.get(url).status_code == 403
                res = c2.post(f"{url}/update/confirm", data={"csrf_token": token2})
                assert res.status_code == 403
            assert _confirm(c, batch, page).status_code == 303
            assert run(_db(settings, _lines))[f"{NET}1"][:2] == (SERVER, 2070)
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_add_a_node_registering_a_new_console_server(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        operator = make_user(settings, UserRole.OPERATOR)
        admin = make_user(settings, UserRole.ADMIN)
        data = {
            "pop": NEM,
            "mgmt_ip": f"{NET}20",
            "cli_method": "none",
            "console_server": NEW_HOST,
            "console_port": "2001",
        }
        with client_for(settings, MODS) as c:
            token = login(c, operator)
            res = c.post("/m/discovery/nodes/new", data={**data, "csrf_token": token})
            assert res.status_code == 400
            assert "requiere un administrador" in res.text
            assert f"{NET}20" not in run(_db(settings, _lines))
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            preview = c.get(
                "/m/discovery/nodes/new/console-preview", params={"console_server": NEW_HOST}
            ).text
            assert "Servidor nuevo" in preview
            assert "telnet" in preview
            res = c.post("/m/discovery/nodes/new", data={**data, "csrf_token": token})
            assert res.status_code == 303, res.text
            assert run(_db(settings, _lines))[f"{NET}20"] == (NEW_HOST, 2001, None, None)
            ficha = c.get(res.headers["location"].split("/catalog")[0]).text  # the node page
            assert f"{NEW_HOST}:2001" in ficha
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


IMPORT = (
    "ip_gestion,sitio,nodo,ip_safe,servidor_consola,puerto_linea,protocolo_consola,credencial_safe"
)


def test_import_new_nodes_with_and_without_console(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            header = c.get("/m/discovery/bulk/template.csv").text.splitlines()[0]
            for column in ("servidor_consola", "puerto_linea", "protocolo_consola"):
                assert column in header
            rows = [
                IMPORT,
                f"{NET}30,{NEM},K-CON,198.18.9.9,{NEW_HOST},2001,,",
                f"{NET}31,{NEM},K-CON2,,{NEW_HOST},2002,telnet,{CRED}",
                f"{NET}32,{NEM},K-SIN,,,,,",
                f"{NET}33,{NEM},K-DUP-LINE,,{SERVER},2080,,",
                f"{NET}34,{NEM},K-DUP-LINE2,,198.18.0.20,2080,,",  # ambiguous: two records
                f"{NET}35,{NEM},K-DUP-LINE3,,{ALIAS},2080,,",  # same address and port
            ]
            res = c.post(
                "/m/discovery/bulk",
                data={"csrf_token": token, "mode": "nodes", "list": "\n".join(rows)},
            )
            assert res.status_code == 303, res.text
            url = res.headers["location"]
            page = c.get(url).text
            shown = _text(page)
            assert "se creará" in shown
            assert "se reutiliza (nuevo en esta carga)" in shown
            assert "Pendiente de credencial SAFE" in shown
            assert "sin consola" in shown
            assert "coincide con varios servidores" in shown
            assert "la piden varias filas" in shown
            assert NEW_HOST not in {
                s.host for s in run(_db(settings, console_inv.all_servers))
            }  # nothing is created before confirming

            batch = url.split("/bulk/")[1].split("?")[0]

            async def confirm(db: Any) -> None:
                pending = (
                    await db.execute(
                        select(NodeCandidate)
                        .where(NodeCandidate.batch == batch, NodeCandidate.status == "pending")
                        .order_by(NodeCandidate.line_no)
                    )
                ).scalars()
                await candidates.confirm_rows(db, list(pending), user_id=pending_user)

            owner = select(NodeCandidate.created_by).where(NodeCandidate.batch == batch).limit(1)
            pending_user = run(_db(settings, lambda db: db.scalar(owner)))
            run(_db(settings, confirm))
            after = run(_db(settings, _lines))
            assert after[f"{NET}30"] == (NEW_HOST, 2001, None, None)
            assert after[f"{NET}31"] == (NEW_HOST, 2002, CRED, None)
            assert after[f"{NET}32"] == (None, None, None, None)
            assert not {f"{NET}33", f"{NET}34", f"{NET}35"} & after.keys()
            safe = run(_db(settings, lambda db: _node(db, 30))).safe_ip
            assert str(safe) == "198.18.9.9"  # the informative IP stays its own datum
            assert csrf_from(page)
    finally:
        run(_db(settings, _clean))
        cleanup(settings)
