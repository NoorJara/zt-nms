# ruff: noqa: E501
"""Seeds / removes what the «Actualizar nodos existentes» browser check needs: an admin, synthetic
sites TXW01 (3 nodes) and TXW02 (1 node) with nodes that have monitoring items and history events,
two CLI credentials, and the Excel files of the check. Synthetic IPs 198.18.243.x: nothing is contacted.
usage: update_seed.py setup <out_dir> | teardown      (setup prints "user password"; ids.json goes to out_dir)"""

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
    CliCredential,
    CliCredentialLink,
    Event,
    ImportJob,
    ImportUpload,
    MonitoredItem,
    Node,
    NodeCandidate,
    Site,
)
from ztnms.core.roles import UserRole

settings = Settings()
CLIS = ("zt-browser-cli-a", "zt-browser-cli-b")
LAYOUT = {
    "TXW01": [
        ("198.18.243.1", "CSG-1-TXW01", "acceso"),
        ("198.18.243.2", "CSG-2-TXW01", "acceso"),
        ("198.18.243.3", "CSG-3-TXW01", "acceso"),
    ],
    "TXW02": [("198.18.243.4", "CSG-1-TXW02", "PE")],
}


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXW%"))
            nodes = select(Node.id).where(Node.site_id.in_(sites))
            await db.execute(delete(NodeCandidate).where(NodeCandidate.source == "inv_update"))
            await db.execute(
                delete(CliCredentialLink).where(
                    CliCredentialLink.credential_id.in_(
                        select(CliCredential.id).where(CliCredential.name.in_(CLIS))
                    )
                )
            )
            await db.execute(delete(Event).where(Event.node_id.in_(nodes)))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXW%")))
            await db.execute(delete(CliCredential).where(CliCredential.name.in_(CLIS)))
            await db.execute(delete(ImportUpload))
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> dict[str, int]:
    await wipe()
    ids: dict[str, int] = {}
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            box = SecretBox(settings.secret_key)
            for name in CLIS:
                db.add(
                    CliCredential(
                        name=name,
                        username="u",
                        secret_enc=box.encrypt('{"password": "x", "enable": ""}'),
                    )
                )
            for nem, nodes in LAYOUT.items():
                site = Site(name=f"{nem} sitio", nemonico=nem)
                if nem == "TXW01":
                    site.lat, site.lon, site.region = -33.45, -70.66, "Región vieja"
                db.add(site)
                await db.flush()
                for ip, name, role in nodes:
                    node = Node(
                        mgmt_ip=ip,
                        role=role,
                        site_id=site.id,
                        display_name=name,
                        status="identified",
                    )
                    db.add(node)
                    await db.flush()
                    ids[ip] = node.id
                    item = CatalogItem(
                        node_id=node.id,
                        category="base",
                        metric_key="cpu.usage",
                        instance="",
                        oid="1.3.6.1.4.1.9999.1",
                        value_type="gauge",
                        suggested_interval_s=60,
                    )
                    db.add(item)
                    await db.flush()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id, interval_s=60, enabled=True, origin="manual"
                        )
                    )
                    db.add(
                        Event(kind="status", message=f"historial de {ip}", node_id=node.id, data={})
                    )
            await db.commit()
    finally:
        await engine.dispose()
    return ids


async def count_jobs() -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return int((await db.execute(select(func.count()).select_from(ImportJob))).scalar_one())
    finally:
        await engine.dispose()


def book(path: Path, header: list[str], rows: list[list[str]]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)


if sys.argv[1] == "setup":
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    ids = run(seed())
    (out / "ids.json").write_text(json.dumps(ids))
    (out / "jobs.txt").write_text(str(run(count_jobs())))
    # 1. names: the current name identifies, the new name is another column; an empty cell keeps the name
    book(
        out / "nombres.xlsx",
        ["EQUIPO_IP", "NODO_NUEVO"],
        [["198.18.243.1", "BROWSER-NUEVO-1"], ["198.18.243.4", ""]],
    )
    # cancelled in the browser: nothing of it may be applied
    book(out / "cancelar.xlsx", ["ip_gestion", "nodo_nuevo"], [["198.18.243.3", "NO-APLICAR"]])
    # 2. coordinates (data of the SITE: TXW01 has 3 nodes)
    book(
        out / "coordenadas.xlsx",
        ["ip_gestion", "latitud", "longitud"],
        [["198.18.243.1", "-33.5", "-70,7"], ["198.18.243.4", "-33.1", "-70.1"]],
    )
    # 3. an editable parameter of the node
    book(
        out / "parametro.xlsx",
        ["ip_gestion", "rol", "puerto_cli"],
        [["198.18.243.4", "P", "2200"], ["198.18.243.2", "", "2201"]],
    )
    # 4. several fields at once: valid, empty cells, invalid role, no match, IP held by another node, a new IP
    book(out / "combinado.xlsx",
         ["ip_gestion", "nodo_nuevo", "ip_nueva", "rol", "region", "credencial_cli_primaria"],
         [["198.18.243.2", "COMBI-2", "198.18.243.102", "agregacion", "Metropolitana", "zt-browser-cli-a"],
          ["198.18.243.3", "", "", "PE", "", ""],
          ["198.18.243.4", "COMBI-4", "198.18.243.1", "", "", ""],
          ["198.18.243.99", "NADA", "", "", "", ""],
          ["198.18.243.1", "", "", "inventado", "", ""]])  # fmt: skip
    book(
        out / "redescubrir.xlsx",
        ["ip_gestion", "ip_nueva"],
        [["198.18.243.1", "198.18.243.101"]],
    )
    print(make_user(settings, UserRole.ADMIN, tag="updbrowser"), PASSWORD)
else:
    run(wipe())
    cleanup(settings)
