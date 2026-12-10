"""Pool of named CLI credential sets and where they are used (ADR-034).

A credential set is ONE row (``cli_credential``): changing its password there updates every node
that uses it. A node, a site or the default points to an ordered list of sets (first = preferred,
the rest are fallbacks tried only when authentication fails).
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CliCredential, CliCredentialLink, Node, Site

MAX_CHAIN = 5
SCOPES = ("node", "site", "default")


class CliCredentialsError(Exception):
    """A pool problem whose message is shown to the operator."""


async def chain(db: AsyncSession, scope: str, scope_id: int = 0) -> list[int]:
    """Credential ids of a scope, in order of use."""
    rows = await db.execute(
        select(CliCredentialLink.credential_id)
        .where(CliCredentialLink.scope == scope, CliCredentialLink.scope_id == scope_id)
        .order_by(CliCredentialLink.position, CliCredentialLink.id)
    )
    return [r for (r,) in rows.all()]


async def set_chain(
    db: AsyncSession, scope: str, scope_id: int, credential_ids: Sequence[int | None]
) -> list[int]:
    """Replace the ordered list of a scope. Blanks and repeats are dropped; unknown ids fail."""
    if scope not in SCOPES:
        raise CliCredentialsError(f"Ámbito inválido: {scope!r}")
    ordered: list[int] = []
    for cid in credential_ids:
        if cid is not None and cid not in ordered:
            ordered.append(int(cid))
    if len(ordered) > MAX_CHAIN:
        raise CliCredentialsError(f"Máximo {MAX_CHAIN} credenciales por ámbito.")
    for cid in ordered:
        if await db.get(CliCredential, cid) is None:
            raise CliCredentialsError("Una de las credenciales elegidas no existe.")
    if ordered == await chain(db, scope, scope_id):
        return ordered
    await db.execute(
        delete(CliCredentialLink).where(
            CliCredentialLink.scope == scope, CliCredentialLink.scope_id == scope_id
        )
    )
    for pos, cid in enumerate(ordered):
        db.add(CliCredentialLink(scope=scope, scope_id=scope_id, credential_id=cid, position=pos))
    await db.flush()
    return ordered


async def effective_chain(
    db: AsyncSession, node_id: int, site_id: int | None
) -> tuple[list[CliCredential], str]:
    """Node's own list, else its site's, else the default list. Returns (credentials, source)."""
    for scope, scope_id in (("node", node_id), ("site", site_id or -1), ("default", 0)):
        ids = await chain(db, scope, scope_id)
        if ids:
            creds = [c for i in ids if (c := await db.get(CliCredential, i)) is not None]
            if creds:
                return creds, scope
    return [], "none"


async def purge_orphans(db: AsyncSession) -> int:
    """Drop links of nodes/sites that no longer exist (the link has no foreign key to them)."""
    res = await db.execute(
        delete(CliCredentialLink).where(
            or_(
                and_(
                    CliCredentialLink.scope == "node",
                    CliCredentialLink.scope_id.not_in(select(Node.id)),
                ),
                and_(
                    CliCredentialLink.scope == "site",
                    CliCredentialLink.scope_id.not_in(select(Site.id)),
                ),
            )
        )
    )
    return int(getattr(res, "rowcount", 0) or 0)


async def usage(db: AsyncSession, credential_id: int) -> dict[str, int]:
    await purge_orphans(db)
    rows = dict(
        (
            await db.execute(
                select(CliCredentialLink.scope, func.count())
                .where(CliCredentialLink.credential_id == credential_id)
                .group_by(CliCredentialLink.scope)
            )
        ).all()
    )
    return {s: int(rows.get(s, 0)) for s in SCOPES}
