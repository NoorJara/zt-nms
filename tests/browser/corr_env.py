# ruff: noqa: E501
"""Inside the isolated copy of the correlation walk (``scripts/test_correlation_isolated.sh``): seed it
and report what the worker saved (ADR-097). EVERYTHING HERE IS SYNTHETIC; it refuses any database but
the isolated one. Runs as ``python /t/corr_env.py graph|seed|report``.

Topology (``AGG`` = aggregator)::

    zd-agg1(AGG) ─ zd-acc1 ─ C1-24-XXX ─┬─ ZD-ACC3          scenario 1: C1, ACC3, ACC4 silent; zd-acc1
        │                               └─ ZD-ACC4          records its port towards C1 down
        ├─ zd-hub ─┬─ ZD-X1                                  scenario 2: only ZD-X1 silent
        │          ├─ zd-y
        │          └─ zd-z
        └─ zd-term1 (the SAFE console server)

Silent nodes use management IPs nobody answers; the others are answered by zt-lab-snmpsim. Only
C1-24-XXX has a SAFE line that works. The interface states, the linkDown trap, the audit entries and
the guide are INSERTED here (no poller and no trap receiver run in this environment).
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from typing import Any

import asyncssh
from sqlalchemy import delete, select, text

from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import documents, series
from ztnms.core import inventory as inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.audit import Actor, record
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.doc_index import process_document
from ztnms.core.models import CatalogItem, CliCredential, DataSource, MonitoredItem, NodeStage
from ztnms.modules.alerting import service as alerting
from ztnms.modules.cli.access import encrypt_secret
from ztnms.modules.datasources import service as sources

DATABASE = "ztnms_iso_corr"
CONSOLE = "172.31.10.120"
DOWN_PORT, UP_PORT = "GigabitEthernet0/9/1", "GigabitEthernet0/9/3"
# name, ip, community (None: never answers), console line, aggregator
NODES = (
    ("zd-agg1", "172.31.10.11", "zt-huawei", None, True),
    ("zd-acc1", "172.31.10.17", "zt-huawei", None, False),
    ("C1-24-XXX", "172.31.10.104", None, 2001, False),
    ("ZD-ACC3", "172.31.10.108", None, 2999, False),
    ("ZD-ACC4", "172.31.10.109", None, 2998, False),
    ("zd-hub", "172.31.10.18", "zt-huawei", None, False),
    ("ZD-X1", "172.31.10.106", None, 2997, False),
    ("zd-y", "172.31.10.19", "zt-huawei-sw", None, False),
    ("zd-z", "172.31.10.20", "zt-huawei", None, False),
)
LINKS = (
    ("zd-agg1", "GigabitEthernet0/9/0", "zd-acc1", "GigabitEthernet0/9/0"),
    ("zd-acc1", DOWN_PORT, "C1-24-XXX", "GigabitEthernet0/9/0"),
    ("C1-24-XXX", "GigabitEthernet0/9/2", "ZD-ACC3", "GigabitEthernet0/9/0"),
    ("C1-24-XXX", "GigabitEthernet0/9/4", "ZD-ACC4", "GigabitEthernet0/9/0"),
    ("zd-agg1", "GigabitEthernet0/9/5", "zd-hub", "GigabitEthernet0/9/0"),
    ("zd-hub", UP_PORT, "ZD-X1", "GigabitEthernet0/9/0"),
    ("zd-hub", "GigabitEthernet0/9/6", "zd-y", "GigabitEthernet0/9/0"),
    ("zd-hub", "GigabitEthernet0/9/7", "zd-z", "GigabitEthernet0/9/0"),
    ("zd-agg1", "GigabitEthernet0/9/8", "zd-term1", "eth0"),
)
GUIDE = """# Varios nodos de un tramo sin gestión

Cuando varios equipos de un mismo tramo de transporte pierden la gestión, revise primero el vecino anterior: el estado del puerto que va hacia el tramo, sus errores y la potencia óptica o de radio. Si ese puerto aparece caído, compruebe el enlace y el medio antes de intervenir los equipos que quedaron detrás.

# Un solo equipo sin gestión

Cuando un solo equipo pierde la gestión y los demás siguen respondiendo, no concluya un corte de transporte: compruebe la alimentación del equipo, el estado del puerto del vecino hacia él y la línea de consola antes de escalar.
"""


def graph() -> str:
    ips = {n: ip for n, ip, *_ in NODES} | {"zd-term1": CONSOLE}
    aggs = {n for n, *_, agg in NODES if agg}
    out = []
    for name, ip in ips.items():
        label = ":Host:AGG_DEVICE" if name in aggs else ":Host"
        out.append(
            f"CREATE ({label} {{name: '{name}', ip: '{ip}', marca: 'HUAWEI', ficticio: true}});"
        )
    for a, pa, b, pb in LINKS:
        out.append(
            f"MATCH (a:Host {{name: '{a}'}}), (b:Host {{name: '{b}'}}) CREATE (a)-[:TOPOLOGY_LINK {{link_types: ['FO'], source_ports: ['{pa}'], target_ports: ['{pb}'], source: 'sintetico'}}]->(b);"
        )
    return "\n".join(out)


async def seed(settings: Settings) -> dict[str, Any]:
    box = SecretBox(settings.secret_key)
    engine = create_engine(settings, pool_size=2)
    factory = create_session_factory(engine)
    out: dict[str, Any] = {}
    now = datetime.now(UTC)
    async with factory() as db:
        creds = {}
        for community in sorted({c or "no-responde" for _n, _i, c, _l, _a in NODES}):
            creds[community] = await inv.save_credential(db, box, credential=None, name=f"corr-{community}", version=inv.SnmpVersion.V2C, community=community)  # fmt: skip
        srv = CliCredential(
            name="corr-servidor",
            username="ztconsole",
            secret_enc=encrypt_secret(box, "zt-lab-console-pass", None),
        )
        dev = CliCredential(
            name="corr-equipo",
            username="ztlab",
            secret_enc=encrypt_secret(box, "zt-lab-cli-pass", None),
        )
        db.add_all([srv, dev])
        await db.flush()
        server = await console_inv.save_server(
            db, server=None, name="corr-consola", host=CONSOLE, method="ssh", credential_id=srv.id
        )
        site = await inv.save_site(db, site=None, name="CORR sintetico")
        nodes = {}
        for name, ip, community, line, _agg in NODES:
            node = await inv.create_node(db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.ACCESS, snmp_credential_id=creds[community or "no-responde"].id, cli_method=inv.CliMethod("none"), display_name=name)  # fmt: skip
            node.sys_name, node.profile_id, node.vendor = name, "huawei-vrp", "Huawei"
            nodes[name] = node
            await pool.set_chain(db, "node", node.id, [dev.id])
            if line is not None:
                await console_inv.assign(db, node, server.id, line, dev.id)
            if line == 2001:
                key = await asyncssh.get_server_host_key(CONSOLE, line)
                assert key is not None
                await hk.trust(db, node, line, key.get_fingerprint("sha256"), user_id=None, source="lab", key_type=key.algorithm.decode(), note="laboratorio (entorno aislado)")  # fmt: skip
            out[name] = node.id
        await db.execute(delete(NodeStage))  # no discovery: the topology is the synthetic graph's
        await db.flush()
        # synthetic interface states of the two neighbours
        for owner, port, state in (("zd-acc1", DOWN_PORT, "down"), ("zd-hub", UP_PORT, "up")):
            item = CatalogItem(
                node_id=nodes[owner].id,
                category="interfaces",
                metric_key="if.oper_status",
                instance=port,
                oid="1.3.6.1.2.1.2.2.1.8.901",
                value_type="enum",
                suggested_interval_s=60,
            )
            db.add(item)
            await db.flush()
            mon = MonitoredItem(
                catalog_item_id=item.id,
                interval_s=60,
                origin="manual",
                last_text=state,
                last_at=now,
                last_polled_at=now,
            )
            db.add(mon)
            await db.flush()
            await series.write_status(db, now, [(mon.id, state)])
        await alerting.log_event(
            db, "trap", "linkDown desde zd-acc1 (SINTÉTICO)", node_id=nodes["zd-acc1"].id, severity="warning",
            payload={"trap_oid": "1.3.6.1.6.3.1.1.5.3", "trap_name": "linkDown", "source": "172.31.10.17", "synthetic": True, "varbinds": [{"name": "ifDescr", "value": DOWN_PORT, "oid": "1.3.6.1.2.1.2.2.1.2.901"}]},
        )  # fmt: skip
        who = Actor(None, "ope.sintetico")
        await record(
            db,
            who,
            "console.read",
            object_type="node",
            object_id=nodes["zd-acc1"].id,
            summary="consulta sintética",
        )
        await record(
            db,
            who,
            "node.update",
            object_type="node",
            object_id=nodes["C1-24-XXX"].id,
            summary="cambio sintético del inventario",
        )
        # a container name over plain bolt is not accepted by the form (no proof of identity): the isolated
        # environment of the check inserts the row itself
        db.add(DataSource(type="neo4j", name="grafo-sintetico", uri="bolt://zt-test-corr-neo4j:7687", username="neo4j", secret_enc=sources._seal(box, "bolt://zt-test-corr-neo4j:7687", "zt-test-corr-pw"), cache_ttl_s=30, sync_interval_s=86400, active=True))  # fmt: skip
        doc = await documents.store(db, filename="guia-sintetica-transporte.md", content=GUIDE.encode(), title="Guía sintética: pérdida de gestión en transporte", tags="sintetico", uploaded_by=None, max_bytes=1_000_000, metadata={"vendor": "Huawei", "doc_type": "runbook", "language": "es"})  # fmt: skip
        doc_id = doc.id
        await db.commit()
    out["guide_status"] = await process_document(factory, doc_id)
    await engine.dispose()
    return out


async def report(settings: Settings) -> dict[str, Any]:
    engine = create_engine(settings, pool_size=1)
    async with create_session_factory(engine)() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT n.display_name AS node, d.alert_id, d.status, d.reached_by, d.attempts, "
                    "(SELECT payload FROM alert_event e WHERE e.alert_id = d.alert_id AND e.kind = 'correlation' ORDER BY time DESC, id DESC LIMIT 1) AS report, "
                    "(SELECT count(*) FROM alert_event e WHERE e.alert_id = d.alert_id AND e.kind = 'correlation') AS versions "
                    "FROM node_diagnosis d JOIN node n ON n.id = d.node_id ORDER BY n.display_name"
                )
            )
        ).mappings().all()  # fmt: skip
    await engine.dispose()
    _ = select
    return {r["node"]: json.loads(json.dumps(dict(r), default=str)) for r in rows}


if __name__ == "__main__":
    if sys.argv[1] == "graph":
        print(graph())
        sys.exit()
    st = Settings()
    if st.db_name != DATABASE:
        sys.exit(f"refusing to run on {st.db_name!r}: this walk uses {DATABASE!r} only")
    print(
        json.dumps(
            asyncio.run(seed(st) if sys.argv[1] == "seed" else report(st)), ensure_ascii=False
        )
    )
