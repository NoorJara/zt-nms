# ruff: noqa: E501
"""Seeds / removes what the «Actualizar coordenadas» browser check needs: an admin, synthetic sites
TXB01 (3 nodes, with coordinates), TXB02 (1 node, no coordinates) and a node name used twice, and the
Excel file (real inventory headers). Synthetic IPs 198.18.245.x: nothing is contacted.
usage: coords_seed.py setup <out_dir> | teardown      (setup prints "user password")"""

import sys
from pathlib import Path

import openpyxl
from sqlalchemy import delete, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ImportUpload, Node, NodeCandidate, Site
from ztnms.core.roles import UserRole

settings = Settings()
NODES = {
    "TXB01": [
        ("198.18.245.1", "CSG-1-TXB01"),
        ("198.18.245.2", "CSG-2-TXB01"),
        ("198.18.245.3", "CSG-3-TXB01"),
    ],
    "TXB02": [("198.18.245.4", "CSG-1-TXB02")],
    "TXB03": [("198.18.245.5", "REPETIDO"), ("198.18.245.6", "REPETIDO")],
}
HEADER = ["EQUIPO_IP", "EQUIPO_NOMBRE", "LAT_GOOGLE", "LON_GOOGLE"]
ROWS = [
    ["198.18.245.1", "CSG-1-TXB01", "-33.5", "-70,7"],  # shared site: 2 other nodes change too
    ["198.18.245.4", "CSG-1-TXB02", "-33.1", "-70.1"],  # no coordinates yet
    ["198.18.245.99", "NO-EXISTE", "-33.0", "-70.0"],  # no match
    [
        "198.18.245.5",
        "REPETIDO",
        "-33.9",
        "-70.9",
    ],  # fine by IP (the name repeats only matters by name)
    ["198.18.245.6", "REPETIDO", "abc", "-70.9"],  # invalid coordinates
    ["198.18.245.3", "CSG-3-TXB01", "", ""],  # empty cells keep the site's
]


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXB%"))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "inv_update"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXB%")))
            await db.execute(delete(ImportUpload))
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> None:
    await wipe()
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            for nem, nodes in NODES.items():
                site = Site(name=f"{nem} sitio", nemonico=nem)
                if nem == "TXB01":
                    site.lat, site.lon = -33.45, -70.66
                db.add(site)
                await db.flush()
                for ip, name in nodes:
                    db.add(
                        Node(
                            mgmt_ip=ip,
                            role="acceso",
                            site_id=site.id,
                            display_name=name,
                            status="identified",
                        )
                    )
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
    wb.save(out / "coordenadas.xlsx")
    run(seed())
    print(make_user(settings, UserRole.ADMIN, tag="coordsbrowser"), PASSWORD)
else:
    run(wipe())
    cleanup(settings)
