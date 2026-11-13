"""Node detail: clickable interface counters that filter the interface table (HTMX).

Synthetic node (198.18.82.1). The counters always show the node's TOTAL numbers; the filter only
changes the table and which counter is highlighted.
"""

import re
from datetime import UTC, datetime

from sqlalchemy import delete, select

from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent, Site
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "tni-site")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "tni-site"))
            await db.commit()
    finally:
        await engine.dispose()


async def _seed(settings: Settings, *, polled: bool = True) -> tuple[int, int]:
    """Returns (node with polled readings, node without any)."""
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = await inv.save_site(db, site=None, name="tni-site")
            made = []
            for ip in ("198.18.82.1", "198.18.82.2"):
                node = await inv.create_node(
                    db,
                    mgmt_ip=ip,
                    site_id=site.id,
                    role=inv.NodeRole.OTHER,
                    snmp_credential_id=None,
                )
                for name, oper in (("Gi1", 1), ("Gi2", 1), ("Gi3", 2), ("Gi4", 1), ("Gi5", 1)):
                    db.add(
                        NodeComponent(
                            node_id=node.id,
                            kind="interface",
                            key=name,
                            attrs={
                                "oper": oper,
                                "admin": 1,
                                "alias": f"alias {name}",
                                "descr": name,
                                "high_speed": 1000,
                            },
                        )
                    )
                made.append(node)
            await db.flush()
            node = made[0]

            async def poll(
                metric: str, instance: str, value: float, thresholds: dict | None = None
            ):  # type: ignore[no-untyped-def,type-arg]
                item = CatalogItem(
                    node_id=node.id, category="interfaces", metric_key=metric, instance=instance,
                    oid="1.3", value_type="gauge", suggested_interval_s=60,
                    attrs={"thresholds": thresholds} if thresholds else {},
                )  # fmt: skip
                db.add(item)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id, interval_s=60, origin="manual",
                        last_value=value, last_at=datetime.now(UTC),
                    )
                )  # fmt: skip

            await poll("if.in_errors", "Gi1", 0)
            await poll("if.in_errors", "Gi2", 7)  # errors growing
            warn = {"warn_low": -20.0, "warn_high": 0.0}
            await poll("optic.rx_power", "Gi4", -30.0, warn)  # outside its own limits
            await poll("optic.rx_power", "Gi5", -8.0, warn)  # fine
            await db.commit()
            return made[0].id, made[1].id
    finally:
        await engine.dispose()


def _counters(html: str) -> dict[str, tuple[str, bool]]:
    """label -> (number, highlighted) of the four counters."""
    out = {}
    for m in re.finditer(
        r'<a class="tile([^"]*)"[^>]*>\s*<span class="tile-n">([^<]*)</span>'
        r'<span class="tile-l">([^<]*)</span>',
        html,
    ):
        out[m.group(3)] = (m.group(2), "tile-selected" in m.group(1))
    return out


def _names(html: str) -> list[str]:
    return re.findall(r"<td><code>(Gi\d)</code></td>", html)


def test_counters_filter_the_interface_table(settings: Settings) -> None:
    run(_wipe(settings))
    polled, bare = run(_seed(settings))
    viewer = make_user(settings, UserRole.VIEWER, tag="nivw")
    try:
        with client_for(settings, MODULES) as c:
            assert c.get(f"/inventory/nodes/{polled}/interfaces").status_code in (401, 303)
            login(c, viewer)
            page = c.get(f"/inventory/nodes/{polled}")
            assert page.status_code == 200
            assert 'id="interfaces"' in page.text
            assert _counters(page.text) == {
                "Total": ("5", False),
                "Activas": ("4", False),
                "Con errores": ("1", False),
                "Potencias degradadas": ("1", False),
            }
            assert _names(page.text) == ["Gi1", "Gi2", "Gi3", "Gi4", "Gi5"]

            expect = {
                "active": ["Gi1", "Gi2", "Gi4", "Gi5"],
                "errors": ["Gi2"],
                "degraded_power": ["Gi4"],
                "all": ["Gi1", "Gi2", "Gi3", "Gi4", "Gi5"],
                "": ["Gi1", "Gi2", "Gi3", "Gi4", "Gi5"],
                "nonsense": ["Gi1", "Gi2", "Gi3", "Gi4", "Gi5"],  # unknown filter = no filter
            }
            for flt, names in expect.items():
                frag = c.get(f"/inventory/nodes/{polled}/interfaces", params={"filter": flt})
                assert frag.status_code == 200
                assert _names(frag.text) == names, flt
                counts = _counters(frag.text)
                # the numbers never move with the filter
                assert [
                    counts[k][0]
                    for k in ("Total", "Activas", "Con errores", "Potencias degradadas")
                ] == ["5", "4", "1", "1"]
                assert 'hx-swap-oob="true"' in frag.text  # counters refreshed out of band
                selected = [k for k, (_n, on) in counts.items() if on]
                assert selected == (
                    {
                        "active": ["Activas"],
                        "errors": ["Con errores"],
                        "degraded_power": ["Potencias degradadas"],
                    }.get(flt, [])
                )

            # clicking the active filter again (or "Total") clears it: the links say so
            on = c.get(f"/inventory/nodes/{polled}/interfaces", params={"filter": "errors"}).text
            assert (
                f'hx-get="/inventory/nodes/{polled}/interfaces?filter=all"' in on
            )  # "Con errores" -> clear
            assert (
                f'hx-get="/inventory/nodes/{polled}/interfaces?filter=active"' in on
            )  # others -> set
            assert f'hx-get="/inventory/nodes/{polled}/interfaces?filter=degraded_power"' in on
            # the whole page works without JavaScript too (?ifilter=...)
            nojs = c.get(f"/inventory/nodes/{polled}", params={"ifilter": "degraded_power"})
            assert _names(nojs.text) == ["Gi4"]
            assert [k for k, (_n, on_) in _counters(nojs.text).items() if on_] == [
                "Potencias degradadas"
            ]
            assert f'href="/inventory/nodes/{polled}?ifilter=all#interfaces"' in nojs.text

            # a node nobody polls: "sin datos", never an invented zero, and the filter says why
            plain = c.get(f"/inventory/nodes/{bare}")
            counts = _counters(plain.text)
            assert counts["Con errores"][0] == "sin datos"
            assert counts["Potencias degradadas"][0] == "sin datos"
            assert counts["Total"][0] == "5"
            frag = c.get(f"/inventory/nodes/{bare}/interfaces", params={"filter": "errors"})
            assert "Sin datos" in frag.text
            assert _names(frag.text) == []
            assert c.get("/inventory/nodes/99999999/interfaces").status_code == 404
    finally:
        cleanup(settings)
        run(_wipe(settings))
