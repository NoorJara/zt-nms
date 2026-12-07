"""Who may act on an import batch: its creator, or an administrator.

Shared by the load pages (``routes``), the review screens (``batch_routes``) and the policy
screen (scope «lote»), so a batch somebody else prepared cannot be reviewed, activated, closed or
bound to a policy by another operator."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from ztnms.core import auth
from ztnms.core.models import NodeCandidate
from ztnms.core.roles import UserRole


def own(info: auth.SessionInfo, created_by: int | None) -> None:
    """A load being prepared belongs to who made it (an administrator may also act on it)."""
    if (
        created_by is not None
        and created_by != info.user.id
        and not (UserRole(info.user.role).at_least(UserRole.ADMIN))
    ):
        raise HTTPException(403, "Esta carga la preparó otro usuario.")


async def own_batch(db: Any, info: auth.SessionInfo, batch: str) -> None:
    owner = (
        await db.execute(
            select(NodeCandidate.created_by).where(NodeCandidate.batch == batch).limit(1)
        )
    ).scalar_one_or_none()
    own(info, owner)
