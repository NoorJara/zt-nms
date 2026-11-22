# ruff: noqa: E501, PT018, F401, F811
"""Trust on first use (ADR-070): an unknown SSH key is shown with the node's name, IP, port and fingerprint and a
person decides «Confiar y continuar» / «Cancelar»; who accepted and when is kept and the authentication is bound to that
key; a batch is reviewed and accepted from one screen; a key that CHANGED after being accepted blocks the
authentication and has its own review (never accepted in bulk); credentials are created and assigned from the same flow."""

import re
from time import perf_counter

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import delete, func, select

from tests.integration.test_ssh_hostkeys import Device, _other_fingerprint
from tests.integration.test_ssh_hostkeys_web import _key_id, _seed, _state, _wipe, device, web
from tests.integration.webtools import csrf_from, login, make_user, run
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AppUser,
    AuditLog,
    CliCredential,
    Node,
    Site,
    SnmpCredential,
    SshHostKey,
)
from ztnms.core.roles import UserRole


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


async def _audit(settings: Settings, action: str) -> str:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = (await db.execute(select(AuditLog).where(AuditLog.action == action))).scalars()
            return " ".join(f"{a.summary} {a.after}" for a in rows)
    finally:
        await engine.dispose()


async def _key(settings: Settings, node_id: int) -> SshHostKey:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                (
                    await db.execute(
                        select(SshHostKey)
                        .where(SshHostKey.node_id == node_id)
                        .order_by(SshHostKey.id.desc())
                    )
                )
                .scalars()
                .first()
            )  # type: ignore[return-value]
    finally:
        await engine.dispose()


def test_an_unknown_key_is_shown_and_accepting_binds_the_authentication_to_it(
    web: TestClient, settings: Settings, device: Device
) -> None:
    user = make_user(settings, UserRole.ADMIN)
    token = login(web, user)
    node = run(_seed(settings, device.port))
    web.post(
        f"/m/cli/nodes/{node}/hostkeys/observe", data={"csrf_token": token}
    )  # the device presents its key; nothing is sent to it
    assert device.attempts == []
    page = web.get("/m/cli/hostkeys").text
    t = _text(page)
    assert (
        "127.0.0.1" in t and str(device.port) in t and device.fingerprint in t
    )  # node (IP), port, fingerprint
    assert "Confiar y continuar con los seleccionados" in page and ">Cancelar<" in page
    # «Cancelar» is only a link: nothing is accepted, no credential goes to the device
    assert web.get("/m/cli/hostkeys").status_code == 200
    assert run(_state(settings, node))["keys"] == {device.fingerprint: "pending"}
    assert device.attempts == []
    # a screen that is stale (the device shows another key) is refused, nothing is accepted
    key_id = run(_key_id(settings, node))
    stale = web.post(
        "/m/cli/hostkeys/accept", data={"csrf_token": token, f"key_{key_id}": "SHA256:" + "A" * 43}
    )
    assert "problems=1" in stale.headers["location"]
    assert run(_state(settings, node))["keys"] == {device.fingerprint: "pending"}
    # «Confiar y continuar»: the accepted key, who and when
    ok = web.post(
        "/m/cli/hostkeys/accept", data={"csrf_token": token, f"key_{key_id}": device.fingerprint}
    )
    assert "accepted=1" in ok.headers["location"]
    row = run(_key(settings, node))
    assert (
        row.state == "trusted"
        and row.source == "accepted"
        and row.verified_at is not None
        and row.verified_by is not None
    )
    assert "primera conexión" in (row.note or "")
    assert (
        run(_state(settings, node))["lldp"] == "pending"
    )  # the LLDP that waited for the identity is queued again
    audit = run(_audit(settings, "ssh_hostkey.accept"))
    assert audit and user in audit  # the user who accepted is in the audit
    done = web.get("/m/cli/hostkeys?accepted=1").text
    assert "Se aceptó la clave de" in _text(done)
    # the node page says who accepted it
    assert (
        "usuario #" in web.get(f"/m/cli/nodes/{node}").text
        or "aceptada al conectar" in web.get(f"/m/cli/nodes/{node}").text
    )


def test_a_changed_key_blocks_and_is_reviewed_apart_never_in_bulk(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    node = run(_seed(settings, device.port))
    other = run(_other_fingerprint())

    async def accept_other() -> (
        None
    ):  # an earlier acceptance of ANOTHER key (the device was replaced since)
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                n = await db.get(Node, node)
                assert n is not None
                uid = (await db.execute(select(AppUser.id).limit(1))).scalar_one()
                await hk.trust(
                    db,
                    n,
                    device.port,
                    other,
                    user_id=uid,
                    source="accepted",
                    key_type="ssh-ed25519",
                    note="aceptada en la primera conexión",
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(accept_other())
    web.post(
        f"/m/cli/nodes/{node}/hostkeys/observe", data={"csrf_token": token}
    )  # the device now presents its own key
    assert device.attempts == []  # authentication is blocked: no credential was sent
    page = web.get("/m/cli/hostkeys").text
    t = _text(page)
    assert (
        "Claves que cambiaron" in t and "bloqueada" in t and "no se envió ninguna contraseña" in t
    )
    assert (
        other in t and device.fingerprint in t
    )  # the key accepted before and the one presented now
    assert "Confiar en la clave nueva y continuar" in page
    key_id = run(_key_id(settings, node)) if False else run(_pending_id(settings, node))
    # it is NOT accepted in bulk
    bulk = web.post(
        "/m/cli/hostkeys/accept", data={"csrf_token": token, f"key_{key_id}": device.fingerprint}
    )
    assert "changed=1" in bulk.headers["location"] and "accepted=0" in bulk.headers["location"]
    assert run(_state(settings, node))["keys"][device.fingerprint] == "pending"  # type: ignore[index]
    # only the individual review accepts it (after looking at both fingerprints)
    node_page = _text(web.get(f"/m/cli/nodes/{node}").text)
    assert "La clave SSH de este equipo cambió" in node_page
    one = web.post(
        f"/m/cli/nodes/{node}/hostkeys/{key_id}/approve",
        data={"csrf_token": token, "fingerprint": device.fingerprint, "back": "review"},
    )
    assert one.status_code == 303
    st = run(_state(settings, node))["keys"]
    assert st[device.fingerprint] == "trusted" and st[other] == "revoked"  # type: ignore[index]


async def _pending_id(settings: Settings, node_id: int) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int(
                (
                    await db.execute(
                        select(SshHostKey.id).where(
                            SshHostKey.node_id == node_id, SshHostKey.state == "pending"
                        )
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


def test_several_nodes_are_reviewed_and_accepted_from_one_screen(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    n1 = run(_seed(settings, device.port))

    async def second() -> int:  # a second node (127.0.0.2) behind the same lab device
        from tests.integration.test_ssh_hostkeys import _node

        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                node = await _node(db, settings, device.port, name="n2")
                await db.commit()
                return int(node.id)
        finally:
            await engine.dispose()

    n2 = run(second())
    # «Leer las claves»: both nodes have none yet
    page = web.get("/m/cli/hostkeys").text
    assert "Leer las claves de estos" in page
    read = web.post(
        "/m/cli/hostkeys/observe", data={"csrf_token": token, "node_ids": [str(n1), str(n2)]}
    )
    assert "read=2" in read.headers["location"]
    page = web.get("/m/cli/hostkeys").text
    assert page.count('class="key-pick"') == 2 and "Claves nuevas por aceptar (2)" in _text(page)
    # accept one of the two: the other stays pending
    k1, k2 = run(_pending_id(settings, n1)), run(_pending_id(settings, n2))
    web.post("/m/cli/hostkeys/accept", data={"csrf_token": token, f"key_{k1}": device.fingerprint})
    assert run(_state(settings, n1))["keys"] == {device.fingerprint: "trusted"} and run(
        _state(settings, n2)
    )["keys"] == {device.fingerprint: "pending"}
    # accept the rest from the same screen
    web.post("/m/cli/hostkeys/accept", data={"csrf_token": token, f"key_{k2}": device.fingerprint})
    assert run(_state(settings, n2))["keys"] == {device.fingerprint: "trusted"}
    assert device.attempts == []  # accepting sends no credential either
    assert (
        "Todavía" not in web.get("/m/cli/hostkeys").text
        and "No hay claves nuevas por aceptar" in web.get("/m/cli/hostkeys").text
    )


def test_credentials_are_created_and_assigned_from_the_same_flow(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    n1 = run(_seed(settings, device.port))

    page = web.get("/m/cli/access").text
    assert "+ Nueva credencial" in page and "Vista previa" in page
    assert 'aria-current="page">Asignar a nodos' in page
    assert 'name="community"' in web.get("/inventory/credentials/new").text
    assert 'name="password"' in web.get("/m/cli/credentials/new").text

    snmp = web.post(
        "/inventory/credentials?dialog=1",
        data={"csrf_token": token, "name": "tfu-snmp", "community": "secreto-snmp-123"},
    )
    cli = web.post(
        "/m/cli/credentials?dialog=1",
        data={
            "csrf_token": token,
            "name": "tfu-cli",
            "username": "operador",
            "password": "secreto-cli-456",
        },
    )
    assert snmp.status_code == cli.status_code == 201
    assert snmp.json()["label"] == "tfu-snmp (v2c)" and cli.json()["label"] == "tfu-cli"
    preview = web.post(
        "/m/cli/access/preview",
        data={
            "csrf_token": token, "node_ids": [str(n1)],
            "snmp_choice": snmp.json()["id"],
            "cli_method": "ssh", "cli_port": str(device.port),
            "cli_choice": cli.json()["id"],
        },
    )  # fmt: skip
    preview_token = _access_token(preview.text)
    assert "tfu-snmp (v2c)" in preview.text and "tfu-cli" in preview.text
    assert run(_state(settings, n1))["lldp"] == "skipped"
    done = web.post(
        "/m/cli/access/apply",
        data={"csrf_token": token, "token": preview_token, "intent": "confirm"},
    )
    assert done.status_code == 200 and "1 aplicados" in done.text
    assert (
        run(_state(settings, n1))["lldp"] == "pending"
    )  # the LLDP that waited for this access is queued again
    observed = web.post(
        "/m/cli/hostkeys/observe",
        data={"csrf_token": token, "node_ids": [str(n1)]},
    )
    review = web.get(observed.headers["location"]).text
    assert (
        "Claves nuevas por aceptar (1)" in _text(review) and device.fingerprint in review
    )  # the key was read for the review

    # the credentials exist, encrypted, and are assigned
    async def check() -> tuple[bool, bool, int | None, list[int], str | None]:
        from ztnms.core import cli_credentials as pool

        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                snmp = (
                    await db.execute(
                        select(SnmpCredential).where(SnmpCredential.name == "tfu-snmp")
                    )
                ).scalar_one_or_none()
                cli = (
                    await db.execute(select(CliCredential).where(CliCredential.name == "tfu-cli"))
                ).scalar_one_or_none()
                node = await db.get(Node, n1)
                assert node is not None and snmp is not None and cli is not None
                chain = await pool.chain(db, "node", n1)
                audit = " ".join(
                    str(a.after) + str(a.summary)
                    for a in (
                        await db.execute(
                            select(AuditLog).where(AuditLog.action == "node.access_bulk")
                        )
                    ).scalars()
                )
                leak = "secreto-snmp-123" in audit or "secreto-cli-456" in audit
                result = (
                    node.snmp_credential_id == snmp.id,
                    chain[0] == cli.id,
                    node.cli_port,
                    chain,
                    ("LEAK" if leak else None),
                )
                return result
        finally:
            await engine.dispose()

    snmp_ok, cli_first, port, _chain, leak = run(check())
    assert snmp_ok and cli_first and port == device.port and leak is None  # no secret in the audit
    again = web.post(
        "/m/cli/credentials?dialog=1",
        data={"csrf_token": token, "name": "tfu-cli", "username": "x", "password": "y"},
    )
    assert again.status_code == 400 and again.json()["error"]
    run(_unlink_and_delete(settings, n1))


def _access_token(html: str) -> str:
    match = re.search(r'name="token" value="([^"]+)"', html)
    assert match
    return match[1]


def test_access_assigns_all_500_filtered_nodes(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    prefix = "m8-lote-500-"

    async def nodes(*, cleanup: bool = False, credential: int | None = None) -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                match = Node.display_name.startswith(prefix, autoescape=True)
                if cleanup:
                    await db.execute(delete(Node).where(match))
                    await db.execute(delete(Site).where(Site.nemonico == "TESTM8-500"))
                    await db.execute(delete(SnmpCredential).where(SnmpCredential.name == prefix))
                elif credential is None:
                    site = Site(name="Sitio sintético M8", nemonico="TESTM8-500")
                    db.add(site)
                    await db.flush()
                    db.add_all(
                        [
                            Node(
                                display_name=f"{prefix}{i}",
                                mgmt_ip=f"198.19.{60 + i // 250}.{1 + i % 250}",
                                site_id=site.id,
                                role="otro",
                            )
                            for i in range(500)
                        ]
                    )
                else:
                    count = await db.scalar(
                        select(func.count())
                        .select_from(Node)
                        .where(match, Node.snmp_credential_id == credential)
                    )
                    return int(count or 0)
                await db.commit()
                return 0
        finally:
            await engine.dispose()

    try:
        run(nodes())
        created = web.post(
            "/inventory/credentials?dialog=1",
            data={"csrf_token": token, "name": prefix, "community": "fixture-m8"},
        )
        assert created.status_code == 201
        credential = int(created.json()["id"])
        start = perf_counter()
        preview = web.post(
            "/m/cli/access/preview",
            data={"csrf_token": token, "q": prefix, "scope": "all", "snmp_choice": credential},
        )
        preview_s = perf_counter() - start
        assert preview.status_code == 200 and "500 nodo(s)" in preview.text
        assert run(nodes(credential=credential)) == 0
        start = perf_counter()
        result = web.post(
            "/m/cli/access/apply",
            data={"csrf_token": token, "token": _access_token(preview.text), "intent": "confirm"},
        )
        apply_s = perf_counter() - start
        assert (
            result.status_code == 200
            and "500 aplicados · 0 sin cambios · 0 fallidos" in result.text
        )
        assert run(nodes(credential=credential)) == 500
        print(f"ACCESS_VOLUME nodes=500 preview={preview_s:.2f}s apply={apply_s:.2f}s")
    finally:
        run(nodes(cleanup=True))


def test_access_preview_conflict_retry_and_replay(
    web: TestClient, settings: Settings, device: Device
) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    n1 = run(_seed(settings, device.port))
    n2 = run(_seed(settings, device.port, name="n2"))
    filters = {"ids": f"{n1},{n2}", "q": "127.0.0.", "scope": "all"}

    def preview(**fields: str) -> Response:
        return web.post("/m/cli/access/preview", data={"csrf_token": token, **filters, **fields})

    def confirm(html: str, intent: str = "confirm") -> Response:
        return web.post(
            "/m/cli/access/apply",
            data={"csrf_token": token, "token": _access_token(html), "intent": intent},
        )

    planned = preview(cli_port="2323")
    assert "Todos los resultados del filtro" in planned.text and "2 nodo(s)" in planned.text
    assert "Puerto configurado" in planned.text and "Método configurado" not in planned.text
    cancelled = confirm(planned.text, "cancel")
    assert 'name="q" value="127.0.0."' in cancelled.text and 'value="2323"' in cancelled.text
    assert run(_state(settings, n1))["lldp"] == "skipped"
    assert (
        web.post(
            "/m/cli/access/apply",
            data={"csrf_token": token, "token": "alterado", "intent": "confirm"},
        ).status_code
        == 400
    )

    competing = preview(ids=str(n2), cli_port="2424")
    assert "1 aplicados" in confirm(competing.text).text
    results = confirm(planned.text)
    assert "1 aplicados · 0 sin cambios · 1 fallidos" in results.text
    assert "El acceso cambió desde la vista previa" in results.text
    retried = web.post(
        "/m/cli/access/retry",
        data={"csrf_token": token, "token": _access_token(results.text)},
    )
    assert "Reintento de nodos fallidos" in retried.text and "1 nodo(s)" in retried.text
    assert f"/inventory/nodes/{n1}" not in retried.text
    assert "2424 → 2323" in retried.text
    assert "1 aplicados" in confirm(retried.text).text
    assert "0 aplicados · 2 sin cambios · 0 fallidos" in confirm(planned.text).text

    async def stored() -> list[tuple[str | None, int | None]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    select(Node.cli_method, Node.cli_port).where(Node.id.in_([n1, n2]))
                )
                return [(method, port) for method, port in rows]
        finally:
            await engine.dispose()

    assert run(stored()) == [("ssh", 2323), ("ssh", 2323)]


async def _cleanup_creds(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(CliCredential).where(CliCredential.name.in_(["tfu-cli"])))
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name.in_(["tfu-snmp"])))
            await db.commit()
    finally:
        await engine.dispose()


async def _unlink_and_delete(settings: Settings, node_id: int) -> None:
    from ztnms.core import cli_credentials as pool

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            if node is not None:
                node.snmp_credential_id = None
                await pool.set_chain(db, "node", node_id, [])
            await db.flush()
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name == "tfu-snmp"))
            await db.execute(delete(CliCredential).where(CliCredential.name == "tfu-cli"))
            await db.commit()
    finally:
        await engine.dispose()
