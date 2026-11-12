"""Identify a node: effective SNMP profile -> fingerprint -> node fields and status."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.crypto import SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import Node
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
    attrs["snmp"] = {
        "version": eff.profile.version.value,
        "profile": eff.profile.name,
        "profile_id": eff.profile.id,
        "source": eff.source,
        "checked_at": now.isoformat(),
    }
    try:
        # mgmt_ip is INET: asyncpg returns an ipaddress object once the node was loaded from the DB.
        host = str(node.mgmt_ip)
        async with SnmpClient(host, eff.profile, timeout=wait_s, retries=attempts) as client:
            result = await fingerprint(client, catalog())
    except SnmpError as exc:
        node.status = (
            inv.NodeStatus.AUTH_ERROR.value
            if exc.kind in AUTH_KINDS
            else inv.NodeStatus.UNREACHABLE.value
            if exc.kind is ErrorKind.TIMEOUT
            else inv.NodeStatus.ERROR.value
        )
        node.last_error = exc.message
        node.attrs = attrs
        log.info("node_identify_failed", node_id=node.id, ip=host, kind=exc.kind.value)
        return node
    except FingerprintError as exc:
        node.status = inv.NodeStatus.ERROR.value
        node.last_error = str(exc)
        node.attrs = attrs
        return node
    node.attrs = attrs
    inv.apply_fingerprint(node, result.as_dict())
    node.status = inv.NodeStatus.OK.value
    node.last_error = None
    log.info(
        "node_identified",
        node_id=node.id,
        ip=host,
        profile=result.profile_id,
        family=result.family,
        version=eff.profile.version.value,
    )
    return node
