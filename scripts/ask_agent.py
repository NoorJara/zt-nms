"""Ask the assistant's agent one question against the configured database (read-only).

usage: ask_agent.py "<question>" [node_id]
The model comes from ZTNMS_AI_ENABLED, ZTNMS_AI_BACKEND, ZTNMS_AI_OLLAMA_URL and ZTNMS_AI_MODEL.
It runs as a VIEWER with the tools every module offers; nothing is written."""

import asyncio
import sys

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.roles import UserRole
from ztnms.modules.ai import agent, inference, tools
from ztnms.web.state import CORE_PERMISSIONS


async def main(question: str, node_id: int | None) -> None:
    settings = Settings()
    backend = inference.backend_from(settings)
    if backend is None:
        sys.exit(
            "Set ZTNMS_AI_ENABLED=true, _BACKEND=ollama, _OLLAMA_URL and _MODEL (ZTNMS_AI_ prefix)."
        )
    permissions = {
        **CORE_PERMISSIONS,
        "alerting.view": UserRole.VIEWER,
        "topology.view": UserRole.VIEWER,
        "datasources.view": UserRole.VIEWER,
        "ai.view": UserRole.VIEWER,
    }
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ctx = tools.Ctx(
                db, UserRole.VIEWER, permissions,
                frozenset({"alerting", "topology", "datasources", "ai", "discovery"}), settings,
            )  # fmt: skip
            report, _ = await agent.ask_agent(ctx, backend, question, node_id=node_id)
            await db.rollback()
    finally:
        await engine.dispose()
    print(f"Proveedor: {report.provider} · herramientas: {report.tools} · {report.confidence}")
    print(f"Resumen: {report.summary}")
    for c in report.claims:
        print(f"  - [{c.kind}/{c.confidence}] {c.text}  ← {', '.join(c.refs)}")
    for e in report.evidence:
        print(f"  {e.id} ({e.tool}, {e.kind}, {e.age_s}s, {e.source}): {e.text[:150]}")
    for m in report.missing:
        print(f"  FALTA: {m}")
    for r in report.rejected:
        print(f"  DESCARTADA: {r}")


asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else None))
