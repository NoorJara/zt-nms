"""Evaluate the active items against their rules after each poller round (ADR-036 D1).

Reads what the poller already stored (``monitored_item.last_*``), so it never touches the network.
One alert per (item, metric): its severity follows the worst rule in breach; it resolves when every
rule recovered (hysteresis). A breach that has not lasted ``for_s`` yet is only remembered in memory
(``pending``): a restart restarts those timers, never the alerts."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.alert_rules import Current, Rule, RuleSpec, decide
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, AlertRule, CatalogItem, MonitoredItem, Node
from ztnms.core.series_enums import HEALTHY
from ztnms.modules.alerting import rules as ar
from ztnms.modules.alerting import service
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog
from ztnms.modules.discovery.status import WARN_AFTER_FAILURES

log = get_logger("ztnms.alerting")
NODE_HEALTHY = frozenset({"up", "warning"})
FRESH_FACTOR = 3  # a reading older than this many intervals is stale: it neither opens nor closes
MIN_FRESH_S = 600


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


def _batch_of(node: Node) -> str | None:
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
        current = ar.merge(
            [
                ar.spec_rules(self.defaults, metric, source="default", prefix="default"),
                ar.device_rules(metric, attrs),
                ar.spec_rules(profile_specs, metric, source="vendor", prefix="vendor"),
            ]
        )
        # global < import batch < node < item (a batch layer only reaches the nodes of that batch)
        index = operator if isinstance(operator, RuleIndex) else RuleIndex(operator)
        for kind, scope_id in (("global", 0), ("lote", 0), ("node", node_id), ("item", item_id)):
            layer = index.layer(metric, kind, scope_id, batch)
            rules = [self._db_rule(r) for r in layer if r.enabled]
            tomb = {(r.severity, r.op) for r in layer if not r.enabled}
            current = ar.apply_layer(current, rules, tomb)
        return current

    @staticmethod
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
            # items no longer monitored (deactivated, gone from the device): close their alerts
            for key, alert in list(open_alerts.items()):
                if key.startswith("item:") and key not in live_keys:
                    await service.resolve(db, alert, by="auto", reason="el ítem ya no se monitorea")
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
        if mon.last_at is None or mon.last_error:
            stats.skipped += 1  # nothing (valid) was read: silence never opens or closes
            return
        age = (mon.last_polled_at or mon.last_at).timestamp()
        if now - age > max(FRESH_FACTOR * mon.interval_s, MIN_FRESH_S):
            stats.skipped += 1  # stale: the poller stopped reading it
            return
        if self.seen.get(item.id) == mon.last_at and key not in self.pending:
            return  # same reading as the last pass
        self.seen[item.id] = mon.last_at
        profile = profiles.get(node.profile_id or "")
        rules = self.rules_for(
            item.metric_key, item.attrs or {}, list(profile.alerts) if profile else [], operator,
            node.id, item.id, _batch_of(node),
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
        label = node.label
        await self._apply(db, stats, key, decision, current_alert, open_alerts, node, item,
                          mon.last_value, mon.last_text, label)  # fmt: skip

    async def _apply(
        self,
        db: AsyncSession,
        stats: PassStats,
        key: str,
        decision: Any,
        current_alert: Alert | None,
        open_alerts: dict[str, Alert],
        node: Node,
        item: Any,
        value: float | None,
        value_text: str | None,
        label: str,
    ) -> None:
        if decision.action == "pending":
            self.pending[key] = decision.pending_since
            stats.pending += 1
        elif decision.action == "open" and decision.rule is not None:
            self.pending.pop(key, None)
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
        elif decision.action == "change" and current_alert is not None and decision.rule:
            await service.change_severity(
                db, current_alert, decision.severity, rule_key=decision.rule.key, value=value
            )
            stats.changed += 1
        elif decision.action == "resolve" and current_alert is not None:
            self.pending.pop(key, None)
            await service.resolve(
                db, current_alert, by="auto", reason="volvió a su rango normal", value=value
            )
            open_alerts.pop(key, None)
            stats.resolved += 1
        elif decision.action == "none":
            if decision.pending_since is None:
                self.pending.pop(key, None)
            if current_alert is not None:
                current_alert.last_seen_at = datetime.now(UTC)
                current_alert.value = value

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
            rules = self.rules_for("node.status", {}, [], operator, node.id, 0, _batch_of(node))
            if not rules:
                continue
            state = node.mon_status
            if state == "warning" and node.mon_fail_count >= WARN_AFTER_FAILURES:
                state = "snmp_silent"
            key = node_key(node.id)
            current_alert = open_alerts.get(key)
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
