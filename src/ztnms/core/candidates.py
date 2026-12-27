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
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import audit, bulk_lock, monitor_choice, monpolicy, nemonico_rules, pops
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core.models import (
    AppUser,
    CliCredential,
    ConsoleServer,
    ImportUpload,
    Node,
    NodeCandidate,
    PopType,
    Site,
    SnmpCredential,
)
from ztnms.core.roles import UserRole
from ztnms.core.xlsx_reader import Sheet

MAX_LINES = 5000
# A list WITHOUT a header row is read in this order (the format that always worked).
COLUMNS = ("ip", "nombre", "sitio", "rol", "vendor", "modelo", "perfil")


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


def _is_ip(value: str) -> bool:
    try:
        inv.normalize_ip(value)
    except inv.InventoryError:
        return False
    return True


def sheet_from_text(text: str) -> Sheet:
    """A pasted list or a CSV as a sheet, to be mapped like an Excel file (one engine for all).

    With a header row the columns are the file's. WITHOUT one (the first cell is an IP) they are
    ``COLUMNS`` in order, the format that always worked. A column that looks like it holds
    secrets is refused: a file never carries a community or a password."""
    import hashlib

    text = text.lstrip("\ufeff")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise CandidateError("La lista está vacía.")
    grid = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=_dialect(lines[0])))
    first = [c.strip() for c in grid[0]]
    if first and _is_ip(first[0]):  # no header: positional
        width = min(max(len(r) for r in grid), len(COLUMNS))
        columns, body = list(COLUMNS[:width]), grid
    else:
        columns, body = first, grid[1:]
        secret = [c for c in columns if any(w in c.lower() for w in SECRET_WORDS)]
        if secret:
            raise CandidateError(
                f"La(s) columna(s) {', '.join(secret)} parecen contener credenciales: un archivo "
                "nunca las trae. Quítelas y elija el perfil SNMP por nombre (columna perfil)."
            )
        if not body:
            raise CandidateError("Pegue una fila de encabezado y al menos una fila de datos.")
    if len(body) > MAX_LINES:
        raise CandidateError(f"Demasiadas líneas ({len(body)}); máximo {MAX_LINES} por carga.")
    width = len(columns)
    rows = [[c.strip() for c in (r + [""] * width)[:width]] for r in body]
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


def _dialect(text: str) -> str:
    head = text.splitlines()[0] if text.splitlines() else ""
    return max(("\t", ";", ","), key=head.count) if any(c in head for c in "\t;,") else ","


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
    "ip_safe": "IP safe",
    "nombre": "Nodo (nombre / hostname)",
    "tipo_nodo": "Tipo de nodo (ATN, ACSR, R6K, PE, OTRO)",
    "pop": "Sitio (nemónico)",
    "pop_nombre": "Nombre del sitio",
    "tipo": "Tipo de sitio",
    "vendor": "Vendor",
    "modelo": "Modelo",
    "rol": "Rol",
    "region": "Región",
    "comuna": "Comuna",
    "direccion": "Dirección",
    "lat": "Latitud",
    "lon": "Longitud",
    "perfil": "Credencial SNMP primaria (nombre)",
    "cred_snmp_alt": "Credencial SNMP de respaldo (nombre)",
    "cred_cli": "Credencial CLI primaria (nombre)",
    "cred_cli_alt": "Credencial CLI de respaldo (nombre)",
    "protocolo": "Protocolo CLI (ssh, telnet, ninguno)",
    "categorias": "Categorías a monitorear",
    "consola_servidor": "Consola SAFE: servidor de consolas (nombre o IP)",
    "consola_puerto": "Consola SAFE: puerto TCP de la línea",
    "consola_protocolo": "Consola SAFE: protocolo (telnet o ssh)",
    "consola_credencial": "Consola SAFE: credencial del equipo (nombre guardado)",
    "consola_servidor_credencial": "Consola SAFE: credencial del servidor SSH (nombre guardado)",
    "consola_nombre": "Consola SAFE: nombre exacto esperado en el prompt",
}
CONSOLE_COLUMNS = {
    "consola_servidor": ("servidor_consola", "servidor consola", "servidor de consolas",
                         "consola_servidor", "console_server"),
    "consola_puerto": ("puerto_linea", "puerto linea", "puerto_consola", "linea_consola",
                       "console_port"),
    "consola_protocolo": ("protocolo_consola", "protocolo consola"),
    "consola_credencial": ("credencial_safe", "credencial safe"),
    "consola_servidor_credencial": ("credencial_servidor_consola",),
    "consola_nombre": ("nombre_prompt", "nombre prompt", "prompt_esperado"),
}  # fmt: skip
_GUESS = {
    "ip": (
        *("ip", "ip_noc", "mgmt_ip", "ip_gestion", "ip gestion", "ip de gestión", "address"),
        "equipo_ip",
    ),
    "ip_safe": ("ip_safe", "ip safe", "ip_segura", "safe_ip"),
    "nombre": (
        *("hostname", "nombre", "nodo", "name", "sysname", "equipo", "host"),
        "equipo_nombre",
    ),
    "tipo_nodo": ("tipo_nodo", "tipo nodo", "tipo de nodo"),
    "pop": ("pop", "nemonico", "nemónico", "sitio", "site", "equipo_pop"),
    "pop_nombre": (
        "nombre_pop",
        "nombre pop",
        "nombre sitio",
        "pop_nombre",
        "nombre del pop",
        "nombre_sitio",
    ),
    "tipo": ("tipo", "tipo_pop", "tipo pop", "tipo_sitio"),  # the POP's type
    "vendor": ("vendor", "fabricante", "marca"),
    "modelo": ("modelo", "model", "equipo_mpu"),
    "rol": ("rol", "role", "tipo_equipo"),
    "region": ("region", "región", "equipo_region"),
    "comuna": ("comuna",),
    "direccion": (
        "direccion",
        "dirección",
        "address_pop",
        "dirección del pop",
        "direccion del pop",
        "direccion_sitio",
    ),
    "lat": ("lat", "latitud", "latitude", "lat_google"),
    "lon": ("lon", "lng", "longitud", "longitude", "lon_google"),
    "perfil": ("perfil", "profile", "credencial", "credencial_snmp_primaria", "credencial_snmp"),
    "cred_snmp_alt": ("credencial_snmp_respaldo", "perfil_respaldo"),
    "cred_cli": ("credencial_cli_primaria", "credencial_cli"),
    "cred_cli_alt": ("credencial_cli_respaldo",),
    "protocolo": ("protocolo", "protocolo_cli", "metodo_cli"),
    "categorias": ("categorias_monitoreo", "categorias", "categorías"),
}
_GUESS.update(CONSOLE_COLUMNS)
GUESS_NAMES = (
    _GUESS  # public alias: other import flows (core.node_update) recognise the same headers
)
SECRET_WORDS = ("community", "comunidad", "password", "contraseña", "clave", "secret")
STALE_UPLOAD = timedelta(hours=2)
CHUNK = 1000


@dataclass(frozen=True, slots=True)
class ImportOptions:
    mode: str = "nodes"  # nodes | pops
    extract: bool = True  # derive the mnemonic from the hostname when the column is empty
    on_existing: str = "skip"  # skip | update
    default_role: str = "otro"
    discover: bool = True  # queue the full onboarding pipeline for the new nodes (staggered)
    default_pop_id: int | None = None  # the POP of the rows that do not name one
    # What the batch gives the rows that do not say it themselves (names of SAVED credentials).
    default_snmp_id: int | None = None
    default_snmp_alt_id: int | None = None
    default_cli_id: int | None = None
    default_cli_alt_id: int | None = None
    default_protocol: str = ""  # ssh | telnet | none | "" (inherit)
    # What the batch monitors: the rules of the monitoring-policy table (category + selectors).
    default_rules: tuple[dict[str, Any], ...] = ()
    policy_id: int | None = None  # monitoring policy applied to the batch when discovery ends
    overwrite_coords: bool = (
        False  # replace the coordinates a POP already has (shown in the preview)
    )
    mapping: dict[str, int] = field(default_factory=dict)  # target -> column index
    # SAFE console: what whoever asks for the preview may do (checked again when it is applied)
    console_active: bool = False
    can_assign_console: bool = False
    can_register_console: bool = False
    can_name_console: bool = False


class _ConsolePlanner:
    """The console cells of a new-node sheet: which server each row means (registered or to be
    registered once), and who already has each line."""

    def __init__(
        self,
        options: ImportOptions,
        servers: list[ConsoleServer],
        cli_creds: dict[str, int],
        taken: dict[tuple[str, int], list[str]],
    ) -> None:
        self.options, self.cli_creds, self.taken = options, cli_creds, taken
        self.servers: list[ConsoleServer | console_inv.ServerPlan] = list(servers)

    def row(
        self, row: list[str], mapping: dict[str, int], problems: list[str]
    ) -> dict[str, Any] | None:
        cells = {k: _cell(row, mapping, k) for k in CONSOLE_COLUMNS}
        if not any(cells.values()):
            return None
        data: dict[str, Any] = {
            "server_text": cells["consola_servidor"],
            "port_text": cells["consola_puerto"],
            "protocol_text": cells["consola_protocolo"],
        }
        o = self.options
        if not o.console_active:
            problems.append("la consola SAFE necesita el módulo CLI activo")
            return data
        if not o.can_assign_console:
            problems.append("su usuario no puede asignar consolas")
            return data
        server_text, port_text = cells["consola_servidor"], cells["consola_puerto"]
        name = cells["consola_nombre"]
        try:
            if name and not o.can_name_console:
                raise console_inv.ConsoleError(NAME_NEEDS_ADMIN)
            expected = console_inv.parse_expected_name(name)
            if not server_text and not port_text:
                if (
                    cells["consola_credencial"]
                    or cells["consola_protocolo"]
                    or cells["consola_servidor_credencial"]
                ):
                    raise console_inv.ConsoleError("indique servidor y puerto de la línea")
                return {**data, "expected_name": expected}
            if not server_text or not port_text:
                raise console_inv.ConsoleError("la línea necesita servidor y puerto")
            port = console_inv.parse_port(port_text)
            server_cred = self._credential(cells["consola_servidor_credencial"])
            plan = console_inv.plan_server(
                self.servers,
                server_text,
                protocol=cells["consola_protocolo"],
                server_credential_id=server_cred,
                may_register=o.can_register_console,
            )
            credential = self._credential(cells["consola_credencial"])
        except console_inv.ConsoleError as exc:
            problems.append(f"consola: {exc}")
            return data
        planned_before = plan.create and any(
            isinstance(s, console_inv.ServerPlan) and s.name == plan.name for s in self.servers
        )
        if plan.create and not planned_before:
            self.servers.append(plan)
        return {
            **data,
            "port": port,
            "name": plan.name,
            "host": plan.host,
            "method": plan.method,
            "create": plan.create,
            "first": plan.create and not planned_before,
            "server_credential_id": plan.credential_id if plan.create else None,
            "credential_id": credential,
            "credential": cells["consola_credencial"],
            "expected_name": expected,
        }

    def _credential(self, name: str) -> int | None:
        if not name:
            return None
        found = self.cli_creds.get(name.lower())
        if found is None:
            raise console_inv.ConsoleError(f"la credencial «{name}» no existe")
        return found

    def flag_lines(self, out: list[dict[str, Any]]) -> None:
        """A line that another node has, or that two rows of the file ask for: those rows wait."""
        wanted: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for o in out:
            console = o["data"].get("console") or {}
            problem = o.get("problem") or ""
            # a row that only lacks its site becomes pending once corrected: it counts already
            only_site = (
                o["status"] == Status.INVALID
                and bool(problem)
                and all(p.startswith(_SITE_PROBLEMS) for p in problem.split("; "))
            )
            if (o["status"] == Status.PENDING or only_site) and console.get("host"):
                wanted.setdefault((console["host"].lower(), console["port"]), []).append(o)
        for (host, port), rows in wanted.items():
            held = self.taken.get((host, port))
            if held:
                why = f"ya está asignada a {', '.join(held)}"
            elif len(rows) > 1:
                lines = ", ".join(str(r["line_no"]) for r in rows[:6])
                why = f"la piden varias filas (líneas {lines})"
            else:
                continue
            for o in rows:
                before = f"{o['problem']}; " if o.get("problem") else ""
                o["status"] = Status.CONFLICT
                o["problem"] = f"{before}consola: la línea {port} de {host} {why}"


NAME_NEEDS_ADMIN = "El nombre esperado en el prompt solo lo configura un administrador."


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


def secret_columns(columns: Sequence[str]) -> list[str]:
    """Columns that look like they carry a credential (their cells are never kept)."""
    return [c for c in columns if any(w in c.lower() for w in SECRET_WORDS)]


async def stage_upload(db: AsyncSession, sheet: Sheet, *, user_id: int | None) -> str:
    """Keep the parsed cells (not the file) until the operator maps the columns.

    The cells of a column that looks like a credential are dropped here, before anything is stored
    or shown: a file never carries credentials (ADR-037), so none reaches the database or a page."""
    secret = set(secret_columns(sheet.columns))
    hidden = {i for i, name in enumerate(sheet.columns) if name in secret}
    rows = [["" if i in hidden else cell for i, cell in enumerate(row)] for row in sheet.rows]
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
        rows=rows,
        row_count=len(rows),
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
    node_types = {t.code for t in await inv.node_type_codes(db)}
    cli_creds = {c.name.lower(): c.id for c in (await db.execute(select(CliCredential))).scalars()}
    all_sites = list(
        (await db.execute(select(Site).where(Site.attrs["internal"].astext.is_(None)))).scalars()
    )
    by_nem: dict[str, Site] = {s.nemonico: s for s in all_sites if s.nemonico}
    by_name: dict[str, Site] = {s.name.lower(): s for s in all_sites}  # old lists name the POP
    by_id: dict[int, Site] = {s.id: s for s in all_sites}
    existing: dict[str, tuple[int, int, str | None]] = {
        str(ip): (nid, sid, nem)
        for ip, nid, sid, nem in await db.execute(
            select(func.host(Node.mgmt_ip), Node.id, Node.site_id, Site.nemonico).join(
                Site, Site.id == Node.site_id
            )
        )
    }
    taken: dict[tuple[str, int], list[str]] = {}
    servers = await console_inv.all_servers(db)
    by_server = {s.id: s for s in servers}
    for node in (
        await db.execute(select(Node).where(Node.console_server_id.is_not(None)))
    ).scalars():
        server = by_server.get(node.console_server_id or 0)
        if server is not None and node.console_port is not None:
            line_id = (server.host.lower(), node.console_port)
            taken.setdefault(line_id, []).append(str(node.shown_name or node.mgmt_ip))
    consoles = _ConsolePlanner(options, servers, cli_creds, taken)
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
        tipo_nodo = _cell(row, mapping, "tipo_nodo").upper()
        if tipo_nodo and tipo_nodo not in node_types:
            notes.append(f"tipo de nodo «{tipo_nodo}» no existe: se ignora")
            tipo_nodo = ""
        type_role = inv.role_for_tipo(tipo_nodo)  # the role a type gives when the row says none
        role = (
            roles.get(raw_role.lower())
            if raw_role
            else (type_role.value if type_role else default_role)
        )
        if role is None:
            role = type_role.value if type_role else default_role
            notes.append(f"rol «{raw_role}» no reconocido: se usa «{role}»")
        ext = nemonico_rules.extract(
            rules if options.extract else [],
            hostname=name,
            vendor=vendor,
            role=raw_role or role,
            column=_cell(row, mapping, "pop"),
        )
        nem = ext.nemonico
        col_pop = _cell(row, mapping, "pop")
        pop_site = by_nem.get(nem) if nem else None
        if ext.status == "invalid":
            if ext.source == "columna":
                named = by_name.get(col_pop.lower())  # an old list names the POP instead
                if named is not None:
                    pop_site, nem = named, named.nemonico
                else:
                    problems.append(
                        f"el sitio «{col_pop}» no existe y no es un nemónico válido ({ext.reason})"
                    )
            else:
                notes.append(f"nemónico dudoso ({ext.reason}): queda sin sitio")
        elif ext.status == "none" and options.mode == "pops":
            problems.append("la fila no tiene nemónico")
        if pop_site is None and nem is None and not col_pop and options.default_pop_id:
            pop_site = by_id.get(options.default_pop_id)  # the batch's POP
            nem = pop_site.nemonico if pop_site else None
        safe_ip = ""
        raw_safe = _cell(row, mapping, "ip_safe")
        if raw_safe:
            try:
                safe_ip = inv.normalize_ip(raw_safe)
            except inv.InventoryError:
                problems.append(f"IP safe inválida: {raw_safe!r}")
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
        cred_id = creds.get(cred_name.lower()) if cred_name else options.default_snmp_id
        if cred_name and cred_id is None:
            problems.append(f"el perfil SNMP «{cred_name}» no existe")
        alt_name = _cell(row, mapping, "cred_snmp_alt")
        alt_id = creds.get(alt_name.lower()) if alt_name else options.default_snmp_alt_id
        if alt_name and alt_id is None:
            problems.append(f"la credencial SNMP de respaldo «{alt_name}» no existe")
        if alt_id is not None and alt_id == cred_id:
            problems.append("la credencial SNMP de respaldo debe ser distinta de la primaria")
        cli_ids: list[int | None] = []
        for col, default in (
            ("cred_cli", options.default_cli_id),
            ("cred_cli_alt", options.default_cli_alt_id),
        ):
            name_c = _cell(row, mapping, col)
            found_c = cli_creds.get(name_c.lower()) if name_c else default
            if name_c and found_c is None:
                problems.append(f"la credencial CLI «{name_c}» no existe")
            cli_ids.append(found_c)
        raw_proto = (_cell(row, mapping, "protocolo") or options.default_protocol).strip().lower()
        protocol = {"ninguno": "none"}.get(raw_proto, raw_proto)
        if protocol not in ("", "ssh", "telnet", "none"):
            problems.append(f"protocolo «{raw_proto}» desconocido (ssh, telnet o ninguno)")
            protocol = ""
        raw_cats = _cell(row, mapping, "categorias")
        categories, cat_notes = monpolicy.parse_categories(raw_cats)
        monitor_rules = (
            monpolicy.rules_from_categories(categories)  # the file's column: every item of each
            if categories
            else ([] if raw_cats else list(options.default_rules))  # else the batch's table
        )
        notes += cat_notes
        console: dict[str, Any] | None = None
        if options.mode == "nodes":
            cell_ip = _cell(row, mapping, "ip")
            try:
                known = inv.normalize_ip(cell_ip) in existing or inv.normalize_ip(cell_ip) in seen
            except inv.InventoryError:
                known = False
            if known:  # nodes that exist get their console in «Actualizar nodos existentes»
                if any(_cell(row, mapping, k) for k in CONSOLE_COLUMNS):
                    notes.append(
                        "la consola de esta fila se ignora: el nodo ya existe o está repetido "
                        "(use «Actualizar nodos existentes»)"
                    )
            else:
                console = consoles.row(row, mapping, problems)
        key = nem or ""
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
                notes.append("Sitio «" + str(nem) + "»: " + cdiff[0])
        if options.mode == "pops":
            key = nem or ""
            if not problems:
                if key in seen:
                    status, problems = Status.DUPLICATE, [f"POP repetido (línea {seen[key]})"]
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
                    status, problems = Status.DUPLICATE, [f"IP repetida (línea {seen[ip]})"]
                elif ip in existing:
                    _nid, cur_site, cur_nem = existing[ip]
                    same_pop = (pop_site is not None and pop_site.id == cur_site) or (
                        (pop_site is None and nem is None) or nem == cur_nem
                    )
                    if same_pop:
                        status = Status.DUPLICATE
                        problems = ["ya existe un nodo con esa IP (sin cambios)"]
                    elif options.on_existing == "update":
                        action = "update"
                        notes.append(f"se moverá de «{cur_nem or 'sin sitio'}» a «{nem}»")
                        held = await db.get(Node, _nid) if name else None
                        if held is not None and held.console_server_id is not None:
                            renamed = Node(
                                console_server_id=held.console_server_id,
                                console_expected_name=held.console_expected_name,
                                display_name=name, sys_name=held.sys_name, attrs=held.attrs,
                            )  # fmt: skip
                            exact = held.console_expected_name
                            notes.append(
                                renamed.console_warning
                                or (
                                    f"tiene consola SAFE: la línea sigue esperando el nombre "
                                    f"exacto «{exact}», no el importado"
                                    if exact
                                    else "tiene consola SAFE: el nombre es el que la línea debe "
                                    "responder"
                                )
                            )
                    else:
                        status = Status.CONFLICT
                        problems = [
                            f"ya existe en el sitio «{cur_nem or 'sin sitio'}»; "
                            f"el archivo dice «{nem}»"
                        ]
                    site_id = cur_site if status != Status.PENDING else site_id
            if ip and ip not in seen:
                seen[ip] = line_no
        if problems and status == Status.PENDING:
            status = Status.INVALID
        if (
            pop_site is None
            and nem is None
            and options.mode == "nodes"
            and status == Status.PENDING
        ):
            status = Status.INVALID
            problems.append(
                "sin sitio: indique el sitio (nemónico) de esta fila, puede corregirlo aquí"
            )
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
                    "pop_label": nem or (pop_site.name if pop_site else None),
                    "extraction": {"source": ext.source, "rule": ext.rule, "status": ext.status},
                    "pop": pop_fields,
                    "overwrite_coords": options.overwrite_coords,
                    "pop_new": bool(nem and pop_site is None),
                    "site_id": site_id,
                    "role": role,
                    "safe_ip": safe_ip,
                    "tipo_nodo": tipo_nodo,
                    "hint_vendor": vendor,
                    "hint_model": _cell(row, mapping, "modelo"),
                    "credential_id": cred_id,
                    "credential_alt_id": alt_id,
                    "cli_ids": cli_ids,
                    "protocol": protocol,
                    "rules": monitor_rules,
                    "policy_id": options.policy_id,
                    "notes": notes,
                    "console": console,
                },
                "status": status,
                "problem": "; ".join(problems) or None,
                "created_by": user_id,
            }
        )
    consoles.flag_lines(out)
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


_SITE_PROBLEMS = ("sin POP", "sin sitio", "el POP «", "el sitio «", "nemónico dudoso")


async def set_row_site(db: AsyncSession, row: NodeCandidate, code: str) -> None:
    """Correct the site of one row of the preview (ADR-063). Raises ``PopError`` if ``code`` is
    not a mnemonic. Only the site part of the row changes: the problems about the site are
    cleared, and a row that was invalid only for lack of a site becomes pending."""
    valid = pops.validate_nemonico(code)
    if valid is None:
        raise pops.PopError("Indique el nemónico del sitio.")
    site = await pops.by_nemonico(db, valid)
    data = dict(row.data or {})
    notes = [
        n for n in data.get("notes", []) if not n.startswith(("sitio corregido", "nemónico dudoso"))
    ]
    notes.append(f"sitio corregido a «{valid}»")
    data.update(
        nemonico=valid,
        pop_label=valid,
        pop_new=site is None,
        site_id=site.id if site else None,
        extraction={"source": "corregido", "rule": None, "status": "ok"},
        notes=notes,
    )
    row.data = data
    left = [p for p in (row.problem or "").split("; ") if p and not p.startswith(_SITE_PROBLEMS)]
    row.problem = "; ".join(left) or None
    if row.status == Status.INVALID and not left:
        row.status = Status.PENDING


# the role of «core.inventory.edit» and «discovery.add_node» (a test keeps them equal)
EDIT_ROLE = UserRole.OPERATOR


async def confirm_rows(
    db: AsyncSession,
    rows: list[NodeCandidate],
    *,
    user_id: int | None,
    console_active: bool = True,
) -> list[Node]:
    """Confirm one chunk of pending candidates of a mapped import (used by the background job)."""
    return await _confirm_import(
        db, rows, user_id=user_id, now=datetime.now(UTC), console_active=console_active
    )


async def _create_console(
    db: AsyncSession,
    node: Node,
    data: dict[str, Any],
    batch: str,
    user: AppUser | None,
    console_active: bool,
) -> None:
    """The console of a node being created: permissions, module and conflicts are those of NOW,
    not of the preview. A failure leaves the whole row uncreated."""
    if not console_active:
        raise console_inv.ConsoleError("el módulo CLI ya no está activo")
    role = UserRole(user.role) if user is not None and user.active else None
    if role is None or not role.at_least(UserRole.OPERATOR):
        raise console_inv.ConsoleError("quien confirmó ya no puede asignar consolas")
    admin = role.at_least(UserRole.ADMIN)
    assert user is not None  # noqa: S101
    actor = audit.Actor(user.id, user.username)

    async def leave(
        action: str, kind: str, object_id: int, summary: str, after: dict[str, Any]
    ) -> None:
        await audit.record(
            db, actor, action, object_type=kind, object_id=object_id, summary=summary,
            after={**after, "batch": batch},
        )  # fmt: skip

    if data.get("host"):
        plan = console_inv.plan_server(
            await console_inv.all_servers(db),
            data["server_text"],
            protocol=data["method"],
            server_credential_id=data.get("server_credential_id"),
            may_register=admin and bool(data.get("create")),
        )
        server_id = plan.server_id
        if server_id is None:
            server = await console_inv.register(db, plan)
            server_id = server.id
            await leave(
                "console_server.save", "console_server", server.id,
                f"Servidor de consolas {server.name} ({server.method}) registrado al importar",
                {"host": server.host, "method": server.method},
            )  # fmt: skip
        elif plan.host.lower() != str(data["host"]).lower():
            raise console_inv.ConsoleError("el servidor cambió desde la vista previa")
        await console_inv.assign(db, node, server_id, data["port"], data.get("credential_id"))
        await leave(
            "node.console_line", "node", node.id,
            f"Nodo {node.mgmt_ip}: línea de consola SAFE al importarlo",
            {
                "console_server_id": node.console_server_id,
                "console_port": node.console_port,
                "console_credential_id": node.console_credential_id,
            },
        )  # fmt: skip
    if data.get("expected_name"):
        if not admin:
            raise console_inv.ConsoleError(NAME_NEEDS_ADMIN)
        await console_inv.set_expected_name(db, node, data["expected_name"])
        await leave(
            "node.console_expected_name", "node", node.id,
            f"Nodo {node.mgmt_ip}: nombre esperado en la consola SAFE al importarlo",
            {"console_expected_name": node.console_expected_name},
        )  # fmt: skip


async def _audit_name(
    db: AsyncSession, user: AppUser | None, node: Node, old: str | None, batch: str
) -> None:
    await audit.record(
        db, audit.Actor(user.id if user else None, user.username if user else "sistema"),
        "node.rename", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: nombre puesto por importación",
        before={"display_name": old}, after={"display_name": node.display_name, "batch": batch},
    )  # fmt: skip


async def _confirm_import(
    db: AsyncSession,
    rows: list[NodeCandidate],
    *,
    user_id: int | None,
    now: datetime,
    console_active: bool = True,
) -> list[Node]:
    """Create/update POPs and nodes of the pending candidates of a mapped import."""
    by_nem: dict[str, Site] = {
        s.nemonico: s
        for s in (await db.execute(select(Site).where(Site.nemonico.is_not(None)))).scalars()
        if s.nemonico
    }
    created: list[Node] = []
    added: list[str] = []  # sites the current row created
    user = await db.get(AppUser, user_id, populate_existing=True) if user_id is not None else None
    may_edit = user is not None and user.active and UserRole(user.role).at_least(EDIT_ROLE)
    if user_id is not None and not may_edit:
        for cand in rows:
            cand.status = Status.INVALID
            cand.problem = "quien confirmó ya no tiene permiso para incorporar o editar nodos"
        await db.flush()
        return []
    if any((r.data or {}).get("console") for r in rows):
        await console_inv.lock_lines(db)  # before any node row
    await bulk_lock.serialize(db)  # it may move many existing nodes: after the lines, before rows

    async def ensure_pop(data: dict[str, Any]) -> Site | None:
        nem = data.get("nemonico")
        fields = data.get("pop") or {}
        if data.get("site_id"):  # an existing POP (by mnemonic or, in old lists, by name)
            existing_site = await db.get(Site, int(data["site_id"]))
            if existing_site is not None:
                await _fill_pop(
                    db, existing_site, fields, overwrite=bool(data.get("overwrite_coords"))
                )
                return existing_site
        if not nem:
            raise inv.InventoryError("sin sitio: falta el nemónico del sitio")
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
            added.append(nem)
        await _fill_pop(db, site, fields, overwrite=bool(data.get("overwrite_coords")))
        return site

    for cand in rows:
        data: dict[str, Any] = dict(cand.data or {})
        added.clear()
        try:
            async with db.begin_nested():
                site = await ensure_pop(data)
                if data.get("kind") == "node":
                    assert site is not None  # noqa: S101 - ensure_pop always returns a site here
                    if data.get("action") == "update":
                        if not may_edit:
                            raise inv.InventoryError("actualizar exige un usuario con permiso")
                        node = (
                            await db.execute(
                                select(Node).where(func.host(Node.mgmt_ip) == str(cand.mgmt_ip))
                            )
                        ).scalar_one()
                        node.site_id = site.id
                        if data.get("safe_ip") and not node.safe_ip:  # complete, never replace
                            node.safe_ip = data["safe_ip"]
                        if data.get("tipo_nodo") and not node.tipo:
                            node.tipo = data["tipo_nodo"]
                        if data.get("name"):  # the operator's name: discovery never replaces it
                            old = node.display_name
                            node.display_name = str(data["name"])[:255]
                            if node.display_name != old:
                                await _audit_name(db, user, node, old, cand.batch)
                    else:
                        node = await inv.create_node(
                            db,
                            mgmt_ip=str(cand.mgmt_ip),
                            site_id=site.id,
                            role=inv.NodeRole(data.get("role") or inv.NodeRole.OTHER.value),
                            snmp_credential_id=data.get("credential_id"),
                            hint_vendor=data.get("hint_vendor"),
                            hint_model=data.get("hint_model"),
                            safe_ip=data.get("safe_ip") or None,
                            tipo=data.get("tipo_nodo") or None,
                            snmp_credential_alt_id=data.get("credential_alt_id"),
                            cli_method=_cli_method(data.get("protocol")),
                        )
                        await _after_create(db, node, data, cand.batch, user)
                        if data.get("name"):  # the imported name is the operator's: it goes in
                            node.display_name = str(data["name"])[:255]  # ``display_name``, which
                            # discovery never overwrites (it keeps the device's sysName apart)
                            await _audit_name(db, user, node, None, cand.batch)
                        if data.get("console"):
                            await _create_console(
                                db, node, data["console"], cand.batch, user, console_active
                            )
                        created.append(node)
                    cand.node_id = node.id
        except console_inv.ConsoleError as exc:
            for nem in added:
                by_nem.pop(nem, None)
            cand.status = Status.CONFLICT
            cand.problem = f"consola: {exc}"[:300]
            continue
        except (inv.InventoryError, pops.PopError, ValueError) as exc:
            for nem in added:
                by_nem.pop(nem, None)
            cand.status = Status.DUPLICATE if "Ya existe" in str(exc) else Status.INVALID
            cand.problem = str(exc)
            continue
        cand.status = Status.ADDED
        cand.decided_by = user_id
        cand.decided_at = now
    await db.flush()
    return created


def _cli_method(protocol: str | None) -> inv.CliMethod | None:
    try:
        return inv.CliMethod(protocol) if protocol else None
    except ValueError:
        return None


async def mark_review(db: AsyncSession, batch: str) -> int:
    """«Descubrir y revisar»: the pending candidates of the batch are marked, and the nodes created
    from them keep ``attrs.import_review`` until the operator closes the review: the discovery
    saves the catalog but NO path activates anything new for them (see ``review_holds``)."""
    res = await db.execute(
        text(
            "UPDATE node_candidate SET data = data || CAST(:patch AS jsonb) "
            "WHERE batch = :b AND status = 'pending'"
        ),
        {"patch": '{"review": true}', "b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


async def publish_batch_rules(db: AsyncSession, batch: str) -> int:
    """Confirming the import puts the batch thresholds written on the preview (drafts) in force."""
    res = await db.execute(
        text(
            "UPDATE alert_rule SET draft = false "
            "WHERE scope_kind = 'lote' AND scope_value = :b AND draft"
        ),
        {"b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


async def drop_batch_drafts(db: AsyncSession, batch: str) -> int:
    """Discarding the import deletes its draft thresholds: they never took effect."""
    res = await db.execute(
        text("DELETE FROM alert_rule WHERE scope_kind = 'lote' AND scope_value = :b AND draft"),
        {"b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


async def mark_manual(db: AsyncSession, batch: str) -> None:
    """The new nodes of this batch wait for the operator's choice, also after the review closes:
    no recommended item or inherited policy turns itself on (``core.monitor_choice``)."""
    await db.execute(
        text(
            "UPDATE node_candidate SET data = data || CAST(:patch AS jsonb) "
            "WHERE batch = :b AND status = 'pending' AND coalesce(data->>'action', '') <> 'update'"
        ),
        {"patch": '{"manual": true}', "b": batch},
    )


async def clear_review_choice(db: AsyncSession, batch: str) -> int:
    """The operator now asks to APPLY the batch's policy: pending rows marked earlier with «review
    first» or «I choose» (a confirmation that was interrupted and resumed) drop those marks."""
    res = await db.execute(
        text(
            "UPDATE node_candidate SET data = data - 'manual' - 'review' "
            "WHERE batch = :b AND status = 'pending' AND coalesce(data->>'action', '') <> 'update'"
        ),
        {"b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


async def mark_named(db: AsyncSession, batch: str) -> int:
    """A policy was bound to this batch on purpose: its manual nodes, and the rows still waiting to
    become nodes, follow that policy (and only it) from now on. The review hold is kept."""
    await db.execute(
        text(
            "UPDATE node_candidate SET data = (CASE WHEN data->>'manual' = 'true' "
            "THEN data - 'manual' - 'policy_id' - 'rules' ELSE data END) "
            "|| CAST(:patch AS jsonb) "
            "WHERE batch = :b AND status = 'pending' AND coalesce(data->>'action', '') <> 'update'"
        ),
        {"patch": '{"named": true}', "b": batch},
    )
    held = select(Node).where(Node.attrs["import_batch"].astext == batch).with_for_update()
    await monpolicy.forget_unchosen(db, list(await db.scalars(held)))
    res = await db.execute(
        text(
            "UPDATE node SET attrs = attrs || CAST(:patch AS jsonb) "
            "WHERE attrs->>'import_batch' = :b AND attrs->>'monitor_choice' = 'manual'"
        ),
        {"patch": '{"monitor_choice": "named", "named_policy_selection": true}', "b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


def review_holds(node_attrs: dict[str, Any] | None) -> bool:
    """Does this node wait for its batch review? Every automatic activation checks this."""
    return bool((node_attrs or {}).get("import_review"))


async def _after_create(
    db: AsyncSession,
    node: Node,
    data: dict[str, Any],
    batch: str,
    user: AppUser | None = None,
) -> None:
    """What a new node of an import gets besides its own fields: its batch (the monitoring policy
    chosen for the batch applies to it when its discovery ends), the categories to monitor and
    its CLI credential list (primary, then backup)."""
    attrs = dict(node.attrs or {})
    attrs["import_batch"] = batch
    if data.get("policy_id") or data.get("named"):
        attrs["named_policy_selection"] = True
    if data.get("manual"):
        # the operator chose to review first: nothing is applied by itself, not even the policy
        # preselected for the batch, until they bind or apply it on the review screen
        attrs[monitor_choice.KEY] = monitor_choice.MANUAL
    elif data.get("policy_id") or data.get("rules") or data.get("named"):
        attrs[monitor_choice.KEY] = monitor_choice.NAMED  # what the batch chose, not the inherited
    if data.get("review"):
        attrs["import_review"] = True
    # who decided what applies: only when the load applies it («elegir después» decides nothing)
    by = None
    if user is not None and not data.get("manual"):
        by = audit.Actor(user.id, user.username)
    # «elegir después» keeps nothing of the load's rules or policy on the node: nothing that was
    # not chosen can be applied later by a rediscovery or by choosing something else
    if data.get("rules") and not data.get("manual"):
        attrs["monitor_rules"] = list(data["rules"])
        if by is not None:
            attrs["monitor_authorized"] = {
                "user_id": by.user_id,
                "name": by.username,
                "at": datetime.now(UTC).isoformat(),
            }
    node.attrs = attrs
    cli_ids = [c for c in (data.get("cli_ids") or []) if c is not None]
    if cli_ids:
        await pool.set_chain(db, "node", node.id, cli_ids)
    if data.get("policy_id") and not data.get("manual"):
        await monpolicy.add_binding(db, int(data["policy_id"]), "lote", batch, by=by)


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
