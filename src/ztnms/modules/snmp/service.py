"""SNMP services used by the web and other modules: credential testing and profile resolution."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, replace

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import inventory as inv
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import SnmpCredential
from ztnms.modules.snmp.client import ERROR_MESSAGES, ErrorKind, SnmpClient, SnmpError

log = get_logger("ztnms.snmp")

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYSTEM_OIDS = (SYS_OBJECT_ID, SYS_DESCR, SYS_NAME, SYS_UPTIME)


@dataclass(frozen=True, slots=True)
class CredentialCheck:
    ok: bool
    host: str
    version: str
    profile: str
    source: str  # node | site | default | adhoc | credential
    elapsed_ms: int
    kind: str | None = None
    message: str | None = None
    sys_object_id: str | None = None
    sys_descr: str | None = None
    sys_name: str | None = None

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


async def check_profile(
    host: str, profile: inv.SnmpProfile, *, source: str, wait_s: float = 3.0, attempts: int = 1
) -> CredentialCheck:
    """GET the system group with a profile. Never raises for SNMP problems; never logs secrets."""
    started = time.monotonic()
    common = {
        "host": host,
        "version": profile.version.value,
        "profile": profile.name,
        "source": source,
    }
    try:
        async with SnmpClient(host, profile, timeout=wait_s, retries=attempts) as client:
            values = await client.get(SYSTEM_OIDS)
    except SnmpError as exc:
        kind, message = exc.kind, exc.message
        if kind is ErrorKind.TIMEOUT and profile.security_level is inv.SecurityLevel.AUTH_PRIV:
            kind, message = await _diagnose_priv_timeout(host, profile, wait_s=wait_s)
        elapsed = int((time.monotonic() - started) * 1000)
        log.info("snmp_test_failed", host=host, version=profile.version.value, kind=kind.value)
        return CredentialCheck(
            ok=False, elapsed_ms=elapsed, kind=kind.value, message=message, **common
        )
    elapsed = int((time.monotonic() - started) * 1000)
    oid = values.get(SYS_OBJECT_ID)
    if oid is None:
        return CredentialCheck(
            ok=False,
            elapsed_ms=elapsed,
            kind=ErrorKind.PROTOCOL.value,
            message="El equipo respondió pero no expone sysObjectID (vista SNMP restringida).",
            **common,
        )
    log.info("snmp_test_ok", host=host, version=profile.version.value, elapsed_ms=elapsed)
    return CredentialCheck(
        ok=True,
        elapsed_ms=elapsed,
        sys_object_id=str(oid),
        sys_descr=str(values.get(SYS_DESCR) or ""),
        sys_name=str(values.get(SYS_NAME) or ""),
        **common,
    )


async def _diagnose_priv_timeout(
    host: str, profile: inv.SnmpProfile, *, wait_s: float
) -> tuple[ErrorKind, str]:
    """An authPriv request that times out may be a wrong privacy key or AES variant: many agents
    (net-snmp included) silently drop what they cannot decrypt. Retry with the same user and
    auth key but without privacy: any answer proves user + auth are right."""
    probe = replace(
        profile, security_level=inv.SecurityLevel.AUTH_NO_PRIV, priv_protocol=None, priv_key=None
    )
    try:
        async with SnmpClient(host, probe, timeout=wait_s, retries=0) as client:
            await client.get([SYS_OBJECT_ID])
    except SnmpError as exc:
        if exc.kind is ErrorKind.TIMEOUT:
            return ErrorKind.TIMEOUT, ERROR_MESSAGES[ErrorKind.TIMEOUT]
        if exc.kind in (ErrorKind.AUTH_FAILURE, ErrorKind.UNKNOWN_USER):
            return exc.kind, exc.message
    # The agent answered (or refused the lower level): user and auth key are valid.
    return ErrorKind.DECRYPTION, (
        "El usuario y la clave de autenticación son correctos, pero el equipo no acepta la "
        "privacidad: revise la clave de privacidad y el protocolo; con AES-192/256 pruebe la "
        "otra variante (estándar o '-C')."
    )


def secret_box(key: object) -> SecretBox:
    try:
        return SecretBox(key)  # type: ignore[arg-type]
    except CryptoError as exc:
        raise inv.InventoryError(f"No se pueden usar credenciales: {exc}") from None


async def resolve_for_test(
    db: AsyncSession,
    box: SecretBox,
    *,
    credential_id: int | None,
    site_id: int | None,
    adhoc: dict[str, object] | None,
) -> tuple[inv.SnmpProfile, str]:
    """Pick the profile to test: ad-hoc fields (merging blank secrets from credential_id),
    an explicit credential, or the inherited one (site -> default)."""
    stored: SnmpCredential | None = None
    if credential_id is not None:
        stored = await db.get(SnmpCredential, credential_id)
        if stored is None:
            raise inv.InventoryError("El perfil elegido no existe.")
    if adhoc is not None:
        old = inv.decrypt_profile(box, stored) if stored is not None else None
        fields = dict(adhoc)
        for key in ("community", "auth_key", "priv_key"):
            if not fields.get(key) and old is not None:
                fields[key] = getattr(old, key)
        return inv.profile_from_fields(**fields), "adhoc"  # type: ignore[arg-type]
    if stored is not None:
        return inv.decrypt_profile(box, stored), "credential"
    eff = await inv.effective_profile(db, box, node_cred_id=None, site_id=site_id)
    if eff is None:
        raise inv.InventoryError(
            "No hay perfil SNMP aplicable: elija uno, asígnelo al sitio "
            "o defina el perfil por defecto."
        )
    return eff.profile, eff.source
