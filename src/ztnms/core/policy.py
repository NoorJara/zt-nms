"""Policies (ARCHITECTURE section 4.8, ADR-026): HOW and WHEN to collect, never WHAT.

Inherited global -> site -> role -> node; the most specific scope wins, field by field. The schema
admits no lists of OIDs or metrics (ADR-024, ``tests/unit/test_zero_template.py``): what a node is
monitored for comes from its discovered catalog, not from a policy.

SNMP credential and CLI method/port keep their historical storage (columns of ``node`` and ``site``,
``app_setting snmp.default_credential_id``); a ``role`` policy may set them too. The effective view
shows every value with the scope it came from.

Discovery budget values (PDUs, seconds, nodes in parallel, max-repetitions) can only be LOWERED by
a policy: the environment (``ZTNMS_DISCOVERY_*``) holds the ceilings (ADR-031 D4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import weekly
from ztnms.core.config import Settings
from ztnms.core.models import AppSetting, Node, Policy, Site, SnmpCredential
from ztnms.i18n import translate_text as _t


class PolicyError(Exception):
    """User-facing validation error."""


class Scope(StrEnum):
    GLOBAL = "global"
    SITE = "site"
    ROLE = "role"
    NODE = "node"

    @property
    def label(self) -> str:
        return {"global": "global", "site": "sitio", "role": "rol", "node": "nodo"}[self.value]


class CatalogMode(StrEnum):
    ASK = "ask"  # the operator chooses in the catalog
    AUTO = "auto"  # recommended items are activated automatically


class Category(StrEnum):
    """Catalog categories; also the discovery parts a policy can turn on/off."""

    BASE = "base"
    INTERFACES = "interfaces"
    OPTICS = "optics"
    PROTOCOLS = "protocols"
    MPLS = "mpls"
    LLDP = "lldp"
    ENVIRONMENT = "environment"  # power supplies, fans (vendor tables)
    ALARMS = "alarms"  # vendor alarm tables
    TRANSPORT_RADIO = "transport_radio"  # microwave radio (M11, ADR-044)

    @property
    def label(self) -> str:
        return CATEGORY_LABELS[self]


CATEGORY_LABELS = {
    Category.BASE: "Base",
    Category.INTERFACES: "Interfaces",
    Category.OPTICS: "Ópticas",
    Category.PROTOCOLS: "Routing (BGP/OSPF)",
    Category.MPLS: "MPLS (LSR, LDP, TE, VPN, PW, BFD)",
    Category.LLDP: "LLDP",
    Category.ENVIRONMENT: _t("Environment (fuentes, ventiladores)"),
    Category.ALARMS: "Alarmas",
    Category.TRANSPORT_RADIO: "Transporte: radio (microondas)",
}

Interval = Field(default=None, ge=30, le=86400)


class PolicySettings(BaseModel):
    """One scope's values. ``None`` = inherit. Field names must never look like OIDs/metrics."""

    model_config = ConfigDict(extra="forbid")

    # Access (stored in node/site columns for those scopes; role and global keep them here).
    snmp_credential_id: int | None = None
    cli_method: str | None = Field(default=None, pattern=r"^(ssh|telnet|none)$")
    cli_port: int | None = Field(default=None, ge=1, le=65535)
    # Discovery parts that run (identify always runs).
    discover_base: bool | None = None
    discover_interfaces: bool | None = None
    discover_optics: bool | None = None
    discover_protocols: bool | None = None
    discover_mpls: bool | None = None
    discover_lldp: bool | None = None
    discover_environment: bool | None = None
    discover_alarms: bool | None = None
    discover_transport_radio: bool | None = None
    # When.
    rediscovery_hours: int | None = Field(default=None, ge=0, le=8760)  # 0 = only on demand
    topology_refresh_hours: int | None = Field(default=None, ge=1, le=8760)  # used from M5
    poll_window: str | None = Field(default=None, max_length=120)
    rediscovery_window: str | None = Field(default=None, max_length=120)
    # Catalog.
    catalog_mode: CatalogMode | None = None
    interval_base_s: int | None = Interval
    interval_interfaces_s: int | None = Interval
    interval_optics_s: int | None = Interval
    interval_protocols_s: int | None = Interval
    interval_mpls_s: int | None = Interval
    interval_lldp_s: int | None = Interval
    interval_environment_s: int | None = Interval
    interval_alarms_s: int | None = Interval
    interval_transport_radio_s: int | None = Interval
    # Discovery budget (lowered only; ceilings in ZTNMS_DISCOVERY_*).
    discovery_max_pdus: int | None = Field(default=None, ge=10, le=1_000_000)
    discovery_max_seconds: int | None = Field(default=None, ge=5, le=86400)
    discovery_parallel: int | None = Field(default=None, ge=1, le=10_000)
    snmp_max_repetitions: int | None = Field(default=None, ge=1, le=100)
    snmp_timeout_s: float | None = Field(default=None, ge=0.5, le=60)
    snmp_retries: int | None = Field(default=None, ge=0, le=5)

    @field_validator("poll_window", "rediscovery_window")
    @classmethod
    def validate_window(cls, value: str | None) -> str | None:
        weekly.parse(value)
        return value

    def explicit(self) -> dict[str, Any]:
        """Only the fields this scope sets."""
        return self.model_dump(mode="json", exclude_none=True)


ACCESS_FIELDS = ("snmp_credential_id", "cli_method", "cli_port")
BUDGET_CEILINGS = {
    "discovery_max_pdus": "discovery_max_pdus",
    "discovery_max_seconds": "discovery_max_seconds",
    "discovery_parallel": "discovery_max_parallel",
    "snmp_max_repetitions": "discovery_max_repetitions",
}

# Built-in defaults (the "global" values before any policy is saved). Budget defaults come from
# the environment ceilings.
BUILTIN: dict[str, Any] = {
    "cli_method": "none",
    "discover_base": True,
    "discover_interfaces": True,
    "discover_optics": True,
    "discover_protocols": True,
    "discover_mpls": True,
    "discover_lldp": True,
    "discover_environment": True,
    "discover_alarms": True,
    "discover_transport_radio": True,
    "rediscovery_hours": 24,
    "poll_window": "siempre",
    "rediscovery_window": "siempre",
    "topology_refresh_hours": 12,
    "catalog_mode": CatalogMode.AUTO.value,  # ADR-035 D3: recommended items start by themselves
    "interval_base_s": 300,
    "interval_interfaces_s": 300,
    "interval_optics_s": 300,
    "interval_protocols_s": 300,
    "interval_mpls_s": 300,
    "interval_lldp_s": 3600,
    "interval_environment_s": 300,
    "interval_alarms_s": 300,
    "interval_transport_radio_s": 300,
    "snmp_timeout_s": 3.0,
    "snmp_retries": 1,
}

# Conservative first-run values against a real network (INSTALL.md; ADR-031 D4).
CONSERVATIVE_FIRST_RUN: dict[str, Any] = {
    "discovery_max_pdus": 300,
    "discovery_max_seconds": 60,
    "discovery_parallel": 2,
    "snmp_max_repetitions": 10,
    "snmp_timeout_s": 5.0,
    "snmp_retries": 1,
}


def parse_settings(data: dict[str, Any]) -> PolicySettings:
    try:
        return PolicySettings.model_validate(data)
    except ValidationError as exc:
        errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise PolicyError(f"Política inválida: {errors}") from None


@dataclass(frozen=True, slots=True)
class Valued:
    value: Any
    origin: str  # builtin | env | global | site | role | node | default (credential)
    clamped: bool = False  # a policy asked for more than the environment ceiling


@dataclass(frozen=True, slots=True)
class EffectivePolicy:
    values: dict[str, Valued] = field(default_factory=dict)

    def get(self, name: str) -> Any:
        v = self.values.get(name)
        return v.value if v else None

    def origin(self, name: str) -> str | None:
        v = self.values.get(name)
        return v.origin if v else None

    def part_enabled(self, part: Category) -> bool:
        return bool(self.get(f"discover_{part.value}"))

    def interval_for(self, category: str) -> int:
        return int(self.get(f"interval_{category}_s") or 300)

    @property
    def catalog_mode(self) -> CatalogMode:
        return CatalogMode(self.get("catalog_mode") or CatalogMode.AUTO.value)

    def parallel_key(self) -> str:
        """Scope whose ``discovery_parallel`` applies: nodes sharing it share the limit."""
        return self.origin("discovery_parallel") or "env"


def ceilings(settings: Settings) -> dict[str, int]:
    return {name: int(getattr(settings, attr)) for name, attr in BUDGET_CEILINGS.items()}


async def _policy(db: AsyncSession, scope: Scope, **where: Any) -> Policy | None:
    stmt = select(Policy).where(Policy.scope == scope.value)
    for col, val in where.items():
        stmt = stmt.where(getattr(Policy, col) == val)
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_policy(
    db: AsyncSession,
    scope: Scope,
    *,
    site_id: int | None = None,
    role: str | None = None,
    node_id: int | None = None,
) -> Policy | None:
    if scope is Scope.GLOBAL:
        return await _policy(db, scope)
    if scope is Scope.SITE:
        return await _policy(db, scope, site_id=site_id)
    if scope is Scope.ROLE:
        return await _policy(db, scope, role=role)
    return await _policy(db, scope, node_id=node_id)


async def save_policy(
    db: AsyncSession,
    scope: Scope,
    data: dict[str, Any],
    *,
    user_id: int | None,
    site_id: int | None = None,
    role: str | None = None,
    node_id: int | None = None,
) -> Policy:
    """Validate and store one scope's explicit values (access fields of site/node scopes are kept
    in their columns by the caller, never here)."""
    parsed = parse_settings(data)
    explicit = parsed.explicit()
    if scope in (Scope.SITE, Scope.NODE):
        for name in ACCESS_FIELDS:
            explicit.pop(name, None)
    if parsed.snmp_credential_id is not None and (
        await db.get(SnmpCredential, parsed.snmp_credential_id) is None
    ):
        raise PolicyError("El perfil SNMP elegido no existe.")
    pol = await get_policy(db, scope, site_id=site_id, role=role, node_id=node_id)
    if pol is None:
        pol = Policy(scope=scope.value, site_id=site_id, role=role, node_id=node_id)
        db.add(pol)
    pol.settings = explicit
    pol.updated_by = user_id
    await db.flush()
    return pol


# --- per-field overrides of a node (the simple editing of the node policy) -----------------
# A node's policy row holds only what the node overrides; a field is set or cleared one at a time
# and the site/role/global/builtin layers are never touched.

DISCOVER_FIELDS = tuple(f for f in PolicySettings.model_fields if f.startswith("discover_"))


def _check_field(name: str) -> None:
    if name not in PolicySettings.model_fields or name in ACCESS_FIELDS:
        raise PolicyError("Campo de política desconocido.")


def parse_override(name: str, raw: str) -> Any | None:
    """A form value -> the typed value to store. ``None`` (empty) means: go back to inheriting."""
    _check_field(name)
    try:
        return form_to_settings({name: raw.strip()}).get(name)
    except ValueError:
        raise PolicyError("Valor numérico inválido.") from None


async def set_node_override(
    db: AsyncSession, node_id: int, name: str, value: Any, *, user_id: int | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Override ONE field at node level. Returns the node's settings before and after."""
    _check_field(name)
    current = await get_policy(db, Scope.NODE, node_id=node_id)
    before = dict(current.settings or {}) if current else {}
    after = {**before, name: value}
    saved = await save_policy(db, Scope.NODE, after, user_id=user_id, node_id=node_id)
    return before, dict(saved.settings)


async def clear_node_override(
    db: AsyncSession, node_id: int, name: str, *, user_id: int | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Back to inheriting ONE field. The node's policy row is removed when nothing is left."""
    _check_field(name)
    current = await get_policy(db, Scope.NODE, node_id=node_id)
    before = dict(current.settings or {}) if current else {}
    after = {k: v for k, v in before.items() if k != name}
    if current is None or name not in before:
        return before, before
    if after:
        saved = await save_policy(db, Scope.NODE, after, user_id=user_id, node_id=node_id)
        return before, dict(saved.settings)
    await db.delete(current)
    await db.flush()
    return before, {}


@dataclass(frozen=True, slots=True)
class BulkOverridePreview:
    """What turning one Discovery item on/off for a list of nodes would do (nothing is written)."""

    item: str
    value: bool
    nodes: int  # selected
    changes_value: int  # their effective value changes
    inherited_same: int  # already that value by inheritance: the node override is still stored
    already_set: int  # already overridden to that value: nothing to do

    @property
    def to_write(self) -> int:
        return self.changes_value + self.inherited_same


async def preview_bulk_override(
    db: AsyncSession, settings: Settings, node_ids: list[int], name: str, value: bool
) -> BulkOverridePreview:
    if name not in DISCOVER_FIELDS:
        raise PolicyError("Solo se pueden activar o desactivar ítems de Discovery.")
    changes = same = done = 0
    for nid in node_ids:
        node = await db.get(Node, nid)
        if node is None:
            continue
        own = await get_policy(db, Scope.NODE, node_id=nid)
        if own is not None and (own.settings or {}).get(name) is value:
            done += 1
            continue
        effective = await effective_policy(db, node, settings)
        if bool(effective.get(name)) is value:
            same += 1
        else:
            changes += 1
    return BulkOverridePreview(name, value, len(node_ids), changes, same, done)


async def apply_bulk_override(
    db: AsyncSession, node_ids: list[int], name: str, value: bool, *, user_id: int | None
) -> int:
    """Node-level override of one Discovery item for each node. Never creates or edits a saved
    (site/role/global) policy. Returns how many nodes were written."""
    if name not in DISCOVER_FIELDS:
        raise PolicyError("Solo se pueden activar o desactivar ítems de Discovery.")
    written = 0
    for nid in node_ids:
        if await db.get(Node, nid) is None:
            continue
        own = await get_policy(db, Scope.NODE, node_id=nid)
        if own is not None and (own.settings or {}).get(name) is value:
            continue
        await set_node_override(db, nid, name, value, user_id=user_id)
        written += 1
    return written


async def effective_policy(db: AsyncSession, node: Node, settings: Settings) -> EffectivePolicy:
    """Merge builtin/env defaults <- global <- site <- role <- node, field by field."""
    values: dict[str, Valued] = {k: Valued(v, "builtin") for k, v in BUILTIN.items()}
    limits = ceilings(settings)
    for name, limit in limits.items():
        values[name] = Valued(limit, "env")

    default_cred = await db.get(AppSetting, "snmp.default_credential_id")
    if default_cred is not None and default_cred.value is not None:
        values["snmp_credential_id"] = Valued(int(default_cred.value), "default")

    layers: list[tuple[str, dict[str, Any]]] = []
    glob = await get_policy(db, Scope.GLOBAL)
    if glob is not None:
        layers.append(("global", glob.settings or {}))
    site = await db.get(Site, node.site_id)
    site_pol = await get_policy(db, Scope.SITE, site_id=node.site_id)
    site_values = dict(site_pol.settings or {}) if site_pol else {}
    if site is not None:
        for name in ACCESS_FIELDS:
            col = getattr(site, name)
            if col is not None:
                site_values[name] = col
    layers.append(("site", site_values))
    role_pol = await get_policy(db, Scope.ROLE, role=node.role)
    if role_pol is not None:
        layers.append(("role", role_pol.settings or {}))
    from ztnms.core import monpolicy

    named = monpolicy.linked_windows(
        await monpolicy.collection_layers(db),
        node.id,
        node.site_id,
        node.role,
        node.vendor,
        (node.attrs or {}).get("import_batch"),
    )
    layers.append(("named", named))
    node_pol = await get_policy(db, Scope.NODE, node_id=node.id)
    node_values = dict(node_pol.settings or {}) if node_pol else {}
    for name in ACCESS_FIELDS:
        col = getattr(node, name)
        if col is not None:
            node_values[name] = col
    layers.append(("node", node_values))

    for origin, data in layers:
        for name, value in data.items():
            if value is None or name not in PolicySettings.model_fields:
                continue
            if name in limits and int(value) > limits[name]:
                values[name] = Valued(limits[name], origin, clamped=True)
            else:
                values[name] = Valued(value, origin)
    return EffectivePolicy(values)


def form_to_settings(form: dict[str, str]) -> dict[str, Any]:
    """Web form -> settings dict. Empty field = inherit; checkboxes come as 'inherit'/'on'/'off'."""
    out: dict[str, Any] = {}
    for name, info in PolicySettings.model_fields.items():
        raw = form.get(name)
        if raw is None or raw == "" or raw == "inherit":
            continue
        ann = str(info.annotation)
        if "bool" in ann:
            out[name] = raw == "on"
        elif "float" in ann:
            out[name] = float(raw.replace(",", "."))
        elif "int" in ann:
            out[name] = int(raw)
        else:
            out[name] = raw
    return out


# Spanish labels for the web, grouped (group, label, help).
FIELD_LABELS: dict[str, tuple[str, str, str]] = {
    "snmp_credential_id": ("Acceso", "Perfil SNMP", ""),
    "cli_method": ("Acceso", "Método CLI", "ssh / telnet / none"),
    "cli_port": ("Acceso", "Puerto CLI", ""),
    "discover_base": ("Discovery", "Base (CPU, memoria, temperatura, sensores)", ""),
    "discover_interfaces": ("Discovery", "Interfaces", ""),
    "discover_optics": ("Discovery", "Ópticas", ""),
    "discover_protocols": ("Discovery", "Routing (BGP/OSPF)", ""),
    "discover_mpls": ("Discovery", "MPLS (LSR, LDP, TE, VPN, PW, BFD)", ""),
    "discover_lldp": ("Discovery", "Vecinos LLDP", ""),
    "discover_environment": ("Discovery", "Environment (fuentes de poder, ventiladores)", ""),
    "discover_alarms": ("Discovery", "Alarmas del equipo", ""),
    "discover_transport_radio": ("Discovery", "Transporte: radio (microondas)", ""),
    "poll_window": (
        "Horarios",
        "Monitoreo periódico",
        "Base y Alarmas siguen activas. Ejemplo: 1,2,3,4,5 22:00-06:00 America/Santiago",
    ),
    "rediscovery_window": (
        "Horarios",
        "Redescubrimiento automático",
        "Ejemplo: 1,2,3,4,5 22:00-06:00 America/Santiago",
    ),
    "rediscovery_hours": (
        "Frecuencias",
        "Re-discovery cada (h)",
        "vacío = ZTNMS_REDISCOVERY_INTERVAL_S; 0 = solo bajo demanda",
    ),
    "topology_refresh_hours": ("Frecuencias", "Refresco de topología (h)", "se usa desde M5"),
    "catalog_mode": (
        "Catálogo",
        "Modo del catálogo",
        "ask = preguntar · auto = activar recomendados",
    ),
    "interval_base_s": ("Catálogo", "Intervalo Base (s)", ""),
    "interval_interfaces_s": ("Catálogo", "Intervalo Interfaces (s)", ""),
    "interval_optics_s": ("Catálogo", "Intervalo Ópticas (s)", ""),
    "interval_protocols_s": ("Catálogo", "Intervalo Protocolos (s)", ""),
    "interval_mpls_s": ("Catálogo", "Intervalo MPLS (s)", ""),
    "interval_lldp_s": ("Catálogo", "Intervalo LLDP (s)", ""),
    "interval_environment_s": ("Catálogo", "Intervalo Environment (s)", ""),
    "interval_alarms_s": ("Catálogo", "Intervalo Alarmas (s)", ""),
    "interval_transport_radio_s": ("Catálogo", "Intervalo Transporte: radio (s)", ""),
    "discovery_max_pdus": ("Presupuesto", "PDUs por nodo", "solo se puede bajar"),
    "discovery_max_seconds": ("Presupuesto", "Segundos por nodo", "solo se puede bajar"),
    "discovery_parallel": ("Presupuesto", "Nodos en paralelo", "solo se puede bajar"),
    "snmp_max_repetitions": ("Presupuesto", "max-repetitions GETBULK", "solo se puede bajar"),
    "snmp_timeout_s": ("Presupuesto", "Timeout SNMP (s)", ""),
    "snmp_retries": ("Presupuesto", "Reintentos SNMP", ""),
}


type ScopeKey = tuple[str, int | str | None]


def scope_key(policy: Policy) -> ScopeKey:
    return policy.scope, policy.node_id or policy.site_id or policy.role


def inherited_value(
    layers: dict[ScopeKey, dict[str, Any]], node_id: int, site_id: int, role: str, name: str
) -> tuple[str, Any]:
    for scope, key in (
        ("node", node_id),
        ("named", node_id),
        ("role", role),
        ("site", site_id),
        ("global", None),
    ):
        value = layers.get((scope, key), {}).get(name)
        if value is not None:
            return scope, value
    return "builtin", BUILTIN.get(name)
