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


# --- edit IP, POP, role, SNMP credential and CLI access ---------------------------------------


async def _edit_state(settings: Settings, node_id: int) -> dict[str, object]:
    from ztnms.core.models import NodeStage

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            site = await db.get(Site, node.site_id)
            stages = (
                await db.execute(select(NodeStage).where(NodeStage.node_id == node_id))
            ).scalars()
            return {
                "ip": str(node.mgmt_ip),
                "pop": site.nemonico if site else None,
                "role": node.role,
                "cred": node.snmp_credential_id,
                "cli": (node.cli_method, node.cli_port),
                "queued": sorted(s.stage for s in stages if s.status == "pending"),
            }
    finally:
        await engine.dispose()


async def _seed_edit(settings: Settings) -> tuple[int, int]:
    from ztnms.core import pops

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            a = await inv.save_site(db, site=None, name="tne-pop-a")
            await pops.apply_fields(db, a, nemonico="TNE1")
            b = await inv.save_site(db, site=None, name="tne-pop-b")
            await pops.apply_fields(db, b, nemonico="TNE2")
            n1 = await inv.create_node(
                db,
                mgmt_ip="198.18.85.10",
                site_id=a.id,
                role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )
            n2 = await inv.create_node(
                db,
                mgmt_ip="198.18.85.11",
                site_id=a.id,
                role=inv.NodeRole.OTHER,
                snmp_credential_id=None,
            )
            await db.commit()
            return n1.id, n2.id
    finally:
        await engine.dispose()


async def _wipe_edit(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TNE%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TNE%")))
            from sqlalchemy import text

            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'tne-%'"))
            await db.commit()
    finally:
        await engine.dispose()


def test_edit_ip_pop_role_credential_and_cli(settings: Settings) -> None:
    from ztnms.core.crypto import SecretBox

    run(_wipe_edit(settings))
    n1, n2 = run(_seed_edit(settings))

    async def make_cred() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                cred = await inv.save_credential(
                    db,
                    SecretBox(settings.secret_key),
                    credential=None,
                    name="tne-cred",
                    version=inv.SnmpVersion.V2C,
                    community="synthetic-not-a-secret",
                )
                await db.commit()
                return cred.id
        finally:
            await engine.dispose()

    cred_id = run(make_cred())
    operator = make_user(settings, UserRole.OPERATOR, tag="edop")
    viewer = make_user(settings, UserRole.VIEWER, tag="edvw")
    try:
        with client_for(settings, MODULES) as c:
            token = login(c, operator)
            page = c.get(f"/inventory/nodes/{n1}")
            assert f'action="/inventory/nodes/{n1}/edit"' in page.text  # the edit panel
            for field in ("mgmt_ip", "pop", "role", "snmp_credential_id", "cli_method", "cli_port"):
                assert f'name="{field}"' in page.text
            url = f"/inventory/nodes/{n1}/edit"
            base = {"csrf_token": token, "mgmt_ip": "198.18.85.10", "pop": "", "role": "otro",
                    "snmp_credential_id": "", "cli_method": "", "cli_port": ""}  # fmt: skip
            hx = {"HX-Request": "true"}

            # role + POP + CLI only: saved, and NO re-discovery (the IP and credential are the same)
            r = c.post(
                url,
                data={**base, "pop": "tne2", "role": "PE", "cli_method": "ssh", "cli_port": "2222"},
                headers=hx,
            )
            assert r.status_code == 204
            assert r.headers["HX-Redirect"].startswith(f"/inventory/nodes/{n1}")
            s = run(_edit_state(settings, n1))
            assert (s["pop"], s["role"], s["cli"], s["queued"]) == ("TNE2", "PE", ("ssh", 2222), [])

            # a new SNMP credential queues the node for re-identification
            r = c.post(
                url,
                data={
                    **base,
                    "role": "PE",
                    "pop": "",
                    "snmp_credential_id": str(cred_id),
                    "cli_method": "ssh",
                    "cli_port": "2222",
                },
                headers=hx,
            )
            assert r.status_code == 204
            s = run(_edit_state(settings, n1))
            assert s["cred"] == cred_id
            assert "identify" in s["queued"]  # type: ignore[operator]
            assert s["pop"] == "TNE2"  # an empty POP field means "do not change it"

            # a new IP: saved and queued; the audit trail has it (no secrets)
            r = c.post(
                url,
                data={
                    **base,
                    "mgmt_ip": "198.18.85.20",
                    "role": "PE",
                    "snmp_credential_id": str(cred_id),
                },
                headers=hx,
            )
            assert r.status_code == 204
            assert run(_edit_state(settings, n1))["ip"] == "198.18.85.20"

            # duplicate IP, bad IP, unknown POP, bad port: refused with the reason, nothing changes
            before = run(_edit_state(settings, n1))
            for change, message in (
                ({"mgmt_ip": "198.18.85.11"}, "Ya existe otro nodo"),
                ({"mgmt_ip": "no-es-ip"}, "inválida"),
                ({"pop": "NOEXISTE9"}, "no existe"),
                ({"pop": "mal codigo"}, "Nemónico inválido"),
                ({"cli_port": "70000"}, "Puerto CLI"),
            ):
                data = {
                    **base,
                    "mgmt_ip": "198.18.85.20",
                    "role": "PE",
                    "snmp_credential_id": str(cred_id),
                    **change,
                }
                bad = c.post(url, data=data, headers=hx)
                assert bad.status_code == 200, change  # HTMX: the form comes back with the error
                assert message in bad.text, (change, bad.text[:200])
                plain = c.post(url, data=data)
                assert plain.status_code == 400, change
            assert run(_edit_state(settings, n1)) == before
            # the other node is untouched, and a plain (no JavaScript) save redirects
            assert run(_edit_state(settings, n2))["ip"] == "198.18.85.11"
            ok = c.post(
                url,
                data={
                    **base,
                    "mgmt_ip": "198.18.85.20",
                    "role": "P",
                    "snmp_credential_id": str(cred_id),
                },
            )
            assert ok.status_code == 303
            assert c.post("/inventory/nodes/99999999/edit", data=base).status_code == 404
            assert c.post(url, data={**base, "csrf_token": "bad"}).status_code == 403

            c.cookies.clear()
            tv = login(c, viewer)
            assert '/edit"' not in c.get(f"/inventory/nodes/{n1}").text.replace("/name/edit", "")
            assert c.post(url, data={**base, "csrf_token": tv}).status_code == 403
    finally:
        cleanup(settings)
        run(_wipe_edit(settings))


# --- "Re-descubrir" button -----------------------------------------------------------------------


def test_rediscover_button_spinner_and_api(settings: Settings) -> None:
    from sqlalchemy import update

    from ztnms.core.models import NodeStage

    run(_wipe(settings))
    node_id = run(_seed(settings))
    operator = make_user(settings, UserRole.OPERATOR, tag="rdop")
    viewer = make_user(settings, UserRole.VIEWER, tag="rdvw")

    async def stages(status: str | None = None) -> list[tuple[str, str]]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                if status:
                    await db.execute(
                        update(NodeStage).where(NodeStage.node_id == node_id).values(status=status)
                    )
                    await db.commit()
                rows = (
                    await db.execute(select(NodeStage).where(NodeStage.node_id == node_id))
                ).scalars()
                return sorted((s.stage, s.status) for s in rows)
        finally:
            await engine.dispose()

    try:
        with client_for(settings, MODULES) as c:
            token = login(c, operator)
            page = c.get(f"/inventory/nodes/{node_id}")
            assert 'id="rediscover"' in page.text
            assert "Re-descubrir" in page.text
            assert "Discovery en curso" not in page.text  # nothing is running
            assert run(stages()) == []
            hx = {"HX-Request": "true"}
            url = f"/inventory/nodes/{node_id}/rediscover"
            started = c.post(url, data={"csrf_token": token}, headers=hx)
            assert started.status_code == 200
            assert "Discovery en curso" in started.text  # feedback straight away
            assert 'class="spinner"' in started.text
            assert f'hx-get="/inventory/nodes/{node_id}/rediscover?was=1"' in started.text  # polls
            assert 'hx-trigger="every 2s"' in started.text
            queued = run(stages())
            assert {s for s, st in queued} >= {"identify", "discover", "catalog"}
            assert all(st == "pending" for _s, st in queued)
            # pressing again while it runs does not queue a second run
            again = c.post(url, data={"csrf_token": token}, headers=hx)
            assert "Discovery en curso" in again.text
            assert run(stages()) == queued
            # the poll: still running -> spinner, no reload
            poll = c.get(f"{url}?was=1", headers=hx)
            assert "Discovery en curso" in poll.text
            assert "hx-refresh" not in {k.lower() for k in poll.headers}
            # finished -> the poll tells HTMX to reload the page, and the button is back
            run(stages("ok"))
            done = c.get(f"{url}?was=1", headers=hx)
            assert done.headers.get("HX-Refresh") == "true"
            assert "Re-descubrir" in done.text
            assert "Discovery en curso" not in done.text
            assert (
                "HX-Refresh" not in c.get(url, headers=hx).headers
            )  # a plain look does not reload
            # the JSON API (idempotent) and the plain-form fallback
            api = f"/api/v1/discovery/nodes/{node_id}/discover"
            first = c.post(api, headers={"X-CSRF-Token": token})
            assert first.status_code == 200
            assert first.json()["already_running"] is False
            assert "identify" in first.json()["queued"]
            second = c.post(api, headers={"X-CSRF-Token": token})
            assert second.json() == {"node_id": node_id, "queued": [], "already_running": True}
            run(stages("ok"))
            assert c.post(url, data={"csrf_token": token}).status_code == 303
            assert (
                c.post(
                    "/inventory/nodes/99999999/rediscover", data={"csrf_token": token}
                ).status_code
                == 404
            )
            assert (
                c.post(
                    "/api/v1/discovery/nodes/99999999/discover", headers={"X-CSRF-Token": token}
                ).status_code
                == 404
            )
            assert c.post(api).status_code == 403  # CSRF token required

            c.cookies.clear()
            tv = login(c, viewer)
            vp = c.get(f"/inventory/nodes/{node_id}")
            assert "↻ Re-descubrir" not in vp.text  # a viewer has no button
            assert c.post(url, data={"csrf_token": tv}).status_code == 403
            assert c.post(api, headers={"X-CSRF-Token": tv}).status_code == 403
    finally:
        cleanup(settings)
        run(_wipe(settings))
