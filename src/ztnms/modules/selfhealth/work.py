"""Is the collection work being done? One decision, used by the «Sistema» page, the health API and
the alert (ADR-093).

It is judged on WORK, not on how often the poller writes a cycle (it writes one only when it had
something to read): an item is overdue when the moment the poller would have read it passed more
than a margin ago, and a poller shard is silent when neither its load report (every minute, also
when idle) nor a cycle arrived for five minutes. Once degraded, only a valid sample saved after the
detection confirms the recovery of each affected lane.

``assess`` reads the database and never writes; ``step`` is pure; ``publish`` (the collector, once a
minute) is the only one that keeps state and raises or closes the alert. Nothing touches a device.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import alert_closure, coverage, monpolicy, weekly
from ztnms.core import policy as pol
from ztnms.core.config import Settings
from ztnms.core.events import emit
from ztnms.core.models import AppSetting, Policy
from ztnms.core.names import clean_name
from ztnms.modules.alerting import service
from ztnms.modules.poller.runner import CLI_MIN_INTERVAL_S, advance_slot, phase_offset

# how late a read may be before it counts as overdue: scheduler tick, queue, timeouts and retries
GRACE_S = {"snmp": 90, "cli": 180}
LANES = (("snmp", "SNMP"), ("cli", "SSH/Telnet"))
IDLE, WAITING, FAILED, OVERDUE = "idle", "waiting", "failed", "overdue"
STATE_LABELS = {
    IDLE: "Sin trabajo programado",
    WAITING: "Esperando el próximo sondeo",
    FAILED: "Consulta fallida",
    OVERDUE: "Trabajo vencido",
}
MAX_LISTED = 5
STATE_KEY = "selfhealth.poller_incident"
KNOWN_KEY = "selfhealth.poller_known"
DEDUP = "system:poller"
RULE_KEY = "system.poller.work"
TITLE = "Recolección vencida o detenida (poller)"
SERVICE_CHECK = "docker compose ps zt-poller · docker compose logs --tail 50 zt-poller"


def at_words(at: datetime | str | None) -> str:
    if at is None or at == "":
        return "nunca"
    if isinstance(at, str):
        at = datetime.fromisoformat(at)
    return f"{at.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def deadline(
    nominal: datetime,
    interval_s: int,
    offset_s: int | None,
    window: weekly.WeeklyWindow | None = None,
    since: datetime | None = None,
) -> datetime:
    """When the poller would read an item whose slot is ``nominal``, counting from the moment it
    could (``since``: it was activated later; a collection window opened). With spread starts
    (``offset_s``) it waits for its phase inside the current interval."""
    start = max(nominal, since) if since else nominal
    if window is not None:
        start = window.next_open(start)
    if offset_s is None:
        return start
    current, _ = advance_slot(nominal, start, interval_s)
    return max(start, current + timedelta(seconds=offset_s))


@dataclass(slots=True)
class Lane:
    shard: str
    lane: str
    items: int = 0
    next_due: datetime | None = None
    last_valid: dict[str, Any] | None = None
    last_valid_at: datetime | None = None
    last_attempt_at: datetime | None = None
    overdue: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)
    outside_window: int = 0

    @property
    def key(self) -> str:
        return f"{self.shard}:{self.lane}"

    @property
    def name(self) -> str:
        return f"Recolector {self.shard} · carril {dict(LANES)[self.lane]}"

    @property
    def state(self) -> str:
        if self.overdue:
            return OVERDUE
        if self.failed:
            return FAILED
        return WAITING if self.items else IDLE

    def public(self) -> dict[str, Any]:
        return {
            "shard": self.shard,
            "lane": self.lane,
            "label": dict(LANES)[self.lane],
            "state": self.state,
            "state_label": STATE_LABELS[self.state],
            "items": self.items,
            "next_due": _iso(self.next_due),
            "last_valid": self.last_valid,
            "last_attempt_at": _iso(self.last_attempt_at),
            "overdue_count": len(self.overdue),
            "overdue": self.overdue[:MAX_LISTED],
            "failed_count": len(self.failed),
            "failed": self.failed[:MAX_LISTED],
            "outside_window": self.outside_window,
        }


@dataclass(slots=True)
class Assessment:
    at: datetime
    lanes: list[Lane]
    shards: list[dict[str, Any]]  # shard, silent, heartbeat_at, cycle_at
    active: list[int]  # monitored items seen now

    @property
    def silent(self) -> list[dict[str, Any]]:
        return [s for s in self.shards if s["silent"]]

    @property
    def overdue(self) -> list[Lane]:
        return [x for x in self.lanes if x.overdue]


_ITEMS = text(
    """
    SELECT m.id, c.node_id, c.metric_key, c.instance, c.category, c.unit,
           COALESCE(c.attrs->>'source', 'snmp') AS source, m.interval_s, m.created_at,
           m.poll_slot_at, m.last_polled_at, m.last_at, m.last_value, m.last_text, m.last_error,
           host(n.mgmt_ip) AS host, n.display_name, n.sys_name, n.site_id, n.role, n.vendor,
           n.attrs->>'import_batch' AS batch
    FROM monitored_item m
    JOIN catalog_item c ON c.id = m.catalog_item_id
    JOIN node n ON n.id = c.node_id
    WHERE m.enabled AND c.gone_at IS NULL AND m.origin <> 'internal'
    ORDER BY m.id
    """
)


async def _signals(db: AsyncSession) -> dict[str, tuple[datetime | None, datetime | None]]:
    """shard -> (its latest load report, its latest cycle)."""
    reports = await db.execute(
        text("SELECT substr(key, 13), updated_at FROM app_setting WHERE key LIKE 'poller.load.%'")
    )
    out: dict[str, tuple[datetime | None, datetime | None]] = {s: (at, None) for s, at in reports}
    cycles = await db.execute(text("SELECT shard, max(at) FROM poller_cycle GROUP BY shard"))
    for shard, at in cycles:
        out[shard] = (out.get(shard, (None, None))[0], at)
    return out


async def assess(db: AsyncSession, settings: Settings, now: datetime | None = None) -> Assessment:
    """The state of every lane of every expected shard, from what the database holds now."""
    now = now or datetime.now(UTC)
    rows = (await db.execute(_ITEMS)).mappings().all()
    layout = await coverage.shards(db, settings.poller_shards_total)
    total = layout.total if layout else max(settings.poller_shards_total, 1)
    dead = set(layout.dead) if layout else (set(range(total)) if rows else set())
    signals = await _signals(db)
    shards = []
    for index in range(total):
        name = f"{index}/{total}"
        beat, cycle = signals.get(name, (None, None))
        shards.append(
            {"shard": name, "silent": index in dead, "heartbeat_at": _iso(beat),
             "cycle_at": _iso(cycle)}
        )  # fmt: skip
    lanes = {
        (f"{i}/{total}", kind): Lane(f"{i}/{total}", kind)
        for i in range(total)
        for kind, _ in LANES
    }
    stored = await db.get(AppSetting, KNOWN_KEY)
    known: dict[str, str] | None = dict(stored.value) if stored is not None else None
    layers: dict[Any, Any] = {}
    named: Any = {}
    if rows:
        policies = await db.scalars(select(Policy).where(Policy.settings.op("?")("poll_window")))
        layers = {pol.scope_key(p): p.settings for p in policies}
        named = await monpolicy.collection_layers(db)
    for r in rows:
        kind = "cli" if r["source"] == "cli" else "snmp"
        lane = lanes[(f"{r['node_id'] % total}/{total}", kind)]
        lane.items += 1
        interval = max(r["interval_s"], CLI_MIN_INTERVAL_S if kind == "cli" else 0)
        window = None
        if r["category"] not in weekly.CRITICAL:
            node_id = r["node_id"]
            if named and ("named", node_id) not in layers:
                layers[("named", node_id)] = monpolicy.linked_windows(
                    named, node_id, r["site_id"], r["role"], r["vendor"], r["batch"]
                )
            _, value = pol.inherited_value(layers, node_id, r["site_id"], r["role"], "poll_window")
            window = weekly.parse(value)
        previous = r["poll_slot_at"] or r["last_polled_at"]
        nominal = previous + timedelta(seconds=interval) if previous else r["created_at"]
        # an item activated after the collector started watching counts from that moment
        first = None if known is None else known.get(str(r["id"]), now.isoformat())
        since = datetime.fromisoformat(first) if first else None
        offset = phase_offset(r["host"], kind, interval) if settings.poller_spread_starts else None
        node = clean_name(r["display_name"]) or clean_name(r["sys_name"]) or r["host"]
        what = {
            "monitored_id": r["id"], "node_id": r["node_id"], "node": f"{node} ({r['host']})",
            "metric": r["metric_key"], "instance": r["instance"] or "", "interval_s": interval,
        }  # fmt: skip
        if r["last_polled_at"] and (
            lane.last_attempt_at is None or r["last_polled_at"] > lane.last_attempt_at
        ):
            lane.last_attempt_at = r["last_polled_at"]
        if r["last_at"] and (lane.last_valid_at is None or r["last_at"] > lane.last_valid_at):
            lane.last_valid_at = r["last_at"]
            value_said = r["last_text"] if r["last_text"] is not None else r["last_value"]
            lane.last_valid = {
                **what, "at": r["last_at"].isoformat(),
                "value": None if value_said is None else str(value_said), "unit": r["unit"],
            }  # fmt: skip
        if r["last_error"]:
            lane.failed.append({**what, "error": r["last_error"], "at": _iso(r["last_polled_at"])})
        if window is not None and not window.allows(now):
            lane.outside_window += 1
            due = deadline(nominal, interval, offset, window, max(now, since or now))
        else:
            due = deadline(nominal, interval, offset, window, since)
            if now > due + timedelta(seconds=GRACE_S[kind]):
                lane.overdue.append(
                    {**what, "due_at": due.isoformat(), "last_attempt_at":
                     _iso(r["last_polled_at"]), "last_valid_at": _iso(r["last_at"])}
                )  # fmt: skip
                continue
        if lane.next_due is None or due < lane.next_due:
            lane.next_due = due
    for lane in lanes.values():
        lane.overdue.sort(key=lambda x: x["due_at"])
    return Assessment(now, list(lanes.values()), shards, [r["id"] for r in rows])


# --- the decision ---------------------------------------------------------------------------


def last_signal(shard: dict[str, Any]) -> str | None:
    """The latest load report or cycle of a shard (what the database still keeps of it)."""
    return max(filter(None, (shard["heartbeat_at"], shard["cycle_at"])), default=None)


def began(a: Assessment) -> tuple[datetime | None, str]:
    """(since when the facts show the collection degraded, why that instant), or (None, "") when
    nothing saved dates it: a shard that never reported, or items never read. It is the moment the
    criterion was met, not the moment of the failure, and not the moment it was noticed."""
    found: list[tuple[datetime, str]] = []
    for shard in a.silent:
        if last := last_signal(shard):
            found.append(
                (datetime.fromisoformat(last) + timedelta(minutes=coverage.ALIVE_MIN),
                 f"se cumplieron {coverage.ALIVE_MIN} min sin señal del recolector "
                 f"{shard['shard']}")
            )  # fmt: skip
    for lane in a.overdue:
        margin = GRACE_S[lane.lane]
        found += [
            (datetime.fromisoformat(w["due_at"]) + timedelta(seconds=margin),
             f"se cumplieron {margin} s de margen sin una lectura que debía ejecutarse")
            for w in lane.overdue
            if w["last_attempt_at"]
        ]  # fmt: skip
    return min(found, default=(None, ""))


def _late(a: Assessment) -> dict[str, Any]:
    """The reads that were due and were not run, as the incident keeps them."""
    work_ = sorted((w for x in a.overdue for w in x.overdue), key=lambda w: w["due_at"])
    return {"work": work_[:MAX_LISTED], "expected_read_at": work_[0]["due_at"] if work_ else None}


def problems(a: Assessment) -> list[str]:
    out = []
    for shard in a.silent:
        last = last_signal(shard)
        said = f"última señal recibida el {at_words(last)}" if last else "nunca informó"
        out.append(
            f"El recolector {shard['shard']} no da señal desde hace más de "
            f"{coverage.ALIVE_MIN} min ({said})."
        )
    for lane in a.overdue:
        first = lane.overdue[0]
        out.append(
            f"{lane.name}: {len(lane.overdue)} lectura(s) vencida(s). La más antigua es "
            f"{first['metric']} {first['instance']} de {first['node']}, cada "
            f"{first['interval_s']} s: debía ejecutarse el {at_words(first['due_at'])}."
        )
    return out


def first_check(a: Assessment) -> str:
    if a.silent:
        shard = a.silent[0]["shard"]
        return (
            f"Compruebe que el servicio del recolector {shard} (zt-poller) esté en marcha y "
            f"revise su registro: {SERVICE_CHECK}."
        )
    if a.overdue:
        return (
            f"El recolector da señal pero no completa ese trabajo ({a.overdue[0].name}): revise "
            "sus cupos ocupados en «Cupos avanzados del recolector» y su registro: "
            f"{SERVICE_CHECK}."
        )
    return ""


def _affected(a: Assessment) -> list[str]:
    silent = {s["shard"] for s in a.silent}
    return [x.key for x in a.lanes if x.overdue or (x.shard in silent and x.items)]


def _proof(a: Assessment, keys: Sequence[str], since: datetime) -> tuple[list[str], list[str]]:
    """(evidence of the lanes recovered, what is still missing) for an incident's lanes."""
    lanes = {x.key: x for x in a.lanes}
    silent = {s["shard"] for s in a.silent}
    found, missing = [], []
    for key in keys:
        lane = lanes.get(key)
        if lane is None or not lane.items:
            continue
        if (
            not lane.overdue
            and lane.shard not in silent
            and lane.last_valid is not None
            and lane.last_valid_at is not None
            and lane.last_valid_at > since
        ):
            v = lane.last_valid
            shown = f"{v['value']} {v['unit'] or ''}".strip()
            found.append(
                f"{lane.name}: muestra válida de {v['metric']} {v['instance']} de {v['node']} "
                f"guardada el {at_words(v['at'])} (valor {shown})."
            )
        else:
            missing.append(f"{lane.name}: falta una muestra válida posterior a {at_words(since)}.")
    return found, missing


def step(a: Assessment, incident: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str]:
    """(the incident after this assessment, what changed: "" | opened | recovered | closed)."""
    open_now = incident is not None and incident.get("status") == "open"
    bad = problems(a)
    if not open_now:
        if not bad:
            return incident, ""
        affected = _affected(a)
        shards = {k.split(":")[0] for k in affected} | {s["shard"] for s in a.silent}
        since, basis = began(a)
        new = {
            "status": "open",
            "degraded_since": _iso(since),
            "since_basis": basis,
            "signals": [
                {"shard": s["shard"], "last_signal_at": last_signal(s)}
                for s in a.shards
                if s["shard"] in shards
            ],
            **_late(a),
            "detected_at": a.at.isoformat(),
            "lanes": affected,
            "reasons": bad,
            "first_check": first_check(a),
            "waiting": [],
        }
        return new, "opened"
    assert incident is not None  # noqa: S101 - open_now
    keys = list(dict.fromkeys([*incident["lanes"], *_affected(a)]))
    since = datetime.fromisoformat(incident["detected_at"])
    found, missing = _proof(a, keys, since)
    updated = {**incident, "lanes": keys, "waiting": missing}
    if bad:
        updated.update(reasons=bad, first_check=first_check(a))
        if not incident.get("expected_read_at") and a.overdue:
            updated.update(_late(a))  # the first read to fall due after the detection
        return updated, ""
    if missing:
        return updated, ""
    updated.update(status="recovered", closed_at=a.at.isoformat(), evidence=found)
    if found:
        return updated, "recovered"
    updated.update(status="closed")
    return updated, "closed"


@dataclass(slots=True)
class Verdict:
    assessment: Assessment
    incident: dict[str, Any] | None
    degraded: bool
    reasons: list[str]
    check: str

    def public(self) -> dict[str, Any]:
        return {
            "status": "degraded" if self.degraded else "ok",
            "assessed_at": self.assessment.at.isoformat(),
            "reasons": self.reasons,
            "first_check": self.check,
            "lanes": [x.public() for x in self.assessment.lanes],
            "shards": self.assessment.shards,
            "incident": self.incident,
        }


def verdict(a: Assessment, incident: dict[str, Any] | None) -> Verdict:
    """The decision for these facts and the incident kept so far. Pure."""
    after, _ = step(a, incident)
    open_now = after is not None and after["status"] == "open"
    reasons = problems(a)
    check = first_check(a)
    if open_now and not reasons:
        assert after is not None  # noqa: S101
        reasons = ["Sondeos pendientes de confirmar. " + " ".join(after["waiting"])]
        check = (
            "Espere el próximo sondeo; si ya pasó y falló, revise la consulta fallida en la "
            "tabla de carriles."
        )
    return Verdict(a, after, open_now, reasons, check)


async def stored_incident(db: AsyncSession) -> dict[str, Any] | None:
    row = await db.get(AppSetting, STATE_KEY)
    return dict(row.value) if row is not None else None


async def current(db: AsyncSession, settings: Settings) -> Verdict:
    return verdict(await assess(db, settings), await stored_incident(db))


async def _keep(db: AsyncSession, key: str, value: Any, description: str) -> None:
    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value, description=description))
    elif row.value != value:
        row.value = value


async def publish(db: AsyncSession, settings: Settings, node_id: int) -> str:
    """The collector's pass: keep the incident, and raise or close its one alert."""
    a = await assess(db, settings)
    stored = await db.get(AppSetting, KNOWN_KEY)
    # the first pass only takes note of what was already active; later arrivals are dated
    fresh = "" if stored is None else a.at.isoformat()
    before = {} if stored is None else dict(stored.value)
    await _keep(
        db, KNOWN_KEY, {str(i): before.get(str(i), fresh) for i in a.active},
        "poller: desde cuándo se ve activo cada ítem",
    )  # fmt: skip
    incident, change = step(a, await stored_incident(db))
    if incident is None:
        return change
    alerting = "alerting" in settings.module_names
    if change == "opened":
        message = " ".join(incident["reasons"])
        if alerting:
            alert = await service.open_alert(
                db, dedup_key=DEDUP, source="rule", severity="critical", title=TITLE,
                node_id=node_id, rule_key=RULE_KEY,
                detail={k: incident[k] for k in
                        ("degraded_since", "expected_read_at", "detected_at", "signals",
                         "reasons", "first_check")},
            )  # fmt: skip
            alert = alert or await service.get_open(db, DEDUP)
            incident["alert_id"] = alert.id if alert else None
        await emit(
            db, "system.poller.stalled", f"Sistema: {message}"[:500], node_id=node_id,
            severity="warn",
            data={"state": "active"} | {k: incident[k] for k in
                  ("degraded_since", "expected_read_at", "detected_at")},
        )  # fmt: skip
    elif change in ("recovered", "closed"):
        proof = (
            " ".join(incident["evidence"])
            or "No queda trabajo programado en lo afectado: no hay una muestra que lo confirme."
        )
        found = await service.get_open(db, DEDUP) if alerting else None
        if found is not None:
            found.detail = {**found.detail, "work_recovery": proof}
            await service.log_event(
                db, "evidence", proof, alert_id=found.id, node_id=node_id,
                severity=found.severity,
            )  # fmt: skip
            reason = (
                alert_closure.RECOVERED
                if change == "recovered"
                else alert_closure.CONFIG + "no queda trabajo programado en lo afectado"
            )
            await service.resolve(db, found, by="auto", reason=reason)
        await emit(
            db, "system.poller.stalled", f"Sistema: {proof}"[:500], node_id=node_id,
            data={"state": "recovered", "evidence": incident["evidence"]},
        )  # fmt: skip
    await _keep(db, STATE_KEY, incident, "poller: incidente de recolección")
    return change


__all__ = [
    "GRACE_S",
    "RULE_KEY",
    "assess",
    "current",
    "deadline",
    "publish",
    "step",
    "verdict",
]
