"""Node detail: edit the name inline (HTMX). Synthetic IPs only (198.18.85.0/24)."""

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, csrf_from, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name.like("tne-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tne-%")))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tne-a")
            node = await inv.create_node(
                db,
                mgmt_ip="198.18.85.1",
                site_id=site.id,
                role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )
            node.sys_name = "sysname-edit"
            await db.commit()
            return node.id
    finally:
        await engine.dispose()


async def _read(settings: Settings, node_id: int) -> tuple[str | None, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            n = len(
                (
                    await db.execute(
                        select(AuditLog).where(
                            AuditLog.action == "node.rename", AuditLog.object_id == str(node_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
            return node.display_name, n
    finally:
        await engine.dispose()


def test_inline_rename(settings: Settings) -> None:
    run(_wipe(settings))
    node_id = run(_seed(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="neop")
    viewer = make_user(settings, UserRole.VIEWER, tag="nevw")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, operator)
            page = c.get(f"/inventory/nodes/{node_id}")
            assert 'id="node-name"' in page.text
            assert "sysname-edit" in page.text
            assert f'hx-get="/inventory/nodes/{node_id}/name/edit"' in page.text  # the edit button
            edit = c.get(f"/inventory/nodes/{node_id}/name/edit", headers={"HX-Request": "true"})
            assert edit.status_code == 200
            assert 'name="display_name"' in edit.text
            assert "<html" not in edit.text
            hx = {"HX-Request": "true"}
            saved = c.post(
                f"/inventory/nodes/{node_id}/name",
                data={"csrf_token": csrf_from(page.text), "display_name": "  Mi nodo  "},
                headers=hx,
            )
            assert saved.status_code == 200
            assert "Mi nodo" in saved.text  # the fragment shows the new name, no page reload
            assert "<html" not in saved.text
            assert run(_read(settings, node_id)) == ("Mi nodo", 1)
            assert "<h1" in c.get(f"/inventory/nodes/{node_id}").text
            assert "Mi nodo" in c.get(f"/inventory/nodes/{node_id}").text
            # empty = back to the discovered sysName
            cleared = c.post(
                f"/inventory/nodes/{node_id}/name",
                data={"csrf_token": token, "display_name": "   "},
                headers=hx,
            )
            assert "sysname-edit" in cleared.text
            assert "Mi nodo" not in cleared.text
            assert run(_read(settings, node_id)) == (None, 2)
            # too long, wrong CSRF, unknown node, no JavaScript (plain redirect)
            long_ = c.post(
                f"/inventory/nodes/{node_id}/name",
                data={"csrf_token": token, "display_name": "x" * 300},
                headers=hx,
            )
            assert "Máximo 255" in long_.text
            assert (
                c.post(
                    f"/inventory/nodes/{node_id}/name",
                    data={"csrf_token": "bad", "display_name": "x"},
                ).status_code
                == 403
            )
            assert (
                c.post("/inventory/nodes/99999999/name", data={"csrf_token": token}).status_code
                == 404
            )
            plain = c.post(
                f"/inventory/nodes/{node_id}/name",
                data={"csrf_token": token, "display_name": "Sin JS"},
            )
            assert plain.status_code == 303
            assert run(_read(settings, node_id))[0] == "Sin JS"
            # a viewer sees the name but has no edit button and cannot change it
            c.cookies.clear()
            tv = login(c, viewer)
            vp = c.get(f"/inventory/nodes/{node_id}")
            assert "Sin JS" in vp.text
            assert "/name/edit" not in vp.text
            assert c.get(f"/inventory/nodes/{node_id}/name/edit").status_code == 403
            assert (
                c.post(
                    f"/inventory/nodes/{node_id}/name",
                    data={"csrf_token": tv, "display_name": "no"},
                ).status_code
                == 403
            )
    finally:
        cleanup(settings)
        run(_wipe(settings))
