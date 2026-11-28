"""Evaluate the active items against their rules after each poller round (ADR-036 D1).

Reads what the poller already stored (``monitored_item.last_*``), so it never touches the network.
One alert per (item, metric): its severity follows the worst rule in breach; it resolves when every
rule of the side that opened it recovered (hysteresis). A breach that has not lasted ``for_s`` yet,
or that only one reading shows, is only remembered in memory (``pending``): a restart or a gap
without readings restarts those timers, never the alerts.

Only evidence closes an alert (ADR-090): a reading past the recovery limit, an answer of the node,
or a later reading of the port up for a linkDown trap. The one exception is an item that stopped
being monitored, closed with that reason and not as a recovery."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.alert_rules import Current, Decision, Rule, RuleSpec, decide
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, AlertRule, CatalogItem, MonitoredItem, Node, NodeComponent
from ztnms.core.series_enums import HEALTHY
from ztnms.modules.alerting import rules as ar
from ztnms.modules.alerting import service
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog
from ztnms.modules.discovery.status import WARN_AFTER_FAILURES

log = get_logger("ztnms.alerting")
NODE_HEALTHY = frozenset({"up", "warning"})
FRESH_FACTOR = 3  # a reading older than this many intervals is stale: it neither opens nor closes
MIN_FRESH_S = 600
# why an alert was resolved, as its history keeps it
RECOVERED = "volvió a su rango normal"
NOT_MONITORED = "el ítem ya no se monitorea"
PORT_READ_UP = "una lectura SNMP posterior muestra la interfaz arriba"
LINK_METRIC = "if.oper_status"


@dataclass(slots=True)
class PassStats:
    items: int = 0
    opened: int = 0
    changed: int = 0
    resolved: int = 0
    pending: int = 0
    skipped: int = 0
    errors: int = 0
    keys: list[str] = field(default_factory=list)


def item_key(item_id: int, metric: str) -> str:
    return f"item:{item_id}:{metric}"


def node_key(node_id: int) -> str:
    return f"node:{node_id}:status"


def unreadable(mon: MonitoredItem, now: float) -> str | None:
    """Why the stored reading can neither open nor close: never | error | stale (None: it can)."""
    if mon.last_at is None:
        return "never"
    if mon.last_error:
        return "error"
    asked = (mon.last_polled_at or mon.last_at).timestamp()
    if now - asked > max(FRESH_FACTOR * mon.interval_s, MIN_FRESH_S):
        return "stale"
    return None


def answered_since(node: Node, opened_at: datetime) -> bool:
    """Did the latest state check get an answer, after the alert opened? A refused or failed query
    leaves the node in «warning» too, and proves no recovery."""
    ok = node.mon_last_ok_at
    return ok is not None and ok > opened_at and ok == node.mon_status_at


def link_trap_index(alert: Alert) -> str | None:
    """The ifIndex of an alert opened by a linkDown trap (None for any other alert)."""
    if alert.source != "trap" or alert.detail.get("trap") != "linkDown":
        return None
    index = alert.detail.get("ifindex")
    return None if index is None else str(index)


async def port_reading(
    db: AsyncSession, node_id: int, ifindex: str
) -> tuple[MonitoredItem, CatalogItem] | None:
    """The monitored operational state of the interface a link trap names, if it is monitored."""
    row = (
        await db.execute(
            select(MonitoredItem, CatalogItem)
            .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
            .join(NodeComponent, NodeComponent.id == CatalogItem.component_id)
            .where(
                CatalogItem.node_id == node_id,
                CatalogItem.metric_key == LINK_METRIC,
                CatalogItem.gone_at.is_(None),
                MonitoredItem.enabled.is_(True),
                NodeComponent.snmp_index == ifindex,
                NodeComponent.valid_to.is_(None),
            )
            .order_by(MonitoredItem.last_at.desc().nulls_last())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row else None


def rules_for(
    defaults: list[RuleSpec],
    metric: str,
    attrs: dict[str, Any],
    profile_specs: list[RuleSpec],
    operator: list[AlertRule] | RuleIndex,
    node_id: int,
    item_id: int,
    batch: str | None = None,
) -> list[Rule]:
    """The rules in force for one metric of one item, every layer applied."""
    current = ar.merge(
        [
            ar.spec_rules(defaults, metric, source="default", prefix="default"),
            ar.device_rules(metric, attrs),
            ar.spec_rules(profile_specs, metric, source="vendor", prefix="vendor"),
        ]
    )
    # global < import batch < node < item (a batch layer only reaches the nodes of that batch)
    index = operator if isinstance(operator, RuleIndex) else RuleIndex(operator)
    for kind, scope_id in (("global", 0), ("lote", 0), ("node", node_id), ("item", item_id)):
        layer = index.layer(metric, kind, scope_id, batch)
        rules = [_db_rule(r) for r in layer if r.enabled]
        tomb = {(r.severity, r.op) for r in layer if not r.enabled}
        current = ar.apply_layer(current, rules, tomb)
    return current


def _db_rule(r: AlertRule) -> Rule:
    return Rule(
        key=f"db:{r.id}",
        metric=r.metric_key,
        op=r.op,
        trigger=r.trigger,
        recover=r.recover if r.recover is not None else r.trigger,
        for_s=r.for_s,
        severity=r.severity,
        title=r.name,
        source="custom",
    )


def batch_of(node: Node) -> str | None:
    batch = (node.attrs or {}).get("import_batch")
    return str(batch) if batch else None


async def operator_rules(db: AsyncSession) -> list[AlertRule]:
    """The operator's rules in force: the drafts of an import that was not confirmed are not."""
    return list((await db.execute(select(AlertRule).where(AlertRule.draft.is_(False)))).scalars())


class RuleIndex:
    """The operator's rules grouped once per pass by (metric, layer, scope), each group keeping the
    order of the original list (a later rule of the same slot in a layer still wins, as before).
    ``layer`` answers what the old per-item scan of the whole list answered."""

    def __init__(self, operator: list[AlertRule]) -> None:
        self._by: dict[tuple[str, str, object], list[AlertRule]] = {}
        for r in operator:
            if r.scope_kind == "global":
                scope: object = None
            elif r.scope_kind == "lote":
                scope = r.scope_value
            else:
                scope = r.scope_id
            self._by.setdefault((r.metric_key, r.scope_kind, scope), []).append(r)

    def layer(self, metric: str, kind: str, scope_id: int, batch: str | None) -> list[AlertRule]:
        if kind == "global":
            return self._by.get((metric, kind, None), [])
        if kind == "lote":
            return self._by.get((metric, kind, batch), []) if batch is not None else []
        return self._by.get((metric, kind, scope_id), [])


class Evaluator:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        defaults: list[RuleSpec] | None = None,
        profiles: Callable[[], Catalog] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.factory = factory
        self.defaults = defaults if defaults is not None else ar.load_defaults()
        self.profiles = profiles or (lambda: load_catalog(default_profiles_dir()))
        self.clock = clock
        self.pending: dict[str, float] = {}
        self.first_breach: dict[str, datetime] = {}  # reading that started each pending breach
        self.seen: dict[int, Any] = {}  # item_id -> last_at already evaluated

    # --- rules ---------------------------------------------------------------------------------

    def rules_for(
        self,
        metric: str,
        attrs: dict[str, Any],
        profile_specs: list[RuleSpec],
        operator: list[AlertRule] | RuleIndex,
        node_id: int,
        item_id: int,
        batch: str | None = None,
    ) -> list[Rule]:
        return rules_for(
            self.defaults, metric, attrs, profile_specs, operator, node_id, item_id, batch
        )

    _db_rule = staticmethod(_db_rule)

    # --- one pass --------------------------------------------------------------------------------

    async def run_once(self) -> PassStats:
        stats = PassStats()
        profiles = self.profiles()
        async with self.factory() as db:
            operator = RuleIndex(await operator_rules(db))  # indexed once per pass
            open_alerts = {
                a.dedup_key: a
                for a in (
                    await db.execute(select(Alert).where(Alert.state.in_(service.OPEN_STATES)))
                ).scalars()
            }
            rows = (
                await db.execute(
                    select(MonitoredItem, CatalogItem, Node)
                    .join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .join(Node, Node.id == CatalogItem.node_id)
                    .where(MonitoredItem.enabled.is_(True), CatalogItem.gone_at.is_(None))
                )
            ).all()
            live_keys: set[str] = set()
            now = self.clock()
            for mon, item, node in rows:
                key = item_key(item.id, item.metric_key)
                live_keys.add(key)
                try:
                    await self._item(db, stats, key, mon, item, node, profiles, operator,
                                     open_alerts, now)  # fmt: skip
                except Exception as exc:  # one bad item must never stop the pass
                    stats.errors += 1
                    log.warning("alert_item_failed", item_id=item.id, error=type(exc).__name__)
            await self._nodes(db, stats, operator, open_alerts, now)
            await self._links(db, stats, open_alerts, now)
            for key in [k for k in self.pending if k.startswith("item:") and k not in live_keys]:
                self._forget(key)
            # items no longer monitored (deactivated, gone from the device): close their alerts
            for key, alert in list(open_alerts.items()):
                if key.startswith("item:") and key not in live_keys:
                    await service.resolve(db, alert, by="auto", reason=NOT_MONITORED)
                    stats.resolved += 1
                    open_alerts.pop(key, None)
            await db.commit()
        return stats

    async def _item(
        self,
        db: AsyncSession,
        stats: PassStats,
        key: str,
        mon: MonitoredItem,
        item: CatalogItem,
        node: Node,
        profiles: Catalog,
        operator: RuleIndex,
        open_alerts: dict[str, Alert],
        now: float,
    ) -> None:
        stats.items += 1
        why_not = unreadable(mon, now)
        if why_not is not None:
            stats.skipped += 1  # nothing valid and recent: silence never opens or closes
            if why_not == "stale":
                self._forget(key)  # a breach not seen for that long did not «last» through it
            return
        if self.seen.get(item.id) == mon.last_at and key not in self.pending:
            return  # same reading as the last pass
        self.seen[item.id] = mon.last_at
        profile = profiles.get(node.profile_id or "")
        rules = self.rules_for(
            item.metric_key, item.attrs or {}, list(profile.alerts) if profile else [], operator,
            node.id, item.id, batch_of(node),
        )  # fmt: skip
        if not rules:
            return
        current_alert = open_alerts.get(key)
        decision = decide(
            rules,
            mon.last_value if item.value_type not in ("enum", "text") else None,
            mon.last_text if item.value_type in ("enum", "text") else None,
            HEALTHY.get(item.metric_key),
            Current(current_alert.severity, current_alert.rule_key) if current_alert else None,
            self.pending.get(key),
            now,
        )
        decision = self._confirmed(key, decision, mon.last_at)
        label = node.label
        await self._apply(db, stats, key, decision, current_alert, open_alerts, node, item,
                          mon.last_value, mon.last_text, label)  # fmt: skip

    def _forget(self, key: str) -> None:
        self.pending.pop(key, None)
        self.first_breach.pop(key, None)

    def _confirmed(self, key: str, decision: Decision, read_at: datetime | None) -> Decision:
        """A rule with a minimum duration needs a second reading: time passing over one reading
        shows nothing about how long the breach lasted."""
        if decision.action == "pending" and read_at is not None:
            self.first_breach.setdefault(key, read_at)
        elif (
            decision.action == "open"
            and decision.rule is not None
            and decision.rule.for_s > 0
            and self.first_breach.get(key, read_at) == read_at
        ):
            if read_at is not None:
                self.first_breach[key] = read_at
            return Decision("pending", pending_since=decision.pending_since)
        return decision

    async def _links(
        self,
        db: AsyncSession,
        stats: PassStats,
        open_alerts: dict[str, Alert],
        now: float,
    ) -> None:
        """A linkDown trap alert whose linkUp never came: a later reading of the port up closes
        it. A reading taken before the last linkDown proves nothing about it."""
        for key, alert in list(open_alerts.items()):
            index = link_trap_index(alert)
            if index is None or alert.node_id is None:
                continue
            found = await port_reading(db, alert.node_id, index)
            if found is None:
                continue
            mon = found[0]
            if (
                unreadable(mon, now) is None
                and mon.last_at is not None
                and mon.last_at > alert.last_seen_at
                and mon.last_text in HEALTHY[LINK_METRIC]
            ):
                await service.resolve(
                    db, alert, by="auto", reason=PORT_READ_UP, value=mon.last_value
                )
                open_alerts.pop(key, None)
                stats.resolved += 1

    async def _apply(
        self,
        db: AsyncSession,
        stats: PassStats,
        key: str,
        decision: Decision,
        current_alert: Alert | None,
        open_alerts: dict[str, Alert],
        node: Node,
        item: Any,
        value: float | None,
        value_text: str | None,
        label: str,
    ) -> None:
        if decision.action == "pending" and decision.pending_since is not None:
            self.pending[key] = decision.pending_since
            stats.pending += 1
        elif decision.action == "open" and decision.rule and decision.severity:
            self._forget(key)
            where = f"{label} {item.instance}".strip()
            alert = await service.open_alert(
                db,
                dedup_key=key,
                source="rule",
                severity=decision.severity,
                title=f"{decision.rule.title} — {where}",
                node_id=node.id,
                item_id=item.id,
                rule_key=decision.rule.key,
                detail={
                    "metric": item.metric_key,
                    "instance": item.instance,
                    "unit": item.unit,
                    "state": value_text,
                    "trigger": decision.rule.trigger,
                    "recover": decision.rule.recover,
                    "rule_source": decision.rule.source,
                },
                value=value,
            )
            if alert is not None:
                open_alerts[key] = alert
                stats.opened += 1
                stats.keys.append(key)
        elif (
            decision.action == "change"
            and current_alert is not None
            and decision.rule
            and decision.severity
        ):
            await service.change_severity(
                db, current_alert, decision.severity, rule_key=decision.rule.key, value=value
            )
            stats.changed += 1
        elif decision.action == "resolve" and current_alert is not None:
            self._forget(key)
            await service.resolve(db, current_alert, by="auto", reason=RECOVERED, value=value)
            open_alerts.pop(key, None)
            stats.resolved += 1
        elif decision.action == "none":
            if decision.pending_since is None:
                self._forget(key)
            if current_alert is not None:
                current_alert.last_seen_at = datetime.now(UTC)
                current_alert.value = value
                if decision.rule is not None:  # the breach may have moved to the other side
                    current_alert.rule_key = decision.rule.key

    async def _nodes(
        self,
        db: AsyncSession,
        stats: PassStats,
        operator: RuleIndex,
        open_alerts: dict[str, Alert],
        now: float,
    ) -> None:
        """Repeated SNMP silence still alerts without labelling the node as physically down."""
        for node in (await db.execute(select(Node))).scalars():
            if node.mon_status == "unmonitored":
                continue  # no reading: neither open nor close
            rules = self.rules_for("node.status", {}, [], operator, node.id, 0, batch_of(node))
            if not rules:
                continue
            state = node.mon_status
            if state == "warning" and node.mon_fail_count >= WARN_AFTER_FAILURES:
                state = "snmp_silent"
            key = node_key(node.id)
            current_alert = open_alerts.get(key)
            if (
                current_alert is not None
                and state in NODE_HEALTHY
                and not answered_since(node, current_alert.opened_at)
            ):
                continue  # «warning» without an answer: no evidence either way
            decision = decide(
                rules, None, state, NODE_HEALTHY,
                Current(current_alert.severity) if current_alert else None,
                self.pending.get(key), now,
            )  # fmt: skip
            label = node.label
            await self._apply(
                db, stats, key, decision, current_alert, open_alerts, node,
                _VirtualItem(), None, state, label,
            )  # fmt: skip


class _VirtualItem:
    """Stands in for a catalog item in node-level alerts."""

    id = None
    metric_key = "node.status"
    instance = ""
    unit = None
