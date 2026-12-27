# ruff: noqa: E501
"""Bulk update of EXISTING nodes from an import list (inventory, ADR-067).

The second operation of «Importar nodos» (the first creates nodes): the nodes already exist and the
file corrects some of their data. The operator chooses how each row finds its node (current IP or
current name), which fields are updated, and the file says the new values.

* Only the chosen fields change. A column that is not assigned is out of the update; an empty cell
  keeps the value the node has; to ERASE an optional value the cell says ``[borrar]``.
* Each field keeps the rules of its owner (the node edit screen, the POP edit screen, the import):
  the same validations, the same manual-vs-discovered distinction (vendor / model are the operator's
  HINTS; what the equipment reports is never written here), nodes keep their identity (id, history,
  samples, monitoring) when the name or the IP changes.
* Fields of the POP (coordinates, region, commune, address, POP type) are shared by every node in the
  site: the preview lists all the affected nodes and confirming asks to acknowledge it.
* The preview is per change (node, field, current -> new) and tells apart rows with no match,
  ambiguous ones, invalid ones, IP conflicts and contradictory values for a shared site. Confirming
  rechecks each value against the current data (a value that changed since the preview is reported as a
  conflict, never overwritten) and is idempotent: a retry applies nothing twice.
* Changing the IP, the SNMP credential or the CLI access tells which check applies (identification of
  the node, SSH identity) and offers to run it; monitoring selection stays in its later flow.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import bulk_lock, candidates, pops
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core.models import (
    CliCredential,
    ConsoleServer,
    ImportUpload,
    Node,
    NodeCandidate,
    Site,
    SnmpCredential,
)
from ztnms.core.names import clean_name

SOURCE = "inv_update"
MAX_HISTORY = 500  # nodes whose own history gets an entry per confirmation
CLEAR = "[borrar]"  # the explicit action that erases an optional value
IDENTIFIERS = {
    "ip": "IP de gestión actual",
    "name": "Nombre actual",
    "auto": "IP de gestión; si la celda está vacía, nombre exacto",
}
CONSOLE_FIELDS = ("console", "console_credential", "console_name")


@dataclass(frozen=True, slots=True)
class Target:
    """A column of the file: what it is and the headers it is recognised by."""

    label: str
    names: tuple[str, ...]


# mapping target -> column description (in the order the mapping screen shows them)
TARGETS: dict[str, Target] = {
    "cur_ip": Target(
        "IP de gestión ACTUAL (identifica el nodo)",
        (
            "ip",
            "ip_gestion",
            "ip gestion",
            "ip de gestión",
            "mgmt_ip",
            "equipo_ip",
            "ip_actual",
            "ip actual",
        ),
    ),
    "cur_name": Target(
        "Nombre ACTUAL (identifica el nodo)",
        ("nombre", "nodo", "hostname", "name", "equipo_nombre", "nombre_actual", "nombre actual"),
    ),
    "new_name": Target(
        "Nombre NUEVO", ("nombre_nuevo", "nodo_nuevo", "nombre nuevo", "nuevo_nombre", "name_new")
    ),
    "new_ip": Target(
        "IP de gestión NUEVA",
        ("ip_nueva", "ip nueva", "nueva_ip", "ip_nuevo", "new_ip", "ip_gestion_nueva"),
    ),
    "safe_ip": Target("IP safe", ("ip_safe", "ip safe", "ip_segura", "safe_ip")),
    "pop": Target(
        "Sitio (nemónico del sitio de destino)",
        ("sitio", "pop", "nemonico", "nemónico", "site", "equipo_pop"),
    ),
    "role": Target("Rol", ("rol", "role")),
    "tipo": Target(
        "Tipo de nodo (ATN, ACSR, R6K, PE, OTRO)", ("tipo_nodo", "tipo nodo", "tipo de nodo")
    ),
    "snmp": Target(
        "Credencial SNMP primaria (nombre guardado)",
        ("credencial_snmp_primaria", "credencial_snmp", "perfil", "credencial"),
    ),
    "snmp_alt": Target(
        "Credencial SNMP de respaldo (nombre guardado)",
        ("credencial_snmp_respaldo", "perfil_respaldo"),
    ),
    "cli": Target(
        "Credencial CLI primaria (nombre guardado)", ("credencial_cli_primaria", "credencial_cli")
    ),
    "cli_alt": Target("Credencial CLI de respaldo (nombre guardado)", ("credencial_cli_respaldo",)),
    "protocol": Target(
        "Acceso CLI (ssh, telnet o ninguno)", ("protocolo", "protocolo_cli", "metodo_cli")
    ),
    "cli_port": Target("Puerto CLI", ("puerto_cli", "cli_port", "puerto")),
    "hint_vendor": Target("Vendor (pista del operador)", ("vendor", "fabricante", "marca")),
    "hint_model": Target("Modelo (pista del operador)", ("modelo", "model", "equipo_mpu")),
    "lat": Target("Latitud (del sitio)", ("lat", "latitud", "latitude", "lat_google")),
    "lon": Target("Longitud (del sitio)", ("lon", "lng", "longitud", "longitude", "lon_google")),
    "region": Target("Región (del sitio)", ("region", "región", "equipo_region")),
    "comuna": Target("Comuna (del sitio)", ("comuna",)),
    "direccion": Target(
        "Dirección (del sitio)", ("direccion_sitio", "direccion", "dirección", "address_pop")
    ),
    "site_tipo": Target(
        "Tipo de sitio (RE, POP, NOC, DATACENTER)", ("tipo_sitio", "tipo_pop", "tipo pop")
    ),
    "console_server": Target(
        "Servidor de consolas SAFE (nombre o IP del servidor)",
        (
            "servidor_consola",
            "servidor consola",
            "servidor de consolas",
            "consola_servidor",
            "console_server",
        ),
    ),
    "console_port": Target(
        "Puerto TCP de la línea de consola",
        ("puerto_linea", "puerto linea", "puerto_consola", "linea_consola", "console_port"),
    ),
    "console_credential": Target(
        "Credencial SAFE (nombre guardado)", ("credencial_safe", "credencial safe")
    ),
    "console_name": Target(
        "Nombre exacto esperado en el prompt", ("nombre_prompt", "nombre prompt", "prompt_esperado")
    ),
}
IDENT_TARGETS = ("cur_ip", "cur_name")


@dataclass(frozen=True, slots=True)
class FieldDef:
    key: str
    label: str
    columns: tuple[str, ...]  # targets that must be mapped
    group: str  # node | site
    clearable: bool
    effect: str  # inventory | identify | access
    note: str = ""


FIELDS: dict[str, FieldDef] = {f.key: f for f in (
    FieldDef("name", "Nombre", ("new_name",), "node", True, "inventory", "El nombre que le da el operador; «[borrar]» vuelve al sysName descubierto."),
    FieldDef("ip", "IP de gestión", ("new_ip",), "node", False, "identify", "Cambia la IP del MISMO nodo (conserva su historial y su monitoreo)."),
    FieldDef("safe_ip", "IP safe", ("safe_ip",), "node", True, "inventory"),
    FieldDef("site", "Sitio del nodo", ("pop",), "node", False, "inventory", "Mueve el nodo a otro sitio que ya existe."),
    FieldDef("role", "Rol", ("role",), "node", False, "inventory"),
    FieldDef("tipo", "Tipo de nodo", ("tipo",), "node", True, "inventory", "Un tipo puesto aquí es manual: la sugerencia automática no lo reemplaza."),
    FieldDef("snmp", "Credencial SNMP primaria", ("snmp",), "node", True, "identify", "Por nombre de una credencial guardada; «[borrar]» vuelve a heredar la del sitio."),
    FieldDef("snmp_alt", "Credencial SNMP de respaldo", ("snmp_alt",), "node", True, "inventory"),
    FieldDef("cli", "Credencial CLI primaria", ("cli",), "node", True, "access", "Por nombre de una credencial CLI guardada."),
    FieldDef("cli_alt", "Credencial CLI de respaldo", ("cli_alt",), "node", True, "access"),
    FieldDef("protocol", "Acceso CLI", ("protocol",), "node", True, "access", "ssh, telnet o ninguno; «[borrar]» hereda del sitio."),
    FieldDef("cli_port", "Puerto CLI", ("cli_port",), "node", True, "access"),
    FieldDef("hint_vendor", "Vendor (pista)", ("hint_vendor",), "node", True, "inventory", "Es la pista del operador, que el discovery verifica; el vendor que reporta el equipo no se escribe aquí."),
    FieldDef("hint_model", "Modelo (pista)", ("hint_model",), "node", True, "inventory", "Igual: pista del operador. El modelo y la versión descubiertos no se editan."),
    FieldDef("coords", "Coordenadas del sitio", ("lat", "lon"), "site", False, "inventory", "Son del sitio: las comparten todos sus nodos."),
    FieldDef("region", "Región del sitio", ("region",), "site", True, "inventory"),
    FieldDef("comuna", "Comuna del sitio", ("comuna",), "site", True, "inventory"),
    FieldDef("direccion", "Dirección del sitio", ("direccion",), "site", True, "inventory"),
    FieldDef("site_tipo", "Tipo de sitio", ("site_tipo",), "site", True, "inventory"),
    FieldDef("console", "Línea de consola SAFE", ("console_server", "console_port"), "node", False, "inventory", "Es la dirección del servidor de consolas y el puerto de la línea, no la «IP safe» informativa. Una celda vacía conserva ese dato."),
    FieldDef("console_credential", "Credencial SAFE", ("console_credential",), "node", True, "inventory", "Por nombre de una credencial guardada. Sin ella la línea queda «Pendiente de credencial SAFE»."),
    FieldDef("console_name", "Nombre esperado en el prompt", ("console_name",), "node", True, "inventory", "Solo administradores; «[borrar]» vuelve al nombre del nodo (o, si falta, al sysName)."),
)}  # fmt: skip
SITE_LIMITS = {"region": 120, "comuna": 100, "direccion": 300}

# result of a row: what the preview tells apart
UPDATE, UNCHANGED, NO_MATCH, AMBIGUOUS, INVALID, CONFLICT = (
    "update", "unchanged", "nomatch", "ambiguous", "invalid", "conflict",
)  # fmt: skip
RESULT_LABELS = {
    UPDATE: "se actualizará",
    UNCHANGED: "sin cambios",
    NO_MATCH: "sin coincidencia",
    AMBIGUOUS: "ambigua",
    INVALID: "inválida",
    CONFLICT: "en conflicto",
}


class UpdateError(candidates.CandidateError):
    """User-facing error of the update flow."""


@dataclass(frozen=True, slots=True)
class UpdateOptions:
    identifier: str = "ip"  # ip | name
    fields: tuple[str, ...] = ()
    mapping: dict[str, int] = field(default_factory=dict)  # TARGETS key -> column index


def guess_mapping(columns: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for key, target in TARGETS.items():
        for idx, col in enumerate(columns):
            low = col.strip().lower()
            if any(w in low for w in candidates.SECRET_WORDS):
                continue
            if low in target.names and idx not in out.values():
                out[key] = idx
                break
    return out


TEMPLATE_HEADERS = {
    "cur_ip": "ip_gestion", "cur_name": "nodo", "new_name": "nodo_nuevo", "new_ip": "ip_nueva",
    "safe_ip": "ip_safe", "pop": "sitio", "role": "rol", "tipo": "tipo_nodo",
    "snmp": "credencial_snmp_primaria", "snmp_alt": "credencial_snmp_respaldo",
    "cli": "credencial_cli_primaria", "cli_alt": "credencial_cli_respaldo",
    "protocol": "protocolo", "cli_port": "puerto_cli", "hint_vendor": "vendor",
    "hint_model": "modelo", "lat": "latitud", "lon": "longitud", "region": "region",
    "comuna": "comuna", "direccion": "direccion_sitio", "site_tipo": "tipo_sitio",
    "console_server": "servidor_consola", "console_port": "puerto_linea",
    "console_credential": "credencial_safe", "console_name": "nombre_prompt",
}  # fmt: skip


def template_columns() -> list[str]:
    """The header of the update template: the current IP and name identify the node, then one
    column per field. Every header is one the mapping recognises."""
    return [TEMPLATE_HEADERS[k] for k in TARGETS]


def documented_columns() -> list[tuple[str, str, str]]:
    """(header, what it is, whose data it is) for the help table of the update screen."""
    owner = {
        k: ("Sitio (todos sus nodos)" if f.group == "site" else "Nodo") for k, f in FIELDS.items()
    }
    out = []
    for key, target in TARGETS.items():
        field_key = next((k for k, f in FIELDS.items() if key in f.columns), None)
        who = "Identifica el nodo" if key in IDENT_TARGETS else owner.get(field_key or "", "")
        out.append((TEMPLATE_HEADERS[key], target.label, who))
    return out


CONSOLE_TEMPLATE = ("cur_ip", "cur_name", "console_server", "console_port",
                    "console_credential", "console_name")  # fmt: skip


def console_template_columns() -> list[str]:
    return [TEMPLATE_HEADERS[k] for k in CONSOLE_TEMPLATE]


def default_fields(mapping: dict[str, int]) -> list[str]:
    """The fields whose columns the file has: the screen ticks them (the operator can untick)."""
    return [k for k, f in FIELDS.items() if all(c in mapping for c in f.columns)]


def validate_options(options: UpdateOptions) -> None:
    if options.identifier not in IDENTIFIERS:
        raise UpdateError("Elija cómo se identifica cada nodo: IP actual o nombre actual.")
    ident = "cur_name" if options.identifier == "name" else "cur_ip"
    if options.identifier == "auto" and "cur_name" in options.mapping:
        ident = "cur_name" if "cur_ip" not in options.mapping else ident
    if ident not in options.mapping:
        raise UpdateError(f"Asigne la columna de «{TARGETS[ident].label}».")
    fields = [f for f in options.fields if f in FIELDS]
    if not fields:
        raise UpdateError("Elija al menos un campo para actualizar.")
    for key in fields:
        missing = [TARGETS[c].label for c in FIELDS[key].columns if c not in options.mapping]
        if missing:
            raise UpdateError(
                f"Para actualizar «{FIELDS[key].label}» asigne la columna: "
                + ", ".join(missing)
                + "."
            )
    for cur, new, what in (("cur_name", "new_name", "nombre"), ("cur_ip", "new_ip", "IP")):
        if (
            cur in options.mapping
            and new in options.mapping
            and options.mapping[cur] == options.mapping[new]
        ):
            raise UpdateError(
                f"La columna del {what} actual y la del {what} nuevo no pueden ser la misma."
            )


def _cell(row: list[str], mapping: dict[str, int], key: str) -> str:
    idx = mapping.get(key)
    return row[idx].strip() if idx is not None and idx < len(row) else ""


def _is_clear(text: str) -> bool:
    return text.strip().lower() == CLEAR


def _coords_text(lat: float | None, lon: float | None) -> str:
    return "—" if lat is None or lon is None else f"{lat:.5f}, {lon:.5f}"


def _shown(value: Any) -> str:
    return "—" if value in (None, "", []) else str(value)


@dataclass(slots=True)
class Lookups:
    """What a row is checked against (read once per preview)."""

    snmp: dict[str, SnmpCredential]
    cli: dict[str, CliCredential]
    by_nem: dict[str, Site]
    node_types: set[str]
    roles: dict[str, str]
    pop_types: set[str]
    snmp_names: dict[int, str]
    cli_names: dict[int, str]
    chains: dict[int, list[int]]
    sites: dict[int, Site]
    servers: dict[int, ConsoleServer] = field(default_factory=dict)
    # (server address, port) -> the nodes that have that line, under any server record
    held: dict[tuple[str, int], list[Node]] = field(default_factory=dict)


def _line_text(lk: Lookups, server_id: int | None, port: int | None) -> str:
    server = lk.servers.get(server_id) if server_id is not None else None
    if server is None:
        return "sin consola"
    return f"{server.name} ({server.host}, {server.method}) · línea {port}"


def _console_text(
    lk: Lookups, line: list[int | None], cred_id: int | None, name: str | None
) -> str:
    if line[0] is None:
        return "sin consola" + (f" · nombre esperado {name}" if name else "")
    cred = f"credencial {lk.cli_names.get(cred_id, '—')}" if cred_id else "sin credencial SAFE"
    out = f"{_line_text(lk, line[0], line[1])} · {cred}"
    return out + (f" · nombre esperado {name}" if name else "")


def _console_changes(
    row: list[str], options: UpdateOptions, fields: set[str], node: Node, lk: Lookups,
    problems: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:  # fmt: skip
    """The node's SAFE console for one row: (changes, what the preview shows, result when it is
    not simply valid). An empty cell keeps what the node has. The rules are those of its page."""
    m = options.mapping
    out: list[dict[str, Any]] = []
    result = ""
    cur_line: list[int | None] = [node.console_server_id, node.console_port]
    line = list(cur_line)
    asked = ""  # what the row asks for when it names no usable server
    said = any(
        _cell(row, m, column)
        for key in CONSOLE_FIELDS
        if key in fields
        for column in FIELDS[key].columns
    )
    cred_id = node.console_credential_id
    name = node.console_expected_name

    def host_of(pair: list[int | None]) -> str | None:
        server = lk.servers.get(pair[0]) if pair[0] is not None else None
        return server.host.lower() if server else None

    def method_of(pair: list[int | None]) -> str | None:
        server = lk.servers.get(pair[0]) if pair[0] is not None else None
        return server.method if server else None

    if "console" in fields:
        server_text = _cell(row, m, "console_server")
        port_text = _cell(row, m, "console_port")
        if _is_clear(server_text) or _is_clear(port_text):
            problems.append("la línea de consola no se borra desde una planilla: use la ficha")
            server_text = port_text = ""
        if server_text:
            found = console_inv.match_servers(list(lk.servers.values()), server_text)
            if len(found) != 1:
                asked = f"{server_text} (sin identificar) · línea {port_text or cur_line[1] or '—'}"
            if not found:
                problems.append(f"servidor de consolas desconocido: «{server_text}»")
                result = NO_MATCH
            elif len(found) > 1:
                names = ", ".join(sorted(s.name for s in found))
                problems.append(
                    f"«{server_text}» coincide con varios servidores ({names}): use el nombre"
                )
                result = AMBIGUOUS
            else:
                line[0] = found[0].id
        if port_text:
            try:
                line[1] = console_inv.parse_port(port_text)
            except console_inv.ConsoleError as exc:
                problems.append(str(exc))
        if (server_text or port_text) and not problems:
            if line[0] is None:
                problems.append("falta el servidor de consolas de la línea")
            elif line[1] is None:
                problems.append("falta el puerto TCP de la línea")
            elif line != cur_line:
                others = _line_holders(lk, line, node)
                if others:
                    who = ", ".join(n.label for n in others)
                    problems.append(f"la línea {line[1]} de ese servidor ya está asignada a {who}")
                    result = CONFLICT
                out.append(
                    _change("console", cur_line, line, _line_text(lk, cur_line[0], cur_line[1]),
                            _line_text(lk, line[0], line[1]))
                )  # fmt: skip
    if "console_credential" in fields:
        text = _cell(row, m, "console_credential")
        old_text = lk.cli_names.get(cred_id, "—") if cred_id else "—"
        if _is_clear(text):
            if cred_id:
                out.append(
                    _change(
                        "console_credential", cred_id, None, old_text, "—", clear=True, line=line
                    )
                )
                cred_id = None
        elif text:
            cred = lk.cli.get(text.lower())
            if cred is None:
                problems.append(
                    f"la credencial SAFE «{text}» no existe (se elige por el nombre de una guardada)"
                )
            elif line[0] is None:
                problems.append("el nodo no tiene línea de consola: indique servidor y puerto")
            elif cred.id != cred_id:
                out.append(
                    _change("console_credential", cred_id, cred.id, old_text, cred.name, line=line)
                )
                cred_id = cred.id
    if "console_name" in fields:
        text = _cell(row, m, "console_name")
        if _is_clear(text):
            if name:
                out.append(
                    _change("console_name", name, None, name, "(sysName)", clear=True, line=line)
                )
                name = None
        elif text:
            try:
                value = console_inv.parse_expected_name(text)
            except console_inv.ConsoleError as exc:
                problems.append(str(exc))
            else:
                if value != name:
                    out.append(
                        _change("console_name", name, value, _shown(name), _shown(value), line=line)
                    )
                    name = value
    for change in out:
        change["host"] = host_of(change["line"] if "line" in change else change["new"])
        change["method"] = method_of(change["line"] if "line" in change else change["new"])
    if said and not problems and line == cur_line and cur_line[0] is not None:
        others = _line_holders(lk, line, node)
        if others:
            who = ", ".join(n.label for n in others)
            problems.append(
                f"la línea actual de este nodo también está asignada a {who}: resuélvalo en la "
                "ficha (quitar la línea a quien no corresponda) y repita la carga"
            )
            result = CONFLICT
    if not out:
        kind = "same"
    elif cur_line[0] is None and line[0] is not None:
        kind = "new"
    elif any(c["old"] not in (None, [None, None]) for c in out):
        kind = "replace"
    else:
        kind = "complete"
    shown = {
        "current": _console_text(lk, cur_line, node.console_credential_id, node.console_expected_name),
        "proposed": asked or _console_text(lk, line, cred_id, name),
        "said": said,
        "unresolved": bool(asked),  # names no usable server: it proposes nothing to compare
        "kind": kind,
        "wanted": [line, cred_id, name],
        "line": line,
        "pending_credential": line[0] is not None and cred_id is None,
    }  # fmt: skip
    return out, shown, result


def _line_key(lk: Lookups, line: list[int | None]) -> tuple[str, int] | None:
    server = lk.servers.get(line[0]) if line[0] is not None else None
    return (server.host.lower(), line[1]) if server is not None and line[1] is not None else None


def _line_holders(lk: Lookups, line: list[int | None], node: Node) -> list[Node]:
    key = _line_key(lk, line)
    return [n for n in lk.held.get(key, []) if n.id != node.id] if key else []


CONSOLE_KINDS = {
    "new": "Asignación nueva", "replace": "Reemplazo", "complete": "Completa datos",
    "same": "Sin cambios",
}  # fmt: skip


def _change(
    key: str, old: Any, new: Any, old_text: str, new_text: str, *, clear: bool = False, **extra: Any
) -> dict[str, Any]:
    return {
        "field": key, "old": old, "new": new, "old_text": old_text, "new_text": new_text,
        "clear": clear, **extra,
    }  # fmt: skip


def _node_changes(
    row: list[str], options: UpdateOptions, fields: set[str], node: Node, lk: Lookups,
    problems: list[str], notes: list[str],
) -> list[dict[str, Any]]:  # fmt: skip
    """The changes of the NODE's own fields for one row (validated like the node edit screen)."""
    out: list[dict[str, Any]] = []
    m = options.mapping

    def get(key: str) -> tuple[str, bool]:
        text = _cell(row, m, key)
        return text, _is_clear(text)

    def need_clearable(key: str) -> bool:
        if FIELDS[key].clearable:
            return True
        problems.append(f"«{FIELDS[key].label}» no se puede borrar")
        return False

    if "name" in fields:
        text, clear = get("new_name")
        if clear and need_clearable("name"):
            if node.display_name:
                out.append(
                    _change(
                        "name", node.display_name, None, node.display_name, "(sysName)", clear=True
                    )
                )
        elif text and len(text) > 255:
            problems.append("el nombre nuevo supera 255 caracteres")
        elif text and text != (node.display_name or ""):
            out.append(_change("name", node.display_name, text, _shown(node.display_name), text))
        if (
            any(c["field"] == "name" for c in out)
            and node.console_server_id is not None
            and not node.console_expected_name
        ):
            new_name = next(c["new"] for c in out if c["field"] == "name")
            probe = Node(
                console_server_id=node.console_server_id, display_name=new_name,
                sys_name=node.sys_name, attrs=node.attrs,
            )  # fmt: skip
            notes.append(
                probe.console_warning
                or "este nodo tiene consola SAFE: su nombre es el que la línea debe responder"
            )
    if "ip" in fields:
        text, clear = get("new_ip")
        if clear:
            need_clearable("ip")
            text = ""
        if text:
            try:
                ip = inv.normalize_ip(text)
            except inv.InventoryError as exc:
                problems.append(f"IP nueva: {exc}")
            else:
                if ip != str(node.mgmt_ip):
                    out.append(_change("ip", str(node.mgmt_ip), ip, str(node.mgmt_ip), ip))
    if "safe_ip" in fields:
        text, clear = get("safe_ip")
        cur = str(node.safe_ip) if node.safe_ip else None
        if clear and need_clearable("safe_ip"):
            if cur:
                out.append(_change("safe_ip", cur, None, cur, "—", clear=True))
        elif text:
            try:
                ip = inv.normalize_ip(text)
            except inv.InventoryError as exc:
                problems.append(f"IP safe: {exc}")
            else:
                if ip != cur:
                    out.append(_change("safe_ip", cur, ip, _shown(cur), ip))
    if "site" in fields:
        text, clear = get("pop")
        if clear:
            need_clearable("site")
            text = ""
        if text:
            code = pops.validate_nemonico(text)
            target = lk.by_nem.get(code) if code else None
            if target is None:
                problems.append(f"el sitio «{text}» no existe. Créelo antes al incorporar un nodo")
            elif target.id != node.site_id:
                cur_site = lk.sites.get(node.site_id)
                out.append(
                    _change("site", node.site_id, target.id,
                            (cur_site.nemonico or cur_site.name) if cur_site else "—",
                            target.nemonico or target.name)
                )  # fmt: skip
    if "role" in fields:
        text, clear = get("role")
        if clear:
            need_clearable("role")
            text = ""
        if text:
            role = lk.roles.get(text.lower())
            if role is None:
                problems.append(f"rol desconocido: {text!r}")
            elif role != node.role:
                out.append(_change("role", node.role, role, node.role, role))
    if "tipo" in fields:
        text, clear = get("tipo")
        if clear and need_clearable("tipo"):
            if node.tipo:
                out.append(_change("tipo", node.tipo, None, node.tipo, "—", clear=True))
        elif text:
            code = text.upper()
            if code not in lk.node_types:
                problems.append(f"tipo de nodo desconocido: {text!r}")
            elif code != (node.tipo or ""):
                out.append(_change("tipo", node.tipo, code, _shown(node.tipo), code))
    for key, attr_id, names in (
        ("snmp", "snmp_credential_id", lk.snmp),
        ("snmp_alt", "snmp_credential_alt_id", lk.snmp),
    ):
        if key not in fields:
            continue
        text, clear = get(key)
        cur_id = getattr(node, attr_id)
        cur_name = lk.snmp_names.get(cur_id, "—") if cur_id else "—"
        if clear and need_clearable(key):
            if cur_id:
                out.append(
                    _change(
                        key,
                        cur_id,
                        None,
                        cur_name,
                        "(hereda del sitio)" if key == "snmp" else "—",
                        clear=True,
                    )
                )
        elif text:
            cred = names.get(text.lower())
            if cred is None:
                problems.append(
                    f"la credencial SNMP «{text}» no existe (se elige por el nombre de una guardada)"
                )
            elif cred.id != cur_id:
                out.append(_change(key, cur_id, cred.id, cur_name, cred.name))
    chain = lk.chains.get(node.id, [])
    for key, pos in (("cli", 0), ("cli_alt", 1)):
        if key not in fields:
            continue
        text, clear = get(key)
        cur_id = chain[pos] if len(chain) > pos else None
        cur_name = lk.cli_names.get(cur_id, "—") if cur_id else "—"
        if clear and need_clearable(key):
            if cur_id:
                out.append(_change(key, cur_id, None, cur_name, "—", clear=True))
        elif text:
            cli_cred = lk.cli.get(text.lower())
            if cli_cred is None:
                problems.append(
                    f"la credencial CLI «{text}» no existe (se elige por el nombre de una guardada)"
                )
            elif cli_cred.id != cur_id:
                out.append(_change(key, cur_id, cli_cred.id, cur_name, cli_cred.name))
    if "protocol" in fields:
        text, clear = get("protocol")
        if clear and need_clearable("protocol"):
            if node.cli_method:
                out.append(
                    _change(
                        "protocol", node.cli_method, None, node.cli_method, "(hereda)", clear=True
                    )
                )
        elif text:
            word = {"ninguno": "none", "none": "none"}.get(text.lower(), text.lower())
            if word not in {c.value for c in inv.CliMethod}:
                problems.append(f"acceso CLI desconocido: {text!r} (ssh, telnet o ninguno)")
            elif word != node.cli_method:
                out.append(
                    _change("protocol", node.cli_method, word, _shown(node.cli_method), word)
                )
    if "cli_port" in fields:
        text, clear = get("cli_port")
        if clear and need_clearable("cli_port"):
            if node.cli_port:
                out.append(
                    _change("cli_port", node.cli_port, None, str(node.cli_port), "—", clear=True)
                )
        elif text:
            if not text.isdigit() or not 1 <= int(text) <= 65535:
                problems.append(f"puerto CLI inválido: {text!r}")
            elif int(text) != node.cli_port:
                out.append(
                    _change("cli_port", node.cli_port, int(text), _shown(node.cli_port), text)
                )
    for key, attr, limit in (("hint_vendor", "hint_vendor", 64), ("hint_model", "hint_model", 128)):
        if key not in fields:
            continue
        text, clear = get(key)
        cur = getattr(node, attr)
        if clear and need_clearable(key):
            if cur:
                out.append(_change(key, cur, None, cur, "—", clear=True))
        elif text:
            if len(text) > limit:
                problems.append(f"{FIELDS[key].label}: máximo {limit} caracteres")
            elif text != (cur or ""):
                out.append(_change(key, cur, text, _shown(cur), text))
    return out


def _site_changes(
    row: list[str], options: UpdateOptions, fields: set[str], site: Site, lk: Lookups,
    problems: list[str], notes: list[str],
) -> list[dict[str, Any]]:  # fmt: skip
    """The changes of the fields of the node's SITE (shared by all its nodes)."""
    out: list[dict[str, Any]] = []
    m = options.mapping
    if "coords" in fields:
        try:
            lat, lon, cnotes = candidates.parse_coords(_cell(row, m, "lat"), _cell(row, m, "lon"))
        except (ValueError, pops.PopError) as exc:
            problems.append(
                "coordenadas inválidas: "
                + (
                    str(exc)
                    if isinstance(exc, pops.PopError)
                    else "use números decimales (p. ej. -33.45)"
                )
            )
        else:
            notes += cnotes
            if lat is not None and lon is not None and (lat, lon) != (site.lat, site.lon):
                out.append(
                    _change("coords", [site.lat, site.lon], [lat, lon],
                            _coords_text(site.lat, site.lon), _coords_text(lat, lon), site_id=site.id)
                )  # fmt: skip
    for key in ("region", "comuna", "direccion", "site_tipo"):
        if key not in fields:
            continue
        text = _cell(row, m, key)
        attr = "tipo" if key == "site_tipo" else key
        cur = getattr(site, attr)
        if _is_clear(text):
            if cur:
                out.append(_change(key, cur, None, cur, "—", clear=True, site_id=site.id))
        elif text:
            if key == "site_tipo":
                text = text.upper()
                if text not in lk.pop_types:
                    problems.append(f"tipo de sitio desconocido: {text!r}")
                    continue
            elif len(text) > SITE_LIMITS[key]:
                problems.append(f"{FIELDS[key].label}: máximo {SITE_LIMITS[key]} caracteres")
                continue
            if text != (cur or ""):
                out.append(_change(key, cur, text, _shown(cur), text, site_id=site.id))
    return out


NAME_NEEDS_ADMIN = "El nombre esperado en el prompt solo lo configura un administrador."


async def preview(
    db: AsyncSession, upload_id: str, options: UpdateOptions, *, user_id: int | None,
    can_set_console_name: bool = False,
) -> tuple[str, dict[str, int]]:  # fmt: skip
    """Build the rows of the preview (``NodeCandidate`` with source ``inv_update``): nothing about
    the inventory changes here. Returns ``(batch, counts by result)``."""
    validate_options(options)
    upload = await db.get(ImportUpload, upload_id)
    if upload is None:
        raise UpdateError("La carga expiró: suba el archivo otra vez.")
    fields = {f for f in options.fields if f in FIELDS}
    if "console_name" in fields and not can_set_console_name:
        raise UpdateError(NAME_NEEDS_ADMIN)
    nodes = list((await db.execute(select(Node).where(Node.origin != "internal"))).scalars())
    by_ip = {str(n.mgmt_ip): n for n in nodes}
    by_name: dict[str, list[Node]] = defaultdict(list)
    for n in nodes:
        for name in {clean_name(n.display_name), clean_name(n.sys_name)}:
            if name:
                by_name[name.lower()].append(n)
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    site_nodes: dict[int, int] = dict(
        (await db.execute(select(Node.site_id, func.count()).group_by(Node.site_id))).all()
    )
    snmp = list((await db.execute(select(SnmpCredential))).scalars())
    cli = list((await db.execute(select(CliCredential))).scalars())
    chains: dict[int, list[int]] = defaultdict(list)
    if {"cli", "cli_alt"} & fields:
        from ztnms.core.models import CliCredentialLink

        for sid, cid in await db.execute(
            select(CliCredentialLink.scope_id, CliCredentialLink.credential_id)
            .where(CliCredentialLink.scope == "node")
            .order_by(CliCredentialLink.scope_id, CliCredentialLink.position, CliCredentialLink.id)
        ):
            chains[int(sid)].append(int(cid))
    lk = Lookups(
        snmp={c.name.lower(): c for c in snmp},
        cli={c.name.lower(): c for c in cli},
        by_nem={s.nemonico: s for s in sites.values() if s.nemonico},
        node_types={t.code for t in await inv.node_type_codes(db)},
        roles={r.value.lower(): r.value for r in inv.NodeRole},
        pop_types={t.code for t in await pops.type_codes(db)},
        snmp_names={c.id: c.name for c in snmp},
        cli_names={c.id: c.name for c in cli},
        chains=chains,
        sites=sites,
        servers={s.id: s for s in await console_inv.all_servers(db)},
    )
    for n in nodes:
        key = _line_key(lk, [n.console_server_id, n.console_port])
        if key:
            lk.held.setdefault(key, []).append(n)
    exact: dict[str, list[Node]] = defaultdict(list)
    for n in nodes:
        for known in {clean_name(n.display_name), clean_name(n.sys_name)}:
            if known:
                exact[known].append(n)
    batch = str(uuid.uuid4())
    out: list[dict[str, Any]] = []
    for line_no, row in enumerate(upload.rows, start=2):
        notes: list[str] = []
        problems: list[str] = []
        result = UPDATE
        node: Node | None = None
        mode = options.identifier
        if mode == "auto":
            mode = "ip" if _cell(row, options.mapping, "cur_ip") else "name"
        ident = _cell(row, options.mapping, "cur_ip" if mode == "ip" else "cur_name")
        if not ident:
            result, problems = INVALID, ["sin identificador (celda vacía)"]
        elif mode == "ip":
            try:
                ip = inv.normalize_ip(ident)
            except inv.InventoryError as exc:
                result, problems = INVALID, [str(exc)]
            else:
                node = by_ip.get(ip)
                if node is None:
                    result, problems = NO_MATCH, [f"no hay un nodo con la IP {ip}"]
        else:
            # without an IP, and always for a console, the name is written as the node has it
            console_row = any(
                _cell(row, options.mapping, column)
                for key in CONSOLE_FIELDS
                if key in fields
                for column in FIELDS[key].columns
            )
            found = (
                exact.get(ident, [])
                if options.identifier == "auto" or console_row
                else by_name.get(ident.lower(), [])
            )
            if not found:
                result, problems = NO_MATCH, [f"no hay un nodo llamado «{ident}»"]
            elif len({n.id for n in found}) > 1:
                ips = ", ".join(sorted({str(n.mgmt_ip) for n in found})[:4])
                result, problems = (
                    AMBIGUOUS,
                    [f"el nombre «{ident}» coincide con varios nodos ({ips})"],
                )
            else:
                node = found[0]
        changes: list[dict[str, Any]] = []
        console_shown: dict[str, Any] | None = None
        site: Site | None = None
        if node is not None and result == UPDATE:
            changes = _node_changes(row, options, fields, node, lk, problems, notes)
            dest = next((c for c in changes if c["field"] == "site"), None)
            site = sites.get(int(dest["new"])) if dest else sites.get(node.site_id)
            if site is not None:
                changes += _site_changes(row, options, fields, site, lk, problems, notes)
            console_result = ""
            if fields & set(CONSOLE_FIELDS):
                more, console_shown, console_result = _console_changes(
                    row, options, fields, node, lk, problems
                )
                changes += more
            if problems:
                result = console_result or INVALID
            elif not changes:
                result, problems = (
                    UNCHANGED,
                    ["sin cambios (celdas vacías o iguales a lo que ya tiene)"],
                )
        elif node is not None:
            site = sites.get(node.site_id)
        out.append(
            {
                "line_no": line_no,
                "ip": str(node.mgmt_ip) if node is not None else None,
                "result": result,
                "problems": problems,
                "data": {
                    "kind": "update",
                    "identifier": ident,
                    "node_id": node.id if node is not None else None,
                    "node_label": node.label if node is not None else None,
                    "site_id": site.id if site is not None else None,
                    "site_label": (site.nemonico or site.name) if site is not None else None,
                    "site_nodes": site_nodes.get(site.id, 0) if site is not None else 0,
                    "changes": changes,
                    "console": console_shown,
                    "console_asked": bool(fields & set(CONSOLE_FIELDS)),
                    "notes": notes,
                },
            }
        )
    _flag_conflicts(out, by_ip)
    if fields & set(CONSOLE_FIELDS):
        _flag_console_conflicts(out, lk)
    rows = [
        NodeCandidate(
            batch=batch,
            source=SOURCE,
            line_no=o["line_no"],
            mgmt_ip=o["ip"],
            data={**o["data"], "result": o["result"], "problems": o["problems"]},
            status=_status_of(o["result"]),
            problem="; ".join(o["problems"]) or None,
            created_by=user_id,
        )
        for o in out
    ]
    db.add_all(rows)
    await db.delete(upload)  # the cells are gone as soon as the preview exists
    await db.flush()
    counts = dict.fromkeys(RESULT_LABELS, 0)
    for o in out:
        counts[o["result"]] += 1
    return batch, {"rows": len(out), **counts}


def _status_of(result: str) -> str:
    if result == UPDATE:
        return candidates.Status.PENDING
    if result == UNCHANGED:
        return candidates.Status.DUPLICATE
    if result == CONFLICT:
        return candidates.Status.CONFLICT
    return candidates.Status.INVALID


def _mark(o: dict[str, Any], result: str, problem: str) -> None:
    o["result"] = result
    o["problems"] = [problem]


def _independent(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two rows of one node that do not get in each other's way: one is about the console, the
    other about something else."""
    first, second = ({c["field"] for c in o["data"]["changes"]} for o in (a, b))
    console = set(CONSOLE_FIELDS)
    return not first & second and bool(first & console) != bool(second & console)


def _flag_conflicts(out: list[dict[str, Any]], by_ip: dict[str, Node]) -> None:
    """Cross-row checks. A node in two rows with different values, a new IP that another node has
    (or that two rows want), and a shared site that the file gives different values for are flagged:
    nothing is applied for those rows (the operator fixes the file)."""
    seen: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for o in out:
        nid = o["data"]["node_id"]
        if o["result"] != UPDATE or nid is None:
            continue
        earlier = seen[nid]
        same = next((p for p in earlier if p["data"]["changes"] == o["data"]["changes"]), None)
        if same is not None:
            _mark(o, UNCHANGED, f"repetida (línea {same['line_no']}), igual a esa")
            continue
        clash = next((p for p in earlier if not _independent(p, o)), None)
        if clash is not None:
            for x in (clash, o):
                _mark(
                    x,
                    AMBIGUOUS,
                    f"el nodo aparece en las líneas {clash['line_no']} y {o['line_no']} con datos distintos",
                )
        earlier.append(o)
    wanted: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for o in out:
        if o["result"] != UPDATE:
            continue
        for c in o["data"]["changes"]:
            if c["field"] == "ip":
                wanted[c["new"]].append(o)
    for ip, rows in wanted.items():
        holder = by_ip.get(ip)
        for o in rows:
            if holder is not None and holder.id != o["data"]["node_id"]:
                _mark(
                    o,
                    CONFLICT,
                    f"la IP {ip} ya la tiene el nodo {holder.label} (si ese nodo cambia de IP, haga primero ese cambio)",
                )
            elif len({r["data"]["node_id"] for r in rows}) > 1:
                _mark(
                    o,
                    CONFLICT,
                    f"la IP nueva {ip} la piden varias filas (líneas {', '.join(str(r['line_no']) for r in rows[:5])})",
                )
    per_site: dict[tuple[int, str], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for o in out:
        if o["result"] != UPDATE:
            continue
        for c in o["data"]["changes"]:
            if "site_id" in c:
                per_site[(int(c["site_id"]), c["field"])].append((o, c))
    for (_sid, fkey), pairs in per_site.items():
        if len({str(c["new"]) for _o, c in pairs}) > 1:
            lines = ", ".join(str(o["line_no"]) for o, _c in pairs[:6])
            for o, _c in pairs:
                _mark(
                    o,
                    AMBIGUOUS,
                    f"«{FIELDS[fkey].label}» es del sitio «{o['data']['site_label']}», compartido, y el archivo le da valores distintos (líneas {lines})",
                )


def _flag_console_conflicts(out: list[dict[str, Any]], lk: Lookups) -> None:
    """Within the file: one node asked for two different consoles, or two nodes for one line. Rows
    that change nothing count too (they also say what the node's console should be)."""
    # a row with empty console cells asks for nothing: it never conflicts with one that does
    saying = [
        o
        for o in out
        if (o["data"].get("console") or {}).get("said")
        and not o["data"]["console"].get("unresolved")
        and o["result"] not in (INVALID, NO_MATCH)
    ]
    per_node: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for o in saying:
        per_node[o["data"]["node_id"]].append(o)
    for rows in per_node.values():
        if len({str(o["data"]["console"]["wanted"]) for o in rows}) > 1:
            lines = ", ".join(str(o["line_no"]) for o in rows[:6])
            for o in rows:
                _mark(
                    o, CONFLICT, f"la planilla da consolas distintas a este nodo (líneas {lines})"
                )
    per_line: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for o in saying:
        key = _line_key(lk, o["data"]["console"]["line"])
        if key:
            per_line[key].append(o)
    for key, rows in per_line.items():
        if len({o["data"]["node_id"] for o in rows}) > 1:
            lines = ", ".join(str(o["line_no"]) for o in rows[:6])
            held = lk.held.get(key, [])
            for o in rows:
                if [n.id for n in held] != [o["data"]["node_id"]]:
                    why = (
                        f"ya está asignada a {', '.join(n.label for n in held)}"
                        if held
                        else "la piden varios nodos"
                    )
                    _mark(o, CONFLICT, f"la línea {key[1]} de {key[0]} {why} (líneas {lines})")


async def batch_rows(db: AsyncSession, batch: str) -> list[NodeCandidate]:
    return list(
        (
            await db.execute(
                select(NodeCandidate)
                .where(NodeCandidate.batch == batch, NodeCandidate.source == SOURCE)
                .order_by(NodeCandidate.line_no)
            )
        ).scalars()
    )


@dataclass(slots=True)
class SiteScope:
    """A field of a shared site that changes: its nodes (all of them are affected)."""

    site_id: int
    label: str
    field: str
    field_label: str
    old: str
    new: str
    nodes: list[tuple[int, str, str]]  # (id, label, ip) of every node of the site
    in_file: int

    @property
    def others(self) -> int:
        return max(len(self.nodes) - self.in_file, 0)


async def scope_of(db: AsyncSession, rows: list[NodeCandidate]) -> list[SiteScope]:
    """For each (site, field of the site) that the pending rows change: the site's nodes."""
    groups: dict[tuple[int, str], dict[str, Any]] = {}
    for r in rows:
        d = r.data or {}
        if r.status != candidates.Status.PENDING:
            continue
        for c in d.get("changes") or []:
            if "site_id" not in c:
                continue
            g = groups.setdefault(
                (int(c["site_id"]), c["field"]),
                {
                    "label": d["site_label"],
                    "old": c["old_text"],
                    "new": c["new_text"],
                    "ids": set(),
                },
            )
            g["ids"].add(int(d["node_id"]))
    out: list[SiteScope] = []
    for (sid, fkey), g in groups.items():
        found = (
            await db.execute(
                select(Node.id, Node, Node.mgmt_ip)
                .where(Node.site_id == sid, Node.origin != "internal")
                .order_by(Node.mgmt_ip)
            )
        ).all()
        nodes = [(int(i), n.label, str(ip)) for i, n, ip in found]
        out.append(
            SiteScope(
                sid, g["label"], fkey, FIELDS[fkey].label, g["old"], g["new"], nodes, len(g["ids"])
            )
        )
    return sorted(out, key=lambda s: (s.label, s.field))


def effects_of(rows: list[NodeCandidate]) -> dict[str, list[int]]:
    """Which nodes need a check after the pending rows apply: ``identify`` (IP or SNMP credential
    changed: the equipment must be identified again) and ``access`` (CLI credentials, method or port
    changed: the SSH identity is verified at the first connection)."""
    out: dict[str, set[int]] = {"identify": set(), "access": set()}
    for r in rows:
        d = r.data or {}
        if r.status != candidates.Status.PENDING:
            continue
        for c in d.get("changes") or []:
            eff = FIELDS[c["field"]].effect
            if eff in out:
                out[eff].add(int(d["node_id"]))
    return {k: sorted(v) for k, v in out.items()}


def counts_of(rows: list[NodeCandidate]) -> dict[str, int]:
    out = dict.fromkeys(RESULT_LABELS, 0)
    for r in rows:
        key = UPDATE if r.status == candidates.Status.ADDED else (r.data or {}).get("result")
        if key in out:
            out[key] += 1
    return out


class StaleError(Exception):
    """A value changed since the preview."""


def _current(node: Node, site: Site | None, chain: list[int], key: str) -> Any:
    if key == "name":
        return node.display_name
    if key == "ip":
        return str(node.mgmt_ip)
    if key == "safe_ip":
        return str(node.safe_ip) if node.safe_ip else None
    if key == "site":
        return node.site_id
    if key in ("role", "tipo", "cli_port"):
        return {"role": node.role, "tipo": node.tipo, "cli_port": node.cli_port}[key]
    if key == "snmp":
        return node.snmp_credential_id
    if key == "snmp_alt":
        return node.snmp_credential_alt_id
    if key == "cli":
        return chain[0] if chain else None
    if key == "cli_alt":
        return chain[1] if len(chain) > 1 else None
    if key == "protocol":
        return node.cli_method
    if key == "console":
        return [node.console_server_id, node.console_port]
    if key == "console_credential":
        return node.console_credential_id
    if key == "console_name":
        return node.console_expected_name
    if key in ("hint_vendor", "hint_model"):
        return getattr(node, key)
    assert site is not None  # noqa: S101 - site fields always come with a site
    if key == "coords":
        return [site.lat, site.lon]
    return getattr(site, "tipo" if key == "site_tipo" else key)


async def _apply_change(
    db: AsyncSession, node: Node, site: Site | None, chain: list[int], c: dict[str, Any]
) -> bool:
    """Apply one change if the value is still the one the preview showed. True = changed,
    False = it already has the new value (a retry). Raises ``StaleError`` when it is something else."""
    key = c["field"]
    cur = _current(node, site, chain, key)
    new = c["new"]
    if cur == new or (key == "coords" and list(cur) == list(new)):
        return False
    old = c["old"]
    if cur != old and not (key == "coords" and list(cur) == list(old)):
        raise StaleError(
            f"«{FIELDS[key].label}» cambió desde la vista previa (era {c['old_text']}, ahora {_cur_text(cur)})"
        )
    if key in ("console_credential", "console_name") and c["line"] != [
        node.console_server_id,
        node.console_port,
    ]:
        raise StaleError("La línea de consola del nodo cambió desde la vista previa")
    if key in CONSOLE_FIELDS:
        server_id = new[0] if key == "console" else node.console_server_id
        server = (
            await db.get(ConsoleServer, server_id, populate_existing=True)
            if server_id is not None
            else None
        )
        now = f"{server.host.lower()}|{server.method}" if server else ""
        if c.get("approved") != now:
            raise StaleError(
                "La dirección o el protocolo del servidor de consolas cambió desde la vista previa "
                f"(era {(c.get('approved') or '—').replace('|', ' ')}, "
                f"ahora {now.replace('|', ' ') or '—'})"
            )
    if key == "console":
        try:
            await console_inv.assign(db, node, new[0], new[1], node.console_credential_id)
        except console_inv.ConsoleError as exc:
            raise StaleError(str(exc)) from None
    elif key == "console_credential":
        try:
            await console_inv.assign(db, node, node.console_server_id, node.console_port, new)
        except console_inv.ConsoleError as exc:
            raise StaleError(str(exc)) from None
    elif key == "console_name":
        await console_inv.set_expected_name(db, node, new)
    elif key == "name":
        node.display_name = new
    elif key == "ip":
        taken = (
            await db.execute(select(Node.id).where(Node.mgmt_ip == new, Node.id != node.id))
        ).scalar_one_or_none()
        if taken is not None:
            raise inv.InventoryError(f"Ya existe otro nodo con la IP {new}.")
        node.mgmt_ip = new
    elif key == "safe_ip":
        node.safe_ip = new
    elif key == "site":
        node.site_id = int(new)
    elif key == "role":
        node.role = inv.NodeRole(new).value
    elif key == "tipo":
        node.attrs = {**(node.attrs or {}), "tipo_source": "manual"}  # the suggestion never returns
        node.tipo = await inv.normalize_tipo(db, new)
    elif key == "snmp":
        node.snmp_credential_id = new
    elif key == "snmp_alt":
        node.snmp_credential_alt_id = new
    elif key in ("cli", "cli_alt"):
        # only the named slot changes: the rest of the chain (up to five entries) is kept as it is
        ids: list[int | None] = [*chain, *([None] * max(0, 2 - len(chain)))]
        ids[0 if key == "cli" else 1] = new
        chain[:] = await pool.set_chain(db, "node", node.id, ids)
    elif key == "protocol":
        node.cli_method = new
    elif key == "cli_port":
        node.cli_port = new
    elif key in ("hint_vendor", "hint_model"):
        setattr(node, key, new)
    else:
        assert site is not None  # noqa: S101
        if key == "coords":
            await pops.apply_fields(db, site, lat=new[0], lon=new[1])
        elif key == "site_tipo":
            await pops.apply_fields(db, site, tipo=new)
        elif key == "comuna":
            await pops.apply_fields(db, site, comuna=new)
        elif key == "direccion":
            await pops.apply_fields(db, site, direccion=new)
        else:
            site.region = new
    if (
        node.snmp_credential_id is not None
        and node.snmp_credential_alt_id == node.snmp_credential_id
    ):
        raise inv.InventoryError("El perfil de respaldo debe ser distinto del principal.")
    return True


def _cur_text(value: Any) -> str:
    if isinstance(value, list):
        return _coords_text(value[0], value[1])
    return _shown(value)


_SHOWN_LINE = re.compile(r"\(([^,()\s]+), (ssh|telnet)\) · línea (\d+)")


def approved_host(data: dict[str, Any], change: dict[str, Any]) -> str | None:
    """The destination the operator saw for a console change, as «address|protocol» ("" = none).
    Older previews did not store it apart: it is taken from the text that was SHOWN; None = it
    cannot be told."""
    if "host" in change and not change["host"]:
        return ""
    if change.get("host") and change.get("method"):
        return f"{change['host']}|{change['method']}"
    pair = change["new"] if change["field"] == "console" else change.get("line")
    shown = change["new_text"] if change["field"] == "console" else ""
    shown = shown or str((data.get("console") or {}).get("proposed") or "")
    found = _SHOWN_LINE.search(shown)
    if pair and pair[0] is not None and found and int(found.group(3)) == pair[1]:
        host = found.group(1).lower()
        if change.get("host") and change["host"] != host:
            return None
        return f"{host}|{found.group(2)}"
    return None


def needs_regeneration(rows: list[NodeCandidate]) -> bool:
    return any(
        approved_host(r.data or {}, c) is None
        for r in rows
        if r.status == candidates.Status.PENDING
        for c in (r.data or {}).get("changes") or []
        if c["field"] in CONSOLE_FIELDS
    )


async def regenerate_destinations(db: AsyncSession, batch: str) -> int:
    """Rewrite the console destination of the pending rows with what it is NOW, so that the
    operator can look at it and approve it. Nothing is applied. Returns the rows rewritten."""
    servers = {s.id: s for s in await console_inv.all_servers(db)}
    changed = 0
    for row in await batch_rows(db, batch):
        data = dict(row.data or {})
        changes = [dict(c) for c in data.get("changes") or []]
        mine = [c for c in changes if c["field"] in CONSOLE_FIELDS]
        if row.status != candidates.Status.PENDING or not mine:
            continue
        shown = ""
        for c in mine:
            pair = c["new"] if c["field"] == "console" else c.get("line")
            server = servers.get(pair[0]) if pair and pair[0] is not None else None
            c["host"] = server.host.lower() if server else None
            c["method"] = server.method if server else None
            if server is not None:
                assert pair is not None  # noqa: S101 - it gave the server
                shown = f"{server.name} ({server.host}, {server.method}) · línea {pair[1]}"
                if c["field"] == "console":
                    c["new_text"] = shown
        data["changes"] = changes
        if data.get("console") and shown:
            data["console"] = {**data["console"], "proposed": f"{shown} · destino regenerado"}
        row.data = data
        changed += 1
    await db.flush()
    return changed


async def confirm(
    db: AsyncSession, batch: str, *, user_id: int | None, ack_shared: bool,
    can_set_console_name: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """Apply the pending rows. The scope over shared sites has to be acknowledged when a site has
    nodes the file does not mention. Every value is rechecked against the current data (a changed
    one is a conflict, not overwritten) and a value that already has its new value is not applied
    twice, so a retry never duplicates anything. Returns the counts and the nodes to check."""
    pending_q = (
        select(NodeCandidate)
        .where(
            NodeCandidate.batch == batch,
            NodeCandidate.source == SOURCE,
            NodeCandidate.status == candidates.Status.PENDING,
        )
        .order_by(NodeCandidate.line_no)
        .with_for_update()
    )
    rows = list((await db.execute(pending_q)).scalars())
    if not rows:
        existing = await batch_rows(db, batch)
        if any(r.status == candidates.Status.ADDED for r in existing):
            return {
                "applied": 0,
                "failed": 0,
                "conflicts": 0,
                "changes": 0,
                "nodes": [],
                "identify": [],
                "access": [],
                "console": [],
                "renames": [],
                "sample": [],
                "again": True,
            }
        raise UpdateError("No hay filas por aplicar en esta carga.")
    if not can_set_console_name and any(
        c["field"] == "console_name" for r in rows for c in (r.data or {}).get("changes") or []
    ):
        raise UpdateError(NAME_NEEDS_ADMIN)
    if needs_regeneration(rows):
        raise UpdateError(
            "Esta vista previa es de una versión anterior y no dice qué destino se aprobó: "
            "use «Regenerar vista previa», revísela y confirme."
        )
    if not ack_shared and any(s.others for s in await scope_of(db, rows)):
        raise UpdateError(
            "Confirme que entiende que los datos del sitio se aplican al sitio completo, "
            "incluidos los nodos que el archivo no menciona."
        )
    if any(c["field"] in CONSOLE_FIELDS for r in rows for c in (r.data or {}).get("changes") or []):
        await console_inv.lock_lines(db)  # before any node row: no two writers wait on each other
    await bulk_lock.serialize(db)  # after the lines, before any node row
    now = datetime.now(UTC)
    applied = failed = conflicts = changes_n = 0
    nodes_changed: set[int] = set()
    identify: set[int] = set()
    access: set[int] = set()
    sample: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    consoles: list[dict[str, Any]] = []
    renames: list[dict[str, Any]] = []
    for cand in rows:
        d = cand.data or {}
        done: list[dict[str, Any]] = []
        try:
            async with db.begin_nested():
                node = await db.get(Node, int(d["node_id"]), with_for_update=True)
                if node is None:
                    raise UpdateError("el nodo ya no existe")
                chain = await pool.chain(db, "node", node.id)
                for stored in d["changes"]:
                    c = (
                        {**stored, "approved": approved_host(d, stored)}
                        if stored["field"] in CONSOLE_FIELDS
                        else stored
                    )
                    site_id = int(c["site_id"]) if "site_id" in c else None
                    site = await db.get(Site, site_id) if site_id is not None else None
                    if await _apply_change(db, node, site, chain, c):
                        done.append(c)
                await db.flush()
        except StaleError as exc:
            cand.status = candidates.Status.CONFLICT
            cand.problem = str(exc)
            cand.data = {**d, "result": CONFLICT, "problems": [str(exc)]}
            conflicts += 1
            continue
        except (UpdateError, inv.InventoryError, pops.PopError, ValueError, IntegrityError) as exc:
            cand.status = candidates.Status.INVALID
            cand.problem = str(exc)[:300]
            cand.data = {**d, "result": INVALID, "problems": [str(exc)[:300]]}
            failed += 1
            continue
        cand.status = candidates.Status.ADDED
        cand.node_id = int(d["node_id"])
        cand.decided_by = user_id
        cand.decided_at = now
        applied += 1
        if done:
            nodes_changed.add(int(d["node_id"]))
            changes_n += len(done)
            consoles += [
                {
                    "node_id": int(d["node_id"]),
                    "field": c["field"],
                    "old": c["old"],
                    "new": c["new"],
                }
                for c in done
                if c["field"] in CONSOLE_FIELDS
            ]
            renames += [
                {"node_id": int(d["node_id"]), "old": c["old"], "new": c["new"]}
                for c in done
                if c["field"] == "name"
            ]
            for c in done:
                eff = FIELDS[c["field"]].effect
                if eff == "identify":
                    identify.add(int(d["node_id"]))
                elif eff == "access":
                    access.add(int(d["node_id"]))
            if len(history) < MAX_HISTORY:
                history.append(
                    {
                        "node_id": int(d["node_id"]),
                        "changes": [
                            f"{FIELDS[c['field']].label}: {c['old_text']} → {c['new_text']}"
                            for c in done
                        ],
                    }
                )
            if len(sample) < 20:
                sample.append(
                    {
                        "node": d["node_label"],
                        "changes": [
                            f"{FIELDS[c['field']].label}: {c['old_text']} → {c['new_text']}"
                            for c in done
                        ],
                    }
                )
    await db.flush()
    return {
        "applied": applied, "failed": failed, "conflicts": conflicts, "changes": changes_n,
        "nodes": sorted(nodes_changed), "identify": sorted(identify), "access": sorted(access),
        "sample": sample, "history": history, "console": consoles, "renames": renames, "again": False,
    }  # fmt: skip
