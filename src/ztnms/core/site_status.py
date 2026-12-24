"""State of a POP, aggregated from what zt-nms already knows of its nodes (D1, ADR-048).

Nothing is queried on the network and nothing is invented: it reads ``node.mon_status`` (kept by
the poller / status check) and the open alerts of the POP's nodes. The internal node is left out.

Rule (approved by the operator):

* only nodes that are being measured count (``up`` / ``warning`` / ``down``); the ``unmonitored``
  ones are counted apart and never make a POP look healthy or broken;
* ``down``    - EVERY measured node is down;
* ``partial`` - at least one measured node is down, but not all;
* ``warn``    - none is down, but some node is in warning or has an open alert;
* ``ok``      - measured, no node down or in warning and no open alert;
* ``unknown`` - the POP has nodes but none is measured; ``empty`` - the POP has no nodes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.i18n import translate_text as _t

LABELS: Final = {
    "down": "Caído",
    "partial": "Parcial",
    "warn": "Con alertas",
    "ok": "OK",
    "unknown": "Sin datos",
    "empty": "Sin nodos",
}
# same visual levels as the node status (lv-ok / lv-warn / lv-down / lv-na)
LEVELS: Final = {
    "down": "down",
    "partial": "down",
    "warn": "warn",
    "ok": "ok",
    "unknown": "na",
    "empty": "na",
}
COLORS: Final = {"down": "#b42318", "partial": "#e4572e", "warn": "#b7791f", "ok": "#1f7a3a"}
NEUTRAL: Final = "#667085"


@dataclass(frozen=True, slots=True)
class SiteState:
    state: str
    nodes: int = 0
    up: int = 0
    warning: int = 0
    down: int = 0
    unmonitored: int = 0
    alerts: int = 0  # open (not resolved) alerts of the POP's nodes

    @property
    def label(self) -> str:
        return LABELS[self.state]

    @property
    def level(self) -> str:
        return LEVELS[self.state]

    @property
    def color(self) -> str:
        return COLORS.get(self.state, NEUTRAL)

    @property
    def detail(self) -> str:
        """One line for a tooltip: how the state came out."""
        if not self.nodes:
            return _t("El POP no tiene nodos.")
        parts = [f"{self.nodes} {_t('nodo(s)')}"]
        for n, name in (
            (self.down, "caídos"),
            (self.warning, "en warning"),
            (self.up, "arriba"),
            (self.unmonitored, "sin monitorear"),
        ):
            if n:
                parts.append(f"{n} {_t(name)}")
        if self.alerts:
            parts.append(f"{self.alerts} {_t('alerta(s) abierta(s)')}")
        return ", ".join(parts)

    def as_dict(self) -> dict[str, int | str]:
        return {
            "state": self.state,
            "label": self.label,
            "nodes": self.nodes,
            "up": self.up,
            "warning": self.warning,
            "down": self.down,
            "unmonitored": self.unmonitored,
            "alerts": self.alerts,
        }


def classify(*, up: int, warning: int, down: int, unmonitored: int, alerts: int) -> SiteState:
    """The state from the counts of a POP's nodes (the rule in the module docstring)."""
    nodes = up + warning + down + unmonitored
    measured = up + warning + down
    if nodes == 0:
        state = "empty"
    elif measured == 0:
        state = "unknown"
    elif down == measured:
        state = "down"
    elif down:
        state = "partial"
    elif warning or alerts:
        state = "warn"
    else:
        state = "ok"
    return SiteState(state, nodes, up, warning, down, unmonitored, alerts)


_NODES = """
SELECT site_id,
       count(*) FILTER (WHERE mon_status = 'up') AS up,
       count(*) FILTER (WHERE mon_status = 'warning') AS warning,
       count(*) FILTER (WHERE mon_status = 'down') AS down,
       count(*) FILTER (WHERE mon_status NOT IN ('up', 'warning', 'down')) AS unmonitored
FROM node
WHERE origin <> 'internal' AND site_id IS NOT NULL{only}
GROUP BY site_id
"""
_ALERTS = """
SELECT n.site_id, count(*) AS alerts
FROM alert a JOIN node n ON n.id = a.node_id
WHERE a.state <> 'resolved' AND n.origin <> 'internal' AND n.site_id IS NOT NULL{only}
GROUP BY n.site_id
"""


async def states(db: AsyncSession, site_ids: list[int] | None = None) -> dict[int, SiteState]:
    """State of the given POPs (all of them when ``site_ids`` is None); a POP without nodes is
    ``empty`` only when asked for by id. Two grouped queries, whatever the number of POPs."""
    if site_ids is not None and not site_ids:
        return {}
    only_n = "" if site_ids is None else " AND site_id = ANY(:ids)"
    only_a = "" if site_ids is None else " AND n.site_id = ANY(:ids)"
    params = {} if site_ids is None else {"ids": list(site_ids)}
    rows = (await db.execute(text(_NODES.format(only=only_n)), params)).all()
    open_alerts = {
        int(r.site_id): int(r.alerts)
        for r in (await db.execute(text(_ALERTS.format(only=only_a)), params)).all()
    }
    out = {
        int(r.site_id): classify(
            up=int(r.up),
            warning=int(r.warning),
            down=int(r.down),
            unmonitored=int(r.unmonitored),
            alerts=open_alerts.get(int(r.site_id), 0),
        )
        for r in rows
    }
    for sid in site_ids or []:
        out.setdefault(sid, classify(up=0, warning=0, down=0, unmonitored=0, alerts=0))
    return out


async def summary(db: AsyncSession) -> dict[str, int]:
    """How many POPs are in each state (the POPs with nodes, plus the empty ones by count)."""
    counts = dict.fromkeys(LABELS, 0)
    for st in (await states(db)).values():
        counts[st.state] += 1
    return counts
