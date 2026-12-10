"""One configuration change over MANY nodes at a time (ADR-111).

Changing the defaults, a site, a selection of nodes or deleting them rewrites, for each node
affected, the revision of its CLI authorizations. Two such changes walking the same rows in
different orders deadlock, so they queue here instead.

Take it FIRST, before locking any row: a transaction that waits here holding a node could be the one
the owner of the queue needs. Released at the end of the transaction."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def serialize(db: AsyncSession) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('ztnms.bulk_config'))"))
