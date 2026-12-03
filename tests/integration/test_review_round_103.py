"""Integration side of the round after ``1979ab4`` (ADR-103)."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import delete, select

from tests.integration.test_console_assign_web import (
    CRED,
    HEADER,
    NET,
    SERVER,
    _confirm,
    _db,
    _lines,
    _upload,
)
from tests.integration.test_console_three_flows import (
    IMPORT,
    MODS,
    _clean,
    _node,
    _server,
    _setup,
)
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import candidates
from ztnms.core import console as console_inv
from ztnms.core import diagnosis as store
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AppUser,
    CliCredential,
    ConsoleLine,
    Node,
    NodeCandidate,
    NodeDiagnosis,
    Site,
)
from ztnms.core.roles import UserRole
from ztnms.modules.cli import access, console, icmp
from ztnms.modules.cli import diagnosis as executor


async def _strip_destination(db: Any, batch: str) -> None:
    """A preview as the previous version stored it, minus what shows the destination."""
    rows = (await db.execute(select(NodeCandidate).where(NodeCandidate.batch == batch))).scalars()
    for row in rows:
        data = dict(row.data)
        data["changes"] = [
            {k: v for k, v in c.items() if k != "host"} | {"new_text": "destino ilegible"}
            for c in data["changes"]
        ]
        data["console"] = {**data["console"], "proposed": "destino ilegible"}
        row.data = data


async def _only_drop_host(db: Any, batch: str) -> None:
    rows = (await db.execute(select(NodeCandidate).where(NodeCandidate.batch == batch))).scalars()
    for row in rows:
        changes = [{k: v for k, v in c.items() if k != "host"} for c in row.data["changes"]]
        row.data = {**row.data, "changes": changes}


def test_a_preview_of_the_previous_version_continues_or_is_regenerated(
    settings: Settings,
) -> None:
    run(_db(settings, _setup))
    try:
        user = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, user)
            # the shown text still says the address: it goes on
            batch, page = _upload(c, token, f"{HEADER}\n{NET}1,,{SERVER},2110,,", ["console"])
            run(_db(settings, lambda db: _only_drop_host(db, batch)))
            assert 'id="update-stale"' not in c.get(f"/m/discovery/bulk/{batch}?mode=update").text
            assert _confirm(c, batch, page).status_code == 303
            assert run(_db(settings, _lines))[f"{NET}1"][:2] == (SERVER, 2110)
            # nothing says what was approved: it is regenerated first
            batch, page = _upload(c, token, f"{HEADER}\n{NET}2,,{SERVER},2111,,", ["console"])
            run(_db(settings, lambda db: _strip_destination(db, batch)))
            stale = c.get(f"/m/discovery/bulk/{batch}?mode=update").text
            assert 'id="update-stale"' in stale
            _confirm(c, batch, page)
            assert run(_db(settings, _lines)).get(f"{NET}2", (None,))[0] is None
            res = c.post(f"/m/discovery/bulk/{batch}/update/regenerate", data={"csrf_token": token})
            assert res.status_code == 303
            fresh = c.get(f"/m/discovery/bulk/{batch}?mode=update").text
            assert 'id="update-stale"' not in fresh
            assert "destino regenerado" in fresh
            assert _confirm(c, batch, fresh).status_code == 303
            assert run(_db(settings, _lines))[f"{NET}2"][:2] == (SERVER, 2111)
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_a_new_address_leaves_the_proof_historical(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)

        async def proven(db: Any) -> int:
            node = await _node(db, 1)
            node.display_name = "K-PROBADO"
            server = await _server(db, SERVER)
            await console_inv.assign(db, node, server.id, 2112)
            node.attrs = {
                **(node.attrs or {}),
                "console_identity": {
                    "at": "2026-12-02T10:00:00+00:00", "line": 2112, "server": SERVER,
                    "host": server.host, "method": server.method, "prompt": "<K-PROBADO>",
                },
            }  # fmt: skip
            return node.id

        nid = run(_db(settings, proven))
        with client_for(settings, MODS) as c:
            login(c, admin)
            page = c.get(f"/inventory/nodes/{nid}").text
            assert 'id="consola-pendiente"' not in page

            async def move(db: Any) -> None:
                (await _server(db, SERVER)).host = "198.18.0.98"  # same name, other address

            async def protocol(db: Any) -> None:
                server = await _server(db, SERVER)
                server.method = "ssh" if server.method == "telnet" else "telnet"

            run(_db(settings, protocol))  # same address, other protocol
            assert 'id="consola-historica"' in c.get(f"/inventory/nodes/{nid}").text
            run(_db(settings, protocol))
            run(_db(settings, move))
            page = c.get(f"/inventory/nodes/{nid}").text
            assert 'id="consola-pendiente"' in page
            assert 'id="consola-historica"' in page
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_reviewed_lines_are_told_from_pending_ones(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)
        operator = make_user(settings, UserRole.OPERATOR, tag="op")

        async def differing(db: Any) -> int:
            node = await _node(db, 1)
            node.display_name, node.sys_name = "NOMBRE-INV", "NOMBRE-SYS"
            await console_inv.assign(db, node, (await _server(db, SERVER)).id, 2113)
            return node.id

        nid = run(_db(settings, differing))
        data = {"node_id": str(nid), "expected": "NOMBRE-INV", "line": "198.18.0.20:2113"}
        with client_for(settings, MODS) as c:
            token = login(c, operator)
            res = c.post("/m/cli/consoles/reviewed", data={**data, "csrf_token": token})
            assert res.status_code == 403
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            assert "pendiente de revisión" in c.get("/m/cli/consoles").text
            stale = c.post(
                "/m/cli/consoles/reviewed",
                data={**data, "expected": "OTRO", "csrf_token": token},
            )
            assert stale.status_code == 409
            res = c.post("/m/cli/consoles/reviewed", data={**data, "csrf_token": token})
            assert res.status_code == 303
            assert ">revisada<" in c.get("/m/cli/consoles").text
            warned = c.post(
                f"/inventory/nodes/{nid}/name",
                data={"display_name": "Router del centro", "csrf_token": token},
                headers={"HX-Request": "true"},
            )
            assert 'id="node-name-console"' in warned.text
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_the_job_refuses_somebody_who_lost_the_permission(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:
        admin = make_user(settings, UserRole.ADMIN)
        with client_for(settings, MODS) as c:
            token = login(c, admin)
            res = c.post(
                "/m/discovery/bulk",
                data={
                    "csrf_token": token,
                    "mode": "nodes",
                    "list": f"{IMPORT}\n{NET}60,TXK01,K-NO,,,,,",
                },
            )
            batch = res.headers["location"].split("/bulk/")[1].split("?")[0]

            async def revoked(db: Any) -> str:
                rows = list(
                    (
                        await db.execute(select(NodeCandidate).where(NodeCandidate.batch == batch))
                    ).scalars()
                )
                user = await db.get(AppUser, rows[0].created_by)
                user.active = False
                await db.flush()
                assert await candidates.confirm_rows(db, rows, user_id=user.id) == []
                return str(rows[0].problem)

            assert "ya no tiene permiso" in run(_db(settings, revoked))
            assert f"{NET}60" not in run(_db(settings, _lines))
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


def test_a_safe_only_credential_is_not_deleted(settings: Settings) -> None:
    run(_db(settings, _setup))
    try:

        async def work(db: Any) -> None:
            cred = (
                await db.execute(select(CliCredential).where(CliCredential.name == CRED))
            ).scalar_one()
            await console_inv.assign(
                db, await _node(db, 1), (await _server(db, SERVER)).id, 2114, cred.id
            )
            with pytest.raises(access.CliCredentialError, match="credencial SAFE"):
                await access.delete_credential(db, cred)

        run(_db(settings, work))
    finally:
        run(_db(settings, _clean))
        cleanup(settings)


async def test_a_session_longer_than_the_reservation_keeps_the_line(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(console, "LINE_HOLD_S", 1.5)
    engine = create_engine(settings, pool_size=3)
    factory = create_session_factory(engine)
    try:
        async with factory() as first, console.line_lease(first, "198.18.0.55", 2001, 1):
            await asyncio.sleep(3.5)  # more than twice the reservation
            async with factory() as second:
                with pytest.raises(console.LineBusyError):
                    async with console.line_lease(second, "198.18.0.55", 2001, 0.3):
                        pass
        async with factory() as db:
            assert not (await db.execute(select(ConsoleLine))).scalars().all()
    finally:
        async with factory() as db:
            await db.execute(delete(ConsoleLine))
            await db.commit()
        await engine.dispose()


async def test_a_diagnosis_that_fails_halfway_does_not_stay_running(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(settings, pool_size=4)
    factory = create_session_factory(engine)

    def boom(*_a: Any) -> Any:
        raise RuntimeError("synthetic")

    monkeypatch.setattr(executor, "conclude", boom)
    try:
        async with factory() as db:
            site = Site(name="zt-partial", nemonico="ZTPART01")
            db.add(site)
            await db.flush()
            node = Node(mgmt_ip="198.18.79.1", site_id=site.id, role="access")
            db.add(node)
            await db.flush()
            row = await store.create_adhoc(db, node.id, origin="api", goal="full")
            await db.commit()
        with pytest.raises(RuntimeError):
            await executor.run(factory, settings, row.id, ping=_silent)
        async with factory() as db:
            saved = await db.get(NodeDiagnosis, row.id)
            assert (saved.status, saved.node_state) == ("failed", "unknown")
            assert "falló antes de terminar" in saved.conclusion
    finally:
        async with factory() as db:
            await db.execute(delete(Node).where(Node.mgmt_ip == "198.18.79.1"))
            await db.execute(delete(Site).where(Site.nemonico == "ZTPART01"))
            await db.commit()
        await engine.dispose()


async def _silent(_ip: str, _timeout: float) -> icmp.Echo:
    return icmp.Echo("timeout")
