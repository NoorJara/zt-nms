# ruff: noqa: E501
"""Seeds / removes what the OID-probe browser check needs: an admin, a saved SNMP credential for the
lab nodes (community of lab/snmpsim/nodes.conf) and the Excel file with the real inventory headers.
usage: excel_seed.py setup <out_dir> | teardown      (setup prints "user password credential")"""

import json
import sys
from pathlib import Path

import openpyxl
from sqlalchemy import delete, func, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CatalogItem,
    ImportJob,
    ImportUpload,
    Node,
    NodeCandidate,
    OidProbe,
    Site,
    SnmpCredential,
)
from ztnms.core.roles import UserRole

settings = Settings()
IPS = ["172.31.10.11", "172.31.10.17", "172.31.10.18"]  # lab nodes, community "zt-huawei"
POP_CODES = ["TXO01"]
CRED = "zt-browser-oid"
CRED_BAD = "zt-browser-oid-bad"  # a credential the lab nodes do not answer to: the browser assigns it to one node
HEADER = ["EQUIPO_IP", "EQUIPO_NOMBRE", "EQUIPO_POP"]
ROWS = [[ip, f"CSG-OID-{n}-XX-LAB", "TXO01"] for n, ip in enumerate(IPS, start=1)]


WIPE_IPS = [*IPS, "172.31.10.19"]  # .19 may be left by an earlier run of this check


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(WIPE_IPS))
            await db.execute(delete(CatalogItem).where(CatalogItem.node_id.in_(nodes)))
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(WIPE_IPS)))
            await db.execute(delete(Site).where(Site.nemonico.in_(POP_CODES)))
            await db.execute(delete(OidProbe))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "xlsx"))
            await db.execute(delete(ImportUpload))
            await db.execute(
                delete(ImportJob).where(
                    ImportJob.status.in_(["done", "queued", "running", "failed", "cancelled"])
                )
            )
            await db.execute(
                delete(SnmpCredential).where(SnmpCredential.name.in_([CRED, CRED_BAD]))
            )
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> None:
    await wipe()
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            db.add(SnmpCredential(name=CRED, version="v2c",
                                  secret_enc=SecretBox(settings.secret_key).encrypt(json.dumps({"community": "zt-huawei"}))))  # fmt: skip
            db.add(SnmpCredential(name=CRED_BAD, version="v2c",
                                  secret_enc=SecretBox(settings.secret_key).encrypt(json.dumps({"community": "wrong-community"}))))  # fmt: skip
            await db.commit()
    finally:
        await engine.dispose()


if sys.argv[1] == "setup":
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(HEADER)
    for r in ROWS:
        ws.append(r)
    wb.save(out / "inventario.xlsx")
    run(seed())
    print(make_user(settings, UserRole.ADMIN, tag="oidbrowser"), PASSWORD, CRED)
else:
    run(wipe())
    cleanup(settings)
