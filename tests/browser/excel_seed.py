# ruff: noqa: E501
"""Seeds / removes what the Excel-flow browser check needs: an admin, a saved SNMP credential for the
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
    Site,
    SnmpCredential,
)
from ztnms.core.roles import UserRole

settings = Settings()
IPS = ["172.31.10.11", "172.31.10.17", "172.31.10.18"]  # lab nodes, community "zt-huawei"
POP_CODES = ["TXX01", "TXX02"]
CRED = "zt-browser-lab"
HEADER = ["EQUIPO_IP", "EQUIPO_NOMBRE", "EQUIPO_MPU", "EQUIPO_REGION", "EQUIPO_POP"]
ROWS = [
    [IPS[0], "CSG-0001-XX-LAB-A", "NE8000 M8", "Región de Prueba", "TXX01"],
    [IPS[1], "CSG-0002-XX-LAB-B", "NE40E", "Región de Prueba", "TXX01"],
    [IPS[2], "CSG-0003-XX-LAB-C", "NE05E", "Región de Prueba", "TXX02"],
]


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            nodes = select(Node.id).where(func.host(Node.mgmt_ip).in_(IPS))
            await db.execute(delete(CatalogItem).where(CatalogItem.node_id.in_(nodes)))
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(IPS)))
            await db.execute(delete(Site).where(Site.nemonico.in_(POP_CODES)))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "xlsx"))
            await db.execute(delete(ImportUpload))
            await db.execute(
                delete(ImportJob).where(
                    ImportJob.status.in_(["done", "queued", "running", "failed", "cancelled"])
                )
            )
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name == CRED))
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
    print(make_user(settings, UserRole.ADMIN, tag="xlbrowser"), PASSWORD, CRED)
else:
    run(wipe())
    cleanup(settings)
