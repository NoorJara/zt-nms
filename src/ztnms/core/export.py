"""Inventory export (ADR-023): nodes, sites, components and interfaces to CSV and Excel, with the
filters of the node list (site, vendor, role). Excel uses openpyxl (ADR-031 D6). Cells that could
be read as formulas are neutralised.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Node, NodeComponent, Site

Table = tuple[list[str], list[list[Any]]]
SHEETS = ("nodes", "sites", "components", "interfaces")
TITLES = {
    "nodes": "Nodos",
    "sites": "Sitios",
    "components": "Componentes",
    "interfaces": "Interfaces",
}


@dataclass(frozen=True, slots=True)
class Filter:
    site_id: int | None = None
    vendor: str = ""
    role: str = ""

    def apply(self, stmt: Any) -> Any:
        stmt = stmt.where(Node.origin != "internal")  # never the system's own node
        if self.site_id is not None:
            stmt = stmt.where(Node.site_id == self.site_id)
        if self.vendor:
            stmt = stmt.where(func.lower(Node.vendor) == self.vendor.lower())
        if self.role:
            stmt = stmt.where(Node.role == self.role)
        return stmt


def safe(value: Any) -> Any:
    """Neutralise spreadsheet formula injection (=, +, -, @ at the start of a text cell)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _ts(value: Any) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value is not None else ""


async def nodes_table(db: AsyncSession, flt: Filter) -> Table:
    stmt = flt.apply(
        select(Node, Site.name).join(Site, Site.id == Node.site_id).order_by(Site.name, Node.id)
    )
    head = [
        "IP",
        "Nombre",
        "sysName",
        "Sitio",
        "Rol",
        "Vendor",
        "Familia",
        "Modelo",
        "SO",
        "Versión",
        "Release",
        "Perfil",
        "sysObjectID",
        "Estado",
        "Último discovery",
        "Agregado",
        "Tipo de nodo",
        "IP safe",
    ]
    rows = []
    for n, site in await db.execute(stmt):
        fp = (n.attrs or {}).get("fingerprint", {})
        rows.append(
            [
                str(n.mgmt_ip),
                n.display_name or n.sys_name or "",  # the operator's name, else the sysName
                n.sys_name or "",  # as discovered, kept as a reference
                site,
                n.role,
                n.vendor or "",
                fp.get("family_label") or n.family or "",
                n.model or "",
                n.os or "",
                n.os_version or "",
                fp.get("os_release") or "",
                n.profile_id or "",
                n.sys_object_id or "",
                n.status,
                _ts(n.last_discovery_at),
                _ts(n.created_at),
                n.tipo or "",
                str(n.safe_ip) if n.safe_ip is not None else "",
            ]
        )
    return head, rows


async def sites_table(db: AsyncSession, flt: Filter) -> Table:
    counts = dict(
        (
            await db.execute(flt.apply(select(Node.site_id, func.count()).group_by(Node.site_id)))
        ).all()
    )
    stmt = select(Site).where(Site.attrs["internal"].astext.is_(None)).order_by(Site.name)
    if flt.site_id is not None:
        stmt = stmt.where(Site.id == flt.site_id)
    rows = [
        [
            s.nemonico or "",
            s.name,
            s.tipo or "",
            s.region or "",
            s.comuna or "",
            s.direccion or "",
            s.lat if s.lat is not None else "",
            s.lon if s.lon is not None else "",
            counts.get(s.id, 0),
        ]
        for s in (await db.execute(stmt)).scalars()
        if not (flt.vendor or flt.role) or counts.get(s.id)
    ]
    # Headers that the import recognises: export, edit in Excel and import again (modo «solo POPs»).
    head = [
        "POP",
        "Nombre del POP",
        "Tipo",
        "Región",
        "Comuna",
        "Dirección del POP",
        "Latitud",
        "Longitud",
        "Nodos",
    ]
    return head, rows


async def _components(db: AsyncSession, flt: Filter, *, interfaces: bool) -> Any:
    stmt = (
        select(NodeComponent, Node, Site.name)
        .join(Node, Node.id == NodeComponent.node_id)
        .join(Site, Site.id == Node.site_id)
        .where(NodeComponent.valid_to.is_(None))
        .order_by(Site.name, Node.id, NodeComponent.kind, NodeComponent.id)
    )
    kind = NodeComponent.kind == "interface"
    return await db.execute(flt.apply(stmt.where(kind if interfaces else ~kind)))


async def components_table(db: AsyncSession, flt: Filter) -> Table:
    head = [
        "Nodo (IP)",
        "Nodo",
        "Sitio",
        "Tipo",
        "Componente",
        "Índice",
        "Descripción",
        "Modelo",
        "Número de serie",
        "Visto desde",
    ]
    rows = []
    for c, n, site in await _components(db, flt, interfaces=False):
        a = c.attrs or {}
        rows.append(
            [
                str(n.mgmt_ip),
                n.display_name or n.sys_name or "",
                site,
                c.kind,
                c.name or c.key,
                c.snmp_index or "",
                a.get("descr") or "",
                a.get("model") or a.get("part_number") or "",
                a.get("serial") or "",
                _ts(c.valid_from),
            ]
        )
    return head, rows


async def interfaces_table(db: AsyncSession, flt: Filter) -> Table:
    head = [
        "Nodo (IP)",
        "Nodo",
        "Sitio",
        "Interfaz",
        "Descripción",
        "Alias",
        "ifIndex",
        "ifType",
        "Velocidad (Mbps)",
        "Admin",
        "Oper",
        "Física",
        "Con tráfico",
        "Vecino LLDP",
    ]
    state: dict[Any, str] = {1: "up", 2: "down", 3: "testing"}
    yes: dict[Any, str] = {True: "sí", False: "no"}
    rows = []
    for c, n, site in await _components(db, flt, interfaces=True):
        a = c.attrs or {}
        rows.append(
            [
                str(n.mgmt_ip),
                n.display_name or n.sys_name or "",
                site,
                c.key,
                a.get("descr") or "",
                a.get("alias") or "",
                c.snmp_index or "",
                a.get("type") or "",
                a.get("high_speed") if a.get("high_speed") is not None else "",
                state.get(a.get("admin"), a.get("admin") or ""),
                state.get(a.get("oper"), a.get("oper") or ""),
                yes.get(a.get("physical"), ""),
                yes.get(a.get("traffic"), ""),
                yes[bool(a.get("lldp_neighbor"))],
            ]
        )
    return head, rows


BUILDERS = {
    "nodes": nodes_table,
    "sites": sites_table,
    "components": components_table,
    "interfaces": interfaces_table,
}


def to_csv(table: Table) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(table[0])
    writer.writerows([[safe(v) for v in row] for row in table[1]])
    return ("﻿" + out.getvalue()).encode("utf-8")  # BOM: Excel opens it as UTF-8


def to_xlsx(tables: Sequence[tuple[str, Table]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook(write_only=False)
    wb.remove(wb.active)  # type: ignore[arg-type]
    for name, (head, rows) in tables:
        ws = wb.create_sheet(TITLES.get(name, name))
        ws.append(head)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        widths = [len(h) for h in head]
        for row in rows:
            ws.append([safe(v) for v in row])
            for i, v in enumerate(row):
                widths[i] = min(60, max(widths[i], len(str(v))))
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w + 2
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
