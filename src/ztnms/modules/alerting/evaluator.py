"""Evaluate the active items against their rules after each poller round (ADR-036 D1).

Reads what the poller already stored (``monitored_item.last_*``), so it never touches the network.
One alert per (item, metric): its severity follows the worst rule in breach; it resolves when every
rule of the side that opened it recovered (hysteresis). A breach that has not lasted ``for_s`` yet,
or that only one reading shows, is only remembered in memory (``pending``): a restart or a gap
without readings restarts those timers, never the alerts.

Only evidence is a recovery (ADR-090, ADR-091): a reading that meets the criterion which held the
alert, an answer of the node, or a later reading of the port up for a linkDown trap. An item that
stops being monitored, or a rule that is disabled, deleted, replaced or relaxed, closes it with
that action as the reason, never as a recovery."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import alert_closure
from ztnms.core import diagnosis as diagnosis_store
from ztnms.core.alert_rules import Current, Decision, Rule, RuleSpec, decide
from ztnms.core.logging import get_logger
from ztnms.core.models import Alert, AlertRule, CatalogItem, MonitoredItem, Node
from ztnms.core.series_enums import HEALTHY
from ztnms.modules.alerting import holding, link_port, service
from ztnms.modules.alerting import rules as ar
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


def closing_reason(
    held: holding.Holding | None,
    rules: list[Rule],
    operator: list[AlertRule],
    metric: str,
    value: float | None,
    text_value: str | None,
    readable: bool,
) -> str:
    """What gets written when the rules in force no longer hold an alert: the reading recovered
    it, or the configuration let it go. The screens announce it with this same function."""
    stateful = text_value is not None
    healthy = NODE_HEALTHY if metric == "node.status" else HEALTHY.get(metric)
    if held and readable and holding.meets(held, None if stateful else value, text_value, healthy):
        return alert_closure.RECOVERED
    if held:
        done = holding.changes(held, rules, operator, metric)
    elif not rules:
        done = ["ya no hay una regla vigente para esta alarma"]
    else:
        done = []
    return alert_closure.CONFIG + "; ".join(done) if done else alert_closure.NO_CRITERION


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
        self.seen: dict[int, Any] = {}  # item_id -> (last_at, rules signature) already evaluated
        self.operator: list[AlertRule] = []  # the rules of the pass in progress
        self.signature = 0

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
        # what was «already evaluated» only holds if the pass is committed
        kept = dict(self.seen), dict(self.pending), dict(self.first_breach)
        try:
            return await self._pass()
        except BaseException:
            self.seen, self.pending, self.first_breach = kept
            raise

    @asynccontextmanager
    async def _guard(
        self,
        db: AsyncSession,
        key: str,
        stats: PassStats,
        open_alerts: dict[str, Alert],
    ) -> AsyncIterator[None]:
        """A savepoint around what one key writes: if it fails, only that is undone."""
        before = open_alerts.get(key)
        pending, first = self.pending.get(key), self.first_breach.get(key)
        counted = stats.opened, stats.resolved, stats.changed, len(stats.keys)
        try:
            async with db.begin_nested():
                yield
        except Exception:
            self._forget(key)
            if pending is not None:
                self.pending[key] = pending
            if first is not None:
                self.first_breach[key] = first
            stats.opened, stats.resolved, stats.changed = counted[:3]
            del stats.keys[counted[3] :]
            if before is None:
                open_alerts.pop(key, None)
            else:
                await db.refresh(before)  # the rollback expired it
                open_alerts[key] = before
            raise

    def _writing(
        self,
        db: AsyncSession,
        key: str,
        stats: PassStats,
        open_alerts: dict[str, Alert],
        decision: Decision,
        current_alert: Alert | None,
    ) -> AbstractAsyncContextManager[None]:
        """The savepoint costs two round trips: only for decisions that write."""
        if current_alert is None and decision.action in ("none", "pending"):
            return nullcontext()
        return self._guard(db, key, stats, open_alerts)

    async def _pass(self) -> PassStats:
        stats = PassStats()
        profiles = self.profiles()
        async with self.factory() as db:
            self.operator = await operator_rules(db)
            # a changed rule re-evaluates the readings already seen
            self.signature = hash(
                tuple(
                    sorted(
                        (r.id, r.enabled, r.metric_key, r.scope_kind, r.scope_id,
                         r.scope_value or "", r.op, r.severity, str(r.trigger), str(r.recover),
                         r.for_s)
                        for r in self.operator
                    )
                )
            )  # fmt: skip
            operator = RuleIndex(self.operator)  # indexed once per pass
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
                mon_item_id = item.id
                try:
                    await self._item(db, stats, key, mon, item, node, profiles, operator,
                                     open_alerts, now)  # fmt: skip
                except Exception as exc:  # one bad item must never stop the pass
                    self.seen.pop(mon_item_id, None)  # not evaluated: again next pass
                    stats.errors += 1
                    log.warning("alert_item_failed", item_id=item.id, error=type(exc).__name__)
            await self._nodes(db, stats, operator, open_alerts, now)
            for key in [k for k in self.pending if k.startswith("item:") and k not in live_keys]:
                self._forget(key)
            # items no longer monitored (deactivated, gone from the device): close their alerts
            for key, alert in list(open_alerts.items()):
                if key.startswith("item:") and key not in live_keys:
                    try:
                        async with self._guard(db, key, stats, open_alerts):
                            reason = await self._why_not_monitored(db, alert)
                            await service.resolve(db, alert, by="auto", reason=reason)
                            stats.resolved += 1
                            open_alerts.pop(key, None)
                    except Exception as exc:
                        stats.errors += 1
                        log.warning("alert_close_failed", key=key, error=type(exc).__name__)
            links = sorted(
                a.id for a in open_alerts.values() if link_port.trap_index(a) is not None
            )
            await db.commit()
        await self._links(stats, links, now)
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
        current_alert = open_alerts.get(key)

        def in_force() -> list[Rule]:
            profile = profiles.get(node.profile_id or "")
            return self.rules_for(
                item.metric_key, item.attrs or {}, list(profile.alerts) if profile else [],
                operator, node.id, item.id, batch_of(node),
            )  # fmt: skip

        # with no rule left there is nothing to wait a reading for
        rules = in_force() if current_alert is not None else None
        if current_alert is not None and not rules:
            async with self._guard(db, key, stats, open_alerts):
                await self._close(db, stats, key, current_alert, open_alerts, [], item.metric_key,
                                  mon.last_value, mon.last_text,
                                  unreadable(mon, now) is None)  # fmt: skip
            return
        why_not = unreadable(mon, now)
        if why_not is not None:
            stats.skipped += 1  # nothing valid and recent: silence never opens or closes
            if why_not == "stale":
                self._forget(key)  # a breach not seen for that long did not «last» through it
            return
        seen = (mon.last_at, self.signature)
        if self.seen.get(item.id) == seen and key not in self.pending:
            return  # same reading and same rules as the last pass
        self.seen[item.id] = seen
        if rules is None:
            rules = in_force()
        if not rules:
            return
        held = (current_alert.detail.get("holding") or {}) if current_alert else {}
        decision = decide(
            rules,
            mon.last_value if item.value_type not in ("enum", "text") else None,
            mon.last_text if item.value_type in ("enum", "text") else None,
            HEALTHY.get(item.metric_key),
            Current(current_alert.severity, current_alert.rule_key, held.get("op"))
            if current_alert
            else None,
            self.pending.get(key),
            now,
        )
        decision = self._confirmed(key, decision, mon.last_at)
        label = node.label
        async with self._writing(db, key, stats, open_alerts, decision, current_alert):
            await self._apply(db, stats, key, decision, current_alert, open_alerts, node, item,
                              mon.last_value, mon.last_text, label, rules)  # fmt: skip

    async def _why_not_monitored(self, db: AsyncSession, alert: Alert) -> str:
        """Which action took the item of this alert out of the monitoring."""
        row = (
            await db.execute(
                select(CatalogItem.gone_at, MonitoredItem.enabled)
                .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
                .where(CatalogItem.id == alert.item_id)
            )
        ).first()
        if row is not None and row.enabled is False:
            return alert_closure.ITEM_DISABLED
        if row is not None and row.gone_at is not None:
            return alert_closure.ITEM_GONE
        return alert_closure.ITEM_REMOVED

    async def _close(
        self,
        db: AsyncSession,
        stats: PassStats,
        key: str,
        alert: Alert,
        open_alerts: dict[str, Alert],
        rules: list[Rule],
        metric: str,
        value: float | None,
        text_value: str | None,
        readable: bool,
    ) -> None:
        """No rule in force holds the alert any more: say whether the reading recovered it or
        the configuration let it go."""
        held = alert.detail.get("holding") or holding.inferred(
            alert, rules, await service.opening_rule(db, alert)
        )
        reason = closing_reason(held, rules, self.operator, metric, value, text_value, readable)
        self._forget(key)
        try:
            await service.resolve(db, alert, by="auto", reason=reason, value=value)
        except service.AlertError:  # an operator closed it after this pass read it: theirs stays
            open_alerts.pop(key, None)
            return
        open_alerts.pop(key, None)
        stats.resolved += 1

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

    async def _links(self, stats: PassStats, alert_ids: list[int], now: float) -> None:
        """A linkDown trap alert whose linkUp never came: a reading of that same port, asked
        after the last linkDown and up, closes it.

        Each one in its own transaction, after the rest of the pass is committed: the trap
        receiver locks these rows in the order its traps arrive, so this side must never wait
        for one row while holding another (a deadlock lost the receiver's whole batch)."""
        for alert_id in alert_ids:
            try:
                async with self.factory() as db:
                    if await self._link_recovered(db, alert_id, now):
                        await db.commit()
                        stats.resolved += 1
            except Exception as exc:  # the next pass tries again
                stats.errors += 1
                log.warning("alert_link_failed", alert_id=alert_id, error=type(exc).__name__)

    async def _link_recovered(self, db: AsyncSession, alert_id: int, now: float) -> bool:
        alert = await db.get(Alert, alert_id)
        if alert is None or alert.state not in service.OPEN_STATES:
            return False
        port = await link_port.of_alert(db, alert)
        if port.reading is None:
            return False
        mon = port.reading[0]
        if unreadable(mon, now) is not None or mon.last_text not in HEALTHY[link_port.METRIC]:
            return False
        # the receiver may be recording a new fall right now: wait for it and read again
        await db.refresh(alert, with_for_update=True)
        down = link_port.down_at(alert)
        if alert.state not in service.OPEN_STATES or mon.last_at is None or mon.last_at <= down:
            return False
        alert.detail = {
            **alert.detail,
            "confirmed_by": {
                "state": mon.last_text,
                "read_at": mon.last_at.isoformat(),
                "down_at": down.isoformat(),
            },
        }
        await service.resolve(
            db, alert, by="auto", reason=alert_closure.RECOVERED, value=mon.last_value
        )
        return True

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
        rules: list[Rule],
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
                    "holding": holding.snapshot(rules, decision.rule, decision.severity),
                },
                value=value,
            )
            if alert is not None:
                open_alerts[key] = alert
                stats.opened += 1
                stats.keys.append(key)
                if item.metric_key == "node.status":
                    # the alarm of a silent node starts its own diagnosis (ADR-095): one per
                    # episode, queued in this same transaction and run by the worker
                    await diagnosis_store.enqueue_for_alert(db, alert, node)
        elif (
            decision.action == "change"
            and current_alert is not None
            and decision.rule
            and decision.severity
        ):
            done = self._config_changes(current_alert, rules, item.metric_key)
            await service.change_severity(
                db,
                current_alert,
                decision.severity,
                rule_key=decision.rule.key,
                value=value,
                reason=alert_closure.CONFIG + "; ".join(done) if done else None,
            )
            self._hold(current_alert, rules, decision)
            stats.changed += 1
        elif decision.action == "resolve" and current_alert is not None:
            await self._close(db, stats, key, current_alert, open_alerts, rules, item.metric_key,
                              value, value_text, True)  # fmt: skip
        elif decision.action == "none":
            if decision.pending_since is None:
                self._forget(key)
            if current_alert is not None:
                current_alert.last_seen_at = datetime.now(UTC)
                current_alert.value = value
                if decision.rule is not None:  # the breach may have moved to the other side
                    done = self._config_changes(current_alert, rules, item.metric_key)
                    if done:  # still in breach under the new configuration: keep what was done
                        await service.log_event(
                            db,
                            "config",
                            f"{current_alert.title}: {alert_closure.CONFIG}{'; '.join(done)}",
                            alert_id=current_alert.id,
                            node_id=current_alert.node_id,
                            severity=current_alert.severity,
                        )
                    current_alert.rule_key = decision.rule.key
                    self._hold(current_alert, rules, decision)

    def _config_changes(self, alert: Alert, rules: list[Rule], metric: str) -> list[str]:
        held = alert.detail.get("holding")
        return holding.changes(held, rules, self.operator, metric) if held else []

    @staticmethod
    def _hold(alert: Alert, rules: list[Rule], decision: Decision) -> None:
        if decision.rule is None:
            return
        held = holding.snapshot(rules, decision.rule, alert.severity)
        if alert.detail.get("holding") != held:
            alert.detail = {**alert.detail, "holding": held}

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
            node_id = node.id
            if node.mon_status == "unmonitored":
                continue  # no reading: neither open nor close
            rules = self.rules_for("node.status", {}, [], operator, node.id, 0, batch_of(node))
            key = node_key(node.id)
            if not rules:
                orphan = open_alerts.get(key)
                if orphan is not None:
                    answered = answered_since(node, orphan.opened_at)
                    try:
                        async with self._guard(db, key, stats, open_alerts):
                            await self._close(
                                db, stats, key, orphan, open_alerts, [], "node.status", None,
                                "up" if answered else "snmp_silent", True,
                            )  # fmt: skip
                    except Exception as exc:
                        stats.errors += 1
                        log.warning("alert_node_failed", node_id=node_id, error=type(exc).__name__)
                continue
            state = node.mon_status
            if state == "warning" and node.mon_fail_count >= WARN_AFTER_FAILURES:
                state = "snmp_silent"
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
            try:
                async with self._writing(db, key, stats, open_alerts, decision, current_alert):
                    await self._apply(
                        db, stats, key, decision, current_alert, open_alerts, node,
                        _VirtualItem(), None, state, label, rules,
                    )  # fmt: skip
            except Exception as exc:  # one bad node must never stop the pass
                stats.errors += 1
                log.warning("alert_node_failed", node_id=node_id, error=type(exc).__name__)


class _VirtualItem:
    """Stands in for a catalog item in node-level alerts."""

    id = None
    metric_key = "node.status"
    instance = ""
    unit = None
