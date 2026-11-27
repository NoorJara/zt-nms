"""One filtered view of the alerts, shared by the home page, the assistant and the alerts screen.

Permissions, scope, state, time window and alarm type are applied BEFORE counting, ordering and
paginating, so a total, its examples, its citations and the «Ver alertas» link always describe the
same set. The type of an alarm comes from what zt-nms stored about it (the metric of its item, the
rule that opened it, M17's correlation), never from its wording; only a type nobody can resolve is
searched as text, and the caller says so.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, false, func, or_, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Alert, AlertRule, CatalogItem, Node, Site

LOOP_RULE = "l2-correlation-v1"  # M17 correlated incidents
TRAP_RULE_PREFIX = "traprule:"  # alarms opened by an operator's trap rule
OPEN = ("active", "acknowledged")
VIEWS = (
    "abiertas", "recientes", "resueltas", "pendientes", "reconocidas", "ventana", "todas",
    "historial",  # every resolved alert, however old
)  # fmt: skip
RECENT = timedelta(hours=24)
HISTORY = timedelta(days=7)
MAX_MATCHES = 20000


@dataclass(frozen=True, slots=True)
class Family:
    key: str
    label: str
    pattern: str  # how a question names it
    metrics: tuple[str, ...] = ()  # metric_key prefixes of the items that raise it
    rules: tuple[int, ...] = ()  # operator trap rules of this type

    def named_in(self, question: str) -> bool:
        return re.search(self.pattern, plain(question), re.I) is not None


def plain(value: str) -> str:
    """Lower case without accents: how names and questions are compared."""
    folded = unicodedata.normalize("NFKD", value)
    return "".join(c for c in folded if not unicodedata.combining(c)).casefold().strip()


# the order matters when a label is chosen for an alarm: the first prefix that matches wins
BUILTIN: tuple[Family, ...] = (
    Family("bgp", "BGP", r"\bbgp\b", ("bgp.",)),
    Family("ospf", "OSPF", r"\bospf\b", ("ospf.",)),
    Family("ldp", "LDP", r"\bldp\b", ("mpls.ldp",)),
    Family("lldp", "LLDP", r"\blldp\b", ("lldp.",)),
    Family("pw", "Pseudowire", r"pseudo ?wires?|\bpw\b", ("mpls.pw",)),
    Family("tunnel", "Túnel MPLS", r"\btunel(es)?\b", ("mpls.tunnel",)),
    Family("vrf", "VRF", r"\bvrfs?\b", ("mpls.vrf",)),
    Family("if", "Interfaz", r"\binterfaz\b|\binterfaces\b|\blinkdown\b", ("if.",)),
    Family("optic", "Óptica", r"\boptic[ao]s?\b|\bpotencia\b|transceptor", ("optic.",)),
    Family("radio", "Radio", r"\bradio\b|microondas", ("radio.",)),
    Family("temp", "Temperatura", r"temperatura", ("sensor.temperature",)),
    Family("sys", "CPU y memoria", r"\bcpu\b|memoria", ("cpu.", "mem.")),
    Family("node", "Nodo sin respuesta", r"nodos? sin respuesta", ("node.status",)),
    Family("macflap", "MAC flapping", r"mac[ -]*flap\w*|\bflapping\b|movimientos? de mac"),
    Family("loop", "Loop L2", r"\bloops?\b|\blazos?\b|\bbucles?\b"),
)


@dataclass(frozen=True, slots=True)
class TrapType:
    """What the type catalogue needs to know about an operator's trap rule."""

    id: int
    name: str
    family: str
    enabled: bool


async def trap_types(db: AsyncSession) -> list[TrapType]:
    try:
        async with db.begin_nested():
            rows = await db.execute(
                text("SELECT id, name, family, enabled FROM trap_rule ORDER BY id")
            )
            return [TrapType(r.id, r.name, r.family or "", r.enabled) for r in rows]
    except ProgrammingError:  # the table belongs to a newer schema: no trap rules then
        return []


def catalogue(rules: Sequence[TrapType]) -> list[Family]:
    """The built-in types, each with the trap rules that name it, plus the operator's own types."""
    families = {f.key: f for f in BUILTIN}
    for rule in rules:
        said = f"{rule.family} {rule.name}"
        own = rule.family.strip()
        hit = next((f for f in BUILTIN if own and f.named_in(own)), None) or (
            None if own else next((f for f in BUILTIN if f.named_in(said)), None)
        )
        if hit is not None:
            key = hit.key
        else:
            label = own or rule.name
            key = f"tr:{plain(label)}"
            families.setdefault(key, Family(key, label, rf"\b{re.escape(plain(label))}\b"))
        families[key] = replace(families[key], rules=(*families[key].rules, rule.id))
    return list(families.values())


def family_named(question: str, families: Sequence[Family]) -> Family | None:
    """The type a question names; the operator's own types first (they are the most specific)."""
    own = [f for f in families if f.key.startswith("tr:") and f.named_in(question)]
    if own:
        return max(own, key=lambda f: len(f.label))
    return next((f for f in families if f.named_in(question)), None)


@dataclass(frozen=True, slots=True)
class AlertFilter:
    view: str = "abiertas"
    hours: int | None = None  # the window of «ventana»
    site_id: int | None = None
    node_id: int | None = None
    alert_id: int | None = None
    family: str | None = None
    text: str | None = None  # only when no stored type matches: searched in the title
    severity: str | None = None
    node_text: str | None = None  # name or address of the device
    opened_from: datetime | None = None  # the date range of the full history (opening time)
    opened_before: datetime | None = None

    def without_type(self) -> AlertFilter:
        return replace(self, family=None, text=None)


def family_condition(family: Family) -> Any:
    """SQL: the alarm belongs to this type, by its stored provenance."""
    any_of: list[Any] = []
    for prefix in family.metrics:
        any_of.append(
            Alert.item_id.in_(
                select(CatalogItem.id).where(CatalogItem.metric_key.startswith(prefix))
            )
        )
        any_of.append(
            Alert.rule_key.in_(
                select(func.concat("db:", AlertRule.id)).where(
                    AlertRule.metric_key.startswith(prefix)
                )
            )
        )
    if family.key == "node":
        any_of.append(Alert.dedup_key.like("node:%:status"))
    if family.key == "if":  # the linkDown trap of the receiver
        any_of.append(Alert.dedup_key.like("trap:%:link:%"))
    if family.key == "loop":
        any_of.append(Alert.rule_key == LOOP_RULE)
    if family.rules:
        any_of.append(Alert.rule_key.in_([f"{TRAP_RULE_PREFIX}{i}" for i in family.rules]))
    return or_(*any_of) if any_of else false()


def _in_site(site_id: int) -> Any:
    # a loop incident has no node: its dedup key carries the site
    return or_(Node.site_id == site_id, Alert.dedup_key.like(f"trap:loop:{site_id}:%"))


def view_condition(view: str, now: datetime, hours: int | None = None) -> Any:
    if view == "pendientes":
        return Alert.state == "active"
    if view == "reconocidas":
        return Alert.state == "acknowledged"
    if view == "resueltas":
        return and_(Alert.state == "resolved", Alert.resolved_at >= now - HISTORY)
    if view == "resueltas_24h":
        return and_(Alert.state == "resolved", Alert.resolved_at >= now - RECENT)
    if view == "recientes":
        return or_(Alert.state != "resolved", view_condition("resueltas_24h", now))
    if view == "ventana":  # opened or resolved inside the window asked for
        since = now - timedelta(hours=hours or 24)
        return or_(Alert.opened_at >= since, Alert.resolved_at >= since)
    if view == "todas":
        return Alert.id.is_not(None)
    if view == "historial":
        return Alert.state == "resolved"
    return Alert.state != "resolved"  # «abiertas»: open now, however old


def scope_conditions(flt: AlertFilter, families: Sequence[Family]) -> list[Any]:
    """Everything but state and time: scope, type and severity (needs an outer join with Node)."""
    out: list[Any] = []
    if flt.alert_id:
        return [Alert.id == flt.alert_id]
    if flt.node_id:
        out.append(Alert.node_id == flt.node_id)
    if flt.site_id:
        out.append(_in_site(flt.site_id))
    if flt.family:
        family = next((f for f in families if f.key == flt.family), None)
        out.append(family_condition(family) if family else false())
    if flt.text:
        escaped = flt.text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        out.append(Alert.title.ilike(f"%{escaped}%", escape="\\"))
    if flt.severity:
        out.append(Alert.severity == flt.severity)
    if flt.node_text:
        like = f"%{flt.node_text}%"
        out.append(
            or_(
                Node.display_name.ilike(like),
                Node.sys_name.ilike(like),
                func.text(Node.mgmt_ip).like(like),
            )
        )
    if flt.opened_from:
        out.append(Alert.opened_at >= flt.opened_from)
    if flt.opened_before:
        out.append(Alert.opened_at < flt.opened_before)
    return out


ORDER = (
    case((Alert.state == "active", 0), (Alert.state == "acknowledged", 1), else_=2),
    case((Alert.severity == "critical", 0), (Alert.severity == "warning", 1), else_=2),
    Alert.opened_at.desc(),
    Alert.id.desc(),
)

RESOLVED_ORDER = Alert.resolved_at.desc()


def type_label(
    metric: str | None, rule_key: str | None, dedup: str, families: Sequence[Family]
) -> str:
    key = rule_key or ""
    if key.startswith(TRAP_RULE_PREFIX):
        number = key.removeprefix(TRAP_RULE_PREFIX)
        owner = next((f for f in families if any(str(i) == number for i in f.rules)), None)
        return owner.label if owner else "Regla de trap"
    if key == LOOP_RULE:
        return "Loop L2"
    if metric:
        for family in families:
            if any(metric.startswith(p) for p in family.metrics):
                return family.label
    if dedup.startswith("node:"):
        return "Nodo sin respuesta"
    if dedup.startswith("trap:") and ":link:" in dedup:
        return "Interfaz"
    return "Otras"


def _head(title: str) -> str:
    """«Sesión BGP caída — host peer» → «Sesión BGP caída»: the failure without its instance."""
    return title.split(" — ")[0].strip()[:90]


async def search(
    db: AsyncSession,
    flt: AlertFilter,
    *,
    now: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
    families: Sequence[Family] | None = None,
) -> dict[str, Any]:
    """Counts, grouping over ALL matches and one ordered page of the filtered set."""
    now = now or datetime.now(UTC)
    families = families if families is not None else catalogue(await trap_types(db))
    scope = scope_conditions(flt, families)
    condition = (
        Alert.id == flt.alert_id if flt.alert_id else view_condition(flt.view, now, flt.hours)
    )

    def joined(stmt: Any) -> Any:
        return stmt.outerjoin(Node, Node.id == Alert.node_id).where(*scope)

    counts: dict[str, int] = {}
    for key in ("abiertas", "pendientes", "reconocidas", "recientes", "resueltas_24h",
                "resueltas"):  # fmt: skip
        stmt = joined(select(func.count()).select_from(Alert)).where(view_condition(key, now))
        counts[key] = int((await db.execute(stmt)).scalar_one())
    matches = (
        await db.execute(
            joined(
                select(
                    Alert.severity, Alert.state, Alert.title, Alert.rule_key, Alert.dedup_key,
                    Alert.opened_at, CatalogItem.metric_key, Node.site_id,
                )
            )
            .outerjoin(CatalogItem, CatalogItem.id == Alert.item_id)
            .where(condition)
            .limit(MAX_MATCHES)
        )
    ).all()  # fmt: skip
    total = int(
        (
            await db.execute(joined(select(func.count()).select_from(Alert)).where(condition))
        ).scalar_one()
    )
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    by_type: Counter[str] = Counter()
    by_failure: dict[str, Counter[str]] = {}
    for m in matches:
        by_type[type_label(m.metric_key, m.rule_key, m.dedup_key, families)] += 1
        site = sites.get(m.site_id) if m.site_id else None
        by_failure.setdefault(_head(m.title), Counter())[site.name if site else "sin sitio"] += 1
    rows = (
        await db.execute(
            joined(select(Alert, Node, CatalogItem.metric_key))
            .outerjoin(CatalogItem, CatalogItem.id == Alert.item_id)
            .where(condition)
            .order_by(*((RESOLVED_ORDER,) if flt.view == "historial" else ORDER), Alert.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "total": total,
        "counts": counts,
        "by_type": by_type.most_common(),
        "by_failure": sorted(
            ((name, sum(c.values()), c.most_common()) for name, c in by_failure.items()),
            key=lambda row: (-row[1], row[0]),
        ),
        "severities": Counter(m.severity for m in matches),
        "open": sum(1 for m in matches if m.state in OPEN),
        "oldest": min((m.opened_at for m in matches), default=None),
        "rows": [_row(alert, node, metric, sites, families, now) for alert, node, metric in rows],
    }


ATTENTION = {"active": "Pendiente", "acknowledged": "Reconocida", "resolved": "Resuelta"}


def _row(
    alert: Alert,
    node: Node | None,
    metric: str | None,
    sites: dict[int, Site],
    families: Iterable[Family],
    now: datetime,
) -> dict[str, Any]:
    stored = alert.detail.get("site_id") if alert.node_id is None else None
    site = sites.get(node.site_id if node is not None else int(stored or 0))
    resolver = alert.resolved_by
    if alert.state == "resolved":
        who = "automática" if resolver == "auto" else resolver
    else:
        who = alert.acked_by
    return {
        "id": alert.id,
        "title": alert.title,
        "severity": alert.severity,
        "state": alert.state,
        "attention": ATTENTION.get(alert.state, alert.state),
        "responsible": who,
        "acked_by": alert.acked_by,
        "acked_at": alert.acked_at,
        "since": alert.opened_at,
        "last_seen": alert.last_seen_at,
        "age_s": max(0, int((now - alert.opened_at).total_seconds())),
        "resolved_at": alert.resolved_at,
        "resolved_by": alert.resolved_by,
        "node_id": node.id if node is not None else None,
        "node_name": node.shown_name if node is not None else None,
        "node_ip": str(node.mgmt_ip) if node is not None else None,
        "site": site.name if site is not None else None,
        "type": type_label(metric, alert.rule_key, alert.dedup_key, list(families)),
        "detail": alert.detail,
        "rule_key": alert.rule_key,
        "source": alert.source,
        "root_cause": alert.root_cause,
    }
