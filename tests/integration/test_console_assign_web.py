"""Assigning the SAFE console when a node is added and from a sheet (ADR-100): the node page's
rules and permissions, a preview per row, and no console session on save or import."""

import re
from typing import Any

from sqlalchemy import delete, select

from tests.integration.webtools import PREFIX, cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import node_update
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AuditLog,
    CliCredential,
    ConsoleServer,
    Node,
    NodeCandidate,
    Site,
)
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODS = load_modules(["about", "snmp", "discovery", "cli"])
NEM = "TXK01"
SERVER = f"{PREFIX}consola-a"
OTHER = f"{PREFIX}consola-b"
CRED = f"{PREFIX}safe-cred"
NET = "198.18.246."


async def _db(settings: Settings, fn: Any) -> Any:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            out = await fn(db)
            await db.commit()
            return out
    finally:
        await engine.dispose()


async def _wipe(db: Any) -> None:
    site = select(Site.id).where(Site.nemonico == NEM)
    await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "inv_update"))
    await db.execute(delete(Node).where(Node.site_id.in_(site)))
    await db.execute(delete(Site).where(Site.nemonico == NEM))
    await db.execute(delete(ConsoleServer).where(ConsoleServer.name.in_((SERVER, OTHER))))
    await db.execute(delete(CliCredential).where(CliCredential.name == CRED))


async def _seed(db: Any) -> None:
    await _wipe(db)
    site = Site(name=f"{PREFIX}{NEM}", nemonico=NEM)
    db.add_all(
        [
            site,
            ConsoleServer(name=SERVER, host="198.18.0.20", method="telnet"),
            ConsoleServer(name=OTHER, host="198.18.0.21", method="telnet"),
            CliCredential(name=CRED, username="u", secret_enc=b"x"),
        ]
    )
    await db.flush()
    for i, name in enumerate(("K-UNO", "K-DOS", "K-TRES", "K-DUP", "K-DUP"), start=1):
        db.add(Node(mgmt_ip=f"{NET}{i}", site_id=site.id, role="otro", display_name=name))


async def _lines(db: Any) -> dict[str, tuple[Any, ...]]:
    names = {s.id: s.name for s in (await db.execute(select(ConsoleServer))).scalars()}
    creds = {c.id: c.name for c in (await db.execute(select(CliCredential))).scalars()}
    site = select(Site.id).where(Site.nemonico == NEM)
    return {
        str(n.mgmt_ip): (
            names.get(n.console_server_id),
            n.console_port,
            creds.get(n.console_credential_id),
            n.console_expected_name,
        )
        for n in (await db.execute(select(Node).where(Node.site_id.in_(site)))).scalars()
    }


async def _audits(db: Any, actions: tuple[str, ...]) -> int:
    rows = await db.execute(select(AuditLog.id).where(AuditLog.action.in_(actions)))
    return len(rows.all())


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _upload(c: Any, token: str, csv: str, fields: list[str]) -> tuple[str, str]:
    up = c.post("/m/discovery/bulk", data={"csrf_token": token, "mode": "update", "list": csv})
    assert up.status_code == 303, up.text
    mapping = c.get(up.headers["location"])
    upload_id = up.headers["location"].split("/map/")[1].split("?")[0]
    guess = node_update.guess_mapping(csv.splitlines()[0].split(","))
    data = {"csrf_token": csrf_from(mapping.text), "mode": "update", "identifier": "auto"}
    data.update({f"map_{k}": str(i) for k, i in guess.items()})
    data.update({f"field_{f}": "1" for f in fields})
    res = c.post(f"/m/discovery/bulk/map/{upload_id}", data=data)
    if res.status_code != 303:
        return "", res.text
    batch = res.headers["location"].split("/bulk/")[1].split("?")[0]
    return batch, c.get(res.headers["location"]).text


def _confirm(c: Any, batch: str, page: str) -> Any:
    return c.post(f"/m/discovery/bulk/{batch}/update/confirm", data={"csrf_token": csrf_from(page)})


HEADER = "ip_gestion,nodo,servidor_consola,puerto_linea,credencial_safe,nombre_prompt"


def test_template_columns_are_recognised() -> None:
    columns = node_update.console_template_columns()
    assert columns == HEADER.split(",")
    mapping = node_update.guess_mapping(columns)
    assert set(node_update.default_fields(mapping)) >= set(node_update.CONSOLE_FIELDS)


def test_sheet_preview_apply_conflicts_and_second_import(settings: Settings) -> None:
    run(_db(settings, _seed))
    try:
        user = make_user(settings, UserRole.OPERATOR)
        with client_for(settings, MODS) as c:
            token = login(c, user)
            assert c.get("/m/discovery/bulk/template-console.csv").text.strip("﻿\r\n") == HEADER
            before = run(_db(settings, _lines))
            first = "\n".join(
                [
                    HEADER,
                    f"{NET}1,,{SERVER},2001,,",  # new, by IP, credential pending
                    ",K-DOS,198.18.0.20,2002,,",  # by exact name, server by IP
                    ",k-tres,{SERVER},2003,,".replace("{SERVER}", SERVER),  # not exact
                    f",K-DUP,{SERVER},2004,,",  # ambiguous name
                    f"{NET}3,,no-existe,2005,,",  # unknown server
                    f"{NET}99,,{SERVER},2006,,",  # unknown node
                ]
            )
            fields = ["console", "console_credential"]
            batch, page = _upload(c, token, first, fields)
            shown = _text(page)
            assert shown.count("Asignación nueva") == 2
            assert "Pendiente de credencial SAFE" in shown
            assert "no hay un nodo llamado «k-tres»" in shown
            assert "coincide con varios nodos" in shown
            assert "servidor de consolas desconocido" in shown
            assert f"no hay un nodo con la IP {NET}99" in shown
            assert run(_db(settings, _lines)) == before  # the preview saved nothing
            assert _confirm(c, batch, page).status_code == 303
            after = run(_db(settings, _lines))
            assert after[f"{NET}1"] == (SERVER, 2001, None, None)
            assert after[f"{NET}2"] == (SERVER, 2002, None, None)
            assert after[f"{NET}3"] == (None, None, None, None)
            assert run(_db(settings, lambda db: _audits(db, ("node.console_line",)))) >= 2

            again = "\n".join([HEADER, f"{NET}1,,{SERVER},2001,,", ",K-DOS,198.18.0.20,2002,,"])
            batch, page = _upload(c, token, again, fields)
            assert _text(page).count("Sin cambios") >= 2
            assert "Asignación nueva" not in page
            assert "Reemplazo" not in page

            conflicts = "\n".join(
                [
                    HEADER,
                    f"{NET}3,,{SERVER},2001,,",  # line of another node
                    f"{NET}4,,{OTHER},3001,,",  # two nodes ask for one line
                    f"{NET}5,,{OTHER},3001,,",
                    f"{NET}2,,{OTHER},3002,,",  # one node, two consoles
                    f"{NET}2,,{OTHER},3003,,",
                    f"{NET}1,,,,{CRED},",  # empty cells keep the line; the credential is added
                ]
            )
            batch, page = _upload(c, token, conflicts, fields)
            shown = _text(page)
            assert "de 198.18.0.20 ya está asignada a K-UNO" in shown
            assert "la piden varios nodos" in shown
            assert "consolas distintas a este nodo" in shown
            assert "Completa datos" in shown
            assert _confirm(c, batch, page).status_code == 303
            final = run(_db(settings, _lines))
            assert final[f"{NET}1"] == (SERVER, 2001, CRED, None)
            assert final[f"{NET}2"] == after[f"{NET}2"]
            assert all(final[f"{NET}{i}"][0] is None for i in (3, 4, 5))

            replace = "\n".join([HEADER, f"{NET}2,,,2022,,"])
            batch, page = _upload(c, token, replace, fields)
            assert "Reemplazo" in page

            # the line is taken between preview and confirmation: nothing is overwritten
            async def take(db: Any) -> None:
                node = (
                    await db.execute(select(Node).where(Node.mgmt_ip == f"{NET}3"))
                ).scalar_one()
                server = (
                    await db.execute(select(ConsoleServer).where(ConsoleServer.name == SERVER))
                ).scalar_one()
                node.console_server_id, node.console_port = server.id, 2022

            run(_db(settings, take))
            assert _confirm(c, batch, page).status_code == 303
            assert run(_db(settings, _lines))[f"{NET}2"] == (SERVER, 2002, None, None)

            # the expected name is the administrator's
            _, page = _upload(c, token, f"{HEADER}\n{NET}1,,,,,K-UNO.example", ["console_name"])
            assert "solo lo configura un administrador" in page
    finally:
        run(_db(settings, _wipe))
        cleanup(settings)


def test_new_node_with_its_console_in_one_form(settings: Settings) -> None:
    run(_db(settings, _seed))
    try:
        operator = make_user(settings, UserRole.OPERATOR)
        admin = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, operator)
            page = c.get("/m/discovery/nodes/new").text
            assert page.index("Acceso SSH/Telnet") < page.index('id="new-node-console"')
            assert 'name="console_expected_name"' not in page
            found = c.get(
                "/m/discovery/nodes/new/console-preview", params={"console_server": "198.18.0.20"}
            ).text
            assert SERVER in found
            assert "telnet" in found

            base = {"csrf_token": token, "pop": NEM, "cli_method": "none"}
            cred = run(
                _db(
                    settings,
                    lambda db: db.scalar(
                        select(CliCredential.id).where(CliCredential.name == CRED)
                    ),
                )
            )
            data = {
                **base,
                "mgmt_ip": f"{NET}10",
                "console_server": SERVER,
                "console_port": "2001",
                "console_credential_id": str(cred),
            }
            res = c.post("/m/discovery/nodes/new", data=data)
            assert res.status_code == 303, res.text
            assert run(_db(settings, _lines))[f"{NET}10"] == (SERVER, 2001, CRED, None)

            # a line in use: the form comes back and the node is not created
            res = c.post("/m/discovery/nodes/new", data={**data, "mgmt_ip": f"{NET}11"})
            assert res.status_code == 400
            assert "ya está asignada" in res.text
            assert f"{NET}11" not in run(_db(settings, _lines))

            named = {**base, "mgmt_ip": f"{NET}12", "console_expected_name": "K-NUEVO"}
            assert c.post("/m/discovery/nodes/new", data=named).status_code == 403
            assert f"{NET}12" not in run(_db(settings, _lines))

        with client_for(settings, MODS) as c:
            token = login(c, admin)
            assert 'name="console_expected_name"' in c.get("/m/discovery/nodes/new").text
            res = c.post(
                "/m/discovery/nodes/new",
                data={
                    "csrf_token": token,
                    "pop": NEM,
                    "mgmt_ip": f"{NET}12",
                    "console_server": SERVER,
                    "console_port": "2012",
                    "console_expected_name": "K-NUEVO",
                },
            )
            assert res.status_code == 303, res.text
            assert run(_db(settings, _lines))[f"{NET}12"] == (SERVER, 2012, None, "K-NUEVO")
            ficha = c.get(res.headers["location"].split("/catalog")[0]).text  # the node page
            assert "Pendiente de credencial SAFE" in ficha
    finally:
        run(_db(settings, _wipe))
        cleanup(settings)
