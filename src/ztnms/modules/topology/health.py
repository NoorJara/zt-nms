"""State of a link's two ends from STORED data (no network I/O): the interface's operStatus and the
Rx power of its optic, taken from the poller's last fresh readings (``monitored_item.last_value``)
or, for operStatus, from the last discovery. The graph colours edges with it and the link panel
prints it: red (down / no light) > orange (degraded power) > green (ok) > grey (no data).

Rx power is judged against the transceiver's own warning limit when the device reports one (as
the validator does) and otherwise against ``ZTNMS_TOPOLOGY_RX_WARN_DBM``; below
``ZTNMS_TOPOLOGY_RX_DEAD_DBM`` there is no light and the link is treated as broken.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.modules.cli.parsers.lldp import canon_if

LEVELS = ("down", "degraded", "ok", "na")  # worst first
LABELS = {"down": "DOWN", "degraded": "DEGRADADO", "ok": "OK", "na": "SIN DATOS"}


@dataclass(frozen=True, slots=True)
class Limits:
    rx_warn_dbm: float = -25.0
    rx_dead_dbm: float = -35.0


@dataclass(frozen=True, slots=True)
class EndData:
    oper: str | None = None  # "up" | "down" | None (unknown)
    rx_dbm: float | None = None
    rx_warn_low: float | None = None  # the transceiver's own warning limit, when it reports one


@dataclass(frozen=True, slots=True)
class Health:
    level: str  # down | degraded | ok | na
    reason: str  # human text, "" when ok / na
    rx_dbm: float | None = None

    @property
    def label(self) -> str:
        return LABELS[self.level]

    def headline(self) -> str:
        """ "DOWN", "DEGRADADO (Rx -38.2 dBm)", "OK" or "SIN DATOS"."""
        if self.level == "degraded" and self.rx_dbm is not None:
            return f"{self.label} (Rx {self.rx_dbm:.1f} dBm)"
        return self.label


def classify_end(ifname: str, data: EndData | None, limits: Limits) -> Health:
    if data is None:
        return Health("na", "")
    if data.oper == "down":
        return Health("down", f"{ifname}: operStatus down")
    rx = data.rx_dbm
    if rx is not None:
        if rx < limits.rx_dead_dbm:
            return Health("down", f"{ifname}: sin luz (Rx {rx:.1f} dBm)", rx)
        floor = data.rx_warn_low if data.rx_warn_low is not None else limits.rx_warn_dbm
        if rx < floor:
            return Health("degraded", f"{ifname}: Rx {rx:.1f} dBm bajo el aviso ({floor:.1f})", rx)
        return Health("ok", "", rx)
    return Health("ok", "") if data.oper == "up" else Health("na", "")


def combine(ends: Iterable[Health]) -> Health:
    """The worst of the ends; a link with no data on any end is "SIN DATOS"."""
    ends = list(ends)
    for level in LEVELS[:2]:
        worst = [h for h in ends if h.level == level]
        if worst:
            reasons = "; ".join(h.reason for h in worst if h.reason)
            rx = min((h.rx_dbm for h in worst if h.rx_dbm is not None), default=None)
            return Health(level, reasons, rx)
    if any(h.level == "ok" for h in ends):
        rx = min((h.rx_dbm for h in ends if h.rx_dbm is not None), default=None)
        return Health("ok", "", rx)
    return Health("na", "")


async def load_ends(db: AsyncSession, node_ids: Iterable[int]) -> dict[tuple[int, str], EndData]:
    """(node_id, canonical interface name) -> operStatus and Rx of the interfaces of these nodes."""
    ids = sorted(set(node_ids))
    if not ids:
        return {}
    oper_state = {1: "up", 2: "down", 7: "down"}  # 7 = lowerLayerDown
    oper: dict[tuple[int, str], str | None] = {}
    for node_id, key, attrs_oper in await db.execute(
        text(
            "SELECT node_id, key, attrs->>'oper' FROM node_component "
            "WHERE kind = 'interface' AND valid_to IS NULL AND node_id = ANY(:ids)"
        ),
        {"ids": ids},
    ):
        try:
            oper[(node_id, canon_if(key))] = oper_state.get(int(attrs_oper))
        except (TypeError, ValueError):
            oper[(node_id, canon_if(key))] = None
    rx: dict[tuple[int, str], tuple[float, float | None]] = {}
    live = await db.execute(
        text(
            "SELECT c.node_id, c.metric_key, c.instance, m.last_value, "
            "(c.attrs->'thresholds'->>'warn_low')::float8 "
            "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
            "WHERE m.enabled AND c.gone_at IS NULL AND m.last_value IS NOT NULL "
            "AND m.last_at > now() - interval '30 minutes' AND c.node_id = ANY(:ids) "
            "AND c.metric_key IN ('optic.rx_power', 'if.oper_status')"
        ),
        {"ids": ids},
    )
    for node_id, metric, instance, value, warn_low in live:
        key = (node_id, canon_if((instance or "").split(" ")[0]))
        if metric == "if.oper_status":  # the poller's reading beats the last discovery's
            oper[(node_id, canon_if(instance or ""))] = oper_state.get(int(value))
        else:
            rx[key] = (float(value), warn_low)
    out: dict[tuple[int, str], EndData] = {}
    for key in oper.keys() | rx.keys():
        reading = rx.get(key)
        out[key] = EndData(
            oper.get(key), reading[0] if reading else None, reading[1] if reading else None
        )
    return out


def end_health(
    ends: dict[tuple[int, str], EndData], node_id: int | None, ifname: str, limits: Limits
) -> Health:
    if node_id is None:
        return Health("na", "")
    return classify_end(ifname, ends.get((node_id, canon_if(ifname))), limits)


def as_dict(h: Health) -> dict[str, Any]:
    return {"status": h.label, "level": h.level, "reason": h.reason, "rx_dbm": h.rx_dbm}
