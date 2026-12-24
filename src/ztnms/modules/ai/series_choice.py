"""The numeric series an operator can pick for analysis, by name and not by identifier: those of
network nodes apart from zt-nms's own. Read only."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CatalogItem, MonitoredItem, Node
from ztnms.i18n import translate_text as _t

NETWORK, INTERNAL = "red", "interna"
MAX_CHOICES = 500
# what a metric is called on screen; one that is not here is shown by its key
NAMES = {
    "sys.uptime": _t("Tiempo en servicio"),
    "cpu.usage": _t("Uso de CPU"),
    "mem.usage": _t("Uso de memoria"),
    "sensor.temperature": _t("Temperatura"),
    "sensor.voltage": _t("Voltaje"),
    "sensor.current": _t("Corriente"),
    "sensor.power": _t("Potencia eléctrica"),
    "sensor.fan": _t("Ventilador"),
    "optic.rx_power": _t("Potencia óptica recibida (RX)"),
    "optic.tx_power": _t("Potencia óptica transmitida (TX)"),
    "optic.power": _t("Potencia óptica"),
    "optic.temperature": _t("Temperatura del transceptor"),
    "optic.bias": _t("Corriente de polarización"),
    "radio.rx_power": _t("Potencia de radio recibida"),
    "system.poller.cycles_per_min": _t("Ciclos del poller por minuto"),
    "system.poller.avg_cycle_ms": _t("Duración media del ciclo"),
    "system.poller.nodes_per_cycle": _t("Nodos por ciclo"),
    "system.poller.timeouts": _t("Consultas sin respuesta"),
    "system.poller.unreachable_nodes": _t("Nodos sin respuesta"),
    "system.poller.active_tasks": _t("Tareas activas del poller"),
    "system.poller.max_lag_s": _t("Atraso máximo del poller"),
    "system.poller.lag_cycles": _t("Ciclos con atraso"),
    "system.poller.monitored_items": _t("Ítems monitoreados"),
    "system.poller.last_cycle_age_s": _t("Antigüedad del último ciclo"),
    "system.storage.disk_free_pct": _t("Disco libre (%)"),
    "system.storage.disk_free_bytes": _t("Disco libre"),
    "system.storage.backup_service": _t("Servicio de respaldo"),
    "system.storage.backup_age_h": _t("Antigüedad del último respaldo"),
    "system.storage.backup_failed": _t("Último respaldo fallido"),
    "system.storage.backup_unwritable": _t("Carpeta de respaldos sin escritura"),
    "system.storage.backup_disk_free_pct": _t("Disco libre de los respaldos (%)"),
    "system.storage.retention_lag_d": _t("Días de datos vencidos sin purgar"),
    "system.storage.policy_idle_h": _t("Horas sin ejecutarse un trabajo de retención"),
    "system.storage.policy_altered": _t("Trabajos de retención pausados o con otra ventana"),
    "system.storage.installed_h": _t("Antigüedad de la instalación"),
    "system.storage.backup_required": _t("Respaldo exigido"),
    "system.db.samples_per_min": _t("Muestras guardadas por minuto"),
    "system.db.hypertable_bytes": _t("Tamaño de las series"),
    "system.db.size_bytes": _t("Tamaño de la base"),
    "system.db.connections": _t("Conexiones a la base"),
    "system.db.connections_pct": _t("Conexiones usadas (%)"),
    "system.db.slow_queries": _t("Consultas lentas"),
    "system.db.notify_queue_pct": _t("Cola de avisos de la base (%)"),
    "system.trapd.expected_sources": _t("Orígenes de traps esperados"),
    "system.trapd.stats_age_s": _t("Antigüedad de los contadores de traps"),
    "system.trapd.listening": _t("Receptor de traps escuchando (1 = sí)"),
    "system.trapd.stalled_s": _t("Tiempo del receptor de traps atascado"),
    "system.trapd.failing": _t("Traps perdidos por fallo del receptor"),
    "system.trapd.dropped_per_min": _t("Traps descartados por cola llena por minuto"),
    "system.trapd.starting": _t("Receptor de traps arrancando (1 = sí)"),
    "system.trapd.received_per_min": _t("Traps recibidos por minuto"),
    "system.trapd.uncorrelated_per_min": _t("Traps sin nodo por minuto"),
    "system.trapd.deduplicated_per_min": _t("Traps repetidos por minuto"),
    "system.trapd.silent_s": _t("Tiempo sin recibir traps"),
    "system.discovery.pending": _t("Descubrimientos pendientes"),
    "system.discovery.running": _t("Descubrimientos en curso"),
    "system.discovery.last_completed_ts": _t("Hora del último descubrimiento"),
    "system.discovery.last_completed_age_s": _t("Antigüedad del último descubrimiento"),
}


def metric_name(metric: str) -> str:
    return NAMES.get(metric, metric)


@dataclass(frozen=True, slots=True)
class Choice:
    item_id: int
    node_id: int
    node: str
    name: str  # the metric by name, with its port or instance
    metric: str
    recent: int  # samples stored in the last 24 h


def _series(origin: str, *, enabled: bool):  # type: ignore[no-untyped-def]
    internal = Node.origin == "internal"
    return (
        select(CatalogItem, Node)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .join(Node, Node.id == CatalogItem.node_id)
        .where(
            internal if origin == INTERNAL else ~internal,
            MonitoredItem.enabled.is_(enabled),
            CatalogItem.gone_at.is_(None),
            CatalogItem.value_type == "gauge",
        )
    )


async def choices(
    db: AsyncSession, origin: str, now: datetime, *, node_id: int | None = None
) -> tuple[list[Choice], int]:
    """The active numeric series of that origin (at most ``MAX_CHOICES``) and how many exist."""
    stmt = _series(origin, enabled=True)
    if node_id:
        stmt = stmt.where(Node.id == node_id)
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        await db.execute(
            stmt.order_by(Node.id, CatalogItem.metric_key, CatalogItem.instance).limit(MAX_CHOICES)
        )
    ).all()
    counted = await db.execute(
        text(
            "SELECT item_id, count(*) FROM sample WHERE item_id = ANY(:ids) AND time >= :since "
            "GROUP BY item_id"
        ),
        {"ids": [item.id for item, _ in rows], "since": now - timedelta(hours=24)},
    )
    recent = {int(i): int(n) for i, n in counted}
    out = []
    for item, node in rows:
        # a self-health item repeats its key as instance: say it once
        where = item.instance if item.instance not in ("", item.metric_key, item.oid) else ""
        if item.metric_key.startswith(("sys.", "system.")):
            where = ""
        name = metric_name(item.metric_key) + (f" · {where}" if where else "")
        out.append(
            Choice(item.id, node.id, node.label, name, item.metric_key, recent.get(item.id, 0))
        )
    return out, total


async def inactive_count(db: AsyncSession, origin: str) -> int:
    """Numeric series in the catalog that are switched off: why a node may be missing."""
    stmt = _series(origin, enabled=False)
    return int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
