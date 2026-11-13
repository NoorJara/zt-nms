"""CLI access of a node: method, port and credential, inherited node -> site -> global default
(ARCHITECTURE 5.1). Secrets are decrypted only here, in memory, and never logged."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import cli_credentials as pool
from ztnms.core.crypto import SecretBox
from ztnms.core.models import AppSetting, CliCredential, Node, Site

DEFAULT_METHOD_KEY = "cli.default_method"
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
    source: str = "node"  # where the list came from: node | site | default
    credential_name: str = ""


def encrypt_secret(box: SecretBox, password: str, enable: str | None) -> bytes:
    return box.encrypt(json.dumps({"password": password, "enable": enable or ""}))


async def _setting(db: AsyncSession, key: str) -> object:
    row = await db.get(AppSetting, key)
    return None if row is None else row.value


async def resolve_accesses(db: AsyncSession, box: SecretBox, node: Node) -> list[CliAccess]:
    """Method, port and the ORDERED credential sets to try (node -> site -> default, ADR-034)."""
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
    creds, source = await pool.effective_chain(db, node.id, node.site_id)
    if not creds:
        raise CliNotConfiguredError(
            "El nodo no tiene credenciales CLI (ni propias, ni del sitio, ni por defecto)."
        )
    out = []
    for cred in creds:
        secret = json.loads(box.decrypt(cred.secret_enc))
        out.append(
            CliAccess(
                method=method,
                port=int(port),
                username=cred.username,
                password=secret.get("password", ""),
                enable=secret.get("enable") or None,
                credential_id=cred.id,
                source=source,
                credential_name=cred.name,
            )
        )
    return out


async def resolve_access(db: AsyncSession, box: SecretBox, node: Node) -> CliAccess:
    """The first (preferred) access, for display."""
    return (await resolve_accesses(db, box, node))[0]


# --- credential management (web, ADR-033) ----------------------------------------------------

_NAME_RE = re.compile(r"^[\w .:/()-]{1,80}$")


class CliCredentialError(Exception):
    """A credential form problem; the message is shown to the operator."""


async def save_credential(
    db: AsyncSession,
    box: SecretBox,
    *,
    credential: CliCredential | None,
    name: str,
    username: str,
    password: str,
    enable: str = "",
) -> CliCredential:
    """Create or edit. When editing, an empty password / enable keeps the stored one."""
    name, username = name.strip(), username.strip()
    if not _NAME_RE.match(name):
        raise CliCredentialError(
            "El nombre es obligatorio (1 a 80 caracteres: letras, números, . : / ( ) -)."
        )
    if not username or len(username) > 64 or any(ord(c) < 33 for c in username):
        raise CliCredentialError("El usuario es obligatorio (máx. 64, sin espacios).")
    dup = (
        await db.execute(
            select(CliCredential.id).where(func.lower(CliCredential.name) == name.lower())
        )
    ).scalar_one_or_none()
    if dup is not None and (credential is None or dup != credential.id):
        raise CliCredentialError(f"Ya existe una credencial CLI llamada {name!r}.")
    if credential is None and not password:
        raise CliCredentialError("La contraseña es obligatoria.")
    old = json.loads(box.decrypt(credential.secret_enc)) if credential is not None else {}
    new_password = password or old.get("password", "")
    new_enable = enable or old.get("enable", "")
    if any(ord(c) < 32 for c in new_password + new_enable):
        raise CliCredentialError("La contraseña no puede tener caracteres de control.")
    obj = credential or CliCredential()
    obj.name, obj.username = name, username
    obj.secret_enc = encrypt_secret(box, new_password, new_enable)
    if credential is None:
        db.add(obj)
    await db.flush()
    return obj


async def credential_usage(db: AsyncSession, cred_id: int) -> dict[str, int]:
    return await pool.usage(db, cred_id)


async def delete_credential(db: AsyncSession, cred: CliCredential) -> None:
    use = await credential_usage(db, cred.id)
    if use["node"] or use["site"] or use["default"]:
        raise CliCredentialError(
            f"En uso por {use['node']} nodo(s), {use['site']} sitio(s)"
            + (" y en la lista por defecto" if use["default"] else "")
            + ": quítela de esas listas antes de borrarla."
        )
    await db.delete(cred)
    await db.flush()


async def set_defaults(
    db: AsyncSession,
    *,
    user_id: int | None,
    method: str | None,
    credential_ids: list[int | None],
    port_ssh: int | None,
    port_telnet: int | None,
) -> None:
    if method not in (None, "", "ssh", "telnet", "none"):
        raise CliCredentialError("Método CLI inválido.")
    for port in (port_ssh, port_telnet):
        if port is not None and not 1 <= port <= 65535:
            raise CliCredentialError("Puerto inválido.")
    try:
        await pool.set_chain(db, "default", 0, credential_ids)
    except pool.CliCredentialsError as exc:
        raise CliCredentialError(str(exc)) from None
    values = {
        DEFAULT_METHOD_KEY: method or None,
        DEFAULT_PORT_KEYS["ssh"]: port_ssh,
        DEFAULT_PORT_KEYS["telnet"]: port_telnet,
    }
    for key, value in values.items():
        row = await db.get(AppSetting, key)
        if row is None:
            row = AppSetting(key=key, description="CLI: valor por defecto")
            db.add(row)
        row.value = value
        row.updated_by = user_id
    await db.flush()


async def read_defaults(db: AsyncSession) -> dict[str, object]:
    return {
        "method": await _setting(db, DEFAULT_METHOD_KEY),
        "credential_ids": await pool.chain(db, "default", 0),
        "port_ssh": await _setting(db, DEFAULT_PORT_KEYS["ssh"]),
        "port_telnet": await _setting(db, DEFAULT_PORT_KEYS["telnet"]),
    }
