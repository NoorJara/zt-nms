# ruff: noqa: E501
"""Brings the facts of one silent node's alarm to ``correlation`` and keeps the report (ADR-097).

It starts from the diagnosis the executor saved (its console readings are copied as they are) and
only reads: the external graph (through the ``datasources`` cache), this database's alarms, traps,
interface states, status checks, audit log and documents. The report is appended to the alarm's
timeline as a ``correlation`` event; a new one is written only when what it says changes.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import doc_search
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.models import (
    Alert,
    AuditLog,
    CatalogItem,
    ConsoleServer,
    DocumentPage,
    MonitoredItem,
    Node,
    NodeComponent,
    NodeDiagnosis,
)
from ztnms.i18n import translate_text
from ztnms.modules.alerting import correlation as co
from ztnms.modules.alerting import link_port, service
from ztnms.modules.alerting.traps import IF_INDEX

log = structlog.get_logger()
BEFORE = timedelta(minutes=15)
AFTER = timedelta(minutes=20)  # the report keeps being completed this long after the diagnosis
AUDIT_BACK = timedelta(hours=24)
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
LINK_UP = "1.3.6.1.6.3.1.1.5.4"
# ifDescr and ifName: a link trap carrying either says which interface it is about
IF_NAMES = ("1.3.6.1.2.1.2.2.1.2.", "1.3.6.1.2.1.31.1.1.1.1.")
REBOOT = "reinicio reciente"
# audit actions that only prove somebody (or zt-nms itself) LOOKED
CONSULTS = ("console.read", "ai.mcp", "ai.ask", "node_item.test", "node_item.cli_test", "oid_probe.run", "batch_sample.probe", "ssh_hostkey.observe", "node.ssh_key_observe", "cli.refused", "console.refused")  # fmt: skip
CHANGES = (".create", ".update", ".delete", ".move", ".save", ".console_line", ".accept", ".import", ".node_set", ".node_reset", ".monitor", ".monitor_item")  # fmt: skip


def _iso(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat() if at else None


def _obs(o: co.Observation) -> dict[str, Any]:
    out = {"at": _iso(o.at), "source": o.source, "text": o.text}
    return {**out, "incident": o.incident} if o.incident else out


async def _area(
    factory: async_sessionmaker[AsyncSession], settings: Settings, ip: str, names: list[str]
) -> tuple[dict[str, Any] | None, str, datetime | None, str | None]:
    """(answer, source name, when it was read from the graph, error) from the first active source."""
    from ztnms.modules.datasources import transport

    async with factory() as db:
        views = await transport.area_views(db, SecretBox(settings.secret_key), ip, names)
        found: tuple[dict[str, Any] | None, str, datetime | None, str | None] = (
            None,
            "",
            None,
            None,
        )
        for view in views:
            source, answer = view["source"], view["area"]
            if answer.data is None:
                found = (None, source.name, None, answer.error or "sin respuesta")
                continue
            read_at = datetime.now(UTC) - timedelta(seconds=answer.age_s or 0)
            if answer.data.get("found"):
                return answer.data, source.name, read_at, answer.error
            found = (answer.data, source.name, read_at, answer.error)
        return found


def _edges(area: dict[str, Any]) -> list[co.Edge]:
    return [
        co.Edge(
            x["a"],
            x["b"],
            tuple(x.get("a_ports") or ()),
            tuple(x.get("b_ports") or ()),
            int(x.get("lines") or 1),
        )
        for x in area.get("links", [])
    ]


async def _host_facts(
    db: AsyncSession, settings: Settings, area: dict[str, Any], start: datetime, opened: datetime
) -> tuple[dict[str, co.HostFact], dict[str, Node]]:
    from ztnms.modules.datasources import transport

    states = await transport.host_states(db, list(area["hosts"].values()))
    grace = timedelta(seconds=max(2 * settings.status_check_s, 120))
    now = datetime.now(UTC)
    facts: dict[str, co.HostFact] = {}
    nodes: dict[str, Node] = {}
    for name in area["hosts"]:
        state = states.get(name)
        node = await db.get(Node, state.node_id) if state and state.node_id else None
        if node is None:
            facts[name] = co.HostFact()
            continue
        nodes[name] = node
        alarm = (
            await db.execute(
                select(Alert).where(
                    Alert.node_id == node.id, Alert.dedup_key.like("node:%"),
                    Alert.state != "resolved", Alert.opened_at >= start,
                ).order_by(Alert.opened_at.desc()).limit(1)
            )
        ).scalar_one_or_none()  # fmt: skip
        facts[name] = host_fact(name, node, alarm, now, grace, opened)
    return facts, nodes


def host_fact(
    name: str, node: Node, alarm: Alert | None, now: datetime, grace: timedelta, opened: datetime
) -> co.HostFact:
    """What can be said of a device NOW. ``warning`` is not silence: it also covers a device that
    answered and rebooted. Silence needs unanswered queries in a recent check; an old check says
    nothing either way."""
    checked = node.mon_status_at
    if checked is None or checked < now - grace:
        return co.HostFact(co.UNKNOWN, node.id)
    if node.mon_status in ("down", "warning") and node.mon_fail_count > 0:
        seen = (
            co.Observation(alarm.opened_at, f"alarma #{alarm.id}", f"{name} no responde la gestión (alarma {'ya resuelta' if alarm.state == 'resolved' else 'abierta'}; último chequeo {checked:%H:%M:%S} UTC).")
            if alarm
            else co.Observation(checked, "chequeo de estado SNMP", f"{name} no responde la gestión.")
        )  # fmt: skip
        return co.HostFact(co.SILENT, node.id, seen)
    ok_at = node.mon_last_ok_at
    answered = node.mon_fail_count == 0 and ok_at is not None and ok_at >= max(now, opened) - grace
    if answered and node.mon_status in ("up", "warning"):
        words = (
            f"{name} responde, pero se reinició hace poco."
            if node.mon_detail == REBOOT
            else f"{name} sigue respondiendo la gestión."
        )
        return co.HostFact(
            co.RESPONDING, node.id, co.Observation(ok_at, "chequeo de estado SNMP", words)
        )
    return co.HostFact(co.UNKNOWN, node.id)


async def _alive(
    db: AsyncSession, nodes: dict[str, Node], start: datetime, end: datetime
) -> dict[str, co.Observation]:
    """The hosts whose own diagnosis, inside the window, reached them by the SAFE console."""
    ids = {n.id: name for name, n in nodes.items()}
    rows = (
        await db.execute(
            select(NodeDiagnosis)
            .where(NodeDiagnosis.node_id.in_(ids), NodeDiagnosis.reached_by == "safe", NodeDiagnosis.finished_at >= start, NodeDiagnosis.finished_at <= end)
            .order_by(NodeDiagnosis.id)
        )
    ).scalars()  # fmt: skip
    return {
        ids[d.node_id]: co.Observation(d.finished_at, f"diagnóstico #{d.id} (consola SAFE)", f"{ids[d.node_id]} respondió por consola: está encendido sin gestión habitual.")
        for d in rows
    }  # fmt: skip


async def _trap_ports(
    db: AsyncSession, node: Node, payload: dict[str, Any], wanted: dict[str, str]
) -> tuple[list[str] | None, str]:
    """The wanted ports a link trap is about, by its name or by its ifIndex; ``None`` when the trap
    does not allow telling which interface it is."""
    varbinds = payload.get("varbinds", [])
    values = {str(v.get("value", "")).lower() for v in varbinds}
    named = [p for low, p in wanted.items() if low in values]
    if named:
        return named[:1], ""
    # a name written another way (or another interface's): the ifIndex decides when it can
    names_other = any(str(v.get("oid", "")).startswith(IF_NAMES) for v in varbinds)
    index = next((str(v.get("value")) for v in varbinds if str(v.get("oid", "")).startswith(IF_INDEX + ".") or v.get("name") == "ifIndex"), None)  # fmt: skip
    if index is None:
        return ([] if names_other else None), ""
    found = await link_port.interfaces(db, node.id, index)
    if len(found) != 1:
        return ([] if names_other else None), ""
    keys = {str(k).lower() for k in (found[0].key, found[0].name) if k}
    return [p for low, p in wanted.items() if low in keys][:1], f" (por su ifIndex {index})"


async def _port_fact(
    db: AsyncSession, node: Node, ports: tuple[str, ...], start: datetime, end: datetime
) -> co.PortFact:
    """What was observed on those ports of ``node``: interface states and linkDown/linkUp traps."""
    wanted = {p.lower(): p for p in ports}
    if not wanted:
        return co.PortFact()
    name = node.shown_name or str(node.mgmt_ip)
    events: list[tuple[str, str, co.Observation]] = []

    def add(port: str, state: str, at: datetime, source: str, words: str) -> None:
        events.append((port, state, co.Observation(at, source, words, f"{name} · {port}")))

    items = (
        await db.execute(
            select(CatalogItem, MonitoredItem)
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.node_id == node.id, CatalogItem.metric_key == "if.oper_status")
        )
    ).all()
    for item, mon in items:
        port = wanted.get(item.instance.lower())
        if port is None:
            continue
        rows = (
            await db.execute(
                text("SELECT time, value_text FROM sample_status WHERE item_id = :i AND time >= :s AND time <= :e ORDER BY time"),
                {"i": item.id, "s": start, "e": end},  # sample_status is keyed by the catalog item
            )
        ).all()  # fmt: skip
        read = [(t, v) for t, v in rows if v]
        last = mon.last_at
        if (
            last is not None
            and mon.last_text
            and start <= last <= end
            and (not read or last > read[-1][0])
        ):
            read.append((last, mon.last_text))
        # only the changes are listed: the first sample of each run of one state, and the newest
        before = ""
        for at, value in read:
            low = value.lower()
            state = "down" if "down" in low else "up" if low == "up" else value
            words = f"{name}: {item.instance} en estado {value}."
            if state != before:
                add(port, state, at, "muestra de estado de interfaz", words)
            elif at == read[-1][0]:
                add(port, state, at, "muestra de estado de interfaz", f"{name}: {item.instance} sigue en estado {value}.")  # fmt: skip
            before = state
    traps = (
        await db.execute(
            text(
                "SELECT time, payload FROM alert_event WHERE node_id = :n AND kind = 'trap' "
                "AND time >= :s AND time <= :e AND payload->>'trap_oid' IN (:d, :u) ORDER BY time DESC LIMIT 200"
            ),
            {"n": node.id, "s": start, "e": end, "d": LINK_DOWN, "u": LINK_UP},
        )
    ).all()  # fmt: skip
    for at, payload in traps:
        state = "down" if (payload or {}).get("trap_oid") == LINK_DOWN else "up"
        named, how = await _trap_ports(db, node, payload or {}, wanted)
        for hit in named or []:
            add(hit, state, at, f"trap link{state.title()}", f"{name}: trap link{state.title()} de {hit}{how}.")  # fmt: skip
        if named is None and state == "up":
            # a recovery that names no port could be any of them: none stays proven down before it
            for port in wanted.values():
                add(port, "linkUp sin puerto identificable", at, "trap linkUp", f"{name}: trap linkUp que no permite saber de qué puerto es.")  # fmt: skip
    admin = (
        await db.execute(
            select(CatalogItem.instance, MonitoredItem.last_text)
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.node_id == node.id, CatalogItem.metric_key == "if.admin_status")
        )
    ).all()
    # the standard profile keeps ifAdminStatus as an attribute of the interface (discovery), not
    # as a monitored metric: both are looked at, a monitored reading wins
    stored = (
        await db.execute(
            select(NodeComponent.key, NodeComponent.name, NodeComponent.attrs).where(
                NodeComponent.node_id == node.id, NodeComponent.kind == "interface"
            )
        )
    ).all()
    said_by: dict[str, str] = {}
    for key, label, attrs in stored:
        for known in (key, label):
            if known and (attrs or {}).get("admin") is not None:
                said_by[known.lower()] = str(attrs["admin"]).lower()
    said_by |= {i.lower(): str(said).lower() for i, said in admin if said is not None}
    disabled = frozenset(
        name_
        for low, name_ in wanted.items()
        if said_by.get(low, "") == "2" or "down" in said_by.get(low, "")
    )
    return co.port_fact(ports, events, disabled)


async def _other_alarms(
    db: AsyncSession, nodes: dict[str, Node], segment: co.Segment | None, port: co.PortFact,
    start: datetime, end: datetime,
) -> tuple[list[co.Observation], list[co.Observation], list[co.Observation]]:  # fmt: skip
    """(alarms of the fall in force on the segment's port, of earlier falls, any other alarm of
    those devices). Only an interface-state alarm of that very port describes a fall."""
    ids = {n.id: name for name, n in nodes.items()}
    rows = (
        await db.execute(
            select(Alert, CatalogItem.instance, CatalogItem.metric_key)
            .outerjoin(CatalogItem, CatalogItem.id == Alert.item_id)
            .where(Alert.node_id.in_(ids), Alert.opened_at >= start, Alert.opened_at <= end, ~Alert.dedup_key.like("node:%"))
            .order_by(Alert.opened_at)
            .limit(20)
        )
    ).all()  # fmt: skip
    wanted = {p.lower() for p in segment.near_ports} if segment else set()
    same: list[co.Observation] = []
    earlier: list[co.Observation] = []
    other: list[co.Observation] = []
    for alarm, instance, metric in rows:
        if alarm.node_id is None:
            continue
        name = ids[alarm.node_id]
        low = (instance or "").lower()
        # an alarm opened after the port recovered does not belong to that fall
        falls = [
            e
            for e in port.episodes
            if e[0] == low and e[1] <= alarm.opened_at and (e[4] is None or alarm.opened_at <= e[4])
        ]
        if (
            metric == "if.oper_status" and low in wanted and falls
            and segment is not None and name == segment.near
        ):  # fmt: skip
            _port, _at, label, current, _end = max(falls, key=lambda e: e[1])
            (same if current else earlier).append(
                co.Observation(
                    alarm.opened_at,
                    f"alarma #{alarm.id}",
                    f"{name}: {alarm.title} (alarma de estado de ese puerto).",
                    label,
                )
            )
        else:
            of_near_port = (
                metric == "if.oper_status" and segment is not None and name == segment.near
            )
            after = (
                " (abierta después de recuperarse el puerto: no se asocia a esa caída)"
                if of_near_port
                and any(e[0] == low and e[4] and e[4] < alarm.opened_at for e in port.episodes)
                else ""
            )
            if of_near_port and low in port.unsure:
                after = " (orden de sucesos indeterminado: no se asocia a una caída concreta)"
            other.append(
                co.Observation(
                    alarm.opened_at, f"alarma #{alarm.id}", f"{name}: {alarm.title}{after}"
                )
            )
    return same, earlier, other


async def _audits(
    db: AsyncSession, nodes: dict[str, Node], server_id: int | None, end: datetime
) -> list[dict[str, Any]]:
    names = {str(n.id): name for name, n in nodes.items()}
    wanted = (AuditLog.object_type == "node") & AuditLog.object_id.in_(names)
    if server_id is not None:
        wanted = wanted | (
            (AuditLog.object_type == "console_server") & (AuditLog.object_id == str(server_id))
        )
    rows = (
        await db.execute(
            select(AuditLog).where(wanted, AuditLog.at >= end - AUDIT_BACK, AuditLog.at <= end)
            .order_by(AuditLog.at.desc()).limit(12)
        )
    ).scalars()  # fmt: skip
    out = []
    for a in rows:
        if a.action in CONSULTS:
            proves = "acredita una consulta, no un cambio"
        elif a.action.endswith(CHANGES):
            proves = "acredita un cambio en el registro de zt-nms, no en el equipo"
        else:
            proves = "acredita esa acción en zt-nms; no un cambio de configuración del equipo"
        who = a.username or "sistema"
        on = names.get(a.object_id or "", f"{a.object_type} {a.object_id}")
        out.append(
            {
                "at": _iso(a.at),
                "source": f"auditoría #{a.id}",
                "text": f"{who} · {a.action} · {on}",
                "proves": proves,
            }
        )
    return out


def _passage(page: str, words: tuple[str, ...]) -> tuple[int, str]:
    best = (0, "")
    for block in re.split(r"\n\s*\n", page):
        flat = " ".join(block.split())
        score = sum(1 for w in words if w in flat.lower())
        if score > best[0] and len(flat) > 40:
            best = (score, flat[:600])
    return best


async def _guide(db: AsyncSession, verdict: str, node: Node) -> dict[str, Any] | None:
    from ztnms.modules.ai.diagnosis import applicability

    if verdict == "probable_segment":
        query, words = (
            "enlace or puerto or tramo or transporte",
            ("puerto", "enlace", "caíd", "vecino", "tramo"),
        )
    else:
        query, words = (
            "alimentación or gestión or equipo",
            ("alimentación", "gestión", "un solo", "puerto", "equipo"),
        )
    hits, _total = await doc_search.search(db, query, doc_search.SearchFilter(), limit=8)
    best: tuple[int, dict[str, Any]] | None = None
    for hit in hits:
        applies = applicability(hit, node)
        if applies is None:
            continue
        page = (
            await db.execute(select(DocumentPage.text).where(DocumentPage.document_id == hit.document_id, DocumentPage.page_no == hit.page_no))
        ).scalar_one_or_none()  # fmt: skip
        score, quote = _passage(page or "", words)
        if score >= 2 and (best is None or score > best[0]):
            best = (score, {
                "title": hit.title, "page": hit.page_no, "quote": quote, "limit": applies[1],
                "href": f"/documents/{hit.document_id}/view?page={hit.page_no}",
            })  # fmt: skip
    return best[1] if best else None


def _readings(row: NodeDiagnosis) -> list[dict[str, Any]]:
    """The console (or other route) readings of the diagnosis, kept as they were obtained."""
    out = []
    for key, c in (row.checks or {}).items():
        if not isinstance(c, dict) or "via" not in c:
            continue
        if "text" in c:
            said = c["text"]
        elif "state" in c:
            said = f"{c.get('ifname', '')} {c['state']}".strip()
        elif "value" in c:
            said = f"{c['value']}{c.get('unit') or ''}"
        else:
            said = c.get("unknown", "sin dato")
        out.append(
            {"at": c.get("at"), "source": c["via"], "text": f"{c.get('label') or key}: {said}"}
        )
    return out


async def build(
    factory: async_sessionmaker[AsyncSession], settings: Settings, diagnosis_id: int
) -> dict[str, Any] | None:
    """The report of the alarm of ``diagnosis_id``; None when there is nothing to correlate (the
    usual management answered, or no transport source is configured)."""
    async with factory() as db:
        row = await db.get(NodeDiagnosis, diagnosis_id)
        node = await db.get(Node, row.node_id) if row else None
        alert = await db.get(Alert, row.alert_id) if row and row.alert_id else None
        if row is None or node is None or alert is None or row.reached_by not in (None, "safe"):
            return None
        server = (
            await db.get(ConsoleServer, node.console_server_id) if node.console_server_id else None
        )
        ip, names = str(node.mgmt_ip), [n for n in (node.sys_name, node.display_name) if n]
        server_id, server_host = (server.id, server.host) if server else (None, "")
    area, source, read_at, error = await _area(factory, settings, ip, names)
    if not source:
        return None
    start = alert.opened_at - BEFORE
    end = min(datetime.now(UTC), row.created_at + AFTER)
    name = node.shown_name or ip
    mapped = f"mapa «{source}»"
    safe = next((a for a in row.attempts if a.get("route") == "safe"), None)
    what = [{
        "at": _iso(alert.opened_at), "source": f"alarma #{alert.id}",
        "text": f"{name} perdió la gestión habitual.",
    }, {
        "at": _iso(row.finished_at), "source": f"diagnóstico #{row.id}",
        "text": (
            "La consola SAFE respondió: el equipo está operativo; el problema está en la gestión o el transporte hacia él."
            if row.reached_by == "safe"
            else "No respondió ninguna vía; estado actual del equipo desconocido."
            + (f" Consola SAFE: {safe.get('detail')}" if safe else "")
        ),
    }]  # fmt: skip
    dependency: list[dict[str, Any]] = []
    safe_route = "El nodo no tiene línea de consola SAFE asignada." if server_id is None else ""
    same: list[co.Observation] = []
    older: list[co.Observation] = []
    others: list[co.Observation] = []
    audits: list[dict[str, Any]] = []
    if area is None or not area.get("found"):
        judged = co.Judgement(
            "not_in_map",
            headline="No se puede ubicar el tramo en el mapa.",
            cause="Causa no determinada.",
        )
        judged.missing.append(
            f"La fuente de topología «{source}» no respondió ({error})." if area is None
            else f"{name} ({ip}) no está en la fuente de topología «{source}»."
        )  # fmt: skip
        if server_id is not None:
            safe_route = "No se comprobó la ruta del servidor SAFE: no hay mapa del nodo."
    else:
        target = area["host"]
        edges, aggregators = _edges(area), {h for h, v in area["hosts"].items() if v.get("is_agg")}
        async with factory() as db:
            facts, nodes = await _host_facts(db, settings, area, start, alert.opened_at)
            # the node itself too is what its last check says NOW, not what opened the alarm
            current = await db.get(Node, node.id, populate_existing=True)
            assert current is not None  # noqa: S101 - the alarm's node
            nodes[target] = current
            facts[target] = host_fact(
                target, current, alert, datetime.now(UTC),
                timedelta(seconds=max(2 * settings.status_check_s, 120)), alert.opened_at,
            )  # fmt: skip
            ports = {}
            for seg in co.segments_of(target, edges, aggregators):
                if seg.near in nodes:
                    ports[(seg.near, seg.far)] = await _port_fact(
                        db, nodes[seg.near], seg.near_ports, start, end
                    )
            judged = co.judge(
                target, edges, aggregators, facts, ports, await _alive(db, nodes, start, end),
                truncated=bool(area.get("truncated")),
            )  # fmt: skip
            involved = {target}
            for part in (judged.segment, judged.access):
                if part is not None:
                    involved |= {part.near, part.far, *part.members}
            audits = await _audits(
                db, {h: n for h, n in nodes.items() if h in involved}, server_id, end
            )
            port_segment = judged.segment or next(
                (s for s in co.segments_of(target, edges, aggregators) if ports.get((s.near, s.far), co.PortFact()).down),
                None,
            )  # fmt: skip
            fact = (
                ports.get((port_segment.near, port_segment.far), co.PortFact())
                if port_segment is not None
                else co.PortFact()
            )
            same, older, others = await _other_alarms(
                db,
                {h: n for h, n in nodes.items() if h in involved},
                port_segment,
                fact,
                start,
                end,
            )
        if error:
            judged.missing.append(
                f"El mapa mostrado es una copia guardada: la fuente no respondió ({error})."
            )
        for label, part in (
            ("Tramo de acceso del nodo", judged.access),
            ("Tramo señalado", judged.segment),
        ):
            if part is not None and not (label == "Tramo señalado" and part == judged.access):
                dependency.append({
                    "at": _iso(read_at), "source": mapped,
                    "text": f"{label}: {part.words}. Vecino anterior: {part.near}. Comparten este transporte: {', '.join(part.members)}.",
                })  # fmt: skip
        if server_id is not None:
            safe_route = await _safe_route(
                factory, settings, server_host, judged.segment or judged.access, source
            )
    async with factory() as db:
        guide = await _guide(db, judged.verdict, node)
    missing = list(judged.missing)
    missing.append(
        "Registro de cambios de configuración de los equipos: zt-nms no tiene ninguna fuente que lo acredite."
    )
    if guide is None:
        missing.append(
            "Una guía aplicable en Documentos: la búsqueda no encontró un pasaje que respalde la comprobación."
        )
    report: dict[str, Any] = {
        "alert_id": alert.id, "diagnosis_id": row.id, "node": name,
        "window": [_iso(start), _iso(end)], "verdict": judged.verdict, "headline": judged.headline,
        "segment": asdict(judged.segment) if judged.segment else None,
        "what": what, "cause": judged.cause, "readings": _readings(row),
        "pro": [_obs(o) for o in judged.pro] + [_obs(o) for o in same],
        "context": [_obs(o) for o in others],
        "inconclusive": [_obs(o) for o in judged.other],
        "earlier": [_obs(o) for o in [*judged.earlier, *older]],
        "basis": judged.basis, "blockers": judged.blockers,
        "con": [_obs(o) for o in judged.con],
        "dependency": dependency, "safe_route": safe_route,
        "checks_first": judged.checks_first, "missing": missing, "audits": audits, "guide": guide,
        "written_by": "reglas de zt-nms (sin modelo de lenguaje)",
    }  # fmt: skip
    return report


async def _safe_route(
    factory: async_sessionmaker[AsyncSession], settings: Settings, host: str,
    segment: co.Segment | None, source: str,
) -> str:  # fmt: skip
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return f"No se conoce la ruta del servidor SAFE: «{host}» no es una IP que se pueda buscar en el mapa."
    area, used, _at, error = await _area(factory, settings, host, [])
    if area is None or not area.get("found"):
        why = f" ({error})" if area is None else ""
        return f"La ruta del servidor SAFE ({host}) no está registrada en el mapa «{used or source}»{why}."
    edges, aggregators = _edges(area), {h for h, v in area["hosts"].items() if v.get("is_agg")}
    path = co.segments_of(area["host"], edges, aggregators)
    if not path:
        return f"El servidor SAFE ({area['host']}) está en el mapa, sin un camino único hasta un agregador."
    crosses = segment is not None and any(
        {s.near, s.far} == {segment.near, segment.far} for s in path
    )
    way = " · ".join(s.words for s in path)
    verdict = "COMPARTE el tramo analizado" if crosses else "no pasa por el tramo analizado"
    return f"Ruta registrada del servidor SAFE ({area['host']}): {way}. Según el mapa, {verdict}."


def _signature(report: dict[str, Any]) -> str:
    """What the report says, without the times that move at every pass."""
    keep = {
        "verdict": report["verdict"], "headline": report["headline"], "cause": report["cause"],
        "pro": sorted(x["text"] for x in report["pro"]), "con": sorted(x["text"] for x in report["con"]),
        "dependency": [x["text"] for x in report["dependency"]], "missing": report["missing"],
        "safe_route": report["safe_route"], "guide": (report["guide"] or {}).get("href"),
        "basis": report["basis"], "blockers": report["blockers"],
        "context": sorted(x["text"] for x in report["context"]),
        "inconclusive": sorted(x["text"] for x in report["inconclusive"]),
        "earlier": sorted(x["text"] for x in report["earlier"]),
    }  # fmt: skip
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


async def latest(db: AsyncSession, alert_id: int, *, audits: bool = False) -> dict[str, Any] | None:
    """The newest report of the alarm. The audit records are reserved (``core.audit.view``): they
    are removed here, on the server, from every stored report, old ones included, unless the caller
    established that permission."""
    found = (
        await db.execute(
            text("SELECT time, payload FROM alert_event WHERE alert_id = :a AND kind = 'correlation' ORDER BY time DESC, id DESC LIMIT 1"),
            {"a": alert_id},
        )
    ).first()  # fmt: skip
    if not found:
        return None
    report = {**found.payload, "written_at": _iso(found.time)}
    if not audits:
        report.pop("audits", None)
    return report


async def write(
    factory: async_sessionmaker[AsyncSession], settings: Settings, diagnosis_id: int
) -> bool:
    """Build and keep the report; True when a new version was written."""
    report = await build(factory, settings, diagnosis_id)
    if report is None:
        return False
    report["signature"] = _signature(report)
    async with factory() as db:
        before = await latest(db, report["alert_id"])
        if before and before.get("signature") == report["signature"]:
            return False
        alert = await db.get(Alert, report["alert_id"])
        await service.log_event(
            db, "correlation", f"Correlación de transporte: {report['headline']}",
            alert_id=report["alert_id"], node_id=alert.node_id if alert else None,
            payload=report, author="diagnóstico",
        )  # fmt: skip
        await db.commit()
    log.info("correlation_written", alert_id=report["alert_id"], verdict=report["verdict"])
    return True


async def refresh_open(factory: async_sessionmaker[AsyncSession], settings: Settings) -> int:
    """Complete the reports of recent open alarms: neighbours go silent, and traps and samples
    arrive, after the first diagnosis ended."""
    async with factory() as db:
        ids = list(
            (
                await db.execute(
                    select(NodeDiagnosis.id)
                    .join(Alert, Alert.id == NodeDiagnosis.alert_id)
                    .where(NodeDiagnosis.status == "done", Alert.state != "resolved", NodeDiagnosis.created_at >= datetime.now(UTC) - AFTER)
                    .order_by(NodeDiagnosis.id)
                    .limit(50)
                )
            ).scalars()
        )  # fmt: skip
    written = 0
    for diagnosis_id in ids:
        try:
            written += await write(factory, settings, diagnosis_id)
        except Exception as exc:  # one report never stops the rest
            log.warning("correlation_failed", diagnosis_id=diagnosis_id, error=type(exc).__name__)
    return written


__all__ = ["build", "latest", "refresh_open", "write"]


def _catalog_only() -> None:  # never called: lets the extractor harvest the texts of the report
    translate_text("Tramo probable: %(words)s.")
    translate_text(
        "La última observación de cada puerto de %(near)s hacia el tramo (%(ports)s) es caído: "
        "%(readings)s."
    )
    translate_text("%(name)s no responde la gestión (alarma %(state)s; último chequeo %(at)s UTC).")
    translate_text("abierta")
    translate_text("ya resuelta")
    translate_text("chequeo de estado SNMP")
    translate_text("mapa «%(source)s»")
    translate_text("Consola SAFE: %(detail)s")
    translate_text(
        "La línea de consola no está confirmada: un administrador debe confirmar en la ficha "
        "CLI que va a este nodo antes de enviarle la credencial."
    )
    translate_text("%(name)s: trap linkDown de %(port)s.")
    translate_text("%(name)s: trap linkUp de %(port)s.")
    translate_text("%(name)s: trap linkDown de %(port)s")
    translate_text("%(name)s: trap linkUp de %(port)s")
    translate_text("%(name)s: trap linkUp que no permite saber de qué puerto es.")
