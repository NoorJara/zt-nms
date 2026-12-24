"""Audit helpers for web routes (core and modules): actor from the request and object snapshots.

Snapshots list explicit, non-secret fields. Encrypted secrets are never included: for credential
profiles only *whether* the secret changed is recorded.
"""

from __future__ import annotations

import ipaddress
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import audit
from ztnms.core.models import AppUser, Document, Node, Site, SnmpCredential
from ztnms.web.deps import client_ip


def actor(request: Request, *, username: str | None = None) -> audit.Actor:
    """Who is acting: the logged-in viewer, or ``username`` for unauthenticated attempts."""
    viewer = getattr(request.state, "viewer", None)
    ip = _valid_ip(client_ip(request))
    if viewer is not None:
        return audit.Actor(viewer.user_id, viewer.username, ip)
    return audit.Actor(None, (username or "")[:64] or None, ip)


async def audit_action(
    request: Request,
    db: AsyncSession,
    action: str,
    *,
    username: str | None = None,
    **kwargs: Any,
) -> None:
    """Record an audit entry for this request (same transaction as the change)."""
    await audit.record(db, actor(request, username=username), action, **kwargs)


def _valid_ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


def _pick(obj: object, fields: tuple[str, ...]) -> dict[str, Any]:
    return {f: getattr(obj, f) for f in fields}


def snap_user(user: AppUser) -> dict[str, Any]:
    return _pick(user, ("username", "full_name", "email", "role", "active", "must_change_password"))


def snap_document(doc: Document) -> dict[str, Any]:
    return _pick(doc, ("title", "filename", "content_type", "size_bytes", "sha256", "tags"))


def snap_credential(cred: SnmpCredential) -> dict[str, Any]:
    return _pick(
        cred,
        (
            "name",
            "version",
            "username",
            "security_level",
            "auth_protocol",
            "priv_protocol",
            "context_name",
            "use_for_traps",
        ),
    )


def snap_site(site: Site) -> dict[str, Any]:
    return _pick(
        site,
        (
            "name",
            "nemonico",
            "tipo",
            "region",
            "direccion",
            "comuna",
            "lat",
            "lon",
            "snmp_credential_id",
            "cli_method",
            "cli_port",
        ),
    )


def snap_node(node: Node) -> dict[str, Any]:
    data = _pick(
        node,
        (
            "mgmt_ip",
            "sys_name",
            "display_name",
            "site_id",
            "role",
            "vendor",
            "family",
            "model",
            "os",
            "os_version",
            "profile_id",
            "snmp_credential_id",
            "snmp_credential_alt_id",
            "tipo",
            "safe_ip",
            "status",
        ),
    )
    data["mgmt_ip"] = str(data["mgmt_ip"]) if data["mgmt_ip"] is not None else None
    data["safe_ip"] = str(data["safe_ip"]) if data["safe_ip"] is not None else None
    return data
