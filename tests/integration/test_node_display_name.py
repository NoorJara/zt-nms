"""Add-node form: the optional "Nombre" becomes the node's display_name and wins in the UI over
the sysName that discovery stores (kept as always). Synthetic IPs only (198.18.84.0/24)."""

from sqlalchemy import delete, select, text

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "cli", "topology", "validators"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico == "TNM1")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TNM1"))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'v2c-198.18.84.%'"))
            await db.commit()
    finally:
        await engine.dispose()


async def _node(settings: Settings, ip: str) -> Node:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (await db.execute(select(Node).where(Node.mgmt_ip == ip))).scalar_one()
    finally:
        await engine.dispose()


async def _discovered(settings: Settings, ip: str, sys_name: str) -> None:
    """What the identify stage does: it stores the device's own sysName."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (await db.execute(select(Node).where(Node.mgmt_ip == ip))).scalar_one()
            node.sys_name = sys_name
            await db.commit()
    finally:
        await engine.dispose()


def test_display_name_from_the_form_wins_over_sysname(settings: Settings) -> None:
    run(_wipe(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="dnop")
    try:
        with client_for(settings, MODULES) as c:
            login(c, operator)
            form = c.get("/m/discovery/nodes/new")
            assert 'name="display_name"' in form.text
            # the essentials (IP, POP) come first; the name is in «Avanzado», after them
            assert form.text.index('name="mgmt_ip"') < form.text.index('name="pop"')
            assert form.text.index('name="pop"') < form.text.index('name="display_name"')
            advanced = form.text[form.text.index('<details class="advanced"') :]
            assert 'name="display_name"' in advanced.split("</details>")[0]
            token = csrf_from(form.text)
            base = {"csrf_token": token, "pop": "TNM1", "create_pop": "1", "role": "PE",
                    "community": "synthetic-not-a-secret"}  # fmt: skip
            named = c.post(
                "/m/discovery/nodes/new",
                data={**base, "mgmt_ip": "198.18.84.10", "display_name": "  Mi router de prueba  "},
            )
            assert named.status_code == 303, named.text
            plain = c.post(
                "/m/discovery/nodes/new",
                data={**base, "mgmt_ip": "198.18.84.11", "display_name": ""},
            )
            assert plain.status_code == 303, plain.text

            a = run(_node(settings, "198.18.84.10"))
            b = run(_node(settings, "198.18.84.11"))
            assert a.display_name == "Mi router de prueba"  # trimmed
            assert b.display_name is None  # empty stays empty: discovery's sysName will be used
            assert (a.label, b.label) == ("Mi router de prueba", "198.18.84.11")

            # discovery stores the device's sysName; the operator's name keeps the priority
            run(_discovered(settings, "198.18.84.10", "sysname-a"))
            run(_discovered(settings, "198.18.84.11", "sysname-b"))
            a = run(_node(settings, "198.18.84.10"))
            b = run(_node(settings, "198.18.84.11"))
            assert (a.sys_name, a.label) == ("sysname-a", "Mi router de prueba")
            assert (b.sys_name, b.label) == ("sysname-b", "sysname-b")

            page = c.get(f"/inventory/nodes/{a.id}")
            assert '<span id="node-label">Mi router de prueba</span>' in page.text
            assert (
                '<span id="node-label">sysname-b</span>' in c.get(f"/inventory/nodes/{b.id}").text
            )
            listing = c.get("/inventory/nodes", params={"pop": "TNM1"})
            assert "Mi router de prueba" in listing.text
            assert "sysname-a" in listing.text  # the discovered name is still visible, smaller
            assert "sysname-b" in listing.text
            # the validator finds the node by the name the operator gave it
            found = c.get("/m/validators/result", params={"q": "mi router de prueba"})
            assert found.status_code == 200
            assert "NODO Mi router de prueba" in found.text
            # the topology and the data pages use the same label
            assert "Datos de Mi router de prueba" in c.get(f"/inventory/nodes/{a.id}/data").text
    finally:
        cleanup(settings)
        run(_wipe(settings))
