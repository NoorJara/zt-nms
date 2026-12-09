# ruff: noqa: E501
"""Seeds / removes what the layout and identification browser check needs: an admin, sites TXQ01 (R/E)
and TXQ02 (POP), PE and CSG nodes with LONG names, models and versions (plus a renamed node and a node with
no valid name), catalog items, alerts and events. Synthetic IPs 198.18.240.x: nothing is contacted.
usage: ident_seed.py setup <out_dir> | teardown      (setup prints "user password"; names.json goes to out_dir)"""

import json
import sys
from pathlib import Path

from sqlalchemy import delete, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert, CatalogItem, Event, Node, Site
from ztnms.core.roles import UserRole

settings = Settings()
OLD = "CSG-VIEJO-NOMBRE-TXQ01-SECTOR-A"
NEW = "CSG-NUEVO-NOMBRE-TXQ01-SECTOR-A-REEMPLAZADO-POR-OPERACION"
MODEL = "NE40E-X8A Universal Router con chasis de ocho ranuras y placas de linea de 100GE"
VERSION = "V800R021C10SPC600T con parche V800R021SPH101 compilado 20241112"


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.nemonico.like("TXQ%"))
            nodes = select(Node.id).where(Node.site_id.in_(sites))
            await db.execute(delete(Alert).where(Alert.node_id.in_(nodes)))
            await db.execute(delete(Event).where(Event.node_id.in_(nodes)))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXQ%")))
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> dict[str, object]:
    await wipe()
    out: dict[str, object] = {"pe": [], "csg": []}
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ra = Site(name="TXQ01 Radio Estacion Cerro Santa Lucia", nemonico="TXQ01", tipo="RE")
            pop = Site(
                name="TXQ02 POP Santiago Centro con nombre largo", nemonico="TXQ02", tipo="POP"
            )
            db.add_all([ra, pop])
            await db.flush()
            n = 0
            for i in range(1, 7):
                n += 1
                name = f"PE-RAN-NE40E-ZZ901-SANTIAGO-CENTRO-NORTE-ANTENA-SECTOR-{i:02d}"
                node = Node(
                    mgmt_ip=f"198.18.240.{n}",
                    role="PE",
                    site_id=pop.id,
                    display_name=name,
                    sys_name="sysname-descubierto-del-pe",
                    vendor="Huawei",
                    family="ne40e",
                    model=MODEL,
                    os="VRP",
                    os_version=VERSION,
                    status="ok",
                    tipo="PE",
                    mon_status="up",
                )
                db.add(node)
                await db.flush()
                out["pe"].append({"id": node.id, "name": name, "ip": f"198.18.240.{n}"})  # type: ignore[union-attr]
                db.add(
                    CatalogItem(
                        node_id=node.id,
                        category="base",
                        metric_key="cpu.usage",
                        instance="",
                        oid="1.3.6.1.4.1.9999.1",
                        value_type="gauge",
                        suggested_interval_s=60,
                    )
                )
                db.add(
                    Event(
                        kind="status",
                        message=f"{node.mgmt_ip}: UP → DOWN (no responde por SNMP)",
                        node_id=node.id,
                        severity="warn",
                        data={
                            "node": {
                                "id": node.id,
                                "ip": str(node.mgmt_ip),
                                "name": name,
                                "site": "TXQ02",
                            }
                        },
                    )
                )
                if i <= 3:
                    db.add(
                        Alert(
                            dedup_key=f"tq-ident:{node.id}",
                            source="rule",
                            node_id=node.id,
                            severity="critical" if i == 1 else "warning",
                            state="active",
                            title=f"Nodo sin respuesta — {name}",
                            detail={},
                        )
                    )
            for i in range(1, 7):
                n += 1
                name = f"CSG-ATN950B-ZZ902-LA-FLORIDA-COMPLEJO-NORTE-ANTENA-{i:02d}"
                node = Node(
                    mgmt_ip=f"198.18.240.{n}",
                    role="acceso",
                    site_id=ra.id,
                    display_name=name,
                    vendor="Huawei",
                    family="atn",
                    model="ATN 950B con modulos de 10GE y 1GE y una descripcion muy extensa del equipo",
                    os="VRP",
                    os_version=VERSION,
                    status="ok",
                    tipo="ATN",
                    mon_status="up",
                )
                db.add(node)
                await db.flush()
                out["csg"].append({"id": node.id, "name": name, "ip": f"198.18.240.{n}"})  # type: ignore[union-attr]
                db.add(
                    CatalogItem(
                        node_id=node.id,
                        category="base",
                        metric_key="cpu.usage",
                        instance="",
                        oid="1.3.6.1.4.1.9999.1",
                        value_type="gauge",
                        suggested_interval_s=60,
                    )
                )
            n += 1
            renamed = Node(
                mgmt_ip=f"198.18.240.{n}",
                role="acceso",
                site_id=ra.id,
                display_name=NEW,
                sys_name="sysname-del-equipo-renombrado",
                vendor="Huawei",
                model="ATN 910C",
                status="ok",
                tipo="ATN",
            )
            n += 1
            pending = Node(
                mgmt_ip=f"198.18.240.{n}",
                role="acceso",
                site_id=ra.id,
                display_name=None,
                sys_name="<private>",
                status="new",
                tipo=None,
            )
            db.add_all([renamed, pending])
            await db.flush()
            db.add(
                Event(
                    kind="status",
                    message="evento del nodo antes de renombrarlo",
                    node_id=renamed.id,
                    data={
                        "node": {
                            "id": renamed.id,
                            "ip": str(renamed.mgmt_ip),
                            "name": OLD,
                            "site": "TXQ01",
                        }
                    },
                )
            )
            db.add(
                Event(
                    kind="status",
                    message="evento de un nodo sin nombre válido",
                    node_id=pending.id,
                    data={"node": {"id": pending.id, "ip": str(pending.mgmt_ip), "name": None}},
                )
            )
            out.update(
                renamed={"id": renamed.id, "old": OLD, "new": NEW, "ip": str(renamed.mgmt_ip)},
                pending={"id": pending.id, "ip": str(pending.mgmt_ip)},
            )
            await db.commit()
    finally:
        await engine.dispose()
    return out


if sys.argv[1] == "setup":
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "names.json").write_text(json.dumps(run(seed())))
    print(make_user(settings, UserRole.ADMIN, tag="identbrowser"), PASSWORD)
else:
    run(wipe())
    cleanup(settings)
