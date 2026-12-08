"""What each module reports about itself (M9 extension, ADR-108).

A module declares ``selfcheck`` in its manifest: dependencies, last success and last failure from
what it already records, a cheap smoke test, and its known limits. Outside connections happen only
when ``live`` is true (an explicit request of an operator), never carry a device login, and are
bounded in number and time."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Settings
from ztnms.core.logging import get_logger

log = get_logger(__name__)

OK, FAIL, UNKNOWN, OFF = "ok", "fail", "unknown", "off"
LABELS = {OK: "Funciona", FAIL: "Con fallas", UNKNOWN: "Sin evidencia", OFF: "Sin configurar"}
SAMPLE = 3  # devices asked by a live check
MODULE_TIMEOUT_S = 20.0


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: str
    detail: str = ""


@dataclass(slots=True)
class Report:
    smoke: Check
    dependencies: list[Check] = field(default_factory=list)
    last_ok: datetime | None = None
    last_failure: datetime | None = None
    failure: str = ""
    activity: str = ""  # what ``last_ok`` / ``last_failure`` refer to
    limits: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Context:
    db: AsyncSession
    settings: Settings
    live: bool


SelfCheck = Callable[[Context], Awaitable[Report]]


def status_of(report: Report) -> str:
    """Failure of any part wins; an unconfigured dependency is not a failure."""
    states = [report.smoke.status, *(d.status for d in report.dependencies)]
    if FAIL in states:
        return FAIL
    if report.smoke.status == OK:
        return OK
    return report.smoke.status


def not_asked(name: str) -> Check:
    return Check(name, UNKNOWN, "no probado ahora")


async def tcp(name: str, host: str, port: int, wait_s: float = 3.0) -> Check:
    """Only the TCP handshake: nothing is sent and no credential is used."""
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), wait_s)
    except (OSError, TimeoutError):
        return Check(name, FAIL, f"el puerto {port} no acepta conexiones")
    writer.close()
    return Check(name, OK, f"el puerto {port} acepta conexiones (sin iniciar sesión)")


def as_dict(name: str, report: Report) -> dict[str, Any]:
    status = status_of(report)
    return {
        "module": name,
        "status": status,
        "label": LABELS[status],
        "smoke": asdict(report.smoke),
        "dependencies": [asdict(d) for d in report.dependencies],
        "activity": report.activity,
        "last_ok": report.last_ok.isoformat() if report.last_ok else None,
        "last_failure": report.last_failure.isoformat() if report.last_failure else None,
        "failure": report.failure[:200],
        "limits": list(report.limits),
    }


async def run_all(
    modules: Any, factory: Any, settings: Settings, *, live: bool
) -> list[dict[str, Any]]:
    """Every active module, each with its own session: one failing never hides the others."""
    out = []
    for module in modules.modules:
        if module.selfcheck is None:
            report = Report(Check("autodiagnóstico", UNKNOWN, "el módulo no declara ninguno"))
        else:
            try:
                async with factory() as db:
                    ctx = Context(db, settings, live)
                    report = await asyncio.wait_for(module.selfcheck(ctx), MODULE_TIMEOUT_S)
                    await db.rollback()  # a self-check only reads
            except Exception as exc:
                log.warning("selfcheck_failed", module=module.name, error=type(exc).__name__)
                report = Report(
                    Check("autodiagnóstico", FAIL, f"no terminó ({type(exc).__name__})")
                )
        out.append(as_dict(module.name, report))
    return out
