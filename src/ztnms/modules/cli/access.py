"""CLI access of a node: method, port and credential, inherited node -> site -> global default
(ARCHITECTURE 5.1). Secrets are decrypted only here, in memory, and never logged."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import SecretBox
from ztnms.core.models import AppSetting, CliCredential, Node, Site

DEFAULT_METHOD_KEY = "cli.default_method"
DEFAULT_CREDENTIAL_KEY = "cli.default_credential_id"
DEFAULT_PORT_KEYS = {"ssh": "cli.default_port_ssh", "telnet": "cli.default_port_telnet"}
DEFAULT_PORTS = {"ssh": 22, "telnet": 23}


class CliNotConfiguredError(Exception):
    """The node has no usable CLI method or credential. The message says what to set."""


@dataclass(frozen=True, slots=True)
class CliAccess:
    method: str  # ssh | telnet
    port: int
    username: str
    password: str = field(repr=False)
    enable: str | None = field(default=None, repr=False)
    credential_id: int | None = None
    source: str = "node"  # where the credential came from: node | site | default


def encrypt_secret(box: SecretBox, password: str, enable: str | None) -> bytes:
    return box.encrypt(json.dumps({"password": password, "enable": enable or ""}))


async def _setting(db: AsyncSession, key: str) -> object:
    row = await db.get(AppSetting, key)
    return None if row is None else row.value


async def resolve_access(db: AsyncSession, box: SecretBox, node: Node) -> CliAccess:
    site = await db.get(Site, node.site_id)
    method = node.cli_method or (site.cli_method if site else None)
    if not method:
        default = await _setting(db, DEFAULT_METHOD_KEY)
        method = str(default) if default else None
    if not method or method == "none":
        raise CliNotConfiguredError("El nodo no tiene método CLI (ssh o telnet).")
    if method not in DEFAULT_PORTS:
        raise CliNotConfiguredError(f"Método CLI no soportado: {method!r}.")
    port = node.cli_port or (site.cli_port if site else None)
    if not port:
        configured = await _setting(db, DEFAULT_PORT_KEYS[method])
        port = int(str(configured)) if configured else DEFAULT_PORTS[method]

    cred_id, source = node.cli_credential_id, "node"
    if cred_id is None and site is not None and site.cli_credential_id is not None:
        cred_id, source = site.cli_credential_id, "site"
    if cred_id is None:
        default = await _setting(db, DEFAULT_CREDENTIAL_KEY)
        cred_id, source = (int(str(default)) if default else None), "default"
    cred = await db.get(CliCredential, cred_id) if cred_id is not None else None
    if cred is None:
        raise CliNotConfiguredError("El nodo no tiene credencial CLI (nodo, sitio ni por defecto).")
    secret = json.loads(box.decrypt(cred.secret_enc))
    return CliAccess(
        method=method,
        port=int(port),
        username=cred.username,
        password=secret.get("password", ""),
        enable=secret.get("enable") or None,
        credential_id=cred.id,
        source=source,
    )
