"""Node candidates (ARCHITECTURE 4.7, ADR-026): every source proposes nodes as ``node_candidate``
rows; approving them creates the nodes and queues the same onboarding pipeline.

M4 implements the bulk source: a pasted list or an uploaded CSV with the columns
``ip, nombre, sitio, rol, vendor, modelo, perfil`` (header optional; ``,`` ``;`` or TAB separated).
:func:`preview` validates every line and detects duplicates (IP already a node, or repeated in the
list) WITHOUT creating anything but candidates; :func:`confirm` creates the nodes of the valid ones.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.models import Node, NodeCandidate, Site, SnmpCredential

MAX_LINES = 5000
COLUMNS = ("ip", "nombre", "sitio", "rol", "vendor", "modelo", "perfil")
ALIASES = {
    "ip": "ip", "mgmt_ip": "ip", "direccion": "ip", "dirección": "ip", "address": "ip",
    "nombre": "nombre", "name": "nombre", "hostname": "nombre", "sysname": "nombre",
    "sitio": "sitio", "site": "sitio",
    "rol": "rol", "role": "rol",
    "vendor": "vendor", "fabricante": "vendor", "marca": "vendor",
    "modelo": "modelo", "model": "modelo",
    "perfil": "perfil", "profile": "perfil", "credencial": "perfil", "snmp": "perfil",
}  # fmt: skip


class CandidateError(Exception):
    """User-facing error (message safe to show)."""


class Status:
    PENDING = "pending"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    ADDED = "added"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Defaults:
    site_id: int | None
    role: str
    create_sites: bool = False


def _dialect(text: str) -> str:
    head = text.splitlines()[0] if text.splitlines() else ""
    return max(("\t", ";", ","), key=head.count) if any(c in head for c in "\t;,") else ","


def parse_rows(text: str) -> list[tuple[int, dict[str, str]]]:
    """(line number, {column: value}) for every non-empty, non-comment line."""
    text = text.lstrip("﻿")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise CandidateError("La lista está vacía.")
    if len(lines) > MAX_LINES:
        raise CandidateError(f"Demasiadas líneas ({len(lines)}); máximo {MAX_LINES} por carga.")
    reader = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=_dialect(lines[0])))
    first = [c.strip().lower() for c in reader[0]]
    header: list[str] | None = None
    if first and first[0] in ALIASES and ALIASES[first[0]] == "ip":
        unknown = [c for c in first if c and c not in ALIASES]
        if unknown:
            raise CandidateError(
                f"Columna(s) desconocida(s): {', '.join(unknown)}. Válidas: {', '.join(COLUMNS)}."
            )
        header = [ALIASES.get(c, "") for c in first]
        reader = reader[1:]
    names = header or list(COLUMNS)
    rows: list[tuple[int, dict[str, str]]] = []
    for n, cells in enumerate(reader, start=2 if header else 1):
        row = {
            names[i]: cell.strip() for i, cell in enumerate(cells) if i < len(names) and names[i]
        }
        rows.append((n, row))
    return rows


async def preview(
    db: AsyncSession, text: str, defaults: Defaults, *, user_id: int | None, source: str = "bulk"
) -> str:
    """Validate the list and store one candidate per line. Returns the batch id."""
    rows = parse_rows(text)
    sites = {s.name.lower(): s.id for s in (await db.execute(select(Site))).scalars()}
    creds = {c.name.lower(): c.id for c in (await db.execute(select(SnmpCredential))).scalars()}
    existing = {str(ip) for (ip,) in await db.execute(select(func.host(Node.mgmt_ip)))}
    roles = {r.value.lower(): r.value for r in inv.NodeRole}
    batch = str(uuid.uuid4())
    seen: dict[str, int] = {}
    for line_no, row in rows:
        problems: list[str] = []
        status = Status.PENDING
        ip: str | None = None
        try:
            ip = inv.normalize_ip(row.get("ip", ""))
        except inv.InventoryError as exc:
            problems.append(str(exc))
        site_name = row.get("sitio", "")
        site_id = sites.get(site_name.lower()) if site_name else defaults.site_id
        if site_name and site_id is None and not defaults.create_sites:
            problems.append(f"el sitio «{site_name}» no existe")
        if not site_name and site_id is None:
            problems.append("sin sitio (indique la columna sitio o un sitio por defecto)")
        role = roles.get(row.get("rol", "").lower()) if row.get("rol") else defaults.role
        if role is None:
            problems.append(f"rol desconocido «{row.get('rol')}» ({', '.join(roles.values())})")
        cred_name = row.get("perfil", "")
        cred_id = creds.get(cred_name.lower()) if cred_name else None
        if cred_name and cred_id is None:
            problems.append(f"el perfil SNMP «{cred_name}» no existe")
        if problems:
            status = Status.INVALID
        elif ip in existing:
            status, problems = Status.DUPLICATE, ["ya existe un nodo con esa IP"]
        elif ip in seen:
            status, problems = Status.DUPLICATE, [f"IP repetida (línea {seen[ip]})"]
        if ip and ip not in seen:
            seen[ip] = line_no
        db.add(
            NodeCandidate(
                batch=batch,
                source=source,
                line_no=line_no,
                mgmt_ip=ip,
                data={
                    "ip": row.get("ip", ""),
                    "name": row.get("nombre", ""),
                    "site": site_name,
                    "site_id": site_id,
                    "role": role,
                    "hint_vendor": row.get("vendor", ""),
                    "hint_model": row.get("modelo", ""),
                    "credential": cred_name,
                    "credential_id": cred_id,
                },
                status=status,
                problem="; ".join(problems) or None,
                created_by=user_id,
            )
        )
    await db.flush()
    return batch


async def batch_rows(db: AsyncSession, batch: str) -> list[NodeCandidate]:
    return list(
        (
            await db.execute(
                select(NodeCandidate)
                .where(NodeCandidate.batch == batch)
                .order_by(NodeCandidate.line_no, NodeCandidate.id)
            )
        ).scalars()
    )


def counts(rows: list[NodeCandidate]) -> dict[str, int]:
    out = dict.fromkeys(("pending", "invalid", "duplicate", "added", "rejected"), 0)
    for r in rows:
        out[r.status] = out.get(r.status, 0) + 1
    return out


async def confirm(
    db: AsyncSession, batch: str, *, user_id: int | None, create_sites: bool
) -> list[Node]:
    """Create the nodes of the pending candidates of a batch (sites that are missing too, if
    asked). The caller queues the pipeline for the returned nodes and commits."""
    rows = [r for r in await batch_rows(db, batch) if r.status == Status.PENDING]
    if not rows:
        raise CandidateError("No hay candidatos pendientes en esta carga.")
    now = datetime.now(UTC)
    sites = {s.name.lower(): s.id for s in (await db.execute(select(Site))).scalars()}
    created: list[Node] = []
    for cand in rows:
        data: dict[str, Any] = dict(cand.data or {})
        site_id = data.get("site_id")
        site_name = str(data.get("site") or "")
        if site_id is None and site_name:
            site_id = sites.get(site_name.lower())
            if site_id is None and create_sites:
                site = await inv.save_site(db, site=None, name=site_name)
                site_id = sites[site_name.lower()] = site.id
        try:
            if site_id is None:
                raise inv.InventoryError(f"el sitio «{site_name}» no existe")
            async with db.begin_nested():
                node = await inv.create_node(
                    db,
                    mgmt_ip=str(cand.mgmt_ip),
                    site_id=int(site_id),
                    role=inv.NodeRole(data.get("role") or inv.NodeRole.OTHER.value),
                    snmp_credential_id=data.get("credential_id"),
                    hint_vendor=data.get("hint_vendor"),
                    hint_model=data.get("hint_model"),
                )
                if data.get("name"):
                    node.sys_name = str(data["name"])[:255]
                    node.attrs = {**(node.attrs or {}), "given_name": node.sys_name}
        except (inv.InventoryError, ValueError) as exc:
            cand.status = Status.DUPLICATE if "Ya existe" in str(exc) else Status.INVALID
            cand.problem = str(exc)
            continue
        cand.status = Status.ADDED
        cand.node_id = node.id
        cand.decided_by = user_id
        cand.decided_at = now
        created.append(node)
    await db.flush()
    return created


async def reject(db: AsyncSession, batch: str, *, user_id: int | None) -> int:
    rows = [r for r in await batch_rows(db, batch) if r.status == Status.PENDING]
    now = datetime.now(UTC)
    for cand in rows:
        cand.status = Status.REJECTED
        cand.decided_by = user_id
        cand.decided_at = now
    await db.flush()
    return len(rows)
