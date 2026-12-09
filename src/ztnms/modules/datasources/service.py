"""Data sources: create, edit, delete, test and status (M12, ADR-045). The secret is encrypted with
Fernet (``ZTNMS_SECRET_KEY``) and is never returned, logged or audited."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import DataSource
from ztnms.modules.datasources import registry
from ztnms.modules.datasources.registry import TestOutcome

NAME_MAX = 80
STATUS_LABELS = {
    "ok": "conectada",
    "unreachable": "sin respuesta",
    "never": "sin probar",
    "disabled": "desactivada",
}


class SourceFormError(Exception):
    """Invalid form input; the message is shown to the operator (Spanish)."""


@dataclass(frozen=True, slots=True)
class SourceInput:
    type: str
    name: str
    uri: str
    username: str | None
    secret: str | None  # None/"" on edit = keep the stored one
    schema_text: str
    cache_ttl_s: int
    sync_interval_s: int
    active: bool


def status_of(source: DataSource) -> str:
    """conectada / sin respuesta / sin probar / desactivada (a disabled source is never queried)."""
    return "disabled" if not source.active else source.last_status


def secret_box(secret_key: Any) -> SecretBox:
    try:
        return SecretBox(secret_key)
    except CryptoError as exc:
        raise SourceFormError(f"Credenciales no disponibles: {exc}") from None


def _int(value: Any, label: str, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise SourceFormError(f"{label}: debe ser un número entero.") from None
    if not low <= n <= high:
        raise SourceFormError(f"{label}: debe estar entre {low} y {high}.")
    return n


def parse_form(form: Any) -> SourceInput:
    """Form fields -> validated input. The schema map is JSON with only what differs."""
    return SourceInput(
        type=str(form.get("type") or "neo4j").strip(),
        name=str(form.get("name") or "").strip(),
        uri=str(form.get("uri") or "").strip(),
        username=(str(form.get("username") or "").strip() or None),
        secret=(str(form.get("secret") or "") or None),
        schema_text=str(form.get("schema_map") or "").strip(),
        cache_ttl_s=_int(form.get("cache_ttl_s") or 300, "TTL de caché (s)", 0, 86400),
        sync_interval_s=_int(
            form.get("sync_interval_s") or 21600, "Intervalo de sincronización (s)", 60, 604800
        ),
        active=bool(form.get("active")),
    )


def _validated(data: SourceInput) -> tuple[registry.SourceType, str, dict[str, Any]]:
    if not data.name or len(data.name) > NAME_MAX:
        raise SourceFormError(f"El nombre es obligatorio (máximo {NAME_MAX} caracteres).")
    try:
        stype = registry.get(data.type)
        uri = stype.validate_uri(data.uri)
        schema: dict[str, Any] = {}
        if data.schema_text:
            try:
                parsed = json.loads(data.schema_text)
            except json.JSONDecodeError as exc:
                raise SourceFormError(f"Mapa de esquema: JSON inválido ({exc.msg}).") from None
            if not isinstance(parsed, dict):
                raise SourceFormError("Mapa de esquema: debe ser un objeto JSON.")
            schema = stype.validate_schema(parsed)
    except ValueError as exc:
        raise SourceFormError(str(exc)) from None
    return stype, uri, schema


async def save(
    db: AsyncSession,
    box: SecretBox,
    data: SourceInput,
    *,
    source: DataSource | None = None,
) -> DataSource:
    _stype, uri, schema = _validated(data)
    clash = (
        await db.execute(select(DataSource.id).where(DataSource.name == data.name))
    ).scalar_one_or_none()
    if clash is not None and (source is None or clash != source.id):
        raise SourceFormError("Ya existe una fuente con ese nombre.")
    if source is None:
        source = DataSource(type=data.type)
        db.add(source)
    else:
        # over what is stored now, one save at a time (the row lock lasts until commit)
        await db.refresh(source, with_for_update=True)
        if source.secret_enc is not None and not data.secret and source.uri != uri:
            # "Probar conexión" and the automatic sync would send it to the new address
            raise SourceFormError("Cambió el servidor: vuelva a escribir la contraseña.")
    source.name = data.name
    source.uri = uri
    source.username = data.username
    if data.secret:
        source.secret_enc = _seal(box, uri, data.secret)
    source.schema_map = schema
    source.cache_ttl_s = data.cache_ttl_s
    source.sync_interval_s = data.sync_interval_s
    source.active = data.active
    await db.flush()
    return source


_BOUND = "zt-uri\n"


def _seal(box: SecretBox, uri: str, secret: str) -> bytes:
    """The password is stored together with the address it was typed for."""
    return box.encrypt(f"{_BOUND}{uri}\n{secret}")


def decrypt_secret(box: SecretBox, source: DataSource) -> str | None:
    """The password, only for the address it was saved with. One saved before it was bound to an
    address (or whose address changed by any other path) is not sent anywhere: retype it."""
    if not source.secret_enc:
        return None
    plain = box.decrypt(source.secret_enc)
    if not plain.startswith(_BOUND):
        return None
    uri, _, secret = plain[len(_BOUND) :].partition("\n")
    return secret if uri == source.uri else None


def snapshot(source: DataSource) -> dict[str, Any]:
    """Audit snapshot: never the secret, only whether there is one."""
    return {
        "type": source.type,
        "name": source.name,
        "uri": source.uri,
        "username": source.username,
        "has_secret": source.secret_enc is not None,
        "schema_map": source.schema_map,
        "cache_ttl_s": source.cache_ttl_s,
        "sync_interval_s": source.sync_interval_s,
        "active": source.active,
    }


def record_outcome(source: DataSource, outcome: TestOutcome) -> None:
    source.last_checked_at = datetime.now(UTC)
    source.last_status = "ok" if outcome.ok else "unreachable"
    source.last_error = None if outcome.ok else (outcome.error or "sin detalle")[:300]


async def test_source(box: SecretBox, source: DataSource) -> TestOutcome:
    stype = registry.get(source.type)
    return await stype.test(source, decrypt_secret(box, source))


async def list_sources(db: AsyncSession, *, only_active: bool = False) -> list[DataSource]:
    stmt = select(DataSource).order_by(DataSource.name)
    if only_active:
        stmt = stmt.where(DataSource.active.is_(True))
    return list((await db.execute(stmt)).scalars())
