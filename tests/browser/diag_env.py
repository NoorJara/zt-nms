# ruff: noqa: E501
"""Inside the isolated copy of the diagnosis walk (``scripts/test_diagnosis_isolated.sh``): seed it and
report what the worker saved. Runs as ``python /t/diag_env.py <command>`` in a container of the image;
prints one JSON line. SYNTHETIC lab data; it refuses any database but the isolated one.

Four nodes whose SNMP never answers, so the status check turns them silent and the alarm opens by itself:

* ``D1-PING-SSH``   .121, SSH works on the management IP, ping and SNMP do not; line 2002 exists
* ``C1-24-XXX``     .104, nothing answers; SAFE line 2001 reaches the right device
* ``D3-OTRO-EQUIPO`` .109, SAFE line 2004 is wired to ANOTHER device
* ``D4-SIN-VIAS``   .108, nothing answers and there is no console line
"""

import asyncio
import json
import sys
from typing import Any

import asyncssh
from sqlalchemy import select, text

from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, Node
from ztnms.modules.cli.access import encrypt_secret

DATABASE = "ztnms_iso_diag"
CONSOLE = "172.31.10.120"
NODES = (
    # name, management ip, profile, line, cli method on the management IP
    ("D1-PING-SSH", "172.31.10.121", "huawei-vrp", 2002, "ssh"),
    ("C1-24-XXX", "172.31.10.104", "huawei-vrp", 2001, "none"),
    ("D3-OTRO-EQUIPO", "172.31.10.109", "huawei-vrp", 2004, "none"),
    ("D4-SIN-VIAS", "172.31.10.108", "huawei-vrp", None, "none"),
)


async def trust(db: Any, node: Node, host: str, port: int) -> None:
    key = await asyncssh.get_server_host_key(host, port)
    assert key is not None
    await hk.trust(
        db, node, port, key.get_fingerprint("sha256"), user_id=None, source="lab",
        key_type=key.algorithm.decode(), note="laboratorio (entorno aislado)",
    )  # fmt: skip


async def seed(settings: Settings) -> dict[str, Any]:
    box = SecretBox(settings.secret_key)
    engine = create_engine(settings, pool_size=1)
    out: dict[str, Any] = {}
    async with create_session_factory(engine)() as db:
        snmp = await inv.save_credential(
            db, box, credential=None, name="diag-snmp", version=inv.SnmpVersion.V2C, community="no-responde"
        )  # fmt: skip
        srv = CliCredential(
            name="diag-servidor",
            username="ztconsole",
            secret_enc=encrypt_secret(box, "zt-lab-console-pass", None),
        )
        dev = CliCredential(
            name="diag-equipo",
            username="ztlab",
            secret_enc=encrypt_secret(box, "zt-lab-cli-pass", None),
        )
        db.add_all([srv, dev])
        await db.flush()
        server = await console_inv.save_server(
            db, server=None, name="diag-consola", host=CONSOLE, method="ssh", credential_id=srv.id
        )  # fmt: skip
        site = await inv.save_site(db, site=None, name="DIAG aislado")
        for name, ip, profile, line, method in NODES:
            node = await inv.create_node(
                db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=snmp.id,
                cli_method=inv.CliMethod(method), display_name=name,
            )  # fmt: skip
            node.sys_name, node.profile_id = name, profile
            await pool.set_chain(db, "node", node.id, [dev.id])
            if line is not None:
                await console_inv.assign(db, node, server.id, line, dev.id)
                await trust(db, node, CONSOLE, line)
            if method == "ssh":
                await trust(db, node, ip, 22)
            out[name] = node.id
        await db.commit()
    await engine.dispose()
    return out


async def report(settings: Settings) -> dict[str, Any]:
    engine = create_engine(settings, pool_size=1)
    async with create_session_factory(engine)() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT n.display_name AS node, d.id, d.alert_id, d.origin, d.trigger, d.trigger_detail, d.status, d.reached_by, "
                    "d.node_state, d.conclusion, d.attempts, d.created_at, d.finished_at, a.state AS alert_state "
                    "FROM node_diagnosis d JOIN node n ON n.id = d.node_id LEFT JOIN alert a ON a.id = d.alert_id ORDER BY d.id"
                )
            )
        ).mappings().all()  # fmt: skip
        alerts = (
            await db.execute(text("SELECT n.display_name AS node, count(*) AS alerts FROM alert a JOIN node n ON n.id = a.node_id WHERE a.dedup_key LIKE 'node:%' GROUP BY 1"))
        ).mappings().all()  # fmt: skip
        events = (
            await db.execute(text("SELECT alert_id, count(*) AS n FROM alert_event WHERE kind = 'diagnosis' GROUP BY 1"))
        ).mappings().all()  # fmt: skip
    await engine.dispose()
    return {
        "diagnoses": [json.loads(json.dumps(dict(r), default=str)) for r in rows],
        "alerts": [dict(r) for r in alerts],
        "timeline_events": [dict(r) for r in events],
    }


if __name__ == "__main__":
    st = Settings()
    if st.db_name != DATABASE:
        sys.exit(f"refusing to run on {st.db_name!r}: this walk uses {DATABASE!r} only")
    result = asyncio.run(seed(st) if sys.argv[1] == "seed" else report(st))
    print(json.dumps(result, ensure_ascii=False))
    _ = select
