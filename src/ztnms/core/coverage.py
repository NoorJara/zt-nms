"""Who is covering a node's SNMP monitoring, and how fresh its last valid reading is (audit #5).

Four different situations look alike in a node list and are told apart here, each with the
evidence that supports it (nothing is invented; with no evidence it says it could not verify):

* ``collector_down`` - the poller shard that owns the node has reported no cycle recently. The
  node's state is then kept by the fallback status check (a plain SNMP request), not by the poller.
* ``no_first_report`` - the shard is expected but has never reported a cycle (just deployed, or its
  poller never started). Degraded coverage, not a failure of the node: its state is kept by the
  fallback status check, so it is not shown as down because of this.
* ``no_answer``      - the shard is alive and the node does not answer SNMP (state ``down``).
* ``stale``          - the shard is alive, the node is not down, but its last VALID reading is older
  than three of its own intervals.
* ``pending``        - active items and an alive shard, but no valid reading yet: not verified.
* ``cli_only``       - only command (CLI) items: the poller's SNMP lane does not cover it, so its
  state comes from the fallback status check.
* ``ok``             - covered and fresh. ``none`` - no active items at all.

The shards that should exist come from the deployment (``ZTNMS_POLLER_SHARDS_TOTAL``) and win over
the history; without it they are learned from the poller's own cycles (``poller_cycle.shard``,
``"index/total"``, the largest ``total``). A shard that never reported is still expected
(``never``); cycles recorded under another total are ignored. A shard is alive when it recorded
a cycle, or reported its load (it does every minute, also when idle), in the last ``ALIVE_MIN``
minutes; the fallback status check counts cycles only (ADR-093). A node belongs to shard
``node_id % total`` (the same rule the poller plans with).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ALIVE_MIN: Final = 5
LAYOUT_DAYS: Final = 1
MIN_STALE_S: Final = 600
STALE_INTERVALS: Final = 3

LABELS: Final = {
    "ok": "al día",
    "none": "sin ítems activos",
    "cli_only": "solo ítems CLI",
    "pending": "sin lectura válida aún",
    "stale": "lectura vencida",
    "no_answer": "sin respuesta",
    "collector_down": "recolector caído",
    "no_first_report": "sin primer reporte",
}
# how serious each situation is for the operator's eye (lv-ok / lv-warn / lv-down / lv-na)
LEVELS: Final = {
    "ok": "ok",
    "none": "na",
    "cli_only": "na",
    "pending": "na",
    "stale": "warn",
    "no_answer": "down",
    "collector_down": "down",
    "no_first_report": "warn",
}


@dataclass(frozen=True, slots=True)
class Shards:
    total: int
    alive: frozenset[int]
    never: frozenset[int] = frozenset()  # expected, but no cycle recorded in the window

    @property
    def dead(self) -> list[int]:
        return [i for i in range(self.total) if i not in self.alive]


@dataclass(frozen=True, slots=True)
class Coverage:
    state: str
    detail: str = ""
    last_ok_age_s: float | None = None
    shard: str | None = None  # "index/total" of the node, when a layout is known

    @property
    def label(self) -> str:
        return LABELS[self.state]

    @property
    def level(self) -> str:
        return LEVELS[self.state]

    @property
    def quiet(self) -> bool:
        """Nothing worth telling next to the node's status."""
        return self.state in ("ok", "none")


def _age(seconds: float | None) -> str:
    if seconds is None:
        return "nunca"
    if seconds < 90:
        return f"hace {int(seconds)} s"
    if seconds < 5400:
        return f"hace {int(seconds // 60)} min"
    if seconds < 172800:
        return f"hace {int(seconds // 3600)} h"
    return f"hace {int(seconds // 86400)} d"


def classify(
    *,
    snmp_items: int,
    cli_items: int,
    shard_alive: bool,
    mon_status: str,
    last_ok_age_s: float | None,
    min_interval_s: int | None,
    shard: str | None = None,
    shard_never: bool = False,
) -> Coverage:
    if snmp_items == 0:
        if cli_items:
            return Coverage(
                "cli_only",
                "Solo tiene ítems por comando CLI: el poller SNMP no lo cubre; su estado lo da el "
                "chequeo alternativo.",
                last_ok_age_s,
                shard,
            )
        return Coverage(
            "none", "No hay ítems activos: el estado lo da el chequeo alternativo.", None, shard
        )
    if not shard_alive and shard_never:
        return Coverage(
            "no_first_report",
            f"El recolector {shard or ''} está configurado pero aún no ha reportado ningún ciclo: "
            "cobertura degradada, no se pudo verificar. El estado del equipo lo mantiene el "
            "chequeo alternativo (una consulta SNMP simple).",
            last_ok_age_s,
            shard,
        )
    if not shard_alive:
        return Coverage(
            "collector_down",
            f"El recolector {shard or ''} no reporta ciclos: sus nodos no se están leyendo. "
            "El estado lo mantiene el chequeo alternativo (una consulta SNMP simple).".replace(
                "  ", " "
            ),
            last_ok_age_s,
            shard,
        )
    if mon_status == "down":
        return Coverage(
            "no_answer",
            "El recolector está vivo pero el equipo no responde SNMP "
            f"(última lectura válida {_age(last_ok_age_s)}).",
            last_ok_age_s,
            shard,
        )
    if last_ok_age_s is None:
        return Coverage(
            "pending", "Aún no hay una lectura válida: no se pudo verificar.", None, shard
        )
    limit = max(MIN_STALE_S, STALE_INTERVALS * (min_interval_s or 0))
    if last_ok_age_s > limit:
        return Coverage(
            "stale",
            f"Última lectura válida {_age(last_ok_age_s)} "
            f"(más de {STALE_INTERVALS} veces su intervalo).",
            last_ok_age_s,
            shard,
        )
    return Coverage("ok", f"Última lectura válida {_age(last_ok_age_s)}.", last_ok_age_s, shard)


async def shards(db: AsyncSession, expected: int = 0, *, reports: bool = True) -> Shards | None:
    """The expected shard layout and which of its shards are alive. ``expected`` is the total the
    deployment declares (0 = unknown, learn it from the cycles); ``None`` when nothing is known."""
    rows = (
        await db.execute(
            text(
                "SELECT shard, max(at) > now() - make_interval(mins => :alive) AS alive "
                "FROM poller_cycle WHERE at > now() - make_interval(days => :days) GROUP BY shard"
            ),
            {"alive": ALIVE_MIN, "days": LAYOUT_DAYS},
        )
    ).all()
    if reports:
        # a poller with nothing due writes no cycle, but it reports its load every minute
        beating = await db.execute(
            text(
                "SELECT substr(key, 13), true FROM app_setting WHERE key LIKE 'poller.load.%' "
                "AND updated_at > now() - make_interval(mins => :alive)"
            ),
            {"alive": ALIVE_MIN},
        )
        rows = [*rows, *beating.all()]
    parsed: list[tuple[int, int, bool]] = []
    for shard, alive in rows:
        try:
            idx, total = (int(x) for x in str(shard).split("/"))
        except ValueError:
            continue
        parsed.append((idx, total, bool(alive)))
    if not parsed and expected < 1:
        return None
    # a declared total wins over the history (scaling 2 -> 1 leaves old «x/2» cycles for a day);
    # without one the layout is learned: the largest total seen
    total = expected if expected >= 1 else max(t for _i, t, _a in parsed)
    seen = frozenset(i for i, t, _a in parsed if t == total)
    return Shards(
        total,
        frozenset(i for i, t, a in parsed if t == total and a),
        frozenset(range(total)) - seen,
    )


_UNSET: Final = object()
_INPUTS = """
SELECT n.id AS node_id, n.mon_status,
       EXTRACT(EPOCH FROM (now() - x.last_ok)) AS last_ok_age_s,
       COALESCE(x.snmp_items, 0) AS snmp_items, COALESCE(x.cli_items, 0) AS cli_items,
       x.min_interval
FROM node n
LEFT JOIN (
    SELECT c.node_id,
           count(*) FILTER (WHERE COALESCE(c.attrs->>'source', 'snmp') <> 'cli') AS snmp_items,
           count(*) FILTER (WHERE c.attrs->>'source' = 'cli') AS cli_items,
           min(m.interval_s) FILTER (WHERE COALESCE(c.attrs->>'source', 'snmp') <> 'cli')
               AS min_interval,
           max(m.last_polled_at) FILTER (WHERE COALESCE(c.attrs->>'source', 'snmp') <> 'cli'
                                         AND m.last_error IS NULL) AS last_ok
    FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id
    WHERE m.enabled AND c.gone_at IS NULL AND m.origin <> 'internal'
    GROUP BY c.node_id
) x ON x.node_id = n.id
WHERE n.origin <> 'internal'{only}
"""


async def of_nodes(
    db: AsyncSession,
    node_ids: list[int] | None = None,
    layout: object = _UNSET,
    expected: int = 0,
) -> dict[int, Coverage]:
    """Coverage of the given nodes (all of them when ``node_ids`` is None). ``layout`` can be
    passed to avoid reading the shards again."""
    if node_ids is not None and not node_ids:
        return {}
    lay = await shards(db, expected) if layout is _UNSET else layout
    only = "" if node_ids is None else " AND n.id = ANY(:ids)"
    params = {} if node_ids is None else {"ids": list(node_ids)}
    rows = (await db.execute(text(_INPUTS.format(only=only)), params)).mappings().all()
    out: dict[int, Coverage] = {}
    for r in rows:
        nid = int(r["node_id"])
        if isinstance(lay, Shards):
            shard = f"{nid % lay.total}/{lay.total}"
            alive = (nid % lay.total) in lay.alive
            never = (nid % lay.total) in lay.never
        else:  # no poller ever reported: the poller is not running at all
            shard, alive, never = None, False, False
        out[nid] = classify(
            snmp_items=int(r["snmp_items"]),
            cli_items=int(r["cli_items"]),
            shard_alive=alive,
            mon_status=str(r["mon_status"]),
            last_ok_age_s=float(r["last_ok_age_s"]) if r["last_ok_age_s"] is not None else None,
            min_interval_s=int(r["min_interval"]) if r["min_interval"] is not None else None,
            shard=shard,
            shard_never=never,
        )
    return out


async def summary(db: AsyncSession, expected: int = 0) -> dict[str, object]:
    """For the health API: the shard layout and how many nodes are in each situation."""
    lay = await shards(db, expected)
    per = await of_nodes(db, None, lay)
    counts = dict.fromkeys(LABELS, 0)
    for cov in per.values():
        counts[cov.state] += 1
    return {
        "shards": None
        if lay is None
        else {
            "expected": lay.total,
            "alive": sorted(lay.alive),
            "dead": lay.dead,
            "never_reported": sorted(lay.never),
        },
        "nodes": counts,
    }
