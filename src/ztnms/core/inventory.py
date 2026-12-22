"""Inventory: sites, nodes and reusable SNMP credential profiles (ARCHITECTURE sections 4.1, 6.1).

Credential profiles are v2c (community) or v3 (USM). Secrets are stored Fernet-encrypted in
``snmp_credential.secret_enc`` and only decrypted into a :class:`SnmpProfile`, whose repr never
shows them. Effective profile of a node: node -> site -> default
(``app_setting snmp.default_credential_id``).
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Integer, String, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import bulk_lock
from ztnms.core.crypto import SecretBox
from ztnms.core.events import emit, node_ref
from ztnms.core.models import AppSetting, Node, NodeType, Policy, Site, SnmpCredential

DEFAULT_CREDENTIAL_KEY = "snmp.default_credential_id"
MIN_USM_KEY_LENGTH = 8  # RFC 3414: passwords shorter than 8 octets are not allowed


class InventoryError(Exception):
    """User-facing validation error (message safe to show)."""


class SnmpVersion(StrEnum):
    V2C = "v2c"
    V3 = "v3"


class SecurityLevel(StrEnum):
    NO_AUTH_NO_PRIV = "noAuthNoPriv"
    AUTH_NO_PRIV = "authNoPriv"
    AUTH_PRIV = "authPriv"


class AuthProtocol(StrEnum):
    SHA = "SHA"
    SHA224 = "SHA-224"
    SHA256 = "SHA-256"
    SHA384 = "SHA-384"
    SHA512 = "SHA-512"


class PrivProtocol(StrEnum):
    AES128 = "AES-128"
    AES192 = "AES-192"  # Blumenthal key extension (net-snmp and most agents)
    AES256 = "AES-256"
    AES192C = "AES-192-C"  # Reeder key extension ("Cisco"); differs only with short auth hashes
    AES256C = "AES-256-C"


class NodeRole(StrEnum):
    PE = "PE"
    P = "P"
    AGGREGATION = "agregacion"
    ACCESS = "acceso"
    TRANSPORT = "transporte"
    OTHER = "otro"


class CliMethod(StrEnum):
    SSH = "ssh"
    TELNET = "telnet"
    NONE = "none"


class NodeStatus(StrEnum):
    NEW = "new"
    OK = "ok"
    UNREACHABLE = "unreachable"
    AUTH_ERROR = "auth_error"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class SnmpProfile:
    """Decrypted credential profile, kept only in memory. ``repr`` hides every secret."""

    id: int | None
    name: str
    version: SnmpVersion
    community: str | None = field(default=None, repr=False)
    username: str | None = None
    security_level: SecurityLevel | None = None
    auth_protocol: AuthProtocol | None = None
    auth_key: str | None = field(default=None, repr=False)
    priv_protocol: PrivProtocol | None = None
    priv_key: str | None = field(default=None, repr=False)
    context_name: str = ""
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class EffectiveProfile:
    profile: SnmpProfile
    source: str  # "node" | "role" | "site" | "default"


# --- validation ---------------------------------------------------------------------------------

_NAME_RE = re.compile(r"^[\w .:/()-]{1,80}$")


def validate_profile_fields(
    *,
    name: str,
    version: SnmpVersion,
    community: str | None,
    username: str | None,
    security_level: SecurityLevel | None,
    auth_protocol: AuthProtocol | None,
    auth_key: str | None,
    priv_protocol: PrivProtocol | None,
    priv_key: str | None,
    context_name: str,
) -> None:
    if not _NAME_RE.match(name.strip()):
        raise InventoryError("Nombre de perfil inválido (1 a 80 caracteres).")
    if len(context_name) > 32:
        raise InventoryError("El contexto SNMPv3 admite hasta 32 caracteres.")
    if version is SnmpVersion.V2C:
        if not community or len(community) > 128 or any(ch.isspace() for ch in community):
            raise InventoryError("La comunidad v2c es obligatoria (sin espacios, máx. 128).")
        return
    if not username or len(username) > 32:
        raise InventoryError("El usuario SNMPv3 es obligatorio (máx. 32 caracteres).")
    if security_level is None:
        raise InventoryError("Elija el nivel de seguridad SNMPv3.")
    if security_level in (SecurityLevel.AUTH_NO_PRIV, SecurityLevel.AUTH_PRIV):
        if auth_protocol is None:
            raise InventoryError("Elija el protocolo de autenticación.")
        if not auth_key or len(auth_key) < MIN_USM_KEY_LENGTH:
            raise InventoryError(
                f"La clave de autenticación debe tener al menos {MIN_USM_KEY_LENGTH} caracteres."
            )
    if security_level is SecurityLevel.AUTH_PRIV:
        if priv_protocol is None:
            raise InventoryError("Elija el protocolo de privacidad.")
        if not priv_key or len(priv_key) < MIN_USM_KEY_LENGTH:
            raise InventoryError(
                f"La clave de privacidad debe tener al menos {MIN_USM_KEY_LENGTH} caracteres."
            )


def normalize_ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise InventoryError(f"Dirección IP inválida: {value!r}") from None


# --- credential profiles ------------------------------------------------------------------------


def _encrypt(box: SecretBox, payload: dict[str, str]) -> bytes:
    return box.encrypt(json.dumps(payload, separators=(",", ":")))


def decrypt_profile(box: SecretBox, cred: SnmpCredential) -> SnmpProfile:
    secrets: dict[str, str] = json.loads(box.decrypt(cred.secret_enc))
    return SnmpProfile(
        id=cred.id,
        name=cred.name,
        version=SnmpVersion(cred.version),
        community=secrets.get("community"),
        username=cred.username,
        security_level=SecurityLevel(cred.security_level) if cred.security_level else None,
        auth_protocol=AuthProtocol(cred.auth_protocol) if cred.auth_protocol else None,
        auth_key=secrets.get("auth_key"),
        priv_protocol=PrivProtocol(cred.priv_protocol) if cred.priv_protocol else None,
        priv_key=secrets.get("priv_key"),
        context_name=cred.context_name or "",
        updated_at=cred.updated_at,
    )


def profile_from_fields(
    *,
    name: str,
    version: SnmpVersion,
    community: str | None = None,
    username: str | None = None,
    security_level: SecurityLevel | None = None,
    auth_protocol: AuthProtocol | None = None,
    auth_key: str | None = None,
    priv_protocol: PrivProtocol | None = None,
    priv_key: str | None = None,
    context_name: str = "",
) -> SnmpProfile:
    """Unsaved profile (e.g. "test credentials" before creating it). Validates the fields."""
    validate_profile_fields(
        name=name or "prueba",
        version=version,
        community=community,
        username=username,
        security_level=security_level,
        auth_protocol=auth_protocol,
        auth_key=auth_key,
        priv_protocol=priv_protocol,
        priv_key=priv_key,
        context_name=context_name,
    )
    v3 = version is SnmpVersion.V3
    level = security_level if v3 else None
    return SnmpProfile(
        id=None,
        name=name,
        version=version,
        community=community if not v3 else None,
        username=username if v3 else None,
        security_level=level,
        auth_protocol=auth_protocol
        if level and level is not SecurityLevel.NO_AUTH_NO_PRIV
        else None,
        auth_key=auth_key if level and level is not SecurityLevel.NO_AUTH_NO_PRIV else None,
        priv_protocol=priv_protocol if level is SecurityLevel.AUTH_PRIV else None,
        priv_key=priv_key if level is SecurityLevel.AUTH_PRIV else None,
        context_name=context_name if v3 else "",
    )


async def save_credential(
    db: AsyncSession,
    box: SecretBox,
    *,
    credential: SnmpCredential | None,
    name: str,
    version: SnmpVersion,
    community: str | None = None,
    username: str | None = None,
    security_level: SecurityLevel | None = None,
    auth_protocol: AuthProtocol | None = None,
    auth_key: str | None = None,
    priv_protocol: PrivProtocol | None = None,
    priv_key: str | None = None,
    context_name: str = "",
    use_for_traps: bool = False,
) -> SnmpCredential:
    """Create or update a profile. On update, empty secret fields keep the stored secret."""
    name = name.strip()
    if use_for_traps and version != SnmpVersion.V2C:
        raise InventoryError("«Para traps» solo sirve en perfiles v2c: desmarque la casilla.")
    if credential is not None:
        old = decrypt_profile(box, credential)
        community = community or old.community
        auth_key = auth_key or old.auth_key
        priv_key = priv_key or old.priv_key
    profile = profile_from_fields(
        name=name,
        version=version,
        community=community,
        username=username,
        security_level=security_level,
        auth_protocol=auth_protocol,
        auth_key=auth_key,
        priv_protocol=priv_protocol,
        priv_key=priv_key,
        context_name=context_name.strip(),
    )
    dup = await db.execute(
        select(SnmpCredential.id).where(func.lower(SnmpCredential.name) == name.lower())
    )
    dup_id = dup.scalar_one_or_none()
    if dup_id is not None and (credential is None or dup_id != credential.id):
        raise InventoryError(f"Ya existe un perfil llamado {name!r}.")
    secrets = {
        k: v
        for k, v in {
            "community": profile.community,
            "auth_key": profile.auth_key,
            "priv_key": profile.priv_key,
        }.items()
        if v
    }
    cred = credential or SnmpCredential()
    cred.name = name
    cred.version = profile.version.value
    cred.username = profile.username
    cred.security_level = profile.security_level.value if profile.security_level else None
    cred.auth_protocol = profile.auth_protocol.value if profile.auth_protocol else None
    cred.priv_protocol = profile.priv_protocol.value if profile.priv_protocol else None
    cred.context_name = profile.context_name or None
    cred.use_for_traps = use_for_traps
    cred.secret_enc = _encrypt(box, secrets)
    if credential is None:
        db.add(cred)
    await db.flush()
    return cred


async def credential_usage(db: AsyncSession, cred_id: int) -> dict[str, int]:
    nodes = (
        await db.execute(select(func.count()).where(Node.snmp_credential_id == cred_id))
    ).scalar_one()
    sites = (
        await db.execute(select(func.count()).where(Site.snmp_credential_id == cred_id))
    ).scalar_one()
    default = await get_default_credential_id(db)
    return {"nodes": int(nodes), "sites": int(sites), "default": int(default == cred_id)}


async def delete_credential(db: AsyncSession, cred: SnmpCredential) -> None:
    usage = await credential_usage(db, cred.id)
    if any(usage.values()):
        raise InventoryError(
            "El perfil está en uso "
            f"({usage['nodes']} nodo(s), {usage['sites']} sitio(s)"
            f"{', es el perfil por defecto' if usage['default'] else ''}); no se puede borrar."
        )
    await db.delete(cred)


_ID_TEXT = re.compile(r"[0-9]{1,9}")


def credential_id_of(value: object) -> int | None:
    """A profile id as stored in a JSON setting: a whole number, or digits in a string (``"007"``
    is 7). Anything else names no profile. ``applied_credential_id`` reads it the same way in SQL,
    so the two forms of the precedence rule cannot disagree about a hand-edited value."""
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, str) and _ID_TEXT.fullmatch(value):
        return int(value)
    return None


def _id_in_sql(text_value: ColumnElement[str]) -> ColumnElement[int | None]:
    """SQL twin of ``credential_id_of`` for a value already read as text."""
    return case((text_value.op("~")(r"^[0-9]{1,9}$"), cast(text_value, Integer)), else_=None)


async def get_default_credential_id(db: AsyncSession) -> int | None:
    setting = await db.get(AppSetting, DEFAULT_CREDENTIAL_KEY)
    return None if setting is None else credential_id_of(setting.value)


async def set_default_credential(
    db: AsyncSession, cred_id: int | None, *, user_id: int | None
) -> None:
    if cred_id is not None and await db.get(SnmpCredential, cred_id) is None:
        raise InventoryError("El perfil elegido no existe.")
    setting = await db.get(AppSetting, DEFAULT_CREDENTIAL_KEY)
    if setting is None:
        setting = AppSetting(key=DEFAULT_CREDENTIAL_KEY, description="Perfil SNMP por defecto")
        db.add(setting)
    setting.value = cred_id
    setting.updated_by = user_id
    await db.flush()


async def effective_credential(
    db: AsyncSession, *, node_cred_id: int | None, site_id: int | None, role: str | None = None
) -> tuple[SnmpCredential, str] | None:
    """Resolve node -> role policy -> site -> default (ARCHITECTURE 4.8: the most specific wins).
    Returns (credential, source) or None if nothing applies."""
    if node_cred_id is not None:
        cred = await db.get(SnmpCredential, node_cred_id)
        if cred is not None:
            return cred, "node"
    if role:
        pol = (
            await db.execute(select(Policy).where(Policy.scope == "role", Policy.role == role))
        ).scalar_one_or_none()
        role_cred = (
            credential_id_of((pol.settings or {}).get("snmp_credential_id")) if pol else None
        )
        if role_cred is not None:
            cred = await db.get(SnmpCredential, role_cred)
            if cred is not None:
                return cred, "role"
    if site_id is not None:
        site = await db.get(Site, site_id)
        if site is not None and site.snmp_credential_id is not None:
            cred = await db.get(SnmpCredential, site.snmp_credential_id)
            if cred is not None:
                return cred, "site"
    default_id = await get_default_credential_id(db)
    if default_id is not None:
        cred = await db.get(SnmpCredential, default_id)
        if cred is not None:
            return cred, "default"
    return None


def applied_credential_id() -> ColumnElement[int | None]:
    """SQL form of ``effective_credential`` (node -> role policy -> site -> default) for queries
    over ``Node``: one statement, so it reads what is stored now."""
    by_role = (
        select(SnmpCredential.id)
        .join(
            Policy,
            _id_in_sql(Policy.settings["snmp_credential_id"].astext) == SnmpCredential.id,
        )
        .where(Policy.scope == "role", Policy.role == Node.role)
        .correlate(Node)
        .scalar_subquery()
    )
    by_site = (
        select(Site.snmp_credential_id)
        .where(Site.id == Node.site_id)
        .correlate(Node)
        .scalar_subquery()
    )
    by_default = (
        select(SnmpCredential.id)
        .join(
            AppSetting,
            _id_in_sql(func.trim(cast(AppSetting.value, String), '"')) == SnmpCredential.id,
        )
        .where(AppSetting.key == DEFAULT_CREDENTIAL_KEY)
        .scalar_subquery()
    )
    return func.coalesce(Node.snmp_credential_id, by_role, by_site, by_default)


async def effective_profile(
    db: AsyncSession,
    box: SecretBox,
    *,
    node_cred_id: int | None,
    site_id: int | None,
    role: str | None = None,
) -> EffectiveProfile | None:
    found = await effective_credential(db, node_cred_id=node_cred_id, site_id=site_id, role=role)
    if found is None:
        return None
    cred, source = found
    return EffectiveProfile(decrypt_profile(box, cred), source)


# --- sites and nodes ----------------------------------------------------------------------------


async def save_site(
    db: AsyncSession,
    *,
    site: Site | None,
    name: str,
    region: str = "",
    snmp_credential_id: int | None = None,
    cli_method: CliMethod | None = None,
    cli_port: int | None = None,
) -> Site:
    name = name.strip()
    if not name or len(name) > 120:
        raise InventoryError("El nombre del sitio es obligatorio (máx. 120).")
    dup = (
        await db.execute(select(Site.id).where(func.lower(Site.name) == name.lower()))
    ).scalar_one_or_none()
    if dup is not None and (site is None or dup != site.id):
        raise InventoryError(f"Ya existe un sitio llamado {name!r}.")
    if snmp_credential_id is not None and await db.get(SnmpCredential, snmp_credential_id) is None:
        raise InventoryError("El perfil SNMP elegido no existe.")
    if cli_port is not None and not 1 <= cli_port <= 65535:
        raise InventoryError("Puerto CLI inválido.")
    if site is not None:
        await bulk_lock.serialize(db)  # its nodes inherit the CLI access
    obj = site or Site()
    obj.name = name
    obj.region = region.strip() or None
    obj.snmp_credential_id = snmp_credential_id
    obj.cli_method = cli_method.value if cli_method else None
    obj.cli_port = cli_port
    if site is None:
        db.add(obj)
    await db.flush()
    return obj


# The default role of a node type (the role is what policies use; a type only informs). A row can
# always say its own role.
TIPO_ROLE: dict[str, NodeRole] = {
    "ATN": NodeRole.ACCESS,
    "ACSR": NodeRole.ACCESS,
    "R6K": NodeRole.AGGREGATION,
    "PE": NodeRole.PE,
    "OTRO": NodeRole.OTHER,
}


def role_for_tipo(tipo: str | None) -> NodeRole | None:
    return TIPO_ROLE.get((tipo or "").strip().upper())


async def node_type_codes(db: AsyncSession) -> list[NodeType]:
    return list(
        (await db.execute(select(NodeType).order_by(NodeType.sort, NodeType.code))).scalars()
    )


async def normalize_tipo(db: AsyncSession, tipo: str | None) -> str | None:
    """The code of a known node type (any case), None when empty; else an error."""
    code = (tipo or "").strip().upper()
    if not code:
        return None
    if await db.get(NodeType, code) is None:
        raise InventoryError(f"Tipo de nodo desconocido: {tipo!r}.")
    return code


async def create_node(
    db: AsyncSession,
    *,
    mgmt_ip: str,
    site_id: int,
    role: NodeRole | None = None,
    snmp_credential_id: int | None = None,
    cli_method: CliMethod | None = None,
    cli_port: int | None = None,
    hint_vendor: str | None = None,
    hint_model: str | None = None,
    display_name: str | None = None,
    safe_ip: str | None = None,
    tipo: str | None = None,
    snmp_credential_alt_id: int | None = None,
) -> Node:
    ip = normalize_ip(mgmt_ip)
    if (
        await db.execute(select(Node.id).where(Node.mgmt_ip == ip))
    ).scalar_one_or_none() is not None:
        raise InventoryError(f"Ya existe un nodo con la IP {ip}.")
    if await db.get(Site, site_id) is None:
        raise InventoryError("El sitio elegido no existe.")
    if snmp_credential_id is not None and await db.get(SnmpCredential, snmp_credential_id) is None:
        raise InventoryError("El perfil SNMP elegido no existe.")
    if cli_port is not None and not 1 <= cli_port <= 65535:
        raise InventoryError("Puerto CLI inválido.")
    safe = normalize_ip(safe_ip) if safe_ip and safe_ip.strip() else None
    code = await normalize_tipo(db, tipo)
    if snmp_credential_alt_id is not None:
        if await db.get(SnmpCredential, snmp_credential_alt_id) is None:
            raise InventoryError("El perfil SNMP de respaldo no existe.")
        if snmp_credential_alt_id == snmp_credential_id:
            raise InventoryError("El perfil SNMP de respaldo debe ser distinto del principal.")
    chosen_role = role or role_for_tipo(code) or NodeRole.OTHER
    node = Node(
        mgmt_ip=ip,
        site_id=site_id,
        role=chosen_role.value,
        safe_ip=safe,
        tipo=code,
        snmp_credential_alt_id=snmp_credential_alt_id,
        snmp_credential_id=snmp_credential_id,
        cli_method=cli_method.value if cli_method else None,
        cli_port=cli_port,
        hint_vendor=(hint_vendor or "").strip()[:64] or None,
        hint_model=(hint_model or "").strip()[:128] or None,
        display_name=(display_name or "").strip()[:255] or None,
        status=NodeStatus.NEW.value,
        attrs={},
    )
    db.add(node)
    await db.flush()
    await emit(
        db,
        "node_added",
        f"Nodo {ip} agregado",
        node_id=node.id,
        data={
            "node": await node_ref(db, node),
            "role": chosen_role.value,
            "tipo": code,
        },
    )
    return node


def apply_fingerprint(node: Node, result: dict[str, Any]) -> None:
    """Copy a fingerprint result (see modules.discovery) onto the node, keeping details in attrs."""
    for column in (
        "sys_name",
        "sys_object_id",
        "vendor",
        "family",
        "model",
        "os",
        "os_version",
        "profile_id",
    ):
        setattr(node, column, result.get(column))
    attrs = dict(node.attrs or {})
    attrs["fingerprint"] = {
        k: v for k, v in result.items() if k not in {"sys_name", "sys_object_id"}
    }
    node.attrs = attrs
