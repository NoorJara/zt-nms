# ruff: noqa: E501
"""The diagnosis of one node, run by the worker for an alarm and inline by the chat (ADR-095).

ONE executor decides the way: ICMP and SNMP of the usual management, then SSH or Telnet on the
management IP (whichever the node is configured for), and only when none of those yields the checks,
the node's SAFE console line. Every attempt is recorded apart with its own outcome:

``ok`` · ``timeout`` · ``auth_rejected`` · ``no_console`` · ``identity_mismatch`` ·
``hostkey_unverified`` · ``unreachable`` · ``not_configured`` · ``refused`` · ``unavailable`` · ``error``

What is sent is only the profile's ``live`` keys (read-only, closed list); a SAFE line is opened only
after the usual way failed, and its identity is proven first (host key + the prompt carrying the node's
name). The result says what was established and, when it is not enough, that the state is unknown.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import diagnosis as store
from ztnms.core import inventory as inv
from ztnms.core.audit import Actor, record
from ztnms.core.cli_spec import CliRefusedError, CliSpec, ValueSpec
from ztnms.core.config import Settings
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import CatalogItem, ConsoleServer, MonitoredItem, Node
from ztnms.modules.cli import console, icmp, service
from ztnms.modules.cli.access import CliNotConfiguredError, resolve_accesses
from ztnms.modules.snmp.client import ErrorKind, SnmpClient, SnmpError

log = structlog.get_logger()
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
ACCESS = {
    ErrorKind.UNKNOWN_USER, ErrorKind.AUTH_FAILURE, ErrorKind.DECRYPTION,
    ErrorKind.SECURITY_LEVEL, ErrorKind.NO_ACCESS,
}  # fmt: skip
OUTCOMES = (
    "ok", "timeout", "auth_rejected", "no_console", "identity_mismatch", "hostkey_unverified",
    "unreachable", "not_configured", "refused", "unavailable", "error", "busy",
)  # fmt: skip
ROUTE_LABELS = {
    "icmp": "ICMP", "snmp": "SNMP", "ssh": "SSH en la IP de gestión",
    "telnet": "Telnet en la IP de gestión", "safe": "consola SAFE",
}  # fmt: skip
FULL_KEYS = ("uptime", "mgmt_interface")


@dataclass(slots=True)
class Attempt:
    route: str
    outcome: str
    detail: str
    at: datetime
    seconds: float = 0.0
    via: str = ""
    # a line that answered as another device: what was expected, what showed, where and when
    identity: dict[str, Any] | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "route": self.route, "outcome": self.outcome, "detail": self.detail,
            "at": self.at.isoformat(), "seconds": round(self.seconds, 2), "via": self.via,
            **({"identity": self.identity} if self.identity else {}),
        }  # fmt: skip


@dataclass(slots=True)
class Result:
    attempts: list[Attempt] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)
    reached_by: str | None = None
    via: str = ""
    node_state: str = "unknown"
    conclusion: str = ""


Icmp = Callable[[str, float], Awaitable[icmp.Echo]]


def _uptime_text(ticks: int) -> str:
    seconds = ticks // 100
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    return f"{days} d {hours} h {rest // 60} min"


def classify_text(error: str) -> str:
    low = error.lower()
    if "autenticaci" in low or ("rechaz" in low and "credencial" in low):
        return "auth_rejected"
    if "no answer" in low or "timeout" in low or "timed out" in low or "sin respuesta" in low:
        return "timeout"
    if any(
        w in low
        for w in (
            "errno 111",
            "refused",
            "errno 113",
            "unreachable",
            "oserror",
            "connectionerror",
            "connectionreset",
        )
    ):
        return "unreachable"
    return "error"


def _find_key(spec: CliSpec | None, metric: str) -> str | None:
    if spec is None:
        return None
    return next(
        (
            k for k, i in spec.allowed.items()
            if i.value is not None and i.value.metric == metric and "live" in i.resolved_uses
        ),
        None,
    )  # fmt: skip


def _read(spec: CliSpec, key: str, output: str, node: Node) -> dict[str, Any] | None:
    value: ValueSpec | None = spec.allowed[key].value
    if value is None:
        return None
    if value.kind == "row":
        found = value.extract_row(output, str(node.mgmt_ip))
        return (
            None
            if found is None
            else {"ifname": found[0], "state": found[1], "ip": str(node.mgmt_ip)}
        )
    if value.kind == "text":
        text = value.extract_text(output)
        return None if text is None else {"text": text}
    number = value.extract(output)
    return None if number is None else {"value": number, "unit": value.unit}


async def _icmp_attempt(node: Node, probe: Icmp) -> Attempt:
    started, t0 = datetime.now(UTC), time.monotonic()
    echo = await probe(str(node.mgmt_ip), 2.0)
    if echo.outcome == "ok":
        return Attempt("icmp", "ok", f"respondió en {echo.ms:g} ms", started, time.monotonic() - t0)
    if echo.outcome == "unavailable":
        return Attempt("icmp", "unavailable", echo.detail or "sondeo ICMP no disponible", started)
    return Attempt(
        "icmp", "timeout", "sin respuesta al ping en 2 s", started, time.monotonic() - t0
    )


async def _snmp_attempt(
    db: AsyncSession, settings: Settings, node: Node, goal: str, spec: CliSpec | None
) -> tuple[Attempt, dict[str, Any]]:
    started, t0 = datetime.now(UTC), time.monotonic()
    try:
        eff = await inv.effective_profile(
            db, SecretBox(settings.secret_key), node_cred_id=node.snmp_credential_id,
            site_id=node.site_id, role=node.role,
        )  # fmt: skip
    except CryptoError:
        eff = None
    if eff is None:
        return Attempt(
            "snmp", "not_configured", "el nodo no tiene credencial SNMP aplicable", started
        ), {}
    oid, label = SYS_UPTIME, "sysUpTime"
    item = None
    if goal == "cpu":
        item = (
            await db.execute(
                select(CatalogItem).where(
                    CatalogItem.node_id == node.id, CatalogItem.metric_key == "cpu.usage",
                    CatalogItem.gone_at.is_(None),
                ).order_by(CatalogItem.id).limit(1)
            )
        ).scalar_one_or_none()  # fmt: skip
        if item is None:
            return Attempt(
                "snmp", "not_configured", "el catálogo del nodo no tiene un ítem de CPU", started
            ), {}
        oid, label = item.oid, "CPU (ítem del catálogo)"
    try:
        async with SnmpClient(str(node.mgmt_ip), eff.profile, timeout=2.0, retries=0) as client:
            got = await client.get([oid])
    except SnmpError as exc:
        outcome = (
            "auth_rejected"
            if exc.kind in ACCESS
            else ("timeout" if exc.kind == ErrorKind.TIMEOUT else "error")
        )
        words = {
            "auth_rejected": "acceso SNMP rechazado",
            "timeout": "sin respuesta SNMP en 2 s",
            "error": f"consulta SNMP fallida ({exc.kind.value})",
        }[outcome]
        return Attempt("snmp", outcome, words, started, time.monotonic() - t0), {}
    except (TimeoutError, OSError):
        return Attempt(
            "snmp", "timeout", "sin respuesta SNMP en 2 s", started, time.monotonic() - t0
        ), {}
    raw = next(iter(got.values()), None)
    try:
        number = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        number = None
    if number is None:
        return Attempt(
            "snmp",
            "error",
            f"{label}: el equipo no devolvió un valor",
            started,
            time.monotonic() - t0,
        ), {}
    data: dict[str, Any] = (
        {"value": number, "unit": (item.unit if item else None) or "%"}
        if goal == "cpu"
        else {"uptime": {"text": _uptime_text(int(number))}}
    )
    return Attempt(
        "snmp", "ok", f"respondió ({label})", started, time.monotonic() - t0, "SNMP"
    ), data


async def _audit_refusal(
    db: AsyncSession, node: Node, actor: Actor | None, action: str, why: str
) -> None:
    """An attempt stopped before any connection leaves its trace too, with who asked."""
    await record(
        db, actor or Actor(None, "sistema"), action, object_type="node", object_id=node.id,
        summary=f"{node.mgmt_ip}: {why}"[:200],
    )  # fmt: skip


async def _mgmt_cli_attempt(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec | None,
    keys: list[str],
    actor: Actor | None,
) -> tuple[Attempt, dict[str, str], str]:
    started, t0 = datetime.now(UTC), time.monotonic()
    method = node.cli_method
    route = method if method in ("ssh", "telnet") else "ssh"
    if method == "none":
        return (
            Attempt(route, "not_configured", "el acceso CLI del nodo está deshabilitado", started),
            {},
            route,
        )
    if spec is None or not keys:
        return (
            Attempt(
                route, "refused", "el perfil del nodo no tiene lecturas de diagnóstico", started
            ),
            {},
            route,
        )
    try:
        results = await service.run_commands(
            db, settings, node, spec, keys, use="live", actor=actor
        )
    except CliNotConfiguredError as exc:
        await _audit_refusal(db, node, actor, "cli.refused", str(exc))
        return Attempt(route, "not_configured", str(exc)[:160], started), {}, route
    except CliRefusedError as exc:
        await _audit_refusal(db, node, actor, "cli.refused", str(exc))
        return Attempt(route, "refused", str(exc)[:160], started), {}, route
    with contextlib.suppress(Exception):  # the route label only
        route = (await resolve_accesses(db, SecretBox(settings.secret_key), node))[0].method
    seconds = time.monotonic() - t0
    failed = next((r for r in results if not r.ok), None)
    if failed is not None:
        if failed.kind.startswith("hostkey_"):
            return (
                Attempt(
                    route,
                    "hostkey_unverified",
                    "la identidad SSH del equipo no está verificada; no se enviaron credenciales",
                    started,
                    seconds,
                ),
                {},
                route,
            )
        return (
            Attempt(
                route,
                classify_text(failed.error),
                failed.error[:160] or "sin detalle",
                started,
                seconds,
            ),
            {},
            route,
        )
    return (
        Attempt(
            route, "ok", "sesión abierta y lectura hecha", started, seconds, ROUTE_LABELS[route]
        ),
        {r.key: r.output for r in results},
        route,
    )


async def _safe_attempt(
    db: AsyncSession,
    settings: Settings,
    node: Node,
    spec: CliSpec | None,
    keys: list[str],
    actor: Actor | None,
) -> tuple[Attempt, dict[str, str]]:
    started, t0 = datetime.now(UTC), time.monotonic()
    if node.console_server_id is None or node.console_port is None:
        return Attempt(
            "safe", "no_console", "el nodo no tiene una línea de consola SAFE asignada", started
        ), {}
    if spec is None or not keys:
        return Attempt(
            "safe", "refused", "el perfil del nodo no tiene lecturas de diagnóstico", started
        ), {}
    server = await db.get(ConsoleServer, node.console_server_id)
    via = console.via_words(server, int(node.console_port)) if server else "consola SAFE"
    try:
        run = await console.run_keys(db, settings, node, spec, keys, actor=actor)
    except console.ConsoleNotConfiguredError as exc:
        await _audit_refusal(db, node, actor, "console.refused", str(exc))
        return Attempt("safe", "not_configured", str(exc)[:240], started, 0.0, via), {}
    except CliRefusedError as exc:
        await _audit_refusal(db, node, actor, "console.refused", str(exc))
        return Attempt("safe", "refused", str(exc)[:160], started, 0.0, via), {}
    seconds = time.monotonic() - t0
    if run.ok:
        return Attempt(
            "safe",
            "ok",
            f"la línea respondió como {node.shown_name or 'el nodo'} (identidad verificada)",
            started,
            seconds,
            run.via,
        ), run.outputs
    if run.kind == "identity":
        assert server is not None  # noqa: S101 - run_keys talked to it
        port = int(node.console_port)
        expected = " o ".join(sorted(console.expected_names(node)))
        observed = console.hostname_of(run.seen) or run.seen
        sent = (
            "la credencial SAFE del nodo sí llegó al login de esa línea: su nombre solo se ve "
            "después"
            if run.credentials_sent
            else "no se envió ninguna credencial"
        )
        return Attempt(
            "safe",
            "identity_mismatch",
            f"{console.mismatch_words(observed, expected, port)}. "
            + (f"{run.why} " if run.why else "")
            + "El nombre observado es un dato recibido del equipo. No se envió ningún comando de "
            f"diagnóstico y se cerró la conexión ({sent})",
            started,
            seconds,
            run.via,
            {
                "expected": expected,
                "observed": observed,
                "server": server.name,
                "host": server.host,
                "method": server.method,
                "port": port,
                "at": datetime.now(UTC).isoformat(),
                "why": run.why,
                "observed_is": "dato externo recibido del equipo",
            },
        ), {}
    if run.kind.startswith("hostkey_"):
        return Attempt(
            "safe",
            "hostkey_unverified",
            "la identidad SSH del servidor de consolas para esta línea no está verificada; no se enviaron credenciales",
            started,
            seconds,
            run.via,
        ), {}
    return Attempt(
        "safe",
        run.kind if run.kind in OUTCOMES else "error",
        run.error[:160] or "sin detalle",
        started,
        seconds,
        run.via,
    ), {}


def _checks_from(
    spec: CliSpec | None, outputs: dict[str, str], node: Node, via: str, at: datetime
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    if spec is None:
        return checks
    for key, output in outputs.items():
        value = spec.allowed[key].value
        if value is None:
            continue
        found = _read(spec, key, output, node)
        checks[value.metric] = {
            **(found or {"unknown": "la salida no trae el dato esperado"}),
            "via": via,
            "at": at.isoformat(),
            "label": value.label,
        }
    return checks


def _attempts_words(attempts: list[Attempt]) -> str:
    names = {"ok": "respondió", "timeout": "sin respuesta (tiempo agotado)", "auth_rejected": "autenticación rechazada", "no_console": "sin consola asignada", "identity_mismatch": "identidad incorrecta", "hostkey_unverified": "identidad SSH sin verificar", "unreachable": "sin conexión", "not_configured": "no configurado", "refused": "no autorizado por el perfil", "unavailable": "no disponible", "error": "falló", "busy": "línea ocupada"}  # fmt: skip
    return "; ".join(
        f"{ROUTE_LABELS[a.route]}: {names.get(a.outcome, a.outcome)}" for a in attempts
    )


def conclude(node: Node, goal: str, result: Result, now: datetime) -> tuple[str, str]:
    """(node_state, conclusion): short, with the time, the route, the attempts and the evidence."""
    when = f"{now:%Y-%m-%d %H:%M:%S} UTC"
    name = node.shown_name or str(node.mgmt_ip)
    tried = _attempts_words(result.attempts)
    if result.reached_by is None:
        reasons = [
            a for a in result.attempts if a.outcome in ("identity_mismatch", "hostkey_unverified")
        ]
        extra = (
            (" " + " ".join(f"({ROUTE_LABELS[a.route]}: {a.detail}.)" for a in reasons))
            if reasons
            else ""
        )
        what = "la lectura pedida" if goal != "full" else "el estado actual"
        return (
            "unknown",
            f"{when} · No se pudo comprobar {what} de {name}: ninguna vía respondió. Estado actual del nodo: desconocido. Intentos: {tried}.{extra}",
        )
    via = result.via
    parts: list[str] = []
    if goal == "cpu":
        cpu = result.checks.get("cpu", {})
        if "value" in cpu:
            v = cpu["value"]
            parts.append(
                f"CPU {v:.0f}{cpu.get('unit', '')}".replace(".0", "")
                if float(v).is_integer()
                else f"CPU {v:.1f}{cpu.get('unit', '')}"
            )
    else:
        up = result.checks.get("uptime", {})
        if up.get("text"):
            parts.append(f"tiempo en servicio {up['text']}")
        mi = result.checks.get("mgmt_interface")
        if mi and "state" in mi:
            parts.append(f"interfaz de gestión {mi['ifname']} {mi['state']}")
        elif result.reached_by == "snmp":
            parts.append("interfaz de gestión no identificada por SNMP en este diagnóstico")
        elif mi is not None:
            parts.append("interfaz de gestión no identificable en la salida")
    head = f"{when} · {name} respondió por {via}."
    body = (
        (" " + "; ".join(p[0].upper() + p[1:] if i == 0 else p for i, p in enumerate(parts)) + ".")
        if parts
        else " Solo se comprobó que el equipo respondió por esa vía; no se obtuvo ningún otro dato."
    )
    if result.reached_by == "safe":
        body += (
            " Solo se comprobó el equipo por la consola serie: su gestión habitual no respondió."
        )
    return "operational", f"{head}{body} Intentos: {tried}."


async def _mark_cancelled(factory: async_sessionmaker[AsyncSession], diagnosis_id: int) -> None:
    """A cancelled request leaves no diagnosis «running»; an alarm's one stays to be retried."""
    from ztnms.core.models import NodeDiagnosis

    async with factory() as db:
        await db.execute(
            update(NodeDiagnosis)
            .where(
                NodeDiagnosis.id == diagnosis_id,
                NodeDiagnosis.status == "running",
                NodeDiagnosis.alert_id.is_(None),
            )
            .values(
                status="failed",
                finished_at=datetime.now(UTC),
                conclusion="Diagnóstico cancelado antes de terminar.",
            )
        )
        # an alarm's one goes back to the queue at once
        await db.execute(
            update(NodeDiagnosis)
            .where(
                NodeDiagnosis.id == diagnosis_id,
                NodeDiagnosis.status == "running",
                NodeDiagnosis.alert_id.is_not(None),
            )
            .values(status="pending", started_at=None)
        )
        await db.commit()


async def _mark_failed(factory: async_sessionmaker[AsyncSession], diagnosis_id: int) -> None:
    from ztnms.core.models import NodeDiagnosis

    async with factory() as db:
        await db.execute(
            update(NodeDiagnosis)
            .where(NodeDiagnosis.id == diagnosis_id, NodeDiagnosis.status == "running")
            .values(
                status="failed",
                finished_at=datetime.now(UTC),
                node_state="unknown",
                conclusion=(
                    "El diagnóstico falló antes de terminar: estado desconocido. Las sesiones "
                    "que se hayan abierto constan en la auditoría."
                ),
            )
        )
        await db.commit()


async def run(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    diagnosis_id: int,
    *,
    actor: Actor | None = None,
    ping: Icmp = icmp.ping,
    expected_ip: str | None = None,
) -> Result:
    """Run the claimed diagnosis; a cancellation is recorded and passed on.

    ``expected_ip`` is the address a person confirmed: if the device now has another one, nothing
    is contacted. The alarms' own diagnoses pass none."""
    try:
        return await _run(
            factory, settings, diagnosis_id, actor=actor, ping=ping, expected_ip=expected_ip
        )
    except asyncio.CancelledError:
        await console.finish_anyway(_mark_cancelled(factory, diagnosis_id))
        raise
    except Exception:
        # nothing half written: the sessions that happened are audited already, and the diagnosis
        # says it did not finish instead of staying «running»
        await console.finish_anyway(_mark_failed(factory, diagnosis_id))
        raise


async def _run(
    factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    diagnosis_id: int,
    *,
    actor: Actor | None,
    ping: Icmp,
    expected_ip: str | None,
) -> Result:
    """Run the claimed diagnosis ``diagnosis_id`` and save what it found. Never raises for a route
    that fails: the attempt says why."""
    from ztnms.core.models import NodeDiagnosis
    from ztnms.modules.discovery.service import catalog

    async with factory() as db:
        row = await db.get(NodeDiagnosis, diagnosis_id)
        node = await db.get(Node, row.node_id) if row else None
        if row is None or node is None:
            raise LookupError("diagnosis or node not found")
        goal = row.goal
        # the very object every attempt below uses: what is checked here is what gets contacted
        if expected_ip is not None and str(node.mgmt_ip) != expected_ip:
            why = (
                f"La IP del equipo cambió de {expected_ip} a {node.mgmt_ip} después de confirmar: "
                "no se abrió ninguna conexión. Pida el diagnóstico otra vez."
            )
            await store.finish(
                db, row, attempts=[], checks={}, reached_by=None, node_state="unknown",
                conclusion=why, failed=True,
            )  # fmt: skip
            await db.commit()
            return Result(node_state="unknown", conclusion=why)
        profile = catalog().get(node.profile_id or "")
        spec = profile.cli if profile else None
        wanted = ["cpu"] if goal == "cpu" else list(FULL_KEYS)
        keys = [k for m in wanted if (k := _find_key(spec, m))]
        result = Result()
        now = datetime.now(UTC)

        def done_with(attempt: Attempt, route: str, via: str, checks: dict[str, Any]) -> None:
            result.reached_by, result.via = route, via
            result.checks.update(checks)

        # 1. the usual management: ICMP (informational) and SNMP
        if goal == "full":
            result.attempts.append(await _icmp_attempt(node, ping))
        snmp_attempt, snmp_data = await _snmp_attempt(db, settings, node, goal, spec)
        result.attempts.append(snmp_attempt)
        if snmp_attempt.outcome == "ok":
            checks = (
                {
                    "cpu": {
                        **snmp_data,
                        "via": "SNMP",
                        "at": snmp_attempt.at.isoformat(),
                        "label": "CPU",
                    }
                }
                if goal == "cpu"
                else {**snmp_data}
            )
            if goal == "full":
                checks["uptime"].update(
                    {
                        "via": "SNMP",
                        "at": snmp_attempt.at.isoformat(),
                        "label": "Tiempo en servicio",
                    }
                )
            done_with(snmp_attempt, "snmp", "SNMP en la IP de gestión", checks)
        # 2. SSH or Telnet on the management IP
        if result.reached_by is None:
            cli_attempt, outputs, route = await _mgmt_cli_attempt(
                db, settings, node, spec, keys, actor
            )
            result.attempts.append(cli_attempt)
            if cli_attempt.outcome == "ok":
                done_with(
                    cli_attempt,
                    route,
                    f"{ROUTE_LABELS[route]} ({node.mgmt_ip})",
                    _checks_from(spec, outputs, node, ROUTE_LABELS[route], cli_attempt.at),
                )
        # 3. only now the SAFE line
        if result.reached_by is None:
            safe_attempt, outputs = await _safe_attempt(db, settings, node, spec, keys, actor)
            result.attempts.append(safe_attempt)
            if safe_attempt.outcome == "ok":
                done_with(
                    safe_attempt,
                    "safe",
                    safe_attempt.via,
                    _checks_from(spec, outputs, node, safe_attempt.via, safe_attempt.at),
                )
        result.node_state, result.conclusion = conclude(node, goal, result, now)
        if goal == "cpu" and result.reached_by is None:
            last = (
                await db.execute(
                    select(MonitoredItem).join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id).where(
                        CatalogItem.node_id == node.id, CatalogItem.metric_key == "cpu.usage", MonitoredItem.last_value.is_not(None)
                    ).order_by(MonitoredItem.last_at.desc().nulls_last()).limit(1)
                )
            ).scalar_one_or_none()  # fmt: skip
            if last is not None and last.last_at is not None:
                result.checks["last_known"] = {
                    "value": last.last_value,
                    "unit": "%",
                    "at": last.last_at.isoformat(),
                }
        await store.finish(
            db, row, attempts=[a.as_json() for a in result.attempts], checks=result.checks,
            reached_by=result.reached_by, node_state=result.node_state, conclusion=result.conclusion,
        )  # fmt: skip
        if row.alert_id is not None:
            await _attach_to_alert(db, row, node)
        await db.commit()
    log.info(
        "diagnosis_done",
        diagnosis_id=diagnosis_id,
        reached_by=result.reached_by,
        state=result.node_state,
    )
    return result


async def _attach_to_alert(db: AsyncSession, row: Any, node: Node) -> None:
    """The conclusion goes onto the alarm's own timeline (an event: it never closes the alarm)."""
    try:
        from ztnms.modules.alerting import service as alerting
    except ImportError:  # the alerting module is not installed
        return
    await alerting.log_event(
        db, "diagnosis", f"Diagnóstico automático: {row.conclusion}", alert_id=row.alert_id,
        node_id=node.id, severity="info", author="diagnóstico",
        payload={"diagnosis_id": row.id, "reached_by": row.reached_by, "node_state": row.node_state},
    )  # fmt: skip


__all__ = ["Attempt", "Result", "classify_text", "conclude", "run"]
