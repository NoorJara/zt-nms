"""Compare an imported OSPF area with authoritative read-only transport answers."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import auth
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import DataSource
from ztnms.modules.datasources import transport
from ztnms.modules.datasources.client import SourceError
from ztnms.modules.topology.ospf import Comparison, compare
from ztnms.web.app import render
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Reader = Annotated[auth.SessionInfo, Depends(require_permission("topology.view"))]
pages = APIRouter()
api = APIRouter()
MAX_BODY = 256 * 1024
MAX_TRANSPORT_PAIRS = 8
TRANSPORT_S = 10.0


async def _sources(db: AsyncSession) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(DataSource.id, DataSource.name)
        .where(DataSource.type == "neo4j", DataSource.active.is_(True))
        .order_by(DataSource.name, DataSource.id)
    )
    return [{"id": row.id, "name": row.name} for row in rows]


async def _compare(request: Request, db: AsyncSession, selection: Comparison) -> dict[str, Any]:
    result = compare(selection)
    result["transport_source"] = None
    if selection.source_id is None:
        return result
    state = get_state(request)
    if "datasources" not in state.modules.names:
        raise HTTPException(409, "El módulo de Fuentes de datos está deshabilitado.")
    source = await db.get(DataSource, selection.source_id)
    if source is None or source.type != "neo4j" or not source.active:
        raise HTTPException(422, "Seleccione una fuente Neo4j activa.")
    result["transport_source"] = source.name
    box = SecretBox(state.settings.secret_key)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TRANSPORT_S
    results: dict[tuple[str, str], dict[str, Any]] = {}
    for route in result["routes"] + result["alternates"]:
        for edge in route:
            a, b = edge["local_site"], edge["remote_site"]
            if not a or not b:
                edge["transport"] = {"state": "unmapped", "data": None}
                continue
            if a == b:
                edge["transport"] = {"state": "same_site", "data": None}
                continue
            pair = (a, b)
            if pair not in results:
                remaining = deadline - loop.time()
                if len(results) >= MAX_TRANSPORT_PAIRS or remaining <= 0:
                    edge["transport"] = {"state": "budget", "data": None}
                    continue
                try:
                    async with asyncio.timeout(remaining):
                        answer = await transport.site_path(db, box, source, a, b)
                    results[pair] = asdict(answer)
                except TimeoutError:
                    await db.rollback()
                    results[pair] = {"state": "budget", "data": None}
                except (CryptoError, SourceError):
                    results[pair] = {"state": "unavailable", "data": None}
            edge["transport"] = results[pair]
    return result


def _validation_error(error: ValidationError) -> str:
    parts = error.errors(include_input=False, include_context=False, include_url=False)
    return " · ".join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in parts[:5])


@pages.get("/ospf")
async def page(request: Request, db: DB, info: Reader) -> Response:
    sources = await _sources(db) if "datasources" in get_state(request).modules.names else []
    return render(request, "topology/ospf.html", info, sources=sources, draft="")


@pages.post("/ospf", dependencies=[CSRF])
async def calculate(request: Request, db: DB, info: Reader) -> Response:
    data = await request.form()
    draft = data.get("snapshot_json")
    if not isinstance(draft, str) or len(draft.encode()) > MAX_BODY:
        raise HTTPException(413, "La comparación admite hasta 256 KiB.")
    sources = await _sources(db) if "datasources" in get_state(request).modules.names else []
    result = None
    error = None
    source = str(data.get("source_id", ""))
    try:
        document = json.loads(draft)
        if not isinstance(document, dict):
            raise ValueError
        document = {**document, "source_id": source or None}
        result = await _compare(request, db, Comparison.model_validate(document))
    except ValidationError as exc:
        error = _validation_error(exc)
    except ValueError:
        error = "La comparación requiere un objeto JSON válido."
    except HTTPException as exc:
        error = exc.detail
    return render(
        request, "topology/ospf.html", info, sources=sources, draft=draft,
        source=source, result=result, error=error,
    )  # fmt: skip


@api.post("/ospf", dependencies=[CSRF])
async def calculate_api(request: Request, db: DB, _info: Reader) -> dict[str, Any]:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "La comparación admite hasta 256 KiB.")
        content.extend(chunk)
    try:
        selection = Comparison.model_validate_json(content)
    except ValidationError as exc:
        raise HTTPException(422, _validation_error(exc)) from None
    return await _compare(request, db, selection)
