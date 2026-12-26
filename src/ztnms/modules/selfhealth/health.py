"""Reads the internal node's latest values and judges each subsystem (M9, ADR-042).

The levels are the ones the alerts use (``LAG_CYCLES``, ``POOL_PCT``, ...): a subsystem is
``ok``, ``degraded`` or ``unknown`` (no data yet). The API answers 503 when any is degraded.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import coverage
from ztnms.core.config import Settings
from ztnms.i18n import translate_text as _t
from ztnms.modules.selfhealth import metrics, work

UNREACHABLE_SPIKE = 10  # nodes unreachable at once
POOL_PCT = 80.0  # database connections over this % of max_connections
TRAPD_SILENT_S = 300.0  # no trap for this long: said as such, never an alarm (ADR-113)
TRAPD_STALLED_S = 60.0  # one batch of traps in hand for this long
TRAPD_FAILING = 3  # datagrams lost in a row
COLLECTOR_STALE_S = 300.0

# "warning" (amber) is half way to the degraded limits: the operator sees it coming
WARN_UNREACHABLE = 5
WARN_POOL_PCT = 60.0
NOTIFY_QUEUE_PCT = 20.0  # a healthy queue is ~0 %: a listener that stopped reading fills it
WARN_NOTIFY_QUEUE_PCT = 5.0
WARN_SLOW_QUERIES = 3

DISK_LOW_PCT = 10.0  # degraded below this free space
DISK_WARN_PCT = 20.0
BACKUP_OLD_H = 26.0  # one daily run missed
RETENTION_LAG_D = 2.0  # expired data kept this many days: the daily purge is not running
POLICY_IDLE_H = 48.0  # a retention/compression job without a finished run for this long
SUBSYSTEMS = ("poller", "db", "trapd", "discovery", "storage")
RANK = {"unknown": 0, "ok": 1, "warning": 2, "degraded": 3}


async def latest_values(db: AsyncSession) -> tuple[dict[str, float], datetime | None]:
    """``{metric_key: last_value}`` of the internal node and the time of the newest reading."""
    rows = (
        await db.execute(
            text(
                "SELECT c.metric_key, m.last_value, m.last_at FROM monitored_item m "
                "JOIN catalog_item c ON c.id = m.catalog_item_id "
                "JOIN node n ON n.id = c.node_id "
                "WHERE n.origin = 'internal' AND m.origin = 'internal' AND c.gone_at IS NULL "
                "AND m.last_value IS NOT NULL"
            )
        )
    ).all()
    values = {k: float(v) for k, v, _at in rows}
    newest = max((at for _k, _v, at in rows), default=None)
    return values, newest


def _group(values: dict[str, float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {s: {} for s in SUBSYSTEMS}
    for key, value in values.items():
        parts = key.split(".", 2)  # system.<subsystem>.<name>
        if len(parts) == 3 and parts[1] in out:
            out[parts[1]][parts[2]] = value
    return out


def receiver_problem(m: dict[str, float]) -> str | None:
    """What is wrong with the trap receiver itself, if anything (keys without ``system.trapd.``).
    Receiving no traps is not a problem of the receiver."""
    if m.get("starting"):
        return None  # not known yet
    age = m.get("stats_age_s", 0)
    if age > metrics.TRAPD_STALE_S:
        since = f"hace {age:.0f} s" if age < 9999 else "en los últimos 15 min"
        return (
            f"el receptor de traps no reporta {since}: el proceso zt-trapd está caído o no pudo "
            "abrir su puerto"
        )
    if m.get("listening", 1) == 0:
        return "el receptor de traps está en marcha pero no está escuchando"
    stalled = m.get("stalled_s", 0)
    if stalled > TRAPD_STALLED_S:
        return f"el receptor de traps recibe pero no avanza: lleva {stalled:.0f} s atascado"
    if m.get("failing", 0) >= TRAPD_FAILING:
        return (
            f"el receptor de traps perdió {int(m['failing'])} traps porque no pudo procesarlos "
            "o guardarlos"
        )
    if m.get("dropped_per_min", 0) > 0:
        return "el receptor de traps está descartando traps: su cola de entrada está llena"
    return None


def disk_problem(m: dict[str, float]) -> str | None:
    """Keys without ``system.storage.``."""
    pct = m.get("disk_free_pct")
    if pct is None or pct >= DISK_LOW_PCT:
        return None
    free = m.get("disk_free_bytes", 0) / 1024**3
    return f"queda {pct:.0f} % de disco libre ({free:.1f} GB): la base puede detenerse"


def retention_problem(m: dict[str, float]) -> str | None:
    """The automatic purge (and compression) of the series is not running, or cannot be checked,
    so the database would grow without limit (keys without ``system.storage.``). A reading that
    failed is a problem too: it must never pass for "all is well"."""
    if m.get("retention_readable", 1) == 0:
        return (
            "no se pudo leer el estado de la purga automática de métricas: no se puede "
            "asegurar que funcione (vea el registro de zt-worker)"
        )
    missing = int(m.get("policy_missing", 0))
    if missing > 0:
        return (
            f"faltan {missing} trabajo(s) de retención, compresión o refresco de la base: "
            "ejecute «ztnms migrate» para recrearlos"
        )
    lag = m.get("retention_lag_d", 0)
    if lag > RETENTION_LAG_D:
        return (
            f"hay datos vencidos sin borrar desde hace {lag:.0f} días: la purga automática "
            "de métricas no está funcionando y la base crecerá sin límite"
        )
    altered = int(m.get("policy_altered", 0))
    if altered > 0:
        return (
            f"{altered} trabajo(s) de retención, compresión o refresco de la base están "
            "pausados o con otra ventana que la original (refresco: 3 días atrás, 1 hora "
            "antes de ahora); zt-nms no los cambia: si no es deliberado, reactívelos o "
            "corrijalos en la base"
        )
    idle = m.get("policy_idle_h", 0)
    if idle > POLICY_IDLE_H:
        return (
            f"un trabajo de retención, compresión o refresco de la base lleva {idle / 24:.0f} días "
            "sin ejecutarse"
        )
    return None


def backup_problem(m: dict[str, float]) -> str | None:
    service = m.get("backup_service", -1)
    old_enough = m.get("installed_h", 0) > BACKUP_OLD_H
    if m.get("backup_disk_free_pct", 100) < DISK_LOW_PCT:
        return f"queda {m['backup_disk_free_pct']:.0f} % libre en el disco de los respaldos"
    if service < 0:
        if m.get("backup_required") and old_enough:
            return "el servicio de respaldo nunca ha informado"
        return None  # no backup service here (development)
    if service == 0:
        return "el servicio de respaldo no responde"
    if m.get("backup_unwritable"):
        return "el servicio de respaldo no puede escribir en su carpeta"
    if m.get("backup_failed"):
        return "el último respaldo falló"
    age = m.get("backup_age_h", -1)
    if age < 0 and old_enough:
        return "todavía no hay ningún respaldo correcto"
    if age > BACKUP_OLD_H:
        return f"el último respaldo correcto tiene {age:.0f} h"
    return None


def quiet_receiver(m: dict[str, float]) -> str | None:
    """The note of a healthy receiver that has had no traps for a while."""
    silent = m.get("silent_s", 0)
    if receiver_problem(m) or not m or m.get("starting") or silent <= TRAPD_SILENT_S:
        return None
    # a receiver of an older version does not say whether it listens: not claimed
    up = _t("está escuchando") if m.get("listening", -1) == 1 else _t("reporta")
    said = _t("El receptor %(up)s. Sin traps hace %(m)s min.") % {
        "up": up,
        "m": f"{silent / 60:.0f}",
    }
    if m.get("expected_sources", 0) == 0:
        said += _t(" Ningún nodo tiene un perfil SNMP marcado «para traps».")
    return said


def judge(subsystem: str, m: dict[str, float]) -> tuple[str, list[str]]:
    """(status, reasons) of one subsystem from its metrics: ok, warning, degraded or unknown."""
    if not m:
        return "unknown", ["sin datos todavía"]
    if subsystem == "trapd" and m.get("starting"):
        return "unknown", ["esperando la primera señal del receptor"]
    bad: list[str] = []  # degraded
    soon: list[str] = []  # warning
    if subsystem == "poller":
        # whether the work is being done is decided by ``selfhealth.work`` (ADR-093): the age
        # and the lag of the recorded cycles say nothing while there is nothing due
        down = m.get("unreachable_nodes", 0)
        if down >= UNREACHABLE_SPIKE:
            bad.append(f"{int(down)} nodos inalcanzables")
        elif down >= WARN_UNREACHABLE:
            soon.append(f"{int(down)} nodos inalcanzables")
    elif subsystem == "db":
        pct = m.get("connections_pct", 0)
        if pct > POOL_PCT:
            bad.append(f"conexiones al {pct:.0f} % del máximo")
        elif pct > WARN_POOL_PCT:
            soon.append(f"conexiones al {pct:.0f} % del máximo")
        queue = m.get("notify_queue_pct", 0)
        if queue > NOTIFY_QUEUE_PCT:
            bad.append(f"cola NOTIFY al {queue:.0f} %: un oyente no está leyendo")
        elif queue > WARN_NOTIFY_QUEUE_PCT:
            soon.append(f"cola NOTIFY al {queue:.0f} %")
        if m.get("slow_queries", 0) >= WARN_SLOW_QUERIES:
            soon.append(f"{int(m['slow_queries'])} consultas lentas (más de 1 s)")
    elif subsystem == "trapd" and (problem := receiver_problem(m)):
        bad.append(problem)
    elif subsystem == "storage":
        bad += [p for p in (disk_problem(m), backup_problem(m), retention_problem(m)) if p]
        pct = m.get("disk_free_pct", 100)
        if DISK_LOW_PCT <= pct < DISK_WARN_PCT:
            soon.append(f"queda {pct:.0f} % de disco libre")
    if bad:
        return "degraded", bad + soon
    return ("warning", soon) if soon else ("ok", [])


def _collection(
    subsystems: dict[str, Any], cov: dict[str, Any], decided: work.Verdict | None
) -> None:
    """Add the collection decision to the poller and a shard that fell to ``coverage``."""
    poller = subsystems["poller"]
    if decided is not None:
        if decided.degraded:
            others = poller["reasons"] if poller["status"] != "unknown" else []
            poller.update(status="degraded", reasons=[*decided.reasons, *others])
        else:
            failed = sum(len(x.failed) for x in decided.assessment.lanes)
            if failed and poller["status"] in ("ok", "warning"):
                said = f"{failed} consulta(s) fallida(s): vea la tabla de carriles"
                poller.update(status="warning", reasons=[*poller["reasons"], said])
    shards = cov["shards"]
    if shards and shards["dead"]:
        subsystems["coverage"] = {
            "status": "degraded",
            "reasons": [_dead(shards["dead"], shards["never_reported"])],
            "metrics": cov["nodes"],
        }


def _dead(dead: list[int], never: list[int]) -> str:
    said = f"recolector(es) {', '.join(str(d) for d in dead)} sin reportar"
    if never:
        said += f" (sin primer reporte: {', '.join(str(d) for d in never)})"
    return said + ": sus nodos no se están leyendo"


async def report(db: AsyncSession, settings: Settings) -> dict[str, Any]:
    """The structured health of the system: the one answer of the page and of
    ``/api/v1/system/health``."""
    values, newest = await latest_values(db)
    now = datetime.now(UTC)
    age = (now - newest).total_seconds() if newest else None
    grouped = _group(values)
    if grouped["trapd"]:  # read the receiver's beat now, not the collector's last minute
        live = await metrics.gather_trapd(db, settings)
        grouped["trapd"] = {k.removeprefix("system.trapd."): v for k, (v, _u) in live.items()}
    subsystems: dict[str, Any] = {}
    for name in SUBSYSTEMS:
        status, reasons = judge(name, grouped[name])
        subsystems[name] = {"status": status, "reasons": reasons, "metrics": grouped[name]}
    trapd = subsystems["trapd"]
    if "alerting" not in settings.module_names:  # the receiver comes with that module
        trapd.update(status="unknown", reasons=["módulo de alertas desactivado: sin receptor"])
    elif trapd["status"] == "ok" and (note := quiet_receiver(grouped["trapd"])):
        trapd.update(label="Sano, sin traps recientes", note=note)
    cov = await coverage.summary(db, settings.poller_shards_total)
    decided = await work.current(db, settings) if "poller" in settings.module_names else None
    _collection(subsystems, cov, decided)
    broken = any(s["status"] == "degraded" for s in subsystems.values())
    if newest is None:
        overall = "degraded" if broken else "unknown"
    elif age is not None and age > COLLECTOR_STALE_S:
        overall = "degraded"
        subsystems["collector"] = {
            "status": "degraded",
            "reasons": [f"el colector no escribe desde hace {age / 60:.0f} min"],
            "metrics": {},
        }
    else:
        overall = "degraded" if broken else "ok"
    return {
        "status": overall,
        "generated_at": now.isoformat(),
        "collector": {
            "last_at": newest.isoformat() if newest else None,
            "age_s": round(age, 1) if age is not None else None,
        },
        "subsystems": subsystems,
        "coverage": cov,
        "collection": decided.public() if decided else None,
    }


def _catalog_only() -> None:  # never called: the extractor harvests the words built above
    _t("está escuchando")
    _t("reporta")
