"""Data sources: create, edit, delete, test and status (M12, ADR-045). The secret is encrypted with
Fernet (``ZTNMS_SECRET_KEY``) and is never returned, logged or audited."""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import DataSource, DataSourceCache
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


class SourceGoneError(SourceFormError):
    """The source was deleted (by someone else) between loading the form and saving it."""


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


def _validated(
    data: SourceInput, keep_uri: str | None = None
) -> tuple[registry.SourceType, str, dict[str, Any]]:
    if not data.name or len(data.name) > NAME_MAX:
        raise SourceFormError(f"El nombre es obligatorio (máximo {NAME_MAX} caracteres).")
    try:
        stype = registry.get(data.type)
        # an address already stored stays as it is (so the source can still be renamed or turned
        # off); one that is changed or new must be acceptable
        # (not when a new password comes with it: it would be saved for an unusable address)
        same = keep_uri is not None and data.uri.strip() == keep_uri and not data.secret
        uri = data.uri.strip() if same else stype.validate_uri(data.uri)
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
    before: dict[str, Any] | None = None,
) -> DataSource:
    """``before`` (an empty dict) receives the audit snapshot of the row as it is when it is locked,
    which is the state this save really replaces, not the one the form was opened on."""
    if source is not None:
        # over what is stored now, one save at a time (the row lock lasts until commit); what is
        # kept or changed is judged against THIS state, not the one the form was opened on
        try:
            await db.refresh(source, with_for_update=True)
        except InvalidRequestError:  # the row is gone
            raise SourceGoneError("La fuente ya no existe: otra persona la borró.") from None
        if before is not None:
            before.update(snapshot(source))
    _stype, uri, schema = _validated(data, source.uri if source is not None else None)
    clash = (
        await db.execute(select(DataSource.id).where(DataSource.name == data.name))
    ).scalar_one_or_none()
    if clash is not None and (source is None or clash != source.id):
        raise SourceFormError("Ya existe una fuente con ese nombre.")
    if source is None:
        source = DataSource(type=data.type)
        db.add(source)
    else:
        if source.secret_enc is not None and not data.secret and source.uri != uri:
            # "Probar conexión" and the automatic sync would send it to the new address
            raise SourceFormError("Cambió el servidor: vuelva a escribir la contraseña.")
    moved = source.id is not None and source.uri != uri
    account_changed = source.id is not None and (
        bool(data.secret) or (data.username or None) != (source.username or None)
    )
    schema_changed = source.id is not None and schema != source.schema_map
    if moved or account_changed or schema_changed:
        source.generation = (source.generation or 0) + 1  # older answers are no longer accepted
        # what the old address, the old account or the old schema map answered must not pass for
        # what the new ones would (A7-02): the next read asks the source again
        await db.execute(delete(DataSourceCache).where(DataSourceCache.source_id == source.id))
    if moved or account_changed:
        source.last_status = "never"
        source.last_error = None
        source.last_checked_at = None
        source.last_sync_at = None
        source.last_sync_summary = {}
    source.name = data.name
    source.uri = uri
    source.username = data.username
    if data.secret:
        source.secret_enc = _seal(box, uri, data.secret)
    source.schema_map = schema
    source.cache_ttl_s = data.cache_ttl_s
    source.sync_interval_s = data.sync_interval_s
    source.active = data.active
    try:
        await db.flush()
    except IntegrityError:  # another save took the name between the check and now
        raise SourceFormError("Ya existe una fuente con ese nombre.") from None
    return source


_BOUND = "zt-bound-v2:"


def _seal(box: SecretBox, uri: str, secret: str) -> bytes:
    """The password is stored with the address it was typed for and a keyed tag over both: an
    older password, whatever characters it holds, cannot pass for a bound one."""
    body = {"u": uri, "s": secret, "t": box.tag("datasource", uri, secret)}
    return box.encrypt(_BOUND + json.dumps(body))


def _unseal(box: SecretBox, source: DataSource) -> tuple[str | None, str | None]:
    """(address, password) of a bound secret; (None, None) for one that is older, tampered, damaged
    or written with another key: none of them is ever sent, and none of them is an error."""
    if not source.secret_enc:
        return None, None
    try:
        plain = box.decrypt(source.secret_enc)
        if not plain.startswith(_BOUND):
            return None, None
        body = json.loads(plain[len(_BOUND) :])
        uri, secret, tag = body["u"], body["s"], body["t"]
        if not all(isinstance(x, str) for x in (uri, secret, tag)):
            return None, None
        expected = box.tag("datasource", uri, secret)
        if not hmac.compare_digest(tag.encode("ascii"), expected.encode("ascii")):
            return None, None
    except (CryptoError, ValueError, KeyError, TypeError):  # ValueError: JSON and encodings
        return None, None
    return uri, secret


def reseal(old: SecretBox, new: SecretBox, token: bytes) -> bytes:
    """The stored secret under another key: a bound one gets its tag remade, an unbound or
    tampered one stays as unusable as it was."""
    plain = old.decrypt(token)
    if plain.startswith(_BOUND):
        try:
            body = json.loads(plain[len(_BOUND) :])
            uri, secret, tag = body["u"], body["s"], body["t"]
            expected = old.tag("datasource", uri, secret)
            if hmac.compare_digest(tag.encode("ascii"), expected.encode("ascii")):
                return _seal(new, uri, secret)
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
    return new.encrypt(plain)


def secret_is_bound(box: SecretBox, source: DataSource) -> bool:
    """True when the stored password is usable for the source's current address."""
    return _unseal(box, source)[0] == source.uri


def decrypt_secret(box: SecretBox, source: DataSource) -> str | None:
    """The password, only for the address it was saved with. One saved before it was bound to an
    address (or whose address changed by any other path) is not sent anywhere: retype it."""
    uri, secret = _unseal(box, source)
    return secret if uri is not None and uri == source.uri else None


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
