"""Node detail: current CPU / RAM / uptime / temperature from the poller's last readings."""

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "tns-site")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "tns-site"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> dict[str, int]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tns-site")
            ids = {}
            for tag, ip in (
                ("full", "198.18.83.1"),
                ("bare", "198.18.83.2"),
                ("stale", "198.18.83.3"),
                ("pool", "198.18.83.4"),
            ):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                ids[tag] = node.id
            await db.flush()
            now = datetime.now(UTC)

            async def poll(
                tag: str,
                metric: str,
                instance: str,
                value: float,
                age_min: int = 0,
                thresholds: dict | None = None,
                enabled: bool = True,
                v0: float | None = None,
            ):  # type: ignore[no-untyped-def,type-arg]
                item = CatalogItem(
                    node_id=ids[tag],
                    category="base",
                    metric_key=metric,
                    instance=instance,
                    oid="1.3",
                    value_type="gauge",
                    suggested_interval_s=60,
                    attrs={
                        **({"thresholds": thresholds} if thresholds else {}),
                        **({"value_at_discovery": v0} if v0 is not None else {}),
                    },
                )
                db.add(item)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=60,
                        origin="manual",
                        enabled=enabled,
                        last_value=value,
                        last_at=now - timedelta(minutes=age_min),
                    )
                )

            await poll("full", "cpu.usage", "board 1", 58)
            await poll("full", "cpu.usage", "board 2", 90)  # the worst board is shown (warn)
            await poll("full", "mem.usage", "frame", 99)  # critical
            await poll("full", "sys.uptime", "system", 3600 * 50)
            await poll(
                "full",
                "sensor.temperature",
                "slot 3",
                55,
                thresholds={"warn_high": 50, "alarm_high": 60},
            )
            await poll(
                "full",
                "sensor.temperature",
                "slot 4",
                40,
                thresholds={"warn_high": 50, "alarm_high": 60},
            )
            await poll(
                "pool", "mem.used", "Physical memory", 1843200, thresholds={"size": 4096000}
            )  # 45 %
            await poll(
                "pool",
                "mem.used",
                "Processor",
                1610612736,
                thresholds={"free": 536870912},
                v0=1610612736,
            )  # 75 % of used + free
            await poll("pool", "cpu.usage", "cpu 1", 12)
            await poll("stale", "cpu.usage", "board", 10, age_min=60)  # an old reading is not "now"
            await poll("stale", "mem.usage", "frame", 10, enabled=False)  # not monitored
            await db.commit()
            return ids
    finally:
        await engine.dispose()


def _tiles(html: str) -> dict[str, tuple[str, str]]:
    """label -> (state, text) of the status tiles."""
    return {
        m.group(3): (m.group(1), m.group(2))
        for m in re.finditer(
            r'<span class="tile tile-(\w+)"[^>]*>\s*<span class="tile-n">([^<]*)</span>'
            r'<span class="tile-l">([^<]*)</span>',
            html,
        )
    }


def test_status_card_values_severity_and_na(settings: Settings) -> None:
    run(_wipe(settings))
    ids = run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="nsvw")
    try:
        with client_for(settings, MODULES) as c:
            assert c.get(f"/inventory/nodes/{ids['full']}/status").status_code in (401, 303)
            login(c, viewer)
            page = c.get(f"/inventory/nodes/{ids['full']}")
            assert page.status_code == 200
            assert 'id="node-status"' in page.text
            assert 'hx-trigger="every 30s"' in page.text  # refreshes without reloading the page
            tiles = _tiles(page.text)
            assert tiles["CPU"] == ("warn", "90%")  # worst of the two boards
            assert tiles["RAM"] == ("down", "99%")
            assert tiles["Uptime"] == ("ok", "2 d 2 h")
            assert tiles["Temperatura"] == (
                "warn",
                "55 °C",
            )  # sensor's own limits: 50 warn, 60 alarm
            assert "peor de 2" in page.text

            frag = c.get(f"/inventory/nodes/{ids['full']}/status")
            assert frag.status_code == 200
            assert "<html" not in frag.text  # a fragment, ready for hx-swap
            assert _tiles(frag.text) == tiles

            for tag in ("bare", "stale"):  # no data / old data / not monitored: N/A, never a zero
                na = _tiles(c.get(f"/inventory/nodes/{ids[tag]}/status").text)
                assert na == dict.fromkeys(
                    ("CPU", "RAM", "Uptime", "Temperatura"), ("na", "N/A")
                ), tag
            pool = _tiles(c.get(f"/inventory/nodes/{ids['pool']}/status").text)
            # RAM reported as "used": 75 % of the Cisco pool is the worst of the two pools
            assert pool["RAM"] == ("ok", "75%")
            assert pool["CPU"] == ("ok", "12%")
            assert c.get("/inventory/nodes/99999999/status").status_code == 404
    finally:
        cleanup(settings)
        run(_wipe(settings))
