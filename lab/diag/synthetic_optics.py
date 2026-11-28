"""SYNTHETIC optical alarm and document for the review of the chat diagnosis (LAB ONLY).

Everything is invented and labelled SINTETICO: a site, one device in 198.18.0.0/15 without
credentials (nothing ever polls it: its items are disabled), two stored readings that are three
hours old, one open alarm and a short document that is NOT from any vendor. ``remove`` deletes it.

The alarm is written straight into the table, with its own dedup key and no history: the evaluator
did not open it and never re-evaluates it, so it stays open until resolved by hand or removed. For
the real life cycle of an alarm use ``scripts/test_alarm_cycle.sh`` (ADR-090).

    python synthetic_optics.py seed | doc-add | doc-remove | remove

In the development stack:  docker exec -i zt-api python - seed < this_file
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from ztnms.core import doc_index, documents
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    Alert,
    CatalogItem,
    Document,
    MonitoredItem,
    Node,
    NodeComponent,
    Site,
)

SITE = "SINTETICO-optica"
IP = "198.18.98.1"
PORT = "10GE1/0/1"
DEDUP = "synthetic:optic:rx"
TITLE = "SINTÉTICO — Guía de potencia óptica (prueba, no es de un fabricante)"
BODY = """DOCUMENTO SINTÉTICO DE PRUEBA DE zt-nms. No es documentación de ningún fabricante.

Potencia óptica recibida baja

1. Revise la potencia óptica recibida y transmitida del puerto con una lectura nueva, porque \
una lectura antigua no describe el estado actual.
2. Compare la potencia recibida con los límites que informa el transceptor del puerto, porque \
cada módulo tiene su propio rango.
3. Verifique la potencia transmitida por el extremo remoto, porque una transmisión baja en \
origen produce recepción baja aunque la fibra esté en buen estado.
4. Inspeccione y limpie los conectores de la fibra, porque la suciedad aumenta la atenuación.

Sesión BGP caída

1. Revise el estado del vecino BGP.
"""


async def main(action: str) -> None:
    settings = Settings()
    engine = create_engine(settings, pool_size=2)
    factory = create_session_factory(engine)
    try:
        async with factory() as db:
            if action == "seed":
                if await db.scalar(select(Node.id).where(Node.mgmt_ip == IP)) is not None:
                    print("ya estaba sembrado")
                    return
                site = await db.scalar(select(Site).where(Site.name == SITE))
                if site is None:
                    site = await inv.save_site(db, site=None, name=SITE)
                node = await inv.create_node(
                    db, mgmt_ip=IP, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=None
                )
                node.display_name = "SINTETICO-OPT-1"
                node.vendor, node.model = "Huawei", "NE40E-X8"
                port = NodeComponent(node_id=node.id, kind="interface", key=PORT, snmp_index="1")
                db.add(port)
                await db.flush()
                now = datetime.now(UTC)
                read_at = now - timedelta(hours=3)
                ids = {}
                for metric, value in (("optic.rx_power", -24.3), ("optic.tx_power", -2.1)):
                    item = CatalogItem(
                        node_id=node.id,
                        component_id=port.id,
                        category="optics",
                        metric_key=metric,
                        instance=PORT,
                        unit="dBm",
                        value_type="gauge",
                        oid=f"1.3.6.1.4.1.99999.8.{len(ids) + 1}",
                        suggested_interval_s=300,
                    )
                    db.add(item)
                    await db.flush()
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id,
                            interval_s=300,
                            origin="manual",
                            enabled=False,
                            last_value=value,
                            last_at=read_at,
                        )
                    )
                    ids[metric] = item.id
                db.add(
                    Alert(
                        dedup_key=DEDUP,
                        source="rule",
                        rule_key="default:optic-rx-low",
                        node_id=node.id,
                        item_id=ids["optic.rx_power"],
                        severity="warning",
                        title=f"Potencia óptica recibida baja — {PORT}",
                        value=-24.3,
                        opened_at=now - timedelta(hours=4),
                        last_seen_at=read_at,
                    )
                )
                await db.commit()
                alert = await db.scalar(select(Alert.id).where(Alert.dedup_key == DEDUP))
                print(f"fixture listo: {SITE}, alerta #{alert}")
            elif action == "doc-add":
                doc = await documents.store(
                    db,
                    filename="sintetico-guia-optica.txt",
                    content=BODY.encode(),
                    title=TITLE,
                    tags="sintetico",
                    uploaded_by=None,
                    max_bytes=1_000_000,
                    metadata={
                        "vendor": "Huawei",
                        "model": "NE20E",
                        "doc_type": "troubleshooting",
                        "language": "es",
                    },
                )
                await db.commit()
                status = await doc_index.process_document(factory, doc.id)
                print(f"documento sintético #{doc.id}: {status}")
            elif action == "doc-remove":
                done = await db.execute(delete(Document).where(Document.title == TITLE))
                await db.commit()
                print("documentos sintéticos quitados:", done.rowcount)
            else:
                await db.execute(delete(Alert).where(Alert.dedup_key == DEDUP))
                await db.execute(delete(Document).where(Document.title == TITLE))
                await db.execute(delete(Node).where(Node.mgmt_ip == IP))
                await db.execute(delete(Site).where(Site.name == SITE))
                await db.commit()
                print("fixture quitado")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("seed", "doc-add", "doc-remove", "remove"))
    asyncio.run(main(parser.parse_args().action))
