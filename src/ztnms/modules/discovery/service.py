"""Identify a node: effective SNMP profile -> fingerprint -> node fields and status."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.crypto import SecretBox
from ztnms.core.events import emit
from ztnms.core.logging import get_logger
from ztnms.core.models import Node, SnmpCredential
from ztnms.modules.discovery.fingerprint import FingerprintError, fingerprint
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog
from ztnms.modules.snmp.client import ErrorKind, SnmpClient, SnmpError

log = get_logger("ztnms.discovery")

AUTH_KINDS = {
    ErrorKind.UNKNOWN_USER,
    ErrorKind.AUTH_FAILURE,
    ErrorKind.DECRYPTION,
    ErrorKind.SECURITY_LEVEL,
    ErrorKind.NO_ACCESS,
}


def catalog() -> Catalog:
    """Profiles are re-read on every identification: editing a YAML needs no restart."""
    return load_catalog(default_profiles_dir())


async def _suggest_node_type(db: AsyncSession, node: Node, suggested: str | None) -> None:
    """Fill the node type from what the profile says the device is. Never overwrites a type the
    operator chose (only a type this same step set, marked ``tipo_source: auto``, is refreshed);
    a suggestion that is not a known node type is ignored. Never raises: it is only a suggestion."""
    attrs = dict(node.attrs or {})
    if not suggested or (node.tipo and attrs.get("tipo_source") != "auto"):
        return
    code = suggested.strip().upper()
    if code not in {t.code for t in await inv.node_type_codes(db)}:
        return
    if node.tipo != code:
        node.tipo = code
    attrs["tipo_source"] = "auto"
    node.attrs = attrs


async def identify_node(
    db: AsyncSession, box: SecretBox, node: Node, *, wait_s: float = 2.0, attempts: int = 1
) -> Node:
    """Fingerprint ``node`` with its effective profile and store the result. Never raises for
    SNMP problems: the node keeps a status (ok / unreachable / auth_error / error) and a reason."""
    now = datetime.now(UTC)
    node.last_discovery_at = now
    eff = await inv.effective_profile(
        db, box, node_cred_id=node.snmp_credential_id, site_id=node.site_id, role=node.role
    )
    attrs = dict(node.attrs or {})
    if eff is None:
        node.status = inv.NodeStatus.ERROR.value
        node.last_error = (
            "No hay perfil SNMP: asigne uno al nodo o al sitio, o defina el perfil por defecto."
        )
        node.attrs = attrs
        return node
    # The primary credential first; if it does not answer (no response, or refused) the backup one
    # is tried BEFORE the node is called unreachable. The one that answers becomes the primary.
    candidates: list[tuple[Any, str]] = [(eff.profile, eff.source)]
    if node.snmp_credential_alt_id is not None and node.snmp_credential_alt_id != eff.profile.id:
        alt = await db.get(SnmpCredential, node.snmp_credential_alt_id)
        if alt is not None:
            candidates.append((inv.decrypt_profile(box, alt), "respaldo"))
    # mgmt_ip is INET: asyncpg returns an ipaddress object once the node was loaded from the DB.
    host = str(node.mgmt_ip)
    result = None
    used: tuple[Any, str] | None = None
    failures: list[tuple[str, SnmpError]] = []
    for profile, source in candidates:
        try:
            async with SnmpClient(host, profile, timeout=wait_s, retries=attempts) as client:
                result = await fingerprint(client, catalog())
            used = (profile, source)
            break
        except SnmpError as exc:
            failures.append((profile.name, exc))
            if exc.kind not in AUTH_KINDS and exc.kind is not ErrorKind.TIMEOUT:
                break  # another kind of error: the backup credential would not help
        except FingerprintError as exc:
            node.status = inv.NodeStatus.ERROR.value
            node.last_error = str(exc)
            node.attrs = attrs
            return node
    if result is None or used is None:
        first = failures[0][1]
        node.status = (
            inv.NodeStatus.AUTH_ERROR.value
            if first.kind in AUTH_KINDS
            else inv.NodeStatus.UNREACHABLE.value
            if first.kind is ErrorKind.TIMEOUT
            else inv.NodeStatus.ERROR.value
        )
        node.last_error = first.message + (
            f" (también falló la credencial de respaldo «{failures[1][0]}»)"
            if len(failures) > 1
            else ""
        )
        attrs["snmp"] = {
            "version": eff.profile.version.value,
            "profile": eff.profile.name,
            "profile_id": eff.profile.id,
            "source": eff.source,
            "checked_at": now.isoformat(),
        }
        node.attrs = attrs
        log.info("node_identify_failed", node_id=node.id, ip=host, kind=first.kind.value)
        return node
    profile, source = used
    if source == "respaldo":  # swap: the backup answered, so it is the primary from now on
        old = eff.profile
        node.snmp_credential_id = profile.id
        node.snmp_credential_alt_id = old.id
        await emit(
            db,
            "snmp_credential_swap",
            f"La credencial SNMP «{profile.name}» respondió y pasa a ser la principal "
            f"(«{old.name}» no respondió y queda de respaldo)",
            node_id=node.id,
            severity="warn",
        )
        source = "node"
    attrs["snmp"] = {
        "version": profile.version.value,
        "profile": profile.name,
        "profile_id": profile.id,
        "source": source,
        "checked_at": now.isoformat(),
    }
    node.attrs = attrs
    inv.apply_fingerprint(node, result.as_dict())
    await _suggest_node_type(db, node, result.node_type)
    node.status = inv.NodeStatus.OK.value
    node.last_error = None
    log.info(
        "node_identified",
        node_id=node.id,
        ip=host,
        profile=result.profile_id,
        family=result.family,
        version=profile.version.value,
    )
    return node
