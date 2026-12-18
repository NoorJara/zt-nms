"""Change ``ZTNMS_SECRET_KEY``: re-encrypt every secret with a new key (``ztnms rotate-key``).

All or nothing, in the caller's transaction: one secret that the old key cannot read stops it, so a
database never ends up with secrets of two keys.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import AiBackendConfig, CliCredential, DataSource, SnmpCredential

# (old box, new box, token) -> token: how the module that owns the data sources re-seals one
Reseal = Callable[[SecretBox, SecretBox, bytes], bytes]


async def rotate(db: AsyncSession, old: SecretBox, new: SecretBox, reseal: Reseal) -> int:
    """Number of secrets re-encrypted. Raises :class:`CryptoError` and the caller rolls back."""
    await db.execute(
        text(
            "LOCK TABLE snmp_credential, cli_credential, ai_backend_config, data_source "
            "IN EXCLUSIVE MODE"
        )
    )
    done = 0
    models: tuple[type[Any], ...] = (SnmpCredential, CliCredential, AiBackendConfig, DataSource)
    for model in models:
        for row in (await db.execute(select(model).with_for_update())).scalars():
            token = row.secret_enc
            if token is None:
                continue
            if isinstance(row, DataSource):
                row.secret_enc = reseal(old, new, token)
            else:
                row.secret_enc = new.encrypt(old.decrypt(token))
            done += 1
    await db.flush()
    return done


__all__ = ["CryptoError", "rotate"]
