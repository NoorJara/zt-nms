# ruff: noqa: E501
"""M5/E2: CLI credentials and per-node access through the web (never shows or audits a secret)."""

import re

import pytest
from sqlalchemy import delete, select, text

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    mnemo,
    run,
)
from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, CliCredential, Node
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "alerting"])
SECRET = "S3cret-Pa55-do-not-leak"


async def _db_cleanup(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(text("DELETE FROM cli_credential_link WHERE scope = 'default'"))
            await db.execute(
                text(
                    "DELETE FROM cli_credential_link WHERE credential_id IN "
                    "(SELECT id FROM cli_credential WHERE name LIKE 'tw_%')"
                )
            )
            await pool.purge_orphans(db)
            await db.execute(delete(CliCredential).where(CliCredential.name.like(f"{PREFIX}%")))
            await db.execute(text("DELETE FROM app_setting WHERE key LIKE 'cli.default%'"))
            await db.commit()
    finally:
        await engine.dispose()


@pytest.fixture
def settings_clean(settings: Settings):  # type: ignore[no-untyped-def]
    run(_db_cleanup(settings))
    yield settings
    cleanup(settings)  # nodes and sites first: their credential links become orphans
    run(_db_cleanup(settings))


def test_admin_manages_cli_credentials_and_node_access(settings_clean: Settings) -> None:
    settings = settings_clean
    admin = make_user(settings, UserRole.ADMIN, tag="cliadm")
    viewer = make_user(settings, UserRole.VIEWER, tag="cliview")
    with client_for(settings, MODULES) as client:
        csrf = login(client, admin)
        # site + node through the inventory so the node page exists
        sites = client.get("/inventory/pops")
        r = client.post(
            "/inventory/pops",
            data={
                "name": f"{PREFIX}clisite",
                "nemonico": mnemo(f"{PREFIX}clisite"),
                "csrf_token": csrf_from(sites.text),
            },
        )
        assert r.status_code == 303
        r = client.post(
            "/m/cli/credentials",
            data={
                "name": f"{PREFIX}ops",
                "username": "ztlab",
                "password": SECRET,
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303, r.text
        page = client.get("/m/cli/credentials")
        assert f"{PREFIX}ops" in page.text
        assert SECRET not in page.text
        # defaults
        edit_link = re.search(r'href="/m/cli/credentials/(\d+)">Editar</a>', page.text)
        assert edit_link
        cred_id = int(edit_link[1])
        r = client.post(
            "/m/cli/defaults",
            data={
                "method": "ssh",
                "cred_1": str(cred_id),
                "port_ssh": "22",
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303
        # editing with an empty password keeps the secret
        r = client.post(
            "/m/cli/credentials",
            data={
                "id": str(cred_id),
                "name": f"{PREFIX}ops",
                "username": "ztlab2",
                "password": "",
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303

        # a bad credential is a clean error
        r = client.post(
            "/m/cli/credentials",
            data={"name": "", "username": "u", "password": "p", "csrf_token": csrf},
        )
        assert r.status_code == 400

        # the credential cannot be deleted while it is the default
        r = client.post(f"/m/cli/credentials/{cred_id}/delete", data={"csrf_token": csrf})
        assert r.status_code == 400
        assert "en uso" in r.text.lower()

        # viewers cannot even open the credentials page
        client.cookies.clear()
        login(client, viewer)
        assert client.get("/m/cli/credentials").status_code == 403

    async def audit_text() -> str:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = (
                    await db.execute(select(AuditLog).where(AuditLog.action.like("cli_%")))
                ).scalars()
                return " ".join(f"{r.summary} {r.before} {r.after}" for r in rows)
        finally:
            await engine.dispose()

    text_ = run(audit_text())
    assert SECRET not in text_


def test_node_access_inherits_and_is_editable(settings_clean: Settings) -> None:
    from ztnms.core import inventory as inv
    from ztnms.core.crypto import SecretBox
    from ztnms.modules.cli.access import CliNotConfiguredError, encrypt_secret, resolve_access

    settings = settings_clean
    admin = make_user(settings, UserRole.ADMIN, tag="cliacc")

    async def setup() -> tuple[int, int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await inv.save_site(db, site=None, name=f"{PREFIX}accsite")
                cred = CliCredential(
                    name=f"{PREFIX}acc",
                    username="ops",
                    secret_enc=encrypt_secret(SecretBox(settings.secret_key), SECRET, "en"),
                )
                db.add(cred)
                await db.flush()
                node = await inv.create_node(
                    db, mgmt_ip="172.31.10.201", site_id=site.id, role=inv.NodeRole.PE,
                    snmp_credential_id=None,
                )  # fmt: skip
                await db.commit()
                return node.id, cred.id
        finally:
            await engine.dispose()

    node_id, cred_id = run(setup())

    async def resolve() -> str:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                node = await db.get(Node, node_id)
                assert node is not None
                try:
                    a = await resolve_access(db, SecretBox(settings.secret_key), node)
                except CliNotConfiguredError as exc:
                    return f"error: {exc}"
                return f"{a.method}:{a.port}:{a.username}:{a.source}:{a.enable}"
        finally:
            await engine.dispose()

    assert run(resolve()).startswith("error:")  # nothing set anywhere
    with client_for(settings, MODULES) as client:
        csrf = login(client, admin)
        assert "Acceso CLI" in client.get(f"/m/cli/nodes/{node_id}").text
        r = client.post(
            f"/m/cli/nodes/{node_id}/access",
            data={
                "cli_method": "telnet",
                "cli_port": "2323",
                "cred_1": str(cred_id),
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303
        page = client.get(f"/m/cli/nodes/{node_id}")
        assert "Telnet: texto plano" in page.text
        assert SECRET not in page.text
        bad = client.post(
            f"/m/cli/nodes/{node_id}/access",
            data={"cli_method": "rsh", "csrf_token": csrf},
        )
        assert bad.status_code == 400
    assert run(resolve()) == "telnet:2323:ops:node:en"


async def _lab_node_ids(settings: Settings) -> dict[str, int]:
    from tests.integration import cli_lab

    engine = create_engine(settings, pool_size=1)
    try:
        fac = create_session_factory(engine)
        async with fac() as db:
            await cli_lab.clean(db)
        return await cli_lab.lab_nodes(fac, settings, method="telnet")
    finally:
        await engine.dispose()


async def _lab_clean(settings: Settings) -> None:
    from tests.integration import cli_lab

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await cli_lab.clean(db)
    finally:
        await engine.dispose()


def test_web_console_runs_only_menu_keys_and_audits_each_command(settings_clean: Settings) -> None:
    from tests.integration import cli_lab

    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="clirun")
    viewer = make_user(settings, UserRole.VIEWER, tag="cliro")
    node = ids["zt-atn-sim"]
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, operator)
            page = client.get(f"/m/cli/nodes/{node}")
            assert page.status_code == 200
            assert "display lldp neighbor" in page.text  # the menu offers the profile's commands
            assert "system-view" not in page.text
            ok = client.post(
                f"/m/cli/nodes/{node}/run", data={"key": "lldp_neighbors", "csrf_token": csrf}
            )
            assert ok.status_code == 200, ok.text
            assert "zt-xr-sim" in ok.text
            assert "terminal" in ok.text
            for bad in ("system-view", "display version | include x", "reboot", ""):
                r = client.post(f"/m/cli/nodes/{node}/run", data={"key": bad, "csrf_token": csrf})
                assert r.status_code == 400, bad
                assert "Rechazado" in r.text
            # a typed parameter must be an interface of THIS node (the lab node has none stored)
            r = client.post(
                f"/m/cli/nodes/{node}/run",
                data={
                    "key": "transceiver_interface",
                    "p_ifname": "GigabitEthernet0/0/1",
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 400
            # without the token nothing runs
            assert (
                client.post(f"/m/cli/nodes/{node}/run", data={"key": "version"}).status_code == 403
            )

            client.cookies.clear()
            csrf_v = login(client, viewer)
            denied = client.post(
                f"/m/cli/nodes/{node}/run", data={"key": "version", "csrf_token": csrf_v}
            )
            assert denied.status_code == 403
        assert cli_lab.forbidden_log() == ""

        async def audited() -> list[str]:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    rows = (
                        await db.execute(select(AuditLog).where(AuditLog.action == "cli.run"))
                    ).scalars()
                    return [f"{r.username}|{r.summary}" for r in rows]
            finally:
                await engine.dispose()

        entries = run(audited())
        assert any(
            e.startswith(f"{operator}|") and "display lldp neighbor -> ok" in e for e in entries
        ), entries
    finally:
        run(_lab_clean(settings))


def test_web_console_optics_commands_with_a_typed_interface(settings_clean: Settings) -> None:
    """E5: the optics commands are in the menu; the interface must be one of THIS node's."""
    from tests.integration import cli_lab
    from ztnms.core.models import NodeComponent

    settings = settings_clean
    ids = run(_lab_node_ids(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="clioptic")

    async def add_interfaces() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                for host, names in (
                    ("zt-atn-sim", ["GigabitEthernet0/0/1", "GigabitEthernet0/0/2"]),
                    ("zt-xe-sim", ["GigabitEthernet0/0/1"]),
                    ("zt-xr-sim", ["GigabitEthernet0/0/0/1"]),
                ):
                    for n in names:
                        db.add(
                            NodeComponent(
                                node_id=ids[host], kind="interface", key=n, snmp_index="1", attrs={}
                            )
                        )
                await db.commit()
        finally:
            await engine.dispose()

    run(add_interfaces())
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, operator)
            cases = (
                ("zt-atn-sim", "transceiver_interface", "GigabitEthernet0/0/2", "-22.40"),
                ("zt-xe-sim", "interface_transceiver", "GigabitEthernet0/0/1", "Rx Power: -8.4"),
                ("zt-xr-sim", "controllers_phy", "GigabitEthernet0/0/0/1", "Rx Power : -8.0"),
            )
            for host, key, interface, expect in cases:
                page = client.get(f"/m/cli/nodes/{ids[host]}")
                assert key in page.text, (host, key)  # in the menu
                r = client.post(
                    f"/m/cli/nodes/{ids[host]}/run",
                    data={"key": key, "p_ifname": interface, "csrf_token": csrf},
                )
                assert r.status_code == 200, (host, r.text[:300])
                assert expect in r.text, (host, r.text[:300])
            # the whole-device optics command needs no parameter
            r = client.post(
                f"/m/cli/nodes/{ids['zt-atn-sim']}/run",
                data={"key": "transceiver_verbose", "csrf_token": csrf},
            )
            assert r.status_code == 200
            assert "GigabitEthernet0/0/3 transceiver information" in r.text
            # an interface that is not in the node's inventory is refused before the network
            r = client.post(
                f"/m/cli/nodes/{ids['zt-atn-sim']}/run",
                data={
                    "key": "transceiver_interface",
                    "p_ifname": "GigabitEthernet0/0/3",
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 400
            assert "Rechazado" in r.text
            # a parameter on a command that declares none is ignored, never forwarded
            r = client.post(
                f"/m/cli/nodes/{ids['zt-atn-sim']}/run",
                data={
                    "key": "version",
                    "p_ifname": "GigabitEthernet0/0/1; reload",
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 200
        assert cli_lab.forbidden_log() == ""
    finally:
        run(_lab_clean(settings))


def test_console_servers_and_the_line_of_a_node_through_the_web(settings_clean: Settings) -> None:
    """SAFE console (ADR-094): register a server, give a node a line, and the errors are clean."""
    settings = settings_clean
    admin = make_user(settings, UserRole.ADMIN, tag="conadm")
    viewer = make_user(settings, UserRole.VIEWER, tag="conview")
    name = f"{PREFIX}safe-1"
    with client_for(settings, MODULES) as client:
        csrf = login(client, admin)
        r = client.post(
            "/inventory/pops",
            data={
                "name": f"{PREFIX}consite",
                "nemonico": mnemo(f"{PREFIX}consite"),
                "csrf_token": csrf_from(client.get("/inventory/pops").text),
            },
        )
        assert r.status_code == 303
        # a server by SSH needs its credential; a bad address is a clean error
        r = client.post(
            "/m/cli/consoles",
            data={"name": name, "host": "10.1.1.1", "method": "ssh", "csrf_token": csrf},
        )
        assert r.status_code == 400
        assert "credencial" in r.text
        r = client.post(
            "/m/cli/consoles",
            data={"name": name, "host": "bad host!", "method": "telnet", "csrf_token": csrf},
        )
        assert r.status_code == 400
        assert "dirección" in r.text.lower()
        r = client.post(
            "/m/cli/consoles",
            data={"name": name, "host": "198.18.0.9", "method": "telnet", "csrf_token": csrf},
        )
        assert r.status_code == 303, r.text
        page = client.get("/m/cli/consoles")
        assert name in page.text
        assert "198.18.0.9" in page.text
        assert "texto plano" in page.text
        server_id = int(re.search(r"/m/cli/consoles/(\d+)/delete", page.text)[1])  # type: ignore[index]

        async def node_id() -> int:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    from ztnms.core import inventory as inv
                    from ztnms.core.models import Site

                    site = (
                        await db.execute(select(Site).where(Site.name == f"{PREFIX}consite"))
                    ).scalar_one()
                    node = await inv.create_node(
                        db, mgmt_ip="198.18.78.1", site_id=site.id, role=inv.NodeRole.PE
                    )
                    await db.commit()
                    return node.id
            finally:
                await engine.dispose()

        nid = run(node_id())
        node_page = client.get(f"/m/cli/nodes/{nid}")
        assert "Consola SAFE" in node_page.text
        assert "Sin línea asignada" in node_page.text
        for form, needle in (
            ({"console_server_id": str(server_id), "console_port": ""}, "puerto"),
            ({"console_server_id": str(server_id), "console_port": "70000"}, "entre 1 y 65535"),
            ({"console_server_id": "", "console_port": "7001"}, "Elija el servidor"),
        ):
            r = client.post(f"/m/cli/nodes/{nid}/console", data={**form, "csrf_token": csrf})
            assert r.status_code == 400
            assert needle in r.text, (form, r.text[:300])
        r = client.post(
            f"/m/cli/nodes/{nid}/console",
            data={"console_server_id": str(server_id), "console_port": "7001", "csrf_token": csrf},
        )
        assert r.status_code == 303, r.text
        shown = client.get(f"/m/cli/nodes/{nid}")
        assert "Línea <strong>7001</strong>" in shown.text
        assert name in shown.text
        # a server with lines cannot be deleted
        r = client.post(f"/m/cli/consoles/{server_id}/delete", data={"csrf_token": csrf})
        assert r.status_code == 400
        assert "cuelgan" in r.text
        # clearing the line frees it
        r = client.post(
            f"/m/cli/nodes/{nid}/console",
            data={"console_server_id": "", "console_port": "", "csrf_token": csrf},
        )
        assert r.status_code == 303
        r = client.post(f"/m/cli/consoles/{server_id}/delete", data={"csrf_token": csrf})
        assert r.status_code == 303
        # viewers cannot manage servers
        client.cookies.clear()
        login(client, viewer)
        assert client.get("/m/cli/consoles").status_code == 403

    async def audit_text() -> str:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                rows = await db.execute(
                    select(AuditLog.action).where(
                        AuditLog.action.in_(["console_server.save", "node.console_line"])
                    )
                )
                return " ".join(rows.scalars())
        finally:
            await engine.dispose()

    assert "console_server.save" in run(audit_text())
    assert "node.console_line" in run(audit_text())


def test_the_node_page_shows_and_edits_its_safe_line_and_the_alarm_shows_its_diagnosis(
    settings_clean: Settings,
) -> None:
    """Stage 1 (ADR-095): the ficha has the management IP and the console line in one place."""
    from datetime import UTC, datetime

    from ztnms.core import console as console_inv
    from ztnms.core import inventory as inv
    from ztnms.core.models import Alert, ConsoleServer, NodeDiagnosis

    settings = settings_clean
    admin = make_user(settings, UserRole.ADMIN, tag="fichaadm")

    async def seed() -> tuple[int, int, int]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await inv.save_site(db, site=None, name=f"{PREFIX}ficha")
                node = await inv.create_node(
                    db, mgmt_ip="198.18.79.1", site_id=site.id, role=inv.NodeRole.PE
                )
                node.sys_name = "C1-24-XXX"
                a = await console_inv.save_server(
                    db,
                    server=None,
                    name=f"{PREFIX}srv-a",
                    host="198.18.79.50",
                    method="telnet",
                    credential_id=None,
                )
                b = await console_inv.save_server(
                    db,
                    server=None,
                    name=f"{PREFIX}srv-b",
                    host="198.18.79.51",
                    method="telnet",
                    credential_id=None,
                )
                alert = Alert(
                    dedup_key=f"node:{node.id}:status", source="rule", severity="critical", state="active",
                    title=f"Nodo sin respuesta — {PREFIX}ficha", node_id=node.id, detail={},
                )  # fmt: skip
                db.add(alert)
                await db.flush()
                db.add(
                    NodeDiagnosis(
                        node_id=node.id,
                        alert_id=alert.id,
                        origin="alarm",
                        goal="full",
                        trigger="snmp",
                        trigger_detail="SNMP sin respuesta en consultas consecutivas",
                        status="done",
                        finished_at=datetime.now(UTC),
                        attempts=[
                            {
                                "route": "icmp",
                                "outcome": "timeout",
                                "detail": "sin respuesta al ping en 2 s",
                                "at": "2026-12-02T04:00:00+00:00",
                                "seconds": 2.0,
                                "via": "",
                            },
                            {
                                "route": "safe",
                                "outcome": "ok",
                                "detail": "la línea respondió",
                                "at": "2026-12-02T04:00:05+00:00",
                                "seconds": 3.0,
                                "via": "consola SAFE «x» · línea 2001 (ssh)",
                            },
                        ],
                        checks={},
                        reached_by="safe",
                        node_state="operational",
                        conclusion="2026-12-02 04:00:08 UTC · C1-24-XXX respondió por consola SAFE.",
                    )
                )
                await db.commit()
                return node.id, a.id, b.id
        finally:
            await engine.dispose()

    nid, srv_a, srv_b = run(seed())
    with client_for(settings, MODULES) as client:
        csrf = login(client, admin)
        page = client.get(f"/inventory/nodes/{nid}")
        assert "Gestión y consola SAFE" in page.text
        assert "198.18.79.1" in page.text
        assert "sin línea asignada" in page.text
        r = client.post(
            f"/m/cli/nodes/{nid}/console",
            data={
                "console_server_id": str(srv_a),
                "console_port": "2001",
                "next": "inventory",
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303
        assert r.headers["location"].startswith(f"/inventory/nodes/{nid}")
        shown = client.get(f"/inventory/nodes/{nid}").text
        assert "198.18.79.50:2001" in shown
        assert "protocolo <strong>telnet</strong>" in shown
        assert "aún no consta una verificación" in shown
        # another node may use the same server on another port; the same line is refused, back on the ficha
        r = client.post(
            f"/m/cli/nodes/{nid}/console",
            data={
                "console_server_id": str(srv_b),
                "console_port": "70000",
                "next": "inventory",
                "csrf_token": csrf,
            },
        )
        assert r.status_code == 303
        assert "console_error=" in r.headers["location"]

        # the alarm carries its diagnosis
        async def alert_id() -> int:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    return int(
                        (
                            await db.execute(select(Alert.id).where(Alert.node_id == nid))
                        ).scalar_one()
                    )
            finally:
                await engine.dispose()

        alert_page = client.get(f"/m/alerting/alert/{run(alert_id())}")
        assert "Diagnóstico automático" in alert_page.text
        assert "respondió por consola SAFE" in alert_page.text
        assert "origen de la alarma" in alert_page.text
        assert "<strong>SNMP</strong>" in alert_page.text
        assert "identity" not in alert_page.text
        assert "No cierra esta alarma" in alert_page.text

    async def drop() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                await db.execute(delete(Alert).where(Alert.title.like(f"%{PREFIX}ficha")))
                await db.execute(
                    text(
                        "UPDATE node SET console_server_id = NULL, console_port = NULL "
                        "WHERE console_server_id IN (SELECT id FROM console_server WHERE name LIKE 'tw_srv-%')"
                    )
                )
                await db.execute(
                    delete(ConsoleServer).where(ConsoleServer.name.like(f"{PREFIX}srv-%"))
                )
                await db.commit()
        finally:
            await engine.dispose()

    run(drop())
