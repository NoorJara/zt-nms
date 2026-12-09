"""Which model backend the assistant uses, chosen from the web (M15, ADR-081 addendum).

One backend at a time. A saved row replaces the ``ZTNMS_AI_*`` variables (without a row they keep
working as before). The API key of an external service is Fernet-encrypted like the SNMP and CLI
credentials and is never rendered, logged or audited. A backend that fails never stops the
assistant: the agent answers with rules and says why (``agent.ask_agent``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import AiBackendConfig
from ztnms.modules.ai import inference
from ztnms.modules.ai.inference import (
    ANTHROPIC_URL,
    AnthropicBackend,
    Backend,
    OllamaBackend,
    valid_external_url,
    valid_ollama_url,
)

log = get_logger("ztnms.ai")

NONE, OLLAMA, ANTHROPIC = "none", "ollama", "anthropic"
CHOICES = {
    NONE: "Sin modelo (solo reglas)",
    OLLAMA: "Ollama (servidor propio)",
    ANTHROPIC: "API de Anthropic (Claude, servicio externo)",
}
_MODEL = re.compile(r"^[A-Za-z0-9._:/-]{1,100}$")
_KEY = re.compile(r"^[\x21-\x7e]{8,300}$")  # printable ASCII, no spaces or control characters


class BackendFormError(ValueError):
    """The submitted configuration is not acceptable (the message is shown to the admin)."""


@dataclass(frozen=True, slots=True)
class BackendInput:
    backend: str
    base_url: str
    model: str
    api_key: str
    ack_external: bool


def parse_form(form: Any) -> BackendInput:
    def field(name: str, limit: int) -> str:
        return str(form.get(name) or "").strip()[:limit]

    backend = field("backend", 16)
    if backend not in CHOICES:
        raise BackendFormError("Elija un motor de la lista.")
    return BackendInput(
        backend,
        field("base_url", 300),
        field("model", 100),
        str(form.get("api_key") or "").strip()[:400],
        form.get("ack_external") == "on",
    )


def validate(data: BackendInput, row: AiBackendConfig | None) -> tuple[str, str]:
    """(base_url, model) normalised; raises BackendFormError. Nothing is sent anywhere here:
    the key is only checked for shape, and a live check is the separate «Probar» action."""
    if data.backend == NONE:
        return "", ""
    if not _MODEL.match(data.model):
        raise BackendFormError("Indique el modelo (letras, números y . _ : / -).")
    if data.backend == OLLAMA:
        base = valid_ollama_url(data.base_url)
        if base is None:
            raise BackendFormError("La URL de Ollama debe ser http(s)://host:puerto, sin ruta.")
        return base, data.model
    base = valid_external_url(data.base_url or ANTHROPIC_URL)
    if base is None:
        raise BackendFormError("La URL del servicio externo debe ser https://host, sin ruta.")
    if not data.ack_external:
        raise BackendFormError(
            "Confirme que entiende que las evidencias consultadas se enviarán al servicio externo."
        )
    if data.api_key:
        if not _KEY.match(data.api_key):
            raise BackendFormError("La credencial tiene un formato inválido (8-300 caracteres).")
    elif row is None or row.secret_enc is None or row.backend != ANTHROPIC:
        raise BackendFormError("Falta la credencial de la API.")
    elif (valid_external_url(row.base_url) or row.base_url) != base:
        # a stored key is never re-sent to a different destination (spelling does not matter)
        raise BackendFormError("Cambió el servidor: vuelva a escribir la credencial.")
    return base, data.model


async def load(db: AsyncSession) -> AiBackendConfig | None:
    return await db.get(AiBackendConfig, 1)


async def save(
    db: AsyncSession, box: SecretBox | None, data: BackendInput, actor: str
) -> AiBackendConfig:
    # one save at a time, over what is stored now: two admins saving together must not leave one's
    # key next to the other's destination (released at commit or rollback)
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("zt-ai-backend"))))
    row = await db.get(AiBackendConfig, 1, populate_existing=True)
    base, model = validate(data, row)
    if data.backend == ANTHROPIC and data.api_key and box is None:
        raise BackendFormError("No se puede cifrar la credencial: falta ZTNMS_SECRET_KEY.")
    if row is None:
        row = AiBackendConfig(id=1)
        db.add(row)
    was_external = row.backend == ANTHROPIC
    row.backend, row.base_url, row.model = data.backend, base, model
    if data.backend != ANTHROPIC:
        row.secret_enc = None  # a key that is no longer used is not kept
        row.external_ack_by = row.external_ack_at = None
    else:
        if data.api_key and box is not None:
            row.secret_enc = box.encrypt(data.api_key)
        if not was_external or data.api_key:
            row.external_ack_by, row.external_ack_at = actor, datetime.now(UTC)
    row.updated_by = actor
    row.last_test_ok = row.last_test_at = row.last_test_error = None
    await db.flush()
    return row


def snapshot(row: AiBackendConfig | None) -> dict[str, Any]:
    """Audit snapshot: never the key, only whether there is one."""
    if row is None:
        return {"backend": "env"}
    return {
        "backend": row.backend,
        "base_url": row.base_url,
        "model": row.model,
        "has_secret": row.secret_enc is not None,
        "external_ack_by": row.external_ack_by,
    }


def build(row: AiBackendConfig, settings: Settings | None, box: SecretBox | None) -> Backend | None:
    """The backend of a saved row, or None when it is off or no longer usable."""
    timeout = settings.ai_timeout_s if settings else 120.0
    if row.backend == OLLAMA:
        base = valid_ollama_url(row.base_url)
        if base is None or not row.model:
            return None
        return OllamaBackend(
            base,
            row.model,
            timeout_s=timeout,
            num_thread=settings.ai_num_thread if settings else 0,
        )
    if row.backend == ANTHROPIC and row.secret_enc is not None and box is not None:
        base = valid_external_url(row.base_url)
        if base is None or not row.model:
            return None
        try:
            key = box.decrypt(row.secret_enc)
        except CryptoError:
            log.warning("ai_backend_key_undecryptable")
            return None
        return AnthropicBackend(base, row.model, key, timeout_s=timeout)
    return None


def _box(settings: Settings | None) -> SecretBox | None:
    try:
        return SecretBox(settings.secret_key) if settings else None
    except CryptoError:
        return None


async def resolve(db: AsyncSession, settings: Settings | None) -> Backend | None:
    """The backend to use now: the saved choice, else the environment's, else None (rules)."""
    row = await load(db)
    if row is None:
        return inference.backend_from(settings)
    return build(row, settings, _box(settings))


def _tested(row: AiBackendConfig) -> tuple[str, str, str, bytes | None]:
    return row.backend, row.base_url, row.model, row.secret_enc


async def _record_if_unchanged(
    db: AsyncSession, tested: tuple[str, str, str, bytes | None], ok: bool, error: str | None
) -> bool:
    """The check takes a while: another admin may have saved a different engine meanwhile."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("zt-ai-backend"))))
    row = await db.get(AiBackendConfig, 1, populate_existing=True)
    if row is None or _tested(row) != tested:
        return False
    await record_test(db, row, ok, error)
    return True


async def record_test(db: AsyncSession, row: AiBackendConfig, ok: bool, error: str | None) -> None:
    row.last_test_ok = ok
    row.last_test_at = datetime.now(UTC)
    row.last_test_error = None if ok else (error or "sin detalle")[:300]
    await db.flush()


async def test(db: AsyncSession, settings: Settings | None) -> tuple[bool, str]:
    """One live check of the saved backend (never raises)."""
    row = await load(db)
    backend = build(row, settings, _box(settings)) if row else None
    if row is None or backend is None:
        return False, "No hay un motor con modelo configurado."
    tested = _tested(row)
    changed = (False, "La configuración cambió durante la prueba: pruebe de nuevo.")
    if await backend.available():
        if not await _record_if_unchanged(db, tested, True, None):
            return changed
        return True, "El servidor responde y tiene el modelo configurado."
    reason = (
        "no responde, rechaza la credencial o no tiene ese modelo"
        if row.backend == ANTHROPIC
        else "no responde o no tiene ese modelo"
    )
    if not await _record_if_unchanged(db, tested, False, reason):
        return changed
    return False, f"El servidor {reason}."
