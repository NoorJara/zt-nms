# ruff: noqa: E501, PT018, S603, ASYNC221
"""The interconnected lab (zt-lab-topo): the nodes of lab/topo/topology.yaml answer SNMP and SSH on the same
IP; zt-nms identifies them, learns their neighbours through the LLDP CLI mechanism (never SNMP) and the
relations match the planned topology: reciprocal neighbours where both ends have LLDP, one-sided where
only one has, nothing for the isolated node. A link that goes down changes both ends' interface state and
neighbours (stale after two collections) and comes back; repeating the discovery duplicates nothing.
Needs the lab: ``make lab-up`` (or ``docker compose -p zt-lab -f lab/docker-compose.lab.yml up -d zt-lab-topo``)."""

import asyncio
import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import cli_credentials as pool
from ztnms.core import inventory as inv
from ztnms.core import pipeline, ssh_hostkey_import
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import CliCredential, LldpNeighbor, Node, Site, SnmpCredential, TopologyLink
from ztnms.core.modules import load_modules
from ztnms.modules.cli import service
from ztnms.modules.cli.access import encrypt_secret
from ztnms.modules.snmp.client import SnmpClient
from ztnms.modules.topology import lldp

ROOT = Path(__file__).parents[2]
TOPO = json.loads(
    (ROOT / "lab" / "topo" / "generated" / "topology.json").read_text(encoding="utf-8")
)
NODES = {n["id"]: n for n in TOPO["nodes"]}
PREFIX = "tlt-"
COMMUNITY = {"Huawei": "zt-huawei", "Ericsson": "zt-ericsson", "Raisecom": "zt-raisecom"}
STAGES = load_modules(["snmp", "discovery", "cli", "topology"]).pipeline_stages
IF_OPER = "1.3.6.1.2.1.2.2.1.8."


def docker(*args: str) -> str:
    done = subprocess.run(
        [shutil.which("docker") or "docker", *args], capture_output=True, text=True, check=False
    )
    return done.stdout.strip()


def lab_up() -> bool:
    return "(healthy)" in docker("ps", "--filter", "name=zt-lab-topo", "--format", "{{.Status}}")


pytestmark = pytest.mark.skipif(not lab_up(), reason="zt-lab-topo is not running (make lab-up)")


def expected_neighbours() -> dict[str, set[tuple[str, str, str]]]:
    """node hostname -> {(local port, neighbour hostname, neighbour port)}, read ONLY from the plan."""
    out: dict[str, set[tuple[str, str, str]]] = {n["hostname"]: set() for n in TOPO["nodes"]}
    for link in TOPO["links"]:
        for mine, other in (("a", "b"), ("b", "a")):
            if link[mine]["lldp"]:
                me, peer = NODES[link[mine]["node"]], NODES[link[other]["node"]]
                out[me["hostname"]].add((link[mine]["port"], peer["hostname"], link[other]["port"]))
    return out


@pytest.fixture
async def lab(
    engine: AsyncEngine, settings: Settings
) -> AsyncIterator[tuple[async_sessionmaker[AsyncSession], dict[str, int]]]:
    fac = create_session_factory(engine)

    async def clean() -> None:
        async with fac() as db:
            sites = select(Site.id).where(Site.name.like(f"{PREFIX}%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like(f"{PREFIX}%")))
            await pool.purge_orphans(db)
            await db.execute(delete(CliCredential).where(CliCredential.name == f"{PREFIX}cli"))
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name.like(f"{PREFIX}%")))
            await db.commit()

    await clean()
    service.reset_limits()
    box = SecretBox(settings.secret_key)
    ids: dict[str, int] = {}
    async with fac() as db:
        creds = {
            v: await inv.save_credential(
                db,
                box,
                credential=None,
                name=f"{PREFIX}{v.lower()}",
                version=inv.SnmpVersion.V2C,
                community=c,
            )
            for v, c in COMMUNITY.items()
        }
        cli = CliCredential(
            name=f"{PREFIX}cli",
            username="ztlab",
            secret_enc=encrypt_secret(box, "zt-lab-cli-pass", None),
        )
        db.add(cli)
        await db.flush()
        sites: dict[str, Site] = {}
        for n in TOPO["nodes"]:
            site = sites.get(n["site"]) or await inv.save_site(
                db, site=None, name=f"{PREFIX}{n['site']}"
            )
            sites[n["site"]] = site
            node = await inv.create_node(
                db, mgmt_ip=n["ip"], site_id=site.id, role=inv.NodeRole(n["role"]), snmp_credential_id=creds[n["vendor"]].id,
                display_name=n["hostname"], tipo=n["tipo_nodo"], cli_method=inv.CliMethod.SSH if n["persona"] else None,
            )  # fmt: skip
            if n["persona"]:
                await pool.set_chain(db, "node", node.id, [cli.id])
            ids[n["id"]] = node.id
        # the SSH identity of the lab devices, by the existing procedure (inventory import of fingerprints)
        text = docker("exec", "zt-lab-topo", "cat", "/keys/hostkeys.csv")
        entries, errors = ssh_hostkey_import.parse(text)
        assert not errors
        rows = await ssh_hostkey_import.match(db, entries)
        done, _nodes = await ssh_hostkey_import.apply(db, rows, source="inventory", user_id=None)
        assert done["trusted"] == sum(1 for n in TOPO["nodes"] if n["persona"])
        await db.commit()
    for n in TOPO[
        "nodes"
    ]:  # identify every node by SNMP (its profile comes from there), then let the pipeline settle
        async with fac() as db:
            await pipeline.enqueue(db, ids[n["id"]], STAGES, only=["identify"])
            await db.commit()
    sched = pipeline.Scheduler(fac, settings, STAGES)
    await asyncio.wait_for(sched.drain(), timeout=300)
    yield fac, ids
    subprocess.run(
        [
            shutil.which("docker") or "docker",
            "exec",
            "zt-lab-topo",
            "sh",
            "-c",
            "echo '{}' > /state/links.json",
        ],
        check=False,
    )
    await clean()


async def neighbours(
    fac: async_sessionmaker[AsyncSession], ids: dict[str, int], *, state: str = "active"
) -> dict[str, set[tuple[str, str, str]]]:
    by_id = {v: k for k, v in ids.items()}
    out: dict[str, set[tuple[str, str, str]]] = {n["hostname"]: set() for n in TOPO["nodes"]}
    async with fac() as db:
        for r in (
            await db.execute(
                select(LldpNeighbor).where(
                    LldpNeighbor.node_id.in_(list(ids.values())), LldpNeighbor.state == state
                )
            )
        ).scalars():
            out[NODES[by_id[r.node_id]]["hostname"]].add(
                (r.local_if, r.remote_sys_name or "", r.remote_port_id)
            )
    return out


async def collect_all(fac, settings: Settings, ids: dict[str, int]) -> None:  # type: ignore[no-untyped-def]
    for n in TOPO["nodes"]:
        if n["persona"]:
            await lldp.collect_node(fac, settings, ids[n["id"]])


async def oper(settings: Settings, ip: str, port: str, recording_index: dict[str, int]) -> int:
    from ztnms.core.models import SnmpCredential as _  # noqa: F401

    prof = inv.profile_from_fields(
        name="p",
        version=inv.SnmpVersion.V2C,
        community=COMMUNITY[next(n["vendor"] for n in TOPO["nodes"] if n["ip"] == ip)],
    )
    async with SnmpClient(ip, prof, timeout=5, retries=1) as c:
        got = await c.get([f"{IF_OPER}{recording_index[port]}"])
    return int(next(iter(got.values())))


async def test_the_lab_nodes_are_identified_and_the_neighbours_match_the_plan(
    lab, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    fac, ids = lab
    async with fac() as db:
        nodes = {
            str(n.mgmt_ip): n
            for n in (
                await db.execute(select(Node).where(Node.id.in_(list(ids.values()))))
            ).scalars()
        }
    vendors = {NODES[k]["hostname"]: nodes[NODES[k]["ip"]].vendor for k in NODES}
    assert (
        vendors["PE-RAN-LAB1"] == "Huawei"
        and vendors["R6K-LAB-TXL01"] == "Ericsson"
        and vendors["RC-SW-LAB-TXL05"] == "Raisecom"
    )
    assert all(nodes[n["ip"]].profile_id for n in TOPO["nodes"]), (
        "every node was identified by SNMP"
    )
    async with (
        fac() as db
    ):  # a link inferred from a description (made before the LLDP arrived) for a node that will have neighbours
        site_id = (await db.get(Node, ids["acsr"])).site_id  # type: ignore[union-attr]
        db.add(
            TopologyLink(
                node_id=ids["atn"],
                local_if="GigabitEthernet0/2/2",
                kind="descriptor",
                remote_site_id=site_id,
                source_field="alias",
                evidence="to X",
                matched="TXL04",
                confidence=0.5,
            )
        )
        await db.commit()
    await collect_all(fac, settings, ids)
    got = await neighbours(fac, ids)
    want = expected_neighbours()
    assert got == want
    assert (
        want["CSG-ATN-AISLADO-TXL06"] == set() and got["CSG-ATN-AISLADO-TXL06"] == set()
    )  # the isolated node has no neighbour
    # reciprocal where both ends advertise: if A sees B on (a, b), B sees A on (b, a)
    for link in TOPO["links"]:
        a, b = link["a"], link["b"]
        ha, hb = NODES[a["node"]]["hostname"], NODES[b["node"]]["hostname"]
        if a["lldp"] and b["lldp"]:
            assert (a["port"], hb, b["port"]) in got[ha] and (b["port"], ha, a["port"]) in got[
                hb
            ], link["id"]
        elif a["lldp"]:
            assert (a["port"], hb, b["port"]) in got[ha] and not got[hb], link[
                "id"
            ]  # only one end can see it
    # LLDP wins over the links inferred from interface descriptions: nodes that have neighbours keep none
    async with fac() as db:
        inferred = (
            await db.execute(
                select(func.count())
                .select_from(TopologyLink)
                .where(
                    TopologyLink.node_id.in_(
                        [ids[k] for k, v in NODES.items() if any(g for g in got[v["hostname"]])]
                    )
                )
            )
        ).scalar_one()
    assert inferred == 0
    # every neighbour that is a lab node is tied to its node
    async with fac() as db:
        unlinked = (
            await db.execute(
                select(func.count())
                .select_from(LldpNeighbor)
                .where(
                    LldpNeighbor.node_id.in_(list(ids.values())),
                    LldpNeighbor.remote_node_id.is_(None),
                )
            )
        ).scalar_one()
    assert unlinked == 0
    # repeating the collection duplicates nothing
    before = sum(len(v) for v in got.values())
    await collect_all(fac, settings, ids)
    async with fac() as db:
        total = (
            await db.execute(
                select(func.count())
                .select_from(LldpNeighbor)
                .where(LldpNeighbor.node_id.in_(list(ids.values())))
            )
        ).scalar_one()
    assert total == before == sum(len(v) for v in want.values())


async def test_a_link_goes_down_and_comes_back_in_both_ends(lab, settings: Settings) -> None:  # type: ignore[no-untyped-def]
    from ztnms.modules.cli.parsers.lldp import canon_if  # noqa: F401

    fac, ids = lab
    await collect_all(fac, settings, ids)
    base = await neighbours(fac, ids)
    pe1, atn = NODES["pe1"], NODES["atn"]
    port_pe1, port_atn = (
        "GigabitEthernet0/8/1",
        "GigabitEthernet0/2/0",
    )  # link L2, the primary uplink
    rec = {"pe1": {"GigabitEthernet0/8/1": 17}, "atn": {"GigabitEthernet0/2/0": 3}}
    assert (
        await oper(settings, pe1["ip"], port_pe1, rec["pe1"]) == 1
        and await oper(settings, atn["ip"], port_atn, rec["atn"]) == 1
    )
    docker("exec", "zt-lab-topo", "zt-topo-link", "down", "L2")
    assert (
        await oper(settings, pe1["ip"], port_pe1, rec["pe1"]) == 2
    )  # both ends report the port down
    assert await oper(settings, atn["ip"], port_atn, rec["atn"]) == 2
    await collect_all(
        fac, settings, ids
    )  # the neighbour is missing once: still active (a single miss is not a change)
    await collect_all(
        fac, settings, ids
    )  # missing twice: stale on BOTH ends, the other links untouched
    active = await neighbours(fac, ids)
    stale = await neighbours(fac, ids, state="stale")
    assert (port_pe1, atn["hostname"], port_atn) not in active[pe1["hostname"]] and (
        port_atn,
        pe1["hostname"],
        port_pe1,
    ) not in active[atn["hostname"]]
    assert (port_pe1, atn["hostname"], port_atn) in stale[pe1["hostname"]] and (
        port_atn,
        pe1["hostname"],
        port_pe1,
    ) in stale[atn["hostname"]]
    assert active[atn["hostname"]] == base[atn["hostname"]] - {
        (port_atn, pe1["hostname"], port_pe1)
    }  # the redundant uplink (L3) still carries the access node
    docker("exec", "zt-lab-topo", "zt-topo-link", "up", "L2")
    assert await oper(settings, pe1["ip"], port_pe1, rec["pe1"]) == 1
    await collect_all(fac, settings, ids)
    assert (
        await neighbours(fac, ids) == base
    )  # back as planned, the same rows (reactivated, not duplicated)
    async with fac() as db:
        total = (
            await db.execute(
                select(func.count())
                .select_from(LldpNeighbor)
                .where(LldpNeighbor.node_id.in_(list(ids.values())))
            )
        ).scalar_one()
    assert total == sum(len(v) for v in base.values())
