"""Keeps what allows a password to be sent from changing while it is being written (ADR-111).

The rows that grant it are locked FOR SHARE, checked, and held only for the write: a change that
committed before is seen, and one that comes after waits until the password has left. A new row has
nothing to lock, so writers of credential lists and of the default settings also pass through
``cli_send_gate`` (migration 0049), which is held in SHARE here. The locks are
taken with NOWAIT, so this side never waits holding anything and cannot be part of a deadlock."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

import structlog
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.models import (
    CliCredential,
    CliCredentialLink,
    ConsoleServer,
    Node,
    NodeCliConsent,
    Site,
    SshHostKey,
)
from ztnms.modules.cli.errors import CliWithdrawnError

log = structlog.get_logger()

WITHDRAWN = (
    "La autorización o la configuración cambió mientras la conexión esperaba: no se envió la "
    "contraseña."
)
UNCHECKED = "No se pudo comprobar que el envío sigue autorizado: no se envió la contraseña."
ATTEMPTS, PAUSE_S = 10, 0.2  # a row being written right now: try again, holding nothing


async def _lock(
    db: AsyncSession,
    node_id: int,
    credential_ids: Sequence[int],
    consent_kind: str | None,
    server_id: int | None,
    ssh_port: int | None,
) -> None:
    share = {"read": True, "nowait": True}
    await db.execute(text("LOCK TABLE cli_send_gate IN SHARE MODE NOWAIT"))
    node = await db.get(Node, node_id, with_for_update=share)
    if node is not None:  # the method and port it may inherit
        await db.get(Site, node.site_id, with_for_update=share)
    if server_id is not None:
        await db.get(ConsoleServer, server_id, with_for_update=share)
    for cred_id in sorted(set(credential_ids)):
        await db.get(CliCredential, cred_id, with_for_update=share)
    await db.execute(
        select(CliCredentialLink.id)
        .where(CliCredentialLink.credential_id.in_(list(credential_ids)))
        .with_for_update(read=True, nowait=True)
    )
    if ssh_port is not None:
        await db.execute(
            select(SshHostKey.id)
            .where(
                SshHostKey.node_id == node_id,
                SshHostKey.port == ssh_port,
                SshHostKey.state == "trusted",
            )
            .with_for_update(read=True, nowait=True)
        )
    if consent_kind is not None:
        await db.execute(
            select(NodeCliConsent.rev)
            .where(NodeCliConsent.node_id == node_id, NodeCliConsent.kind == consent_kind)
            .with_for_update(read=True, nowait=True)
        )


def _row_busy(exc: Exception) -> bool:
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == "55P03"


@contextlib.asynccontextmanager
async def holding(
    factory: async_sessionmaker[AsyncSession],
    check: Callable[[AsyncSession], Awaitable[None]],
    *,
    node_id: int,
    credential_ids: Sequence[int],
    consent_kind: str | None = None,
    server_id: int | None = None,
    ssh_port: int | None = None,
) -> AsyncIterator[None]:
    """Lock, ``check`` (raises ``CliWithdrawnError``), and keep the locks while the body writes."""
    for attempt in range(1, ATTEMPTS + 1):
        db = factory()
        try:
            async with asyncio.timeout(10):
                await _lock(db, node_id, credential_ids, consent_kind, server_id, ssh_port)
                await check(db)
            break
        except CliWithdrawnError:
            await db.close()
            raise
        except Exception as exc:  # when in doubt, the password stays here
            await db.close()
            if _row_busy(exc) and attempt < ATTEMPTS:
                await asyncio.sleep(PAUSE_S)
                continue
            log.warning("cli_recheck_failed", node_id=node_id, error=type(exc).__name__)
            raise CliWithdrawnError(UNCHECKED) from None
        except BaseException:
            await db.close()
            raise
    try:
        yield
    finally:
        await asyncio.shield(db.close())  # ends the transaction: the locks go
