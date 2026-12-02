"""The expected console name and the missing SAFE credential on the node's page (ADR-099)."""

from sqlalchemy import delete, select

from tests.integration.webtools import client_for, csrf_from, login, make_user, run
from ztnms.core import console as console_inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, ConsoleServer, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODS = load_modules(["about", "snmp", "discovery", "cli"])
TAG = "tw-consolename"


def test_only_an_administrator_sets_the_expected_name_and_it_is_audited(settings: Settings) -> None:
    async def make() -> int:
        eng = create_engine(settings, pool_size=1)
        async with create_session_factory(eng)() as db:
            site = Site(name=TAG, nemonico="TWCONSNAME")
            server = ConsoleServer(name=TAG, host="198.18.0.9", method="telnet")
            db.add_all([site, server])
            await db.flush()
            node = Node(
                mgmt_ip="198.18.78.1", site_id=site.id, role="access", sys_name="device.example.net"
            )
            db.add(node)
            await db.flush()
            await console_inv.assign(db, node, server.id, 2001)
            await db.commit()
            found = node.id
        await eng.dispose()
        return found

    async def read(nid: int) -> tuple[str | None, list[dict[str, object]]]:
        eng = create_engine(settings, pool_size=1)
        async with create_session_factory(eng)() as db:
            node = await db.get(Node, nid)
            assert node is not None
            entries = (
                (
                    await db.execute(
                        select(AuditLog).where(
                            AuditLog.action == "node.console_expected_name",
                            AuditLog.object_id == str(nid),
                        )
                    )
                )
                .scalars()
                .all()
            )
            out = (
                node.console_expected_name,
                [{"before": e.before, "after": e.after, "who": e.username} for e in entries],
            )
        await eng.dispose()
        return out

    async def wipe() -> None:
        eng = create_engine(settings, pool_size=1)
        async with create_session_factory(eng)() as db:
            await db.execute(delete(Node).where(Node.mgmt_ip == "198.18.78.1"))
            await db.execute(delete(ConsoleServer).where(ConsoleServer.name == TAG))
            await db.execute(delete(Site).where(Site.name == TAG))
            await db.commit()
        await eng.dispose()

    run(wipe())
    nid = run(make())
    try:
        for role, allowed in ((UserRole.OPERATOR, False), (UserRole.ADMIN, True)):
            user = make_user(settings, role, tag="consname")
            with client_for(settings, MODS) as client:
                login(client, user)
                for url in (f"/inventory/nodes/{nid}", f"/m/cli/nodes/{nid}"):
                    page = client.get(url)
                    assert page.status_code == 200
                    assert "Falta asignar credencial SAFE" in page.text, url
                    assert "device.example.net" in page.text
                    assert ('name="console_expected_name"' in page.text) is allowed, (role, url)
                token = csrf_from(client.get(f"/inventory/nodes/{nid}").text)
                answer = client.post(
                    f"/m/cli/nodes/{nid}/console-name",
                    data={
                        "csrf_token": token,
                        "next": "inventory",
                        "console_expected_name": "device",
                    },
                )
                assert answer.status_code == (303 if allowed else 403)
                name, entries = run(read(nid))
                assert name == ("device" if allowed else None)
                assert bool(entries) is allowed
                if allowed:
                    assert entries[0]["after"] == {"console_expected_name": "device"}
                    assert entries[0]["who"] == user
    finally:
        run(wipe())
