"""Interfaces of one node for its detail page: a summary (total / active / with errors / degraded
optical power) and the table those counters filter. Read-only over what discovery and the poller
already stored; the definitions are the dashboard's, restricted to one node.

* **active**         operationally up at the last discovery (``oper == 1``);
* **errors**         the poller's last fresh reading of an error/discard counter is above zero;
* **degraded_power** the interface's optic is outside its OWN warning limits (last fresh reading).

``errors`` / ``degraded_power`` are ``None`` (not zero) while nothing of that kind is polled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

FILTERS = ("all", "active", "errors", "degraded_power")
ERROR_KEYS = frozenset({"if.in_errors", "if.out_errors", "if.in_discards", "if.out_discards"})
OPTIC_KEYS = frozenset({"optic.rx_power", "optic.tx_power"})


@dataclass(slots=True)
class IfRow:
    name: str
    alias: str
    descr: str
    admin: int | None
    oper: int | None
    speed_mbps: int | None
    active: bool
    errors: bool | None  # None: this interface has no polled error counters
    degraded_power: bool | None  # None: no polled optic for this interface
    rx: float | None = None
    tx: float | None = None
    orphan: bool = False  # readings exist but the node's inventory has no row for this port


@dataclass(slots=True)
class Summary:
    total: int
    active: int
    errors: int | None
    degraded_power: int | None
    rows: list[IfRow] = field(default_factory=list)

    def counts(self) -> dict[str, int | None]:
        return {
            "all": self.total,
            "active": self.active,
            "errors": self.errors,
            "degraded_power": self.degraded_power,
        }


def normalize_filter(value: str | None) -> str:
    """A known filter, or ``all``. The same filter twice means "clear it" (decided by the page)."""
    return value if value in FILTERS else "all"


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _outside(value: float, thresholds: dict[str, Any]) -> bool:
    low, high = thresholds.get("warn_low"), thresholds.get("warn_high")
    return (low is not None and value < float(low)) or (high is not None and value > float(high))


async def summary(db: AsyncSession, node_id: int) -> Summary:
    comps = (
        await db.execute(
            text(
                "SELECT key, attrs FROM node_component WHERE node_id = :n AND kind = 'interface' "
                "AND valid_to IS NULL ORDER BY key"
            ),
            {"n": node_id},
        )
    ).all()
    live = (
        await db.execute(
            text(
                "SELECT c.metric_key, c.instance, m.last_value, c.attrs->'thresholds' AS th "
                "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
                "WHERE c.node_id = :n AND m.enabled AND c.gone_at IS NULL "
                "AND m.last_at > now() - interval '30 minutes'"  # same freshness as the dashboard
            ),
            {"n": node_id},
        )
    ).all()
    error_seen: set[str] = set()  # interfaces with polled error counters
    error_bad: dict[str, str] = {}  # lower-case name -> name as reported
    optic_seen: set[str] = set()
    optic_bad: dict[str, str] = {}
    power: dict[tuple[str, str], float] = {}
    for metric, instance, value, thresholds in live:
        if value is None:
            continue
        iface = (instance or "").split(" ")[0].lower()
        if metric in ERROR_KEYS:
            error_seen.add((instance or "").lower())
            if value > 0:
                error_bad[(instance or "").lower()] = instance or ""
        elif metric in OPTIC_KEYS:
            optic_seen.add(iface)
            if thresholds and _outside(float(value), thresholds):
                optic_bad[iface] = (instance or "").split(" ")[0]
            power[(iface, "rx" if metric.endswith("rx_power") else "tx")] = float(value)
    rows: list[IfRow] = []
    for key, attrs in comps:
        attrs = attrs or {}
        low = key.lower()
        oper = _int(attrs.get("oper"))
        speed = _int(attrs.get("high_speed")) or (
            (_int(attrs.get("speed")) or 0) // 1_000_000 or None
        )
        rows.append(
            IfRow(
                name=key,
                alias=str(attrs.get("alias") or ""),
                descr=str(attrs.get("descr") or ""),
                admin=_int(attrs.get("admin")),
                oper=oper,
                speed_mbps=speed,
                active=oper == 1,
                errors=(low in error_bad) if low in error_seen else None,
                degraded_power=(low in optic_bad) if low in optic_seen else None,
                rx=power.get((low, "rx")),
                tx=power.get((low, "tx")),
            )
        )
    inventoried = len(rows)
    known = {k.lower() for k, _a in comps}
    # ports with a problem reading but no inventory row (e.g. a transceiver whose port the node's
    # ifTable did not list): they still count as interfaces with a problem, like on the home page
    for low in sorted((error_bad.keys() | optic_bad.keys()) - known):
        rows.append(
            IfRow(
                name=error_bad.get(low) or optic_bad[low],
                alias="sin ficha de interfaz (el nodo no la lista en su ifTable)",
                descr="",
                admin=None,
                oper=None,
                speed_mbps=None,
                active=False,
                errors=True if low in error_bad else None,
                degraded_power=True if low in optic_bad else None,
                rx=power.get((low, "rx")),
                tx=power.get((low, "tx")),
                orphan=True,
            )
        )
    return Summary(
        total=inventoried,
        active=sum(r.active for r in rows),
        errors=sum(bool(r.errors) for r in rows) if error_seen else None,
        degraded_power=sum(bool(r.degraded_power) for r in rows) if optic_seen else None,
        rows=rows,
    )


def apply_filter(rows: list[IfRow], name: str) -> list[IfRow]:
    if name == "active":
        return [r for r in rows if r.active]
    if name == "errors":
        return [r for r in rows if r.errors]
    if name == "degraded_power":
        return [r for r in rows if r.degraded_power]
    return [r for r in rows if not r.orphan]  # "all" = the node's inventory


# --- All nodes (home page counters) ---------------------------------------------------------------


@dataclass(slots=True)
class GlobalRow:
    node_id: int
    node: str
    pop: str | None
    row: IfRow


@dataclass(slots=True)
class GlobalPage:
    rows: list[GlobalRow]
    total: int
    page: int
    per_page: int


async def bad_pairs(
    db: AsyncSession,
) -> tuple[dict[tuple[int, str], str], dict[tuple[int, str], str]]:
    """(node_id, interface) pairs whose last fresh reading is an error / a degraded optic.

    The same definitions as the per-node summary, for every node at once (only polled items)."""
    live = (
        await db.execute(
            text(
                "SELECT c.node_id, c.metric_key, c.instance, m.last_value, c.attrs->'thresholds' "
                "FROM monitored_item m JOIN catalog_item c ON c.id = m.catalog_item_id "
                "WHERE m.enabled AND c.gone_at IS NULL AND m.last_value IS NOT NULL "
                "AND m.last_at > now() - interval '30 minutes' "
                "AND c.metric_key = ANY(:keys)"
            ),
            {"keys": sorted(ERROR_KEYS | OPTIC_KEYS)},
        )
    ).all()
    errors: dict[tuple[int, str], str] = {}
    optics: dict[tuple[int, str], str] = {}
    for node_id, metric, instance, value, thresholds in live:
        if metric in ERROR_KEYS and value > 0:
            errors[(node_id, (instance or "").lower())] = instance or ""
        elif metric in OPTIC_KEYS and thresholds and _outside(float(value), thresholds):
            first = (instance or "").split(" ")[0]
            optics[(node_id, first.lower())] = first
    return errors, optics


async def global_page(
    db: AsyncSession, flt: str, *, page: int = 1, per_page: int = 50
) -> GlobalPage:
    """Interfaces of ALL nodes for one filter (all, active, errors, degraded_power), paginated.

    ``errors`` / ``degraded_power`` list every interface that has a problem reading, INCLUDING ports
    that have readings (an optic, an error counter) but no row in the node's interface inventory (a
    transceiver whose port the node's ifTable did not list): they are shown with "sin ficha".
    That keeps this table equal to the home counter, which counts unique interfaces."""
    flt = normalize_filter(flt)
    per_page = max(10, min(per_page, 500))
    page = max(1, page)
    errors, optics = await bad_pairs(db)
    where = "c.kind = 'interface' AND c.valid_to IS NULL"
    params: dict[str, Any] = {}
    pairs: dict[tuple[int, str], str] = {}
    if flt == "active":
        where += " AND c.attrs->>'oper' = '1'"
    elif flt in ("errors", "degraded_power"):
        pairs = errors if flt == "errors" else optics
        if not pairs:
            return GlobalPage([], 0, page, per_page)
        where += (
            " AND (c.node_id, lower(c.key)) IN (SELECT * FROM unnest(CAST(:nodes AS int[]), "
            "CAST(:names AS text[])))"
        )
        params["nodes"] = [n for n, _i in pairs]
        params["names"] = [i for _n, i in pairs]
    matched_total = int(
        (
            await db.execute(
                text(f"SELECT count(*) FROM node_component c WHERE {where}"),  # noqa: S608
                params,
            )
        ).scalar_one()
    )
    start = (page - 1) * per_page
    found = (
        await db.execute(
            text(
                "SELECT c.node_id, c.key, c.attrs, n.display_name, n.sys_name, host(n.mgmt_ip), "  # noqa: S608
                "s.nemonico FROM node_component c JOIN node n ON n.id = c.node_id "
                "LEFT JOIN site s ON s.id = n.site_id "
                f"WHERE {where} ORDER BY coalesce(n.display_name, n.sys_name, host(n.mgmt_ip)), "
                "c.key LIMIT :lim OFFSET :off"
            ),
            {**params, "lim": per_page, "off": start},
        )
    ).all()
    rows: list[GlobalRow] = []
    seen: set[tuple[int, str]] = set()
    for node_id, key, attrs, display, sysname, ip, pop in found:
        attrs = attrs or {}
        low = key.lower()
        oper = _int(attrs.get("oper"))
        rows.append(
            GlobalRow(
                node_id=node_id,
                node=display or sysname or ip,
                pop=pop,
                row=IfRow(
                    name=key,
                    alias=str(attrs.get("alias") or ""),
                    descr=str(attrs.get("descr") or ""),
                    admin=_int(attrs.get("admin")),
                    oper=oper,
                    speed_mbps=None,
                    active=oper == 1,
                    errors=True if (node_id, low) in errors else None,
                    degraded_power=True if (node_id, low) in optics else None,
                ),
            )
        )
        seen.add((node_id, low))
    total = matched_total
    if pairs:
        # ports with a problem reading and no inventory row: appended after the inventoried ones
        have = {
            (n, k.lower())
            for n, k in (
                await db.execute(
                    text(
                        "SELECT node_id, key FROM node_component WHERE kind = 'interface' "
                        "AND valid_to IS NULL AND node_id = ANY(:ids)"
                    ),
                    {"ids": sorted({n for n, _i in pairs})},
                )
            ).all()
        }
        orphans = sorted((p for p in pairs if p not in have), key=lambda p: (p[0], p[1]))
        total = matched_total + len(orphans)
        room = per_page - len(rows)
        skip = max(0, start - matched_total)
        take = orphans[skip : skip + room] if room > 0 else []
        if take:
            info = {
                nid: (disp or sysn or ip, pop)
                for nid, disp, sysn, ip, pop in (
                    await db.execute(
                        text(
                            "SELECT n.id, n.display_name, n.sys_name, host(n.mgmt_ip), s.nemonico "
                            "FROM node n LEFT JOIN site s ON s.id = n.site_id "
                            "WHERE n.id = ANY(:ids)"
                        ),
                        {"ids": sorted({n for n, _i in take})},
                    )
                ).all()
            }
            for node_id, low in take:
                label, pop = info[node_id]
                rows.append(
                    GlobalRow(
                        node_id=node_id,
                        node=label,
                        pop=pop,
                        row=IfRow(
                            name=pairs[(node_id, low)],
                            alias="sin ficha de interfaz (el nodo no la lista en su ifTable)",
                            descr="",
                            admin=None,
                            oper=None,
                            speed_mbps=None,
                            active=False,
                            errors=True if (node_id, low) in errors else None,
                            degraded_power=True if (node_id, low) in optics else None,
                        ),
                    )
                )
    return GlobalPage(rows, total, page, per_page)
