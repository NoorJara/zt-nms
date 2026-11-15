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
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core import nemonico_rules, pops
from ztnms.core.models import (
    ImportUpload,
    Node,
    NodeCandidate,
    PopType,
    Site,
    SnmpCredential,
)
from ztnms.core.xlsx_reader import Sheet

MAX_LINES = 5000
COLUMNS = ("ip", "nombre", "sitio", "rol", "vendor", "modelo", "perfil")  # positional, no header
# Extra columns that only make sense WITH a header: they complete the POP of the row.
POP_COLUMNS = ("tipo", "lat", "lon", "pop_nombre", "region", "comuna", "direccion_pop")
ALL_COLUMNS = COLUMNS + POP_COLUMNS
ALIASES = {
    "ip": "ip", "mgmt_ip": "ip", "direccion": "ip", "dirección": "ip", "address": "ip",
    "nombre": "nombre", "name": "nombre", "hostname": "nombre", "sysname": "nombre",
    # «sitio» is the POP: its mnemonic (FS764) or, for old lists, its name
    "sitio": "sitio", "site": "sitio", "pop": "sitio", "nemonico": "sitio", "nemónico": "sitio",
    "rol": "rol", "role": "rol",
    "vendor": "vendor", "fabricante": "vendor", "marca": "vendor",
    "modelo": "modelo", "model": "modelo",
    "perfil": "perfil", "profile": "perfil", "credencial": "perfil", "snmp": "perfil",
    "tipo": "tipo", "tipo_pop": "tipo", "tipo pop": "tipo",
    "lat": "lat", "latitud": "lat", "latitude": "lat",
    "lon": "lon", "lng": "lon", "longitud": "lon", "longitude": "lon",
    "pop_nombre": "pop_nombre", "nombre_pop": "pop_nombre", "nombre del pop": "pop_nombre",
    "region": "region", "región": "region", "comuna": "comuna",
    "direccion_pop": "direccion_pop", "dirección del pop": "direccion_pop",
}  # fmt: skip


class CandidateError(Exception):
    """User-facing error (message safe to show)."""


def _coord_value(text: str) -> float | None:
    """A latitude/longitude typed in a sheet: decimal comma, unicode minus and spaces tolerated."""
    cleaned = text.strip().replace("\u2212", "-").replace(",", ".").replace(" ", "")
    return float(cleaned) if cleaned else None


def parse_coords(lat_text: str, lon_text: str) -> tuple[float | None, float | None, list[str]]:
    """(lat, lon, notes). Invalid or half-filled coordinates raise ``ValueError`` / ``PopError``; a
    point that is valid but outside Chile only adds a note (maybe swapped latitude/longitude)."""
    lat, lon = _coord_value(lat_text), _coord_value(lon_text)
    if lat is None and lon is None:
        return None, None, []
    pops.validate_coords(lat, lon)
    notes = []
    note = pops.outside_chile(lat, lon) if lat is not None and lon is not None else None
    if note:
        notes.append(note)
    return lat, lon, notes


def sheet_from_text(text: str) -> Sheet:
    """A pasted list WITH a header row as a sheet (to map its columns like an Excel file)."""
    import hashlib

    text = text.lstrip("\ufeff")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if len(lines) < 2:
        raise CandidateError("Pegue una fila de encabezado y al menos una fila de datos.")
    if len(lines) > MAX_LINES + 1:
        raise CandidateError(f"Demasiadas líneas ({len(lines)}); máximo {MAX_LINES} por carga.")
    grid = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=_dialect(lines[0])))
    columns = [c.strip() for c in grid[0]]
    width = len(columns)
    rows = [[c.strip() for c in (r + [""] * width)[:width]] for r in grid[1:]]
    data = text.encode()
    return Sheet(
        name="lista pegada",
        columns=columns,
        rows=rows,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )


class Status:
    PENDING = "pending"
    INVALID = "invalid"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"  # exists with other data (another POP): skipped unless "update"
    ADDED = "added"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Defaults:
    site_id: int | None
    role: str
    create_sites: bool = False
    overwrite_coords: bool = False  # replace the coordinates a POP already has (with a preview)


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
                f"Columna(s) desconocida(s): {', '.join(unknown)}. "
                f"Válidas: {', '.join(ALL_COLUMNS)}."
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
    all_sites = list((await db.execute(select(Site))).scalars())
    sites = {s.name.lower(): s.id for s in all_sites}
    by_nem = {s.nemonico: s for s in all_sites if s.nemonico}
    types = {t.code for t in (await db.execute(select(PopType))).scalars()}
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
        notes: list[str] = []
        site_id = None
        if site_name:
            nem = pops.normalize_nemonico(
                site_name
            )  # the POP's mnemonic, else (old lists) its name
            by_code = by_nem.get(nem) if nem else None
            site_id = by_code.id if by_code is not None else sites.get(site_name.lower())
        else:
            site_id = defaults.site_id
        if site_name and site_id is None and not defaults.create_sites:
            problems.append(f"el POP «{site_name}» no existe")
        if not site_name and site_id is None:
            problems.append("sin POP (indique la columna pop o un POP por defecto)")
        pop_fields: dict[str, Any] = {
            "name": row.get("pop_nombre", ""),
            "tipo": row.get("tipo", "").upper(),
            "region": row.get("region", ""),
            "comuna": row.get("comuna", ""),
            "direccion": row.get("direccion_pop", ""),
            "lat": None,
            "lon": None,
        }
        try:
            pop_fields["lat"], pop_fields["lon"], coord_notes = parse_coords(
                row.get("lat", ""), row.get("lon", "")
            )
            notes += coord_notes
        except (ValueError, pops.PopError) as exc:
            problems.append(f"coordenadas: {exc}")
        if pop_fields["tipo"] and pop_fields["tipo"] not in types:
            notes.append(f"tipo «{pop_fields['tipo']}» no existe: se ignora")
            pop_fields["tipo"] = ""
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
                    "pop": pop_fields,
                    "overwrite_coords": defaults.overwrite_coords,
                    "notes": notes,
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
    out = dict.fromkeys(("pending", "invalid", "duplicate", "conflict", "added", "rejected"), 0)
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
    if any((r.data or {}).get("kind") for r in rows):  # a mapped (Excel) import
        return await _confirm_import(db, rows, user_id=user_id, now=now)
    all_sites = list((await db.execute(select(Site))).scalars())
    sites = {s.name.lower(): s.id for s in all_sites}
    by_nem = {s.nemonico: s.id for s in all_sites if s.nemonico}
    created: list[Node] = []
    for cand in rows:
        data: dict[str, Any] = dict(cand.data or {})
        site_id = data.get("site_id")
        site_name = str(data.get("site") or "")
        fields = data.get("pop") or {}
        if site_id is None and site_name:
            nem = pops.normalize_nemonico(site_name)
            site_id = by_nem.get(nem) if nem else None
            site_id = site_id or sites.get(site_name.lower())
            if site_id is None and create_sites:
                site = await _create_pop(db, site_name, fields)
                site_id = sites[site.name.lower()] = site.id
                if site.nemonico:
                    by_nem[site.nemonico] = site.id
        try:
            if site_id is None:
                raise inv.InventoryError(f"el POP «{site_name}» no existe")
            async with db.begin_nested():
                site_row = await db.get(Site, int(site_id))
                if site_row is not None and fields:
                    await _fill_pop(
                        db, site_row, fields, overwrite=bool(data.get("overwrite_coords"))
                    )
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
        except (inv.InventoryError, pops.PopError, ValueError) as exc:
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


async def _create_pop(db: AsyncSession, text: str, fields: dict[str, Any]) -> Site:
    """A POP that a pasted list names and does not exist: the text is its mnemonic when it is a
    valid one (FS764), else (an old list with names) its name."""
    try:
        code = pops.validate_nemonico(text)
    except pops.PopError:
        code = None
    name = (fields.get("name") or text)[:120]
    site = await inv.save_site(db, site=None, name=name)
    if code:
        await pops.apply_fields(db, site, nemonico=code)
    return site


async def reject(db: AsyncSession, batch: str, *, user_id: int | None) -> int:
    rows = [r for r in await batch_rows(db, batch) if r.status == Status.PENDING]
    now = datetime.now(UTC)
    for cand in rows:
        cand.status = Status.REJECTED
        cand.decided_by = user_id
        cand.decided_at = now
    await db.flush()
    return len(rows)


# --- Excel import (M8, ADR-037): upload -> map columns -> preview -> confirm ---------------------

# What a column can be mapped to. There is NO target for a community: SNMP credentials are chosen
# apart (a profile), so a file can never inject secrets, and a "community" column is never read.
TARGETS: dict[str, str] = {
    "ip": "IP de gestión",
    "nombre": "Hostname",
    "pop": "POP (nemónico)",
    "pop_nombre": "Nombre del POP",
    "tipo": "Tipo de POP",
    "vendor": "Vendor",
    "modelo": "Modelo",
    "rol": "Rol",
    "region": "Región",
    "comuna": "Comuna",
    "direccion": "Dirección",
    "lat": "Latitud",
    "lon": "Longitud",
    "perfil": "Perfil SNMP (nombre)",
}
_GUESS = {
    "ip": ("ip", "ip_noc", "mgmt_ip", "ip_gestion", "ip gestion", "ip de gestión", "address"),
    "nombre": ("hostname", "nombre", "name", "sysname", "equipo", "host"),
    "pop": ("pop", "nemonico", "nemónico", "sitio", "site", "equipo_pop"),
    "pop_nombre": ("nombre_pop", "nombre pop", "nombre sitio", "pop_nombre", "nombre del pop"),
    "tipo": ("tipo", "tipo_pop", "tipo pop", "tipo_sitio"),
    "vendor": ("vendor", "fabricante", "marca"),
    "modelo": ("modelo", "model"),
    "rol": ("rol", "role", "tipo_equipo"),
    "region": ("region", "región"),
    "comuna": ("comuna",),
    "direccion": (
        "direccion",
        "dirección",
        "address_pop",
        "dirección del pop",
        "direccion del pop",
    ),
    "lat": ("lat", "latitud", "latitude", "lat_google"),
    "lon": ("lon", "lng", "longitud", "longitude", "lon_google"),
    "perfil": ("perfil", "profile", "credencial"),
}
SECRET_WORDS = ("community", "comunidad", "password", "contraseña", "clave", "secret")
STALE_UPLOAD = timedelta(hours=2)
CHUNK = 1000


@dataclass(frozen=True, slots=True)
class ImportOptions:
    mode: str = "nodes"  # nodes | pops
    extract: bool = True  # derive the mnemonic from the hostname when the column is empty
    on_existing: str = "skip"  # skip | update
    default_role: str = "otro"
    discover: bool = False  # queue the onboarding pipeline for the new nodes
    overwrite_coords: bool = (
        False  # replace the coordinates a POP already has (shown in the preview)
    )
    mapping: dict[str, int] = field(default_factory=dict)  # target -> column index


def guess_mapping(columns: list[str]) -> dict[str, int]:
    """Best-effort target -> column index. Secret-looking columns are never proposed."""
    out: dict[str, int] = {}
    for target, names in _GUESS.items():
        for idx, col in enumerate(columns):
            low = col.strip().lower()
            if any(w in low for w in SECRET_WORDS):
                continue
            if low in names and idx not in out.values():
                out[target] = idx
                break
    return out


async def stage_upload(db: AsyncSession, sheet: Sheet, *, user_id: int | None) -> str:
    """Keep the parsed cells (not the file) until the operator maps the columns."""
    await db.execute(
        delete(ImportUpload).where(ImportUpload.created_at < datetime.now(UTC) - STALE_UPLOAD)
    )
    upload = ImportUpload(
        id=str(uuid.uuid4()),
        user_id=user_id,
        sha256=sheet.sha256,
        size_bytes=sheet.size_bytes,
        sheet=sheet.name,
        columns=sheet.columns,
        rows=sheet.rows,
        row_count=len(sheet.rows),
    )
    db.add(upload)
    await db.flush()
    return upload.id


def _cell(row: list[str], mapping: dict[str, int], target: str) -> str:
    idx = mapping.get(target)
    return row[idx].strip() if idx is not None and idx < len(row) else ""


def _float(text: str) -> float | None:
    return float(text.replace(",", ".")) if text else None


async def preview_mapped(
    db: AsyncSession, upload_id: str, options: ImportOptions, *, user_id: int | None
) -> tuple[str, dict[str, Any]]:
    """Classify every row (create / update / unchanged / conflict / invalid) WITHOUT creating nodes
    or POPs. Stores one candidate per row, deletes the staged cells and returns (batch, summary)."""
    upload = await db.get(ImportUpload, upload_id)
    if upload is None:
        raise CandidateError("La carga expiró: suba el archivo otra vez.")
    mapping = {t: i for t, i in options.mapping.items() if t in TARGETS}
    if (
        options.mode == "pops"
        and "pop" not in mapping
        and not (options.extract and "nombre" in mapping)
    ):
        raise CandidateError("Para importar solo POPs, asigne la columna del nemónico.")
    if options.mode == "nodes" and "ip" not in mapping:
        raise CandidateError("Asigne la columna de la IP de gestión.")
    rules = await nemonico_rules.load_rules(db)
    roles = {r.value.lower(): r.value for r in inv.NodeRole}
    default_role = roles.get(options.default_role.lower(), inv.NodeRole.OTHER.value)
    creds = {c.name.lower(): c.id for c in (await db.execute(select(SnmpCredential))).scalars()}
    types = {t.code for t in (await db.execute(select(PopType))).scalars()}
    by_nem: dict[str, Site] = {
        s.nemonico: s
        for s in (await db.execute(select(Site).where(Site.nemonico.is_not(None)))).scalars()
        if s.nemonico
    }
    existing: dict[str, tuple[int, int, str | None]] = {
        str(ip): (nid, sid, nem)
        for ip, nid, sid, nem in await db.execute(
            select(func.host(Node.mgmt_ip), Node.id, Node.site_id, Site.nemonico).join(
                Site, Site.id == Node.site_id
            )
        )
    }
    batch = str(uuid.uuid4())
    seen: dict[str, int] = {}
    out: list[dict[str, Any]] = []
    new_pops: set[str] = set()
    for line_no, row in enumerate(upload.rows, start=2):
        problems: list[str] = []
        notes: list[str] = []
        status = Status.PENDING
        action = "create"
        ip: str | None = None
        name = _cell(row, mapping, "nombre")
        vendor = _cell(row, mapping, "vendor")
        raw_role = _cell(row, mapping, "rol")
        role = roles.get(raw_role.lower()) if raw_role else default_role
        if role is None:
            role = default_role
            notes.append(f"rol «{raw_role}» no reconocido: se usa «{default_role}»")
        ext = nemonico_rules.extract(
            rules if options.extract else [],
            hostname=name,
            vendor=vendor,
            role=raw_role or role,
            column=_cell(row, mapping, "pop"),
        )
        nem = ext.nemonico
        if ext.status == "invalid":
            if ext.source == "columna":
                problems.append(f"POP no válido: {ext.reason}")
            else:
                notes.append(f"nemónico dudoso ({ext.reason}): queda sin POP")
        elif ext.status == "none" and options.mode == "pops":
            problems.append("la fila no tiene nemónico")
        pop_fields: dict[str, Any] = {
            "name": _cell(row, mapping, "pop_nombre"),
            "tipo": _cell(row, mapping, "tipo").upper(),
            "region": _cell(row, mapping, "region"),
            "comuna": _cell(row, mapping, "comuna"),
            "direccion": _cell(row, mapping, "direccion"),
            "lat": None,
            "lon": None,
        }
        try:
            pop_fields["lat"], pop_fields["lon"], coord_notes = parse_coords(
                _cell(row, mapping, "lat"), _cell(row, mapping, "lon")
            )
            notes += coord_notes
        except (ValueError, pops.PopError) as exc:
            problems.append(f"coordenadas: {exc}")
        if pop_fields["tipo"] and pop_fields["tipo"] not in types:
            notes.append(f"tipo «{pop_fields['tipo']}» no existe: se ignora")
            pop_fields["tipo"] = ""
        cred_name = _cell(row, mapping, "perfil")
        cred_id = creds.get(cred_name.lower()) if cred_name else None
        if cred_name and cred_id is None:
            problems.append(f"el perfil SNMP «{cred_name}» no existe")
        key = nem or ""
        pop_site = by_nem.get(nem) if nem else None
        if nem and pop_site is None:
            new_pops.add(nem)
        site_id = pop_site.id if pop_site else None
        if options.mode == "nodes" and pop_site is not None and pop_fields["lat"] is not None:
            cdiff = [
                d
                for d in _pop_diff(pop_site, pop_fields, options.overwrite_coords)
                if d.startswith("coordenadas")
            ]
            if cdiff:
                notes.append("POP «" + str(nem) + "»: " + cdiff[0])
        if options.mode == "pops":
            key = nem or ""
            if not problems:
                if key in seen:
                    status, problems = Status.DUPLICATE, [f"POP repetido (fila {seen[key]})"]
                elif pop_site is not None:
                    diff = _pop_diff(pop_site, pop_fields, options.overwrite_coords)
                    if not diff:
                        status, problems = Status.DUPLICATE, ["el POP ya existe, sin cambios"]
                    elif options.on_existing == "update":
                        action = "update"
                        notes.append("se completará: " + ", ".join(diff))
                    else:
                        status = Status.CONFLICT
                        problems = ["el POP ya existe con datos distintos: " + ", ".join(diff)]
            if key and key not in seen:
                seen[key] = line_no
        else:
            try:
                ip = inv.normalize_ip(_cell(row, mapping, "ip"))
            except inv.InventoryError as exc:
                problems.append(str(exc))
            if not problems and ip is not None:
                if ip in seen:
                    status, problems = Status.DUPLICATE, [f"IP repetida (fila {seen[ip]})"]
                elif ip in existing:
                    _nid, cur_site, cur_nem = existing[ip]
                    if nem is None or nem == cur_nem:
                        status, problems = Status.DUPLICATE, ["ya existe, sin cambios"]
                    elif options.on_existing == "update":
                        action = "update"
                        notes.append(f"se moverá de «{cur_nem or 'sin POP'}» a «{nem}»")
                    else:
                        status = Status.CONFLICT
                        problems = [
                            f"ya existe en el POP «{cur_nem or 'sin POP'}»; el archivo dice «{nem}»"
                        ]
                    site_id = cur_site if status != Status.PENDING else site_id
            if ip and ip not in seen:
                seen[ip] = line_no
        if problems and status == Status.PENDING:
            status = Status.INVALID
        if nem is None and options.mode == "nodes" and status == Status.PENDING:
            status = Status.INVALID
            problems.append("sin POP: indique el nemónico del POP (columna POP) en esa fila")
        out.append(
            {
                "batch": batch,
                "source": "xlsx",
                "line_no": line_no,
                "mgmt_ip": ip,
                "data": {
                    "kind": "pop" if options.mode == "pops" else "node",
                    "action": action,
                    "ip": _cell(row, mapping, "ip"),
                    "name": name,
                    "nemonico": nem,
                    "extraction": {"source": ext.source, "rule": ext.rule, "status": ext.status},
                    "pop": pop_fields,
                    "overwrite_coords": options.overwrite_coords,
                    "pop_new": bool(nem and pop_site is None),
                    "site_id": site_id,
                    "role": role,
                    "hint_vendor": vendor,
                    "hint_model": _cell(row, mapping, "modelo"),
                    "credential_id": cred_id,
                    "notes": notes,
                },
                "status": status,
                "problem": "; ".join(problems) or None,
                "created_by": user_id,
            }
        )
    for i in range(0, len(out), CHUNK):
        await db.execute(insert(NodeCandidate), out[i : i + CHUNK])
    sha, size = upload.sha256, upload.size_bytes
    await db.delete(upload)  # the cells are gone as soon as the preview exists
    await db.flush()
    summary = {
        "rows": len(out),
        "new_pops": len(new_pops),
        "sha256": sha,
        "size_bytes": size,
        **{k: sum(1 for o in out if o["status"] == k) for k in (
            Status.PENDING, Status.INVALID, Status.DUPLICATE, Status.CONFLICT)},
    }  # fmt: skip
    return batch, summary


def _coords_text(lat: float | None, lon: float | None) -> str:
    return "—" if lat is None or lon is None else f"{lat:.5f}, {lon:.5f}"


def _pop_diff(site: Site, new: dict[str, Any], overwrite_coords: bool = False) -> list[str]:
    """Fields the file provides that the existing POP lacks. It never overwrites what is there,
    except the coordinates when asked (and it says old -> new): coordinates inherited from a data
    source are a fallback, so the file's own always replace them."""
    diff = []
    for key in ("tipo", "region", "comuna", "direccion"):
        if new[key] and not getattr(site, key):
            diff.append(key)
        elif new[key] and getattr(site, key) != new[key]:
            diff.append(f"{key}≠")
    if new["lat"] is not None and new["lon"] is not None:
        empty = site.lat is None or site.lon is None or pops.coords_are_inherited(site)
        if empty and (site.lat, site.lon) != (new["lat"], new["lon"]):
            diff.append("coordenadas")
        elif not empty and overwrite_coords and (site.lat, site.lon) != (new["lat"], new["lon"]):
            diff.append(
                f"coordenadas {_coords_text(site.lat, site.lon)} → "
                f"{_coords_text(new['lat'], new['lon'])}"
            )
    if new["name"] and site.attrs.get("nemonico_provisional"):
        diff.append("nombre")
    return diff


async def confirm_rows(
    db: AsyncSession, rows: list[NodeCandidate], *, user_id: int | None
) -> list[Node]:
    """Confirm one chunk of pending candidates of a mapped import (used by the background job)."""
    return await _confirm_import(db, rows, user_id=user_id, now=datetime.now(UTC))


async def _confirm_import(
    db: AsyncSession, rows: list[NodeCandidate], *, user_id: int | None, now: datetime
) -> list[Node]:
    """Create/update POPs and nodes of the pending candidates of a mapped import."""
    by_nem: dict[str, Site] = {
        s.nemonico: s
        for s in (await db.execute(select(Site).where(Site.nemonico.is_not(None)))).scalars()
        if s.nemonico
    }
    created: list[Node] = []

    async def ensure_pop(data: dict[str, Any]) -> Site | None:
        nem = data.get("nemonico")
        fields = data.get("pop") or {}
        if not nem:
            raise inv.InventoryError("sin POP: falta el nemónico del POP")
        site = by_nem.get(nem)
        if site is None:
            name = (fields.get("name") or nem)[:120]
            try:
                site = await inv.save_site(
                    db, site=None, name=name, region=fields.get("region") or ""
                )
            except inv.InventoryError:  # the name is taken by another site: the mnemonic is the key
                site = await inv.save_site(db, site=None, name=f"{name[:100]} ({nem})")
            await pops.apply_fields(db, site, nemonico=nem)
            by_nem[nem] = site
        await _fill_pop(db, site, fields, overwrite=bool(data.get("overwrite_coords")))
        return site

    for cand in rows:
        data: dict[str, Any] = dict(cand.data or {})
        try:
            async with db.begin_nested():
                site = await ensure_pop(data)
                if data.get("kind") == "node":
                    assert site is not None  # noqa: S101 - ensure_pop always returns a site here
                    if data.get("action") == "update":
                        node = (
                            await db.execute(
                                select(Node).where(func.host(Node.mgmt_ip) == str(cand.mgmt_ip))
                            )
                        ).scalar_one()
                        node.site_id = site.id
                        if data.get("name"):
                            node.attrs = {
                                **(node.attrs or {}),
                                "given_name": str(data["name"])[:255],
                            }
                    else:
                        node = await inv.create_node(
                            db,
                            mgmt_ip=str(cand.mgmt_ip),
                            site_id=site.id,
                            role=inv.NodeRole(data.get("role") or inv.NodeRole.OTHER.value),
                            snmp_credential_id=data.get("credential_id"),
                            hint_vendor=data.get("hint_vendor"),
                            hint_model=data.get("hint_model"),
                        )
                        if data.get("name"):
                            node.sys_name = str(data["name"])[:255]
                            node.attrs = {**(node.attrs or {}), "given_name": node.sys_name}
                        created.append(node)
                    cand.node_id = node.id
        except (inv.InventoryError, pops.PopError, ValueError) as exc:
            cand.status = Status.DUPLICATE if "Ya existe" in str(exc) else Status.INVALID
            cand.problem = str(exc)
            continue
        cand.status = Status.ADDED
        cand.decided_by = user_id
        cand.decided_at = now
    await db.flush()
    return created


async def _fill_pop(
    db: AsyncSession, site: Site, fields: dict[str, Any], overwrite: bool = False
) -> None:
    """Complete the POP with what the file brings; what the POP already has is never replaced
    (coordinates excepted: those inherited from a source always, the operator's only on request)."""
    patch: dict[str, Any] = {}
    for key in ("tipo", "comuna", "direccion"):
        if fields.get(key) and not getattr(site, key):
            patch[key] = fields[key]
    if fields.get("region") and not site.region:
        site.region = fields["region"][:120]
    if fields.get("lat") is not None and fields.get("lon") is not None:
        empty = site.lat is None or site.lon is None or pops.coords_are_inherited(site)
        if empty or overwrite:
            patch.update(lat=fields["lat"], lon=fields["lon"])
    if fields.get("name") and (site.attrs or {}).get("nemonico_provisional"):
        site.name = fields["name"][:120]
    if patch:
        await pops.apply_fields(db, site, **patch)


def import_summary(rows: list[NodeCandidate]) -> dict[str, int]:
    """Counts of a mapped import for the preview page (POPs to create, nodes to create...)."""
    out = {"new_pops": 0, "create": 0, "update": 0}
    new: set[str] = set()
    for r in rows:
        d = r.data or {}
        if r.status != Status.PENDING:
            continue
        out["update" if d.get("action") == "update" else "create"] += 1
        if d.get("pop_new") and d.get("nemonico"):
            new.add(d["nemonico"])
    out["new_pops"] = len(new)
    return out
