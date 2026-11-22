"""Home page: the Interfaces counters are clickable and filter a global interface table (HTMX).

Synthetic nodes only (198.18.87.0/24). The row assertions are about THEIR interfaces, because other
nodes may exist in the database; the counters are compared with the dashboard's own numbers.
"""

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import dashboard
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])
LABELS = {
    "total": "Total",
    "active": "Activas",
    "with_errors": "Con errores",
    "degraded_optics": "Potencias degradadas",
}
TILE = (
    r'<a class="tile ([^"]*)" href="/inventory/interfaces\?filter=\w+"[^>]*>\s*'
    r'<span class="tile-n">([^<]*)</span><span class="tile-l">{label}'
)
MINE = (
    r'<a href="/inventory/nodes/\d+[^"]*">(thi-\w+)</a></td>\s*<td>[^<]*</td>\s*'
    r"<td><code>(\w+)</code>"
)


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "thi-a")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "thi-a"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="thi-a")
            nodes = []
            for ip, name in (("198.18.87.1", "thi-uno"), ("198.18.87.2", "thi-dos")):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                node.display_name = name
                nodes.append(node)
                for key, oper in (("Gi1", 1), ("Gi2", 2), ("Gi3", 1)):
                    attrs = {"oper": oper, "alias": f"alias {key}"}
                    db.add(NodeComponent(node_id=node.id, kind="interface", key=key, attrs=attrs))
            await db.flush()
            now = datetime.now(UTC)

            async def poll(node: Node, metric: str, instance: str, value: float, th: Any = None):  # type: ignore[no-untyped-def]
                item = CatalogItem(
                    node_id=node.id,
                    category="interfaces",
                    metric_key=metric,
                    instance=instance,
                    oid="1.3",
                    value_type="gauge",
                    suggested_interval_s=60,
                    attrs={"thresholds": th} if th else {},
                )
                db.add(item)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=60,
                        origin="manual",
                        last_value=value,
                        last_at=now,
                    )
                )

            await poll(nodes[0], "if.in_errors", "Gi1", 4)  # errors on thi-uno Gi1
            await poll(nodes[0], "if.in_errors", "Gi3", 0)
            await poll(nodes[1], "optic.rx_power", "Gi3", -30.0, {"warn_low": -20.0})  # degraded
            # Rx AND Tx of the same interface are bad: still ONE interface with an optical problem
            await poll(nodes[1], "optic.tx_power", "Gi3", -30.0, {"warn_low": -20.0})
            # a transceiver whose port is not in the node's interface inventory (no "Gi9" row)
            await poll(nodes[0], "optic.rx_power", "Gi9", -31.0, {"warn_low": -20.0})
            await db.commit()
    finally:
        await engine.dispose()


async def _counts(settings: Settings) -> dict[str, int | None]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return await dashboard.interface_counts(db)
    finally:
        await engine.dispose()


def _tile(html: str, label: str) -> tuple[str, bool]:
    """(number, highlighted) of one INTERFACE tile (the Nodes panel has its own "Total")."""
    m = re.search(TILE.format(label=label), html)
    assert m, label
    return m.group(2), "tile-selected" in m.group(1)


def _mine(html: str) -> set[tuple[str, str]]:
    return set(re.findall(MINE, html))  # (node, interface) rows of the synthetic nodes


def test_home_counters_filter_the_global_interface_table(settings: Settings) -> None:
    run(_wipe(settings))
    run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="hivw")
    try:
        with client_for(settings, MODULES) as c:
            assert c.get("/inventory/interfaces/table").status_code in (401, 303)
            login(c, viewer)
            home = c.get("/")
            assert home.status_code == 200
            for label in LABELS.values():
                assert _tile(home.text, label)  # the four counters are links
            assert 'hx-get="/inventory/interfaces/table?filter=errors"' in home.text
            assert 'id="home-if-table" hx-preserve' in home.text
            assert 'hx-include="#home-if-filter"' in home.text  # the 30 s refresh keeps the filter

            real = run(_counts(settings))
            shown = {k: _tile(home.text, v)[0] for k, v in LABELS.items()}
            assert shown == {k: str(v) for k, v in real.items()}  # the real, global numbers

            both = ("thi-uno", "thi-dos")
            expect = {
                "all": {(n, i) for n in both for i in ("Gi1", "Gi2", "Gi3")},
                "active": {(n, i) for n in both for i in ("Gi1", "Gi3")},
                "errors": {("thi-uno", "Gi1")},
                "degraded_power": {("thi-dos", "Gi3"), ("thi-uno", "Gi9")},
            }
            highlight = {"active": "Activas", "errors": "Con errores"}
            highlight["degraded_power"] = "Potencias degradadas"
            for flt, want in expect.items():
                frag = c.get("/inventory/interfaces/table", params={"filter": flt, "per_page": 500})
                assert frag.status_code == 200
                assert "<html" not in frag.text
                assert 'hx-swap-oob="true"' in frag.text
                assert _mine(frag.text) == want, flt
                # numbers never change with the filter; only the highlight moves
                assert {k: _tile(frag.text, v)[0] for k, v in LABELS.items()} == shown
                chosen = [v for v in LABELS.values() if _tile(frag.text, v)[1]]
                assert chosen == ([highlight[flt]] if flt in highlight else [])

            # the counter and the table agree: unique interfaces, one row each (Rx+Tx count once),
            # also for the port that has readings but no inventory row
            for flt, key in (("degraded_power", "degraded_optics"), ("errors", "with_errors")):
                table = c.get(
                    "/inventory/interfaces/table", params={"filter": flt, "per_page": 500}
                )
                m = re.search(r"(\d+) interfaces \(", table.text)
                assert m, flt
                assert int(m.group(1)) == real[key], (flt, m.group(1), real[key])
                assert len(re.findall(r"<code>[^<]+</code>", table.text)) == int(m.group(1))
            orphan = c.get(
                "/inventory/interfaces/table", params={"filter": "degraded_power", "per_page": 500}
            )
            assert "Solo transceptor (no listada en ifTable)" in orphan.text
            assert "sin ficha" not in orphan.text
            row = re.search(r"Gi9</code></td>.*?</tr>", orphan.text, re.S)
            assert row
            assert "?" not in re.sub(r"<[^>]+>", "", row.group(0))  # Oper is a dash, not "?"
            assert '<span class="muted">—</span>' in row.group(0)
            # a node's own page counts the same way: thi-uno has 1 degraded port (the orphan)
            nid = run(_node_id(settings, "198.18.87.1"))
            own = c.get(f"/inventory/nodes/{nid}")
            assert _node_tile(own.text, "Potencias degradadas") == "1"
            assert _node_tile(own.text, "Total") == "3"  # the inventory is still 3 interfaces
            frag = c.get(f"/inventory/nodes/{nid}/interfaces", params={"filter": "degraded_power"})
            assert "Gi9" in frag.text
            assert (
                "Gi9"
                not in c.get(f"/inventory/nodes/{nid}/interfaces", params={"filter": "all"}).text
            )
            # the same click clears the filter: the selected tile points at filter=all
            on = c.get("/inventory/interfaces/table", params={"filter": "errors"}).text
            clear = (
                r'hx-get="/inventory/interfaces/table\?filter=all"[^>]*>\s*<span class="tile-n">'
            )
            assert re.search(clear + r'[^<]*</span><span class="tile-l">Con errores', on)
            # the periodic refresh of the panels keeps the highlight
            assert _tile(
                c.get("/ui/home/panels", params={"iffilter": "errors"}).text, "Con errores"
            )[1]
            assert not _tile(c.get("/ui/home/panels").text, "Con errores")[1]
            # without JavaScript: a page, with links to each node's own interface view
            page = c.get("/inventory/interfaces", params={"filter": "errors", "per_page": 500})
            assert page.status_code == 200
            assert _mine(page.text) == {("thi-uno", "Gi1")}
            assert "?ifilter=errors#interfaces" in page.text
            odd = c.get("/inventory/interfaces/table", params={"filter": "x", "per_page": 500})
            assert _mine(odd.text) == expect["all"]  # an unknown filter is "no filter"
    finally:
        cleanup(settings)
        run(_wipe(settings))


async def _node_id(settings: Settings, ip: str) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int((await db.execute(select(Node.id).where(Node.mgmt_ip == ip))).scalar_one())
    finally:
        await engine.dispose()


def _node_tile(html: str, label: str) -> str:
    m = re.search(
        r'<a class="tile[^"]*"\s+href="/inventory/nodes/\d+\?ifilter=\w+#interfaces"[^>]*>\s*'
        rf'<span class="tile-n">([^<]*)</span><span class="tile-l">{label}',
        html,
    )
    assert m, label
    return m.group(1)
