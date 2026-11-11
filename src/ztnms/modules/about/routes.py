"""Pages and API of the ``about`` module."""

from __future__ import annotations

import platform
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert

from ztnms.core import auth
from ztnms.core.migrations import migration_status
from ztnms.modules.about.models import AboutVersionSeen
from ztnms.web.app import render
from ztnms.web.deps import DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("about.view"))]


async def _record_version(db: DB, version: str) -> None:
    stmt = insert(AboutVersionSeen).values(version=version)
    stmt = stmt.on_conflict_do_update(
        index_elements=[AboutVersionSeen.version], set_={"last_seen_at": func.now()}
    )
    await db.execute(stmt)
    await db.commit()


async def _info(request: Request, db: DB) -> dict[str, Any]:
    state = get_state(request)
    await _record_version(db, state.version)
    status = await migration_status(state.engine, state.settings, state.modules)
    pg = (await db.execute(text("SHOW server_version"))).scalar_one()
    history = (
        await db.execute(select(AboutVersionSeen).order_by(AboutVersionSeen.first_seen_at))
    ).scalars()
    return {
        "version": state.version,
        "python": platform.python_version(),
        "postgresql": pg,
        "modules": [
            {"name": m.name, "version": m.version, "description": m.description}
            for m in state.modules.modules
        ],
        "migrations": {"up_to_date": status.up_to_date, "pending": list(status.pending)},
        "history": [
            {
                "version": h.version,
                "first_seen_at": h.first_seen_at.isoformat(),
                "last_seen_at": h.last_seen_at.isoformat(),
            }
            for h in history
        ],
    }


pages = APIRouter()
api = APIRouter()


@pages.get("/")
async def about_page(request: Request, db: DB, info: Reader) -> Response:
    return render(request, "about/index.html", info, about=await _info(request, db))


@api.get("/info")
async def about_api(request: Request, db: DB, _info_: Reader) -> dict[str, Any]:
    return await _info(request, db)
