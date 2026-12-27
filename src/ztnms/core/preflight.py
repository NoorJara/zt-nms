"""Pre-update check: which CLI accesses and trap notifications an update would stop honouring.

The security requirements added by some versions (verified SSH host key, authorization to send a
password over Telnet or a SAFE console, the trap community tied to the profile of the sending node)
can leave a node that worked before an update «pending» after it, without any warning. This module
answers BEFORE the update, from the previous database read in a read-only transaction:

* ``Snapshot`` is what is read (no secrets: names, addresses, ids, states, never a password,
  community or key material);
* ``analyze`` compares, destination by destination (node, purpose, address, port or line), what
  worked under the rules of the OLD version with what works under the rules of this one;
* ``Report`` is the actionable result, with a stable id so an administrator can accept exactly it.

Three different things are never merged: the permission *configured*, the activity *observed*, and
the evidence that is *absent*. Nothing here accepts a key, restores an authorization or activates a
profile: it only informs. Accepting the impact grants no access.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

SCHEMA_VERSION = 3

# Exit codes shared with ``install.sh``.
EXIT_COMPATIBLE = 0
EXIT_LOSS = 20
EXIT_INCOMPLETE = 40
EXIT_APPLIED_WITH_LOSS = 50

# The version whose trapd stopped accepting the community of ANY trap profile (ADR-112): no schema
# change, so the version, not the schema revision, tells which rule the old installation ran.
TRAPS_PER_NODE_SINCE = (0, 19, 1)
SSH_KEY_TABLE_REVISION = 28  # 0028: ssh_host_key
CONSENT_TABLE_REVISION = 47  # 0047: node_cli_consent (Telnet and SAFE authorizations)
CONSENT_BOUND_REVISION = 48  # 0048: authorizations bind the credentials; older ones are dropped

DEFAULT_METHOD_KEY = "cli.default_method"
DEFAULT_PORT_KEYS = {"ssh": "cli.default_port_ssh", "telnet": "cli.default_port_telnet"}
DEFAULT_PORTS = {"ssh": 22, "telnet": 23}
DEFAULT_SNMP_KEY = "snmp.default_credential_id"

SEVERITY_ORDER = {"loss": 0, "risk": 1, "existing": 2, "info": 3}


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """``0.19.1`` → (0, 19, 1); ``0.21.5.dev1`` and ``0.21.5-dev.1`` → (0, 21, 5); else None."""
    if not text:
        return None
    found = re.match(r"^(\d+(?:\.\d+)*)(?:[.+-]?(?:dev|rc|a|b|post)[0-9.]*)?$", text.strip())
    return tuple(int(p) for p in found.group(1).split(".")) if found else None


def revision_number(revisions: Sequence[str]) -> int | None:
    """The core schema revision (``0047`` → 47) among the revisions stored in ``alembic_version``."""
    numbers = [int(r) for r in revisions if r.isdigit()]
    return max(numbers) if numbers else None


@dataclass
class Snapshot:
    """The previous installation as the read-only reader saw it. Holds no secrets."""

    revisions: list[str] = field(default_factory=list)
    version: str | None = None
    tables: set[str] = field(default_factory=set)
    nodes: list[dict[str, Any]] = field(default_factory=list)
    sites: dict[int, dict[str, Any]] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    cli_links: list[dict[str, Any]] = field(default_factory=list)
    host_keys: list[dict[str, Any]] = field(default_factory=list)
    ssh_transition_until: str | None = None  # ``ssh.hostkey_report_until`` (ISO date)
    ssh_transition_max_node: int | None = None  # ``ssh.hostkey_report_max_node``
    consents: list[dict[str, Any]] = field(default_factory=list)
    console_servers: dict[int, dict[str, Any]] = field(default_factory=dict)
    snmp_profiles: dict[int, dict[str, Any]] = field(default_factory=dict)
    role_profiles: dict[str, Any] = field(default_factory=dict)
    cli_reach: dict[int, dict[str, Any]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)  # why the picture is incomplete


@dataclass(frozen=True)
class Destination:
    """One place a password or a trap goes: the unit the comparison is made on."""

    node_id: int
    node: str
    purpose: str  # ssh | telnet | safe | trap
    target: str  # "10.0.0.1:22", "console-1:2001", "v2c trap from 10.0.0.1"
    configured: bool
    observed: str  # "yes" | "no" | "unknown": activity seen, never inferred from the permission
    before: bool
    after: bool
    note: str = ""
    fix: str = ""
    risk: str = ""  # a concrete risk that is not a certain loss
    reason: str = ""  # why the OLD version did (not) let it work: the evidence of «before»
    scope: str = (
        ""  # what decides this access besides its target (id of the effective SNMP profile)
    )
    ident: str = ""  # stable identity when the shown target can change (a console server's name)

    @property
    def key(self) -> str:
        return f"{self.purpose}:{self.node_id}:{self.ident or self.target}"


DESTINATION_FIELDS = ("key", "purpose", "node_id", "target", "before", "after", "scope")


def destinations_digest(rows: Any) -> str:
    """Order-independent digest of EVERY destination field the comparison reads (identity, purpose,
    node, shown target and both states). Raises KeyError/TypeError on a malformed row."""
    flat = sorted((str(r["key"]), [r[f] for f in DESTINATION_FIELDS[1:]]) for r in rows)
    canon = json.dumps(flat, separators=(",", ":"), ensure_ascii=True, sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


@dataclass
class Report:
    source: dict[str, Any]
    target: dict[str, Any]
    config: dict[str, Any]
    findings: list[dict[str, Any]]
    totals: dict[str, int]
    exit_code: int
    incomplete: list[str]
    destinations: list[dict[str, Any]]
    node_ids: list[int] = field(
        default_factory=list
    )  # outside the id: lets a later run tell a removed node

    def body(self) -> dict[str, Any]:
        """What the id covers: nothing that changes between two runs on the same installation.
        ``destinations_digest`` ties the id to the (key, before, after) of EVERY destination, so a
        stored reference whose destinations were edited no longer matches its id."""
        return {
            "destinations_digest": destinations_digest(self.destinations),
            "schema": SCHEMA_VERSION,
            "source": self.source,
            "target": self.target,
            "config": self.config,
            "findings": [{k: v for k, v in f.items() if k != "id"} for f in self.findings],
            "incomplete": self.incomplete,
        }

    @property
    def report_id(self) -> str:
        canon = json.dumps(self.body(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canon.encode()).hexdigest()[:16]

    def to_json(self) -> dict[str, Any]:
        return {
            **self.body(),
            "report_id": self.report_id,
            "totals": self.totals,
            "exit_code": self.exit_code,
            "destinations": self.destinations,
            "nodes": self.node_ids,
        }


# ---------------------------------------------------------------------------------------------
# rules of each version
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rules:
    ssh_keys: bool  # the installation had host-key verification at all (0028, ADR-050)
    ssh_transition: bool  # 0028-0046: «report» transition for nodes that existed (ADR-070)
    consent_needed: bool
    consent_kept: bool  # an authorization granted under these rules is still valid under the next
    traps_per_node: bool


def old_rules(revision: int | None, version: tuple[int, ...] | None) -> Rules:
    """What the previous installation enforced, from its schema revision and its version."""
    rev = revision or 0
    return Rules(
        ssh_keys=rev >= SSH_KEY_TABLE_REVISION,
        ssh_transition=SSH_KEY_TABLE_REVISION <= rev < CONSENT_TABLE_REVISION,  # 0047 ended it
        consent_needed=rev >= CONSENT_TABLE_REVISION,
        consent_kept=rev >= CONSENT_BOUND_REVISION,
        traps_per_node=version is not None and version >= TRAPS_PER_NODE_SINCE,
    )


NEW_RULES = Rules(
    ssh_keys=True, ssh_transition=False, consent_needed=True, consent_kept=True, traps_per_node=True
)


# ---------------------------------------------------------------------------------------------
# effective configuration (the same precedence the product uses)
# ---------------------------------------------------------------------------------------------


def _setting(snap: Snapshot, key: str) -> Any:
    return snap.settings.get(key)


def node_label(node: Mapping[str, Any]) -> str:
    name = node.get("display_name") or node.get("sys_name")
    return f"{name} ({node['mgmt_ip']})" if name else str(node["mgmt_ip"])


def effective_method(snap: Snapshot, node: Mapping[str, Any]) -> tuple[str | None, int | None]:
    site = snap.sites.get(node.get("site_id") or -1, {})
    method = node.get("cli_method") or site.get("cli_method") or _setting(snap, DEFAULT_METHOD_KEY)
    if not method or method == "none" or method not in DEFAULT_PORTS:
        return None, None
    port = node.get("cli_port") or site.get("cli_port")
    if not port:
        configured = _setting(snap, DEFAULT_PORT_KEYS[str(method)])
        port = (
            int(str(configured)) if str(configured or "").isdigit() else DEFAULT_PORTS[str(method)]
        )
    return str(method), int(port)


def effective_cli_chain(snap: Snapshot, node: Mapping[str, Any]) -> list[int]:
    for scope, scope_id in (
        ("node", node["id"]),
        ("site", node.get("site_id") or -1),
        ("default", 0),
    ):
        ids = [
            link["credential_id"]
            for link in sorted(
                (
                    link
                    for link in snap.cli_links
                    if link["scope"] == scope and link["scope_id"] == scope_id
                ),
                key=lambda link: (link["position"], link.get("id", 0)),
            )
        ]
        if ids:
            return ids
    return []


def effective_snmp_profile(snap: Snapshot, node: Mapping[str, Any]) -> tuple[int | None, str]:
    """node → role policy → site → default, as ``inventory.effective_credential``."""
    profiles = snap.snmp_profiles
    if node.get("snmp_credential_id") in profiles:
        return node["snmp_credential_id"], "node"
    role_id = _whole_number(snap.role_profiles.get(node.get("role") or ""))
    if role_id in profiles:
        return role_id, "role"
    site = snap.sites.get(node.get("site_id") or -1, {})
    if site.get("snmp_credential_id") in profiles:
        return site["snmp_credential_id"], "site"
    default = _whole_number(_setting(snap, DEFAULT_SNMP_KEY))
    if default in profiles:
        return default, "default"
    return None, "none"


def _whole_number(value: object) -> int | None:
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str) and value.isdigit() and len(value) <= 9:
        return int(value)
    return None


def telnet_binding(host: str, port: int, credential_ids: Sequence[int]) -> dict[str, Any]:
    return {"host": host, "port": port, "credentials": list(credential_ids)}


def safe_binding(node: Mapping[str, Any], server: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "server_id": server["id"],
        "host": server["host"],
        "method": server["method"],
        "line": node.get("console_port"),
        "credential_id": node.get("console_credential_id"),
    }


# ---------------------------------------------------------------------------------------------
# destinations
# ---------------------------------------------------------------------------------------------


def _consent_for(snap: Snapshot, node_id: int, kind: str) -> dict[str, Any] | None:
    for row in snap.consents:
        if row["node_id"] == node_id and row["kind"] == kind:
            return row
    return None


def _consent_valid(
    row: dict[str, Any] | None, binding: dict[str, Any], *, need_bound: bool
) -> bool:
    if row is None or row.get("binding") is None or not row.get("username"):
        return False
    return row["binding"] == binding if need_bound else True


def cli_reach_observed(snap: Snapshot, node_id: int) -> str:
    row = snap.cli_reach.get(node_id)
    if row is None:
        return "unknown"
    return "yes" if row.get("state") in ("ready", "ok", "reached") else "no"


SSH_REASONS = {
    "no_verification": "la versión anterior no verificaba claves SSH",
    "trusted": "huella verificada para ese destino",
    "transition": "operativo por la transición «report» vigente",
    "enforce": "bloqueado por «enforce»: sin huella verificada y sin transición",
    "transition_expired": "bloqueado: la transición «report» ya venció",
    "transition_not_covered": "bloqueado: el nodo se creó después de habilitar la transición",
    "changed": "huella cambiada: la sesión se detiene antes de autenticar",
    "revoked": "huella revocada",
}


def transition_state(snap: Snapshot, node_id: int, today: date) -> str:
    """``active`` | ``expired`` | ``not_covered`` | ``none`` for a node WITHOUT a verified key."""
    if not snap.ssh_transition_until or snap.ssh_transition_max_node is None:
        return "none"
    try:
        until = date.fromisoformat(str(snap.ssh_transition_until))
    except ValueError:
        return "none"
    if node_id > snap.ssh_transition_max_node:
        return "not_covered"
    return "active" if until >= today else "expired"


def _key_state(keys: Sequence[Mapping[str, Any]]) -> tuple[set[Any], bool, bool]:
    """(trusted fingerprints, a different key is waiting, every key is revoked) for a set of keys."""
    trusted = {k.get("fingerprint") for k in keys if k["state"] == "trusted"}
    changed = bool(trusted) and any(
        k["state"] in ("pending", "changed") and k.get("fingerprint") not in trusted for k in keys
    )
    revoked = bool(keys) and all(k["state"] == "revoked" for k in keys)
    return trusted, changed, revoked


def ssh_verdict(
    snap: Snapshot, old: Rules, node: Mapping[str, Any], port: int, today: date
) -> tuple[bool, bool, str, str]:
    """(operative before, operative after, reason, note) for one SSH destination.

    The old versions (0028-0046) refused a node without a trusted key (``enforce``) unless an admin
    had enabled a dated ``report`` transition for the nodes that existed then; a node with a trusted
    key always enforced it, so a different key stopped the session. A pending key that differs from
    the trusted one is that change. After 0047 there is no transition at all."""
    on_line = node.get("console_server_id") is not None and node.get("console_port") == port
    node_keys = [k for k in snap.host_keys if k["node_id"] == node["id"] and k["port"] == port]
    # AFTER (this version): the management session only trusts management keys. A database older than
    # 0053 has no scope and the migration files a key on the console line's port under the console.
    after_keys = [
        k for k in node_keys if k.get("scope", "console" if on_line else "mgmt") == "mgmt"
    ]
    # BEFORE (the installed version): a database older than 0053 looked a key up by node and port only,
    # so every key counted; from 0053 on the stored scope already applies.
    before_keys = after_keys if all("scope" in k for k in node_keys) else node_keys
    trusted, changed, revoked = _key_state(before_keys)
    after_trusted, after_changed, after_revoked = _key_state(after_keys)
    after = bool(after_trusted) and not after_changed and not after_revoked
    # a key that worked for the device before but cannot be attributed to it now: it must be verified again
    ambiguous = len(before_keys) > len(after_keys)
    note_ambiguous = (
        "la huella guardada no distingue si es del equipo o de la consola: se pedirá verificarla de nuevo"
        if ambiguous
        else ""
    )
    if revoked or changed:
        reason = "revoked" if revoked else "changed"
        return (
            False,
            False,
            reason,
            "clave cambiada o revocada: se revisa aparte, no se evalúa aquí",
        )
    if not old.ssh_keys:
        return True, after, "no_verification", note_ambiguous if not after else ""
    if trusted:
        return True, after, "trusted", note_ambiguous if not after else ""
    if old.ssh_transition:
        state = transition_state(snap, node["id"], today)
        if state == "active":
            return True, False, "transition", ""
        reason = {"expired": "transition_expired", "not_covered": "transition_not_covered"}.get(
            state, "enforce"
        )
        return False, False, reason, ""
    return False, False, "enforce", ""


def mgmt_destinations(snap: Snapshot, old: Rules, today: date) -> list[Destination]:
    out: list[Destination] = []
    for node in snap.nodes:
        if node.get("origin") == "internal":
            continue
        method, port = effective_method(snap, node)
        if method is None or port is None:
            continue
        chain = effective_cli_chain(snap, node)
        if not chain:
            continue  # no credentials: there is nothing a password could be sent for
        label = node_label(node)
        target = f"{node['mgmt_ip']}:{port}"
        observed = cli_reach_observed(snap, node["id"])
        if method == "ssh":
            before, after, reason, note = ssh_verdict(snap, old, node, port, today)
            out.append(
                Destination(
                    node["id"],
                    label,
                    "ssh",
                    target,
                    True,
                    observed,
                    before=before,
                    after=after,
                    note=note,
                    reason=reason,
                    fix=(
                        "Operación → CLI → Identidad SSH: confirmar la huella del equipo "
                        "(«Confiar y continuar»). Si la versión instalada no tiene esa pantalla, "
                        "se regulariza después de actualizar."
                    ),
                )
            )
        else:  # telnet
            binding = telnet_binding(str(node["mgmt_ip"]), port, chain)
            row = _consent_for(snap, node["id"], "telnet")
            before = (not old.consent_needed) or _consent_valid(
                row, binding, need_bound=old.consent_kept
            )
            after = old.consent_kept and _consent_valid(row, binding, need_bound=True)
            out.append(
                Destination(
                    node["id"],
                    label,
                    "telnet",
                    target,
                    True,
                    observed,
                    before=before,
                    after=after,
                    fix=(
                        "Ficha CLI del nodo o «CLI › Identidad SSH»: un administrador autoriza "
                        "enviar la contraseña por Telnet (texto plano) a esa dirección."
                    ),
                )
            )
    return out


def safe_destinations(snap: Snapshot, old: Rules) -> list[Destination]:
    out: list[Destination] = []
    for node in snap.nodes:
        server = snap.console_servers.get(node.get("console_server_id") or -1)
        if server is None or not node.get("console_port"):
            continue
        binding = safe_binding(node, server)
        row = _consent_for(snap, node["id"], "safe")
        before = (not old.consent_needed) or _consent_valid(
            row, binding, need_bound=old.consent_kept
        )
        after = old.consent_kept and _consent_valid(row, binding, need_bound=True)
        out.append(
            Destination(
                node["id"],
                node_label(node),
                "safe",
                f"{server['name']}:{node['console_port']}",
                True,
                cli_reach_observed(snap, node["id"]),
                before=before,
                after=after,
                ident=f"{server['id']}:{node['console_port']}",
                fix=(
                    "Ficha CLI del nodo: un administrador confirma que esa línea de consola va a "
                    "ese nodo. Una autorización de gestión no cubre la consola."
                ),
            )
        )
    return out


def trap_destinations(snap: Snapshot, old: Rules) -> list[Destination]:
    flagged = {
        pid
        for pid, p in snap.snmp_profiles.items()
        if p.get("use_for_traps") and p.get("version") == "v2c"
    }
    out: list[Destination] = []
    if not flagged and not snap.snmp_profiles:
        return out
    for node in snap.nodes:
        if node.get("origin") == "internal":
            continue
        profile_id, source = effective_snmp_profile(snap, node)
        effective_ok = profile_id in flagged
        if old.traps_per_node:
            before = effective_ok
            risk = ""
        else:
            before = bool(flagged)  # any known node, any flagged community
            risk = ""
            if before and not effective_ok and len(flagged) > 1:
                risk = (
                    "antes se admitía la community de varios perfiles y no hay evidencia de cuál "
                    "usa realmente este equipo"
                )
        if not before and not effective_ok:
            continue  # never received traps and will not: nothing to say
        out.append(
            Destination(
                node["id"],
                node_label(node),
                "trap",
                f"trap v2c desde {node['mgmt_ip']}",
                True,
                "unknown",  # no per-node trap history is kept: evidence absent, not «no traps»
                before=before,
                after=effective_ok,
                note=f"perfil efectivo: {source}" if profile_id else "sin perfil SNMP aplicable",
                fix=(
                    "Inventario → Credenciales: marcar «para traps» el perfil SNMP v2c que aplica a "
                    "este nodo (o asignarle el perfil correcto). No se marca solo."
                ),
                risk=risk,
                scope=f"snmp-profile:{profile_id}:{source}" if profile_id else "snmp-profile:none",
            )
        )
    return out


# ---------------------------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------------------------


def _finding(dest: Destination) -> dict[str, Any] | None:
    """One line of the report per destination that is not simply fine."""
    if dest.before and dest.after:
        return None
    if dest.before and not dest.after:
        severity = "loss"
        what = "Antes operativo; quedará pendiente."
        if dest.reason in SSH_REASONS and dest.purpose == "ssh":
            what += f" Antes: {SSH_REASONS[dest.reason]}."
    elif dest.risk:
        severity = "risk"
        what = "Hoy sin recepción confirmada; " + dest.risk + "."
    else:
        severity = "existing"
        what = "Ya estaba pendiente antes de actualizar; sigue pendiente (no es una pérdida nueva)."
        if dest.reason in SSH_REASONS and dest.purpose == "ssh":
            what += f" Antes: {SSH_REASONS[dest.reason]}."
    if dest.risk and severity == "loss":
        what += " " + dest.risk[0].upper() + dest.risk[1:] + "."
    if dest.note and dest.purpose == "ssh" and severity == "loss":
        what += " " + dest.note[0].upper() + dest.note[1:] + "."
    why = {
        "ssh": "falta una huella SSH verificada para ese destino exacto",
        "telnet": "falta la autorización para enviar la contraseña por Telnet a ese destino",
        "safe": "falta confirmar que esa línea de consola va a ese nodo",
        "trap": "el perfil que aplica al nodo no es un perfil v2c marcado «para traps»",
    }[dest.purpose]
    return {
        "id": hashlib.sha256(dest.key.encode()).hexdigest()[:10],
        "severity": severity,
        "purpose": dest.purpose,
        "node_id": dest.node_id,
        "node": dest.node,
        "target": dest.target,
        "configured": dest.configured,
        "observed": dest.observed,
        "evidence": "ausente" if dest.observed == "unknown" else "presente",
        "before": "operativo" if dest.before else "pendiente",
        "after": "operativo" if dest.after else "pendiente",
        "message": f"{dest.node}, {_purpose_words(dest.purpose)} {dest.target}. {what} Motivo: {why}.",
        "before_reason": dest.reason,
        "note": dest.note,
        "fix": dest.fix,
    }


def _purpose_words(purpose: str) -> str:
    return {
        "ssh": "SSH de gestión",
        "telnet": "Telnet de gestión",
        "safe": "consola SAFE",
        "trap": "recepción de traps",
    }[purpose]


def analyze(
    snap: Snapshot,
    *,
    old_version: str | None,
    target_version: str,
    target_revision: int | None,
    today: date | None = None,
) -> Report:
    """Compare, destination by destination, the old rules with the ones of this version."""
    incomplete = list(snap.problems)
    revision = revision_number(snap.revisions)
    version = parse_version(old_version or snap.version)
    if revision is None:
        incomplete.append("no se pudo leer la revisión del esquema de la base anterior")
    elif target_revision is not None and revision > target_revision:
        incomplete.append(
            f"la base anterior es más nueva (esquema {revision:04d}) que esta versión "
            f"({target_revision:04d}): no se analiza una bajada de versión"
        )
    if version is None:
        incomplete.append("no se pudo determinar la versión anterior")
    old = old_rules(revision, version)
    destinations = (
        mgmt_destinations(snap, old, today or date.today())
        + safe_destinations(snap, old)
        + trap_destinations(snap, old)
    )
    findings = [f for d in destinations if (f := _finding(d)) is not None]
    findings.sort(
        key=lambda f: (SEVERITY_ORDER[f["severity"]], f["node"], f["purpose"], f["target"])
    )
    totals = {s: sum(1 for f in findings if f["severity"] == s) for s in SEVERITY_ORDER}
    totals["destinations"] = len(destinations)
    exit_code = EXIT_COMPATIBLE
    if incomplete:
        exit_code = EXIT_INCOMPLETE
    elif totals["loss"] or totals["risk"]:
        exit_code = EXIT_LOSS
    config = {
        "cli_default_method": _setting(snap, DEFAULT_METHOD_KEY),
        "snmp_default_profile": _whole_number(_setting(snap, DEFAULT_SNMP_KEY)),
        "trap_profiles_flagged": sorted(
            pid for pid, p in snap.snmp_profiles.items() if p.get("use_for_traps")
        ),
        "old_rules": {
            "ssh_keys": old.ssh_keys,
            "ssh_transition": old.ssh_transition,
            "consent_needed": old.consent_needed,
            "consent_kept": old.consent_kept,
            "traps_per_node": old.traps_per_node,
        },
        "ssh_transition_until": snap.ssh_transition_until,
        "ssh_transition_max_node": snap.ssh_transition_max_node,
    }
    return Report(
        source={"version": old_version or snap.version or "desconocida", "schema": revision},
        target={"version": target_version, "schema": target_revision},
        config=config,
        findings=findings,
        totals=totals,
        exit_code=exit_code,
        incomplete=incomplete,
        destinations=[_destination_row(d) for d in destinations],
        node_ids=sorted(int(n["id"]) for n in snap.nodes),
    )


def _destination_row(d: Destination) -> dict[str, Any]:
    return {
        "key": d.key,
        "purpose": d.purpose,
        "node_id": d.node_id,
        "target": d.target,
        "before": d.before,
        "after": d.after,
        "scope": d.scope,
        "observed": d.observed,
        "before_reason": d.reason,
    }


# ---------------------------------------------------------------------------------------------
# after the update
# ---------------------------------------------------------------------------------------------


class AmbiguousReportError(ValueError):
    """Two rows with the same destination key: the comparison would depend on their order."""


def _by_key(rows: Any, origin: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["key"] in out:
            raise AmbiguousReportError(f"{origin} repite el destino {row['key']}")
        out[row["key"]] = row
    return out


def compare_after(reference: Mapping[str, Any], current: Report) -> dict[str, Any]:
    """The result of an update against what the preflight foresaw.

    The comparison starts from the destinations of the REFERENCE (what worked before), not from the
    current ones: a destination that the new rules no longer list at all (ATN-04: not flagged before
    nor after the new rules) is still a loss. ``foreseen``: lost and warned. ``unexpected``: lost and
    NOT warned (a bug of the preflight itself). ``pending_no_evidence``: pending now, but it was not
    operative before either, or the reference cannot say. ``removed``: the node itself is gone (not a
    loss of the update). ``current`` was analyzed with the new rules as both sides."""
    ref = _by_key(reference.get("destinations", []), "el informe previo")
    cur = _by_key(current.destinations, "el análisis actual")
    present = set(current.node_ids)  # always listed by analyze(): an empty list is a real answer
    warned = {
        (f["purpose"], f["node_id"], f["target"])
        for f in reference.get("findings", [])
        if f["severity"] in ("loss", "risk")
    }
    # the stored findings carry the shown target; the identity of the destination is its key
    foreseen_keys = {
        k for k, r in ref.items() if (r["purpose"], r["node_id"], r["target"]) in warned
    }
    buckets: dict[str, list[dict[str, Any]]] = {
        "foreseen": [],
        "unexpected": [],
        "pending": [],
        "removed": [],
    }
    for key in sorted(ref.keys() | cur.keys()):
        before_row, now_row = ref.get(key), cur.get(key)
        row = now_row if now_row is not None else before_row
        if row is None:  # pragma: no cover - the key comes from one of the two maps
            continue
        if now_row is not None and now_row["after"]:
            continue
        item = {k: row[k] for k in ("purpose", "node_id", "target")}
        if before_row is None or not before_row["before"]:
            if now_row is not None:
                buckets["pending"].append(item)  # not operative before either: no new loss
            continue
        if now_row is None and row["node_id"] not in present:
            buckets["removed"].append(item)
        elif key in foreseen_keys:
            buckets["foreseen"].append(item)
        else:
            buckets["unexpected"].append(item)
    return {
        "reference_report": reference.get("report_id"),
        "foreseen": buckets["foreseen"],
        "unexpected": buckets["unexpected"],
        "pending_no_evidence": buckets["pending"],
        "removed": buckets["removed"],
        "reference_nodes_left": sorted({r["node_id"] for r in ref.values()} & present),
        "confirmed_loss": bool(buckets["foreseen"] or buckets["unexpected"]),
    }


# ruff: noqa: E501, RUF001
