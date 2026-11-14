"""M4 discovery + catalog against the live lab, through the onboarding pipeline (worker code run
in-process): every lab node produces a catalog with counts per category, budgets are respected,
catalog modes, policy parts, and re-discovery differences (offline variant of the synthetic
node)."""

import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration.test_web_discovery import LAB_V2C
from ztnms.core import inventory as inv
from ztnms.core import pipeline
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent, Site
from ztnms.core.modules import load_modules
from ztnms.modules.discovery.engine import Budget, discover
from ztnms.modules.discovery.recording import RecordingAgent
from ztnms.modules.discovery.service import catalog
from ztnms.modules.discovery.spec import load_base
from ztnms.modules.discovery.store import catalog_counts, store_result

SITE = "td-discovery"
ROOT = Path(__file__).resolve().parents[2]
ATN = ("172.31.10.22", "zt-huawei")
STAGES = load_modules(["snmp", "discovery"]).pipeline_stages


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "gen_huawei_atn_sim", ROOT / "lab/scripts/gen_huawei_atn_sim.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    fac = create_session_factory(engine)
    async with fac() as db:
        await _clean(db)
    yield fac
    async with fac() as db:
        await _clean(db)


async def _clean(db: AsyncSession) -> None:
    sites = select(Site.id).where(Site.name.like(f"{SITE}%"))
    await db.execute(delete(Node).where(Node.site_id.in_(sites)))
    await db.execute(delete(Site).where(Site.name.like(f"{SITE}%")))
    await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'td-discovery%'"))
    await db.execute(text("DELETE FROM policy WHERE scope IN ('global', 'role')"))
    await db.commit()


async def _add(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    nodes: list[tuple[str, str]],
    *,
    site_settings: dict[str, object] | None = None,
) -> tuple[int, list[int]]:
    box = SecretBox(settings.secret_key)
    ids = []
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=f"{SITE}-{len(nodes)}")
        if site_settings:
            await pol.save_policy(db, pol.Scope.SITE, site_settings, user_id=None, site_id=site.id)
        for ip, community in nodes:
            cred = await inv.save_credential(
                db,
                box,
                credential=None,
                name=f"{SITE}-{ip}",
                version=inv.SnmpVersion.V2C,
                community=community,
            )
            node = await inv.create_node(
                db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=cred.id
            )
            await pipeline.enqueue(db, node.id, STAGES)
            ids.append(node.id)
        await db.commit()
    await pipeline.Scheduler(fac, settings, STAGES).drain()
    return site.id, ids


async def test_every_lab_node_gets_a_catalog_within_budget(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    nodes = [(ip, community) for ip, community, _ in LAB_V2C] + [ATN]
    # the built-in default is automatic (ADR-035 D3): ask explicitly to test "nothing activated"
    _, ids = await _add(factory, settings, nodes, site_settings={"catalog_mode": "ask"})
    async with factory() as db:
        for node_id in ids:
            node = await db.get(Node, node_id)
            assert node is not None
            stages = await pipeline.node_stages(db, node_id)
            assert {s: r.status for s, r in stages.items()} == {
                "identify": "ok",
                "discover": "ok",
                "catalog": "ok",
            }, (node.mgmt_ip, {s: r.reason for s, r in stages.items()})
            counts = await catalog_counts(db, node_id)
            assert sum(c["total"] for c in counts.values()) > 0, node.mgmt_ip
            disc = node.attrs["discovery"]
            assert disc["pdus"] <= disc["max_pdus"]
            assert disc["seconds"] <= disc["max_seconds"]
            # mode "ask" (set explicitly): nothing activated
            n = (
                await db.execute(
                    select(MonitoredItem.id).join(CatalogItem).where(CatalogItem.node_id == node_id)
                )
            ).all()
            assert n == [], node.mgmt_ip
        # the node without a vendor profile (generic net-snmp) still gets the generic base
        generic = next(i for i, (ip, _) in zip(ids, nodes, strict=True) if ip == "172.31.10.13")
        counts = await catalog_counts(db, generic)
        assert counts["base"]["total"] >= 1
        assert counts["interfaces"]["total"] >= 1
        atn = ids[-1]
        counts = await catalog_counts(db, atn)
        assert {k: v["total"] for k, v in counts.items()} == {
            "base": 4,
            "interfaces": 64,
            "optics": 12,
            "protocols": 3,
            "mpls": 7,
            "lldp": 2,
        }
        rx = (
            await db.execute(
                select(CatalogItem).where(
                    CatalogItem.node_id == atn,
                    CatalogItem.metric_key == "optic.rx_power",
                    CatalogItem.instance == "GigabitEthernet0/2/0",
                )
            )
        ).scalar_one()
        assert rx.attrs["thresholds"] == {
            "alarm_low": -23.0,
            "alarm_high": 0.5,
            "warn_low": -20.0,
            "warn_high": 0.0,
        }
        assert rx.attrs["value_at_discovery"] == -5.2
        assert rx.unit == "dBm"
        assert rx.recommended
        ge0 = (
            await db.execute(
                select(NodeComponent).where(
                    NodeComponent.node_id == atn,
                    NodeComponent.kind == "interface",
                    NodeComponent.key == "GigabitEthernet0/2/0",
                )
            )
        ).scalar_one()
        assert ge0.attrs["lldp_neighbor"] is True
        assert ge0.attrs["physical"] is True
        assert ge0.attrs["up"] is True


async def test_builtin_default_is_automatic_and_activates_recommended_items(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """ADR-035 D3: with no policy at all, the recommended items start by themselves."""
    _, ids = await _add(factory, settings, [ATN])
    async with factory() as db:
        counts = await catalog_counts(db, ids[0])
        recommended = sum(c["recommended"] for c in counts.values())
        assert recommended > 0
        assert sum(c["monitored"] for c in counts.values()) == recommended


async def test_auto_mode_activates_recommended_and_policy_turns_parts_off(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    _, (node_id,) = await _add(
        factory,
        settings,
        [ATN],
        site_settings={"catalog_mode": "auto", "discover_optics": False, "interval_lldp_s": 900},
    )
    async with factory() as db:
        counts = await catalog_counts(db, node_id)
        assert "optics" not in counts  # part turned off by the site policy
        assert counts["mpls"]["monitored"] == counts["mpls"]["recommended"] > 0
        total_rec = sum(c["recommended"] for c in counts.values())
        assert sum(c["monitored"] for c in counts.values()) == total_rec
        lldp = (
            (
                await db.execute(
                    select(CatalogItem).where(
                        CatalogItem.node_id == node_id, CatalogItem.category == "lldp"
                    )
                )
            )
            .scalars()
            .first()
        )
        assert lldp is not None
        assert lldp.suggested_interval_s == 900
        rows = await pipeline.node_stages(db, node_id)
        assert "omitido por política: optics" in rows["discover"].result["summary"]


async def test_budget_is_respected_and_reported(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    _, (node_id,) = await _add(factory, settings, [ATN], site_settings={"discovery_max_pdus": 10})
    async with factory() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        disc = node.attrs["discovery"]
        assert disc["pdus"] <= 10
        assert disc["incomplete"].startswith("presupuesto agotado")
        rows = await pipeline.node_stages(db, node_id)
        assert rows["discover"].status == "ok"
        assert rows["discover"].reason.startswith("incompleto")


async def test_rediscovery_detects_new_removed_and_renumbered_interfaces(
    factory: async_sessionmaker[AsyncSession], settings: Settings, tmp_path: Path
) -> None:
    variant = tmp_path / "atn-v2.snmprec"
    variant.write_text("\n".join(_generator().build("rediscovery")) + "\n")
    cat = catalog()
    tables = load_base(cat.source) + list(cat.get("huawei-vrp").discover)  # type: ignore[union-attr]
    parts = {c.value for c in pol.Category}
    policy = pol.EffectivePolicy({})
    async with factory() as db:
        site = await inv.save_site(db, site=None, name=f"{SITE}-re")
        node = await inv.create_node(
            db,
            mgmt_ip="198.18.220.1",
            site_id=site.id,
            role=inv.NodeRole.ACCESS,
            snmp_credential_id=None,
        )
        first = await discover(
            RecordingAgent(ROOT / "lab/recordings/synthetic/huawei-atn-sim.snmprec"),
            tables,
            enabled_parts=parts,
            budget=Budget(10_000, 60, 25),
        )
        await store_result(db, node.id, first, policy)
        second = await discover(
            RecordingAgent(variant), tables, enabled_parts=parts, budget=Budget(10_000, 60, 25)
        )
        summary = await store_result(db, node.id, second, policy)
        await db.commit()
        assert "interface:GigabitEthernet0/2/5" in summary["new_components"]
        assert "interface:GigabitEthernet0/2/3" in summary["gone_components"]
        assert "interface:Eth-Trunk1 (8 → 18)" in summary["renumbered"]
        gone = (
            await db.execute(
                select(NodeComponent).where(
                    NodeComponent.node_id == node.id,
                    NodeComponent.kind == "interface",
                    NodeComponent.key == "GigabitEthernet0/2/3",
                )
            )
        ).scalar_one()
        assert gone.valid_to is not None  # closed, not deleted
        trunk = (
            await db.execute(
                select(CatalogItem).where(
                    CatalogItem.node_id == node.id,
                    CatalogItem.metric_key == "if.in_octets",
                    CatalogItem.instance == "Eth-Trunk1",
                )
            )
        ).scalar_one()
        assert trunk.oid.endswith(".18")  # same item, new index
        old = (
            (
                await db.execute(
                    select(CatalogItem).where(
                        CatalogItem.node_id == node.id,
                        CatalogItem.instance == "GigabitEthernet0/2/3",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert old
        assert all(i.gone_at is not None for i in old)


async def test_rediscovery_reports_changes_and_bound_policies_activate_new_items(
    factory: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """M10/4: a policy bound to the role activates what the first discovery finds; a second
    discovery reports what changed (diff in the node, event ``discovery.change``) and activates,
    through the binding, only what is new. The lab recordings are not touched: the change is made
    in the database between the two runs."""
    from ztnms.core import monpolicy as mp
    from ztnms.core.models import Event, MonitoringPolicy

    async with factory() as db:
        await db.execute(delete(MonitoringPolicy).where(MonitoringPolicy.name == "td-bound"))
        policy = await mp.create_policy(
            db,
            "td-bound",
            "",
            [{"category": "interfaces", "match": {"select": "all"}}],
            user_id=None,
        )
        await mp.add_binding(db, policy.id, "role", "PE")
        await db.commit()
    try:
        _, ids = await _add(
            factory, settings, [ATN], site_settings={"catalog_mode": "ask"}
        )  # nothing activated by the mode: whatever is active came from the bound policy
        node_id = ids[0]
        async with factory() as db:
            first = (
                (
                    await db.execute(
                        select(MonitoredItem)
                        .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                        .where(CatalogItem.node_id == node_id)
                    )
                )
                .scalars()
                .all()
            )
            assert first
            assert {m.origin for m in first} == {"policy"}
            node = await db.get(Node, node_id)
            assert node is not None
            assert "rediscovery" not in (node.attrs or {})  # the first discovery is not a diff

            # change the world between the runs: one interface vanishes from the database (so the
            # next walk finds it "new") and an optic that the device no longer has is on record
            iface = (
                (
                    await db.execute(
                        select(NodeComponent).where(
                            NodeComponent.node_id == node_id,
                            NodeComponent.kind == "interface",
                            NodeComponent.valid_to.is_(None),
                        )
                    )
                )
                .scalars()
                .first()
            )
            assert iface is not None
            removed_key = iface.key
            table = (iface.attrs or {}).get("_table")
            await db.execute(delete(CatalogItem).where(CatalogItem.component_id == iface.id))
            await db.delete(iface)
            db.add(
                NodeComponent(
                    node_id=node_id, kind="optic", key="GONE-SFP", snmp_index="9999",
                    name="GONE-SFP", attrs={"_table": table},
                )
            )  # fmt: skip
            await pipeline.enqueue(db, node_id, STAGES, only=["discover"])
            await db.commit()
        await pipeline.Scheduler(factory, settings, STAGES).drain()

        async with factory() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            re = (node.attrs or {}).get("rediscovery")
            assert re, "the second discovery stores its diff in the node"
            diff = re["diff"]
            assert removed_key in diff["interfaces"]["new"]
            assert diff["changed"]
            assert diff["activated"] >= 1  # the returning interface's items, via the binding
            events = (
                (
                    await db.execute(
                        select(Event).where(
                            Event.node_id == node_id, Event.kind == "discovery.change"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(events) == 1
            assert "1 interfaces nuevas" in events[0].message
            assert "1 ópticas retiradas" in events[0].message
            assert events[0].data["interfaces"]["new"] == diff["interfaces"]["new"]
    finally:
        async with factory() as db:
            await db.execute(delete(MonitoringPolicy).where(MonitoringPolicy.name == "td-bound"))
            await db.commit()
