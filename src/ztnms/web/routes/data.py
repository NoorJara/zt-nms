"""Data view of a node (M6, ADR-035): current values of what the operator activated, and charts of
the stored series. Read-only; the numbers come from the poller."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select

from ztnms.core import auth, charts, series, weekly
from ztnms.core import policy as pol
from ztnms.core.models import CatalogItem, MonitoredItem, Node, NodeComponent
from ztnms.core.series_enums import HEALTHY
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

router = APIRouter(prefix="/inventory")
Viewer = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.view"))]

# Counters are stored as octets/s (or packets/s): show traffic in bit/s.
OCTET_METRICS = {"if.in_octets", "if.out_octets"}
# Metrics drawn together in one chart: (chart id, title, unit, members)
FAMILIES: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("traffic", "Tráfico", "bit/s", ("if.in_octets", "if.out_octets")),
    (
        "errors",
        "Errores y descartes",
        "pkt/s",
        ("if.in_errors", "if.out_errors", "if.in_discards", "if.out_discards"),
    ),
    ("optics", "Potencia óptica", "dBm", ("optic.rx_power", "optic.tx_power")),
]
SHORT = {
    "if.in_octets": "entrada",
    "if.out_octets": "salida",
    "if.in_errors": "errores entrada",
    "if.out_errors": "errores salida",
    "if.in_discards": "descartes entrada",
    "if.out_discards": "descartes salida",
    "optic.rx_power": "Rx",
    "optic.tx_power": "Tx",
}


@dataclass(slots=True)
class Row:
    item: CatalogItem
    mon: MonitoredItem


@dataclass(slots=True)
class Group:
    category: str
    instance: str
    rows: list[Row] = field(default_factory=list)


def parse_range(value: str) -> tuple[str, Any]:
    key = value if value in series.RANGES else "24h"
    return key, series.RANGES[key].delta


async def monitored(db: DB, node_id: int, *, limit: int | None = None) -> list[Row]:
    query = (
        select(CatalogItem, MonitoredItem)
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(
            CatalogItem.node_id == node_id,
            CatalogItem.gone_at.is_(None),
            MonitoredItem.enabled.is_(True),
        )
        .order_by(CatalogItem.category, CatalogItem.instance, CatalogItem.metric_key)
    )
    if limit is not None:
        query = query.limit(limit)
    return [Row(i, m) for i, m in (await db.execute(query)).all()]


def display_value(row: Row) -> str:
    """Current value as text, with its unit (traffic in bit/s)."""
    m, it = row.mon, row.item
    if m.last_text and it.value_type in ("enum", "text"):
        return m.last_text
    if m.last_value is None:
        return "—"
    if it.metric_key in OCTET_METRICS:
        return charts.human(m.last_value * 8, "bit/s")
    return charts.human(m.last_value, it.unit or "")


def health(row: Row) -> str:
    """ok / bad / none for the colour of an enum state."""
    healthy = HEALTHY.get(row.item.metric_key)
    if healthy is None or not row.mon.last_text:
        return "none"
    return "ok" if row.mon.last_text in healthy else "bad"


async def chart_for(
    db: DB,
    rows: list[Row],
    rng: Any,
    *,
    family: tuple[str, str, str, tuple[str, ...]] | None = None,
) -> dict[str, Any] | None:
    """One chart (a family of metrics of one instance, or a single metric)."""
    now = datetime.now(UTC)
    start = now - rng
    if family is not None:
        _fid, title, unit, members = family
        chosen = [r for r in rows if r.item.metric_key in members]
        if not chosen:
            return None
        lines = []
        for r in chosen:
            lines.append(
                charts.Series(
                    SHORT.get(r.item.metric_key, r.item.metric_key),
                    await series.read_series(db, r.item.id, rng, now=now),
                )
            )
        scale = 8.0 if chosen[0].item.metric_key in OCTET_METRICS else 1.0
        return {
            "title": title,
            "svg": charts.line_chart(lines, start, now, unit=unit, title=title, scale=scale,
                                     zero_based=unit != "dBm"),
            "legend": charts.legend(lines),
        }  # fmt: skip
    r = rows[0]
    if r.item.value_type in ("enum", "text"):
        pts = await series.read_status(db, r.item.id, rng, now=now)
        return {
            "title": r.item.metric_key,
            "svg": charts.state_strip(
                pts,
                start,
                now,
                HEALTHY.get(r.item.metric_key, frozenset()),
                title=r.item.metric_key,
            ),
            "legend": None,
        }
    line = charts.Series(r.item.metric_key, await series.read_series(db, r.item.id, rng, now=now))
    return {
        "title": r.item.metric_key,
        "svg": charts.line_chart(
            [line],
            start,
            now,
            unit=r.item.unit or "",
            title=r.item.metric_key,
            zero_based=(r.item.unit or "") in ("%", "bytes"),
        ),
        "legend": None,
    }


async def charts_for_rows(db: DB, rows: list[Row], rng: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    used: set[int] = set()
    for fam in FAMILIES:
        c = await chart_for(db, rows, rng, family=fam)
        if c is not None:
            out.append(c)
            used.update(r.item.id for r in rows if r.item.metric_key in fam[3])
    for r in rows:
        if r.item.id not in used:
            c = await chart_for(db, [r], rng)
            if c is not None:
                out.append(c)
    return out


async def _collection_context(request: Request, db: DB, node: Node) -> dict[str, Any]:
    now = datetime.now(UTC)
    policy = await pol.effective_policy(db, node, get_state(request).settings)
    closed = not weekly.permits(policy.get("poll_window"), now)

    def age(stamp: datetime | None) -> str:
        if stamp is None:
            return "sin muestras"
        minutes = max(0, int((now - stamp).total_seconds() // 60))
        return f"hace {minutes} min" if minutes else "hace menos de 1 min"

    return {"collection_closed": closed, "critical_categories": weekly.CRITICAL, "sample_age": age}


@router.get("/nodes/{node_id}/data")
async def node_data(
    request: Request, db: DB, info: Viewer, node_id: int, range: str = "24h"
) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    key, rng = parse_range(range)
    rows = await monitored(db, node_id)
    groups: dict[tuple[str, str], Group] = {}
    for r in rows:
        g = groups.setdefault(
            (r.item.category, r.item.instance), Group(r.item.category, r.item.instance)
        )
        g.rows.append(r)
    by_cat: dict[str, list[Group]] = defaultdict(list)
    for g in groups.values():
        by_cat[g.category].append(g)
    base_charts: list[dict[str, Any]] = []
    for g in by_cat.get("base", [])[:8]:
        base_charts += await charts_for_rows(db, g.rows, rng)
    last_poll = max((r.mon.last_polled_at for r in rows if r.mon.last_polled_at), default=None)
    return render(
        request,
        "inventory/data.html",
        info,
        node=node,
        range_key=key,
        ranges=series.RANGES,
        rows_total=len(rows),
        by_cat=dict(by_cat),
        categories=[c for c in pol.Category if c.value in by_cat],
        base_charts=base_charts,
        last_poll=last_poll,
        errors=sum(1 for r in rows if r.mon.last_error),
        display_value=display_value,
        health=health,
        **await _collection_context(request, db, node),
    )


@router.get("/nodes/{node_id}/data/instance")
async def instance_data(
    request: Request,
    db: DB,
    info: Viewer,
    node_id: int,
    category: str,
    instance: str,
    range: str = "24h",
) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    key, rng = parse_range(range)
    rows = [
        r
        for r in await monitored(db, node_id)
        if r.item.category == category and r.item.instance == instance
    ]
    if not rows:
        raise HTTPException(404, "Esa instancia no tiene ítems activos.")
    now = datetime.now(UTC)
    state_rows = [r for r in rows if r.item.value_type in ("enum", "text")]
    other_rows = [r for r in rows if r not in state_rows]
    histories = [await _history(db, r, rng, now) for r in state_rows]
    return render(
        request,
        "inventory/data_instance.html",
        info,
        node=node,
        category=category,
        instance=instance,
        range_key=key,
        ranges=series.RANGES,
        rows=rows,
        peer=await _peer(db, node, rows),
        histories=histories,
        charts=await charts_for_rows(db, other_rows, rng),
        utc=fmt_utc,
        every=every,
        display_value=display_value,
        health=health,
        **await _collection_context(request, db, node),
    )


def fmt_utc(stamp: datetime | None) -> str:
    """A date and time with its zone, always explicit (the server keeps UTC)."""
    return "—" if stamp is None else stamp.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def every(seconds: int | None) -> str:
    if not seconds:
        return "—"
    if seconds % 3600 == 0:
        return f"cada {seconds // 3600} h"
    return (
        f"cada {seconds // 60} min" if seconds % 60 == 0 and seconds >= 120 else f"cada {seconds} s"
    )


async def _peer(db: DB, node: Node, rows: list[Row]) -> dict[str, Any] | None:
    """What a BGP neighbour is, from the component the discovery read; None for anything else."""
    bgp = next((r for r in rows if r.item.metric_key == "bgp.peer_state"), None)
    if bgp is None:
        return None
    attrs: dict[str, Any] = {}
    if bgp.item.component_id is not None:
        comp = await db.get(NodeComponent, bgp.item.component_id)
        attrs = dict(comp.attrs or {}) if comp else {}
    remote = attrs.get("remote_as")
    return {"ip": bgp.item.instance, "remote_as": remote, "row": bgp}


async def _history(db: DB, row: Row, rng: Any, now: datetime) -> dict[str, Any]:
    """A state item: its history strip, legend, and the table of what was observed."""
    start = now - rng
    pts = await series.read_status(db, row.item.id, rng, now=now)
    healthy = HEALTHY.get(row.item.metric_key, frozenset())
    svg, legend = charts.state_history(
        pts, start, now, healthy,
        last_seen=row.mon.last_at, interval_s=row.mon.interval_s, title=row.item.metric_key,
    )  # fmt: skip
    table: list[dict[str, Any]] = []
    for i, p in enumerate(pts):
        note = "cambio de estado"
        if i == 0:
            note = (
                "estado vigente al comenzar el período"
                if p.at < start
                else "primera lectura guardada"
            )
        table.append({"at": p.at, "state": p.value, "ok": p.value in healthy, "note": note})
    last = row.mon.last_at
    if pts and last is not None and (last - pts[-1].at).total_seconds() > 1:
        table.append({
            "at": last, "state": pts[-1].value, "ok": pts[-1].value in healthy,
            "note": "última lectura, el estado no cambió",
        })  # fmt: skip
    table.reverse()
    return {"row": row, "svg": svg, "legend": legend, "table": table[:200], "count": len(pts)}
