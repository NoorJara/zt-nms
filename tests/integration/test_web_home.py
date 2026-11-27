"""M5/E1: the home panel: counters that filter the inventory, server data, events, 30 s refresh."""

import re

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Event, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


def _setup(settings: Settings) -> None:
    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                site = await inv.save_site(db, site=None, name="tw_home")
                for ip, st in (
                    ("172.31.10.241", "up"),
                    ("172.31.10.242", "down"),
                    ("172.31.10.243", "down"),
                ):
                    n = await inv.create_node(
                        db,
                        mgmt_ip=ip,
                        site_id=site.id,
                        role=inv.NodeRole.PE,
                        snmp_credential_id=None,
                    )
                    n.mon_status = st
                    n.sys_name = f"home-{st}-{ip[-1]}"
                await db.commit()
        finally:
            await engine.dispose()

    run(go())


def _drop_events(settings: Settings) -> None:
    async def go() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                ids = select(Node.id).where(
                    Node.site_id.in_(select(Site.id).where(Site.name == "tw_home"))
                )
                await db.execute(delete(Event).where(Event.node_id.in_(ids)))
                await db.commit()
        finally:
            await engine.dispose()

    run(go())


def test_home_panel_counters_filter_server_and_events(settings: Settings) -> None:
    _setup(settings)
    user = make_user(settings, UserRole.VIEWER, tag="home")
    try:
        with client_for(settings, MODULES) as client:
            login(client, user)
            page = client.get("/")
            assert page.status_code == 200
            assert ">Ver topología</a>" not in page.text  # module inactive
            assert "Secciones de Inicio" not in page.text
            assert "Módulos activos" not in page.text
            sections = (
                "Disponibilidad de nodos",
                "Sitios afectados",
                "Alertas activas",
                "> Interfaces</h2>",
                "> Poller</h2>",
                "Servidor zt-nms",
                'id="resumen-asistente"',
                'id="home-head"',
                "Actividad reciente",
            )
            positions = [page.text.index(section) for section in sections]
            assert positions == sorted(positions)
            assert 'hx-trigger="every 30s"' in page.text  # refreshes by itself
            assert "/inventory/nodes?status=down" in page.text  # clickable counters
            assert "Servidor zt-nms" in page.text
            assert "sin datos" in page.text  # errors / degraded optics: no poller yet, no invention
            activity = client.get("/", params={"ver": "actividad"}).text
            assert "Alta de nodo" in activity  # the node-added events, named by their type

            panel = client.get("/ui/home/panels")
            assert panel.status_code == 200
            assert "<html" not in panel.text  # a fragment, not a page
            down = re.search(r'status=down"><span class="tile-n">(\d+)<', panel.text)
            assert down is not None
            assert int(down.group(1)) >= 2

            filtered = client.get("/inventory/nodes", params={"status": "down"})
            assert "172.31.10.242" in filtered.text
            assert "172.31.10.243" in filtered.text
            assert "172.31.10.241" not in filtered.text
            bad = client.get("/inventory/nodes", params={"status": "nonsense"})
            assert bad.status_code == 200
            assert "172.31.10.241" in bad.text  # an unknown value is ignored, not an error
    finally:
        _drop_events(settings)
        cleanup(settings)


def test_home_distinguishes_idle_poller_from_missing_telemetry(settings: Settings) -> None:
    from datetime import UTC, datetime, timedelta

    from ztnms.core import dashboard
    from ztnms.core.models import AppSetting

    async def verify() -> None:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                now = datetime.now(UTC)
                report = AppSetting(
                    key="poller.load.home-test",
                    value={"snmp_active": 0, "cli_active": 0, "snmp_waiting": 0, "cli_waiting": 0},
                    updated_at=now,
                )
                db.add(report)
                await db.flush()
                fresh = await dashboard.poller_health(db)
                assert fresh is not None
                assert fresh["reporting"]
                assert fresh["jobs"] == 0
                report.updated_at = now - timedelta(minutes=6)
                await db.flush()
                stale = await dashboard.poller_health(db)
                assert stale is None or not stale["reporting"]
        finally:
            await engine.dispose()

    run(verify())
