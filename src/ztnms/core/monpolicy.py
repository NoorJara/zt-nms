"""Monitoring policies (M10, ADR-043): saved selections of WHAT to activate, applied in bulk.

A policy is a set of rules (one per category) plus bindings. A rule is a CLOSED set of selectors
over what each node's catalog really has (recommended / all, only up, only with traffic, only with
values): it never carries OIDs or metric names (ADR-024, ``tests/unit/test_zero_template.py``).
Applying a policy only creates ``monitored_item`` rows; an item the operator already turned off (or
already monitors) is never touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import audit, expected, monitor_choice, weekly
from ztnms.core.models import (
    AppUser,
    CatalogItem,
    MonitoredItem,
    MonitoringPolicy,
    MonitoringPolicyBinding,
    MonitoringPolicyRule,
    Node,
    NodeComponent,
)
from ztnms.core.policy import Category

SCOPE_TYPES = ("vendor", "pop", "role", "node", "lote")  # lote: an import batch (its nodes)
ORIGIN = "policy"  # monitored_item.origin of what a policy activated
MAX_ALIAS_TEXTS = 20


class MonPolicyError(Exception):
    """User-facing validation error."""


class Match(BaseModel):
    """The selectors of a rule. Nothing here names a metric or an OID."""

    model_config = ConfigDict(extra="forbid")

    select: Literal["recommended", "all"] = "recommended"
    # The options (capabilities, ``core/expected.py``) ticked for the category. None = an older rule
    # (the ★ recommended items decide). With a list only items covered by those options match, plus
    # the items outside the vocabulary when ``select`` is «all» («otros de esta categoría»).
    only: list[str] | None = None
    only_up: bool = False  # interfaces administratively and operationally up
    only_traffic: bool = False  # interfaces that carry traffic
    only_physical: bool = False
    only_values: bool = False  # optics that report a value
    # Interfaces by their description (ifAlias, kept in the component's ``alias``). Texts match as a
    # case-insensitive substring. ``alias_include`` keeps the interfaces whose description matches
    # ANY (or ALL) of the texts; ``alias_exclude`` drops those that match any. An interface without
    # a description cannot match an inclusion text: ``alias_empty`` says what happens to it
    # (auto = it only passes when there is no inclusion text; include / exclude = always).
    alias_include: list[str] = []
    alias_exclude: list[str] = []
    alias_mode: Literal["any", "all"] = "any"
    alias_empty: Literal["auto", "include", "exclude"] = "auto"

    @field_validator("alias_include", "alias_exclude")
    @classmethod
    def _texts(cls, value: list[str]) -> list[str]:
        clean = [t.strip()[:60] for t in value if t and t.strip()]
        if len(clean) > MAX_ALIAS_TEXTS:
            raise ValueError(f"Hasta {MAX_ALIAS_TEXTS} textos por criterio.")
        return list(dict.fromkeys(clean))

    @field_validator("only")
    @classmethod
    def _known(cls, value: list[str] | None) -> list[str] | None:
        bad = sorted(set(value or ()) - expected.ALL_KEYS)
        if bad:
            raise ValueError(f"opción desconocida: {', '.join(bad)}")
        return sorted(set(value)) if value is not None else None


def parse_match(raw: dict[str, Any] | None) -> Match:
    try:
        return Match.model_validate(raw or {})
    except ValidationError as exc:
        raise MonPolicyError(
            "Regla inválida: " + "; ".join(e["msg"] for e in exc.errors())
        ) from exc


@dataclass(slots=True)
class RuleView:
    category: str
    match: Match
    interval_s: int | None


@dataclass(slots=True)
class Preview:
    """What applying a policy would do. ``by_category`` counts items to activate."""

    nodes: int = 0
    to_activate: int = 0
    already: int = 0  # matched but already monitored (or turned off by the operator)
    by_category: dict[str, int] = field(default_factory=dict)
    excluded: int = 0
    measured: int = 0
    awaiting_sample: int = 0
    available: int = 0
    missing: int = 0
    pending: int = 0


def validate_rules(rules: list[dict[str, Any]]) -> list[RuleView]:
    valid = {c.value for c in Category}
    seen: set[str] = set()
    out: list[RuleView] = []
    for r in rules:
        cat = str(r.get("category") or "")
        if cat not in valid:
            raise MonPolicyError(f"Categoría desconocida: {cat!r}.")
        if cat in seen:
            raise MonPolicyError(f"La categoría {cat} está repetida.")
        seen.add(cat)
        interval = r.get("interval_s")
        if interval in ("", None):
            interval = None
        else:
            try:
                interval = int(interval)
            except (TypeError, ValueError):
                raise MonPolicyError("Intervalo inválido (30 a 86400 s).") from None
            if not 30 <= interval <= 86400:
                raise MonPolicyError("Intervalo inválido (30 a 86400 s).")
        out.append(RuleView(cat, parse_match(r.get("match")), interval))
    if not out:
        raise MonPolicyError("Una política necesita al menos una regla.")
    return out


async def rules_of(db: AsyncSession, policy_id: int) -> list[RuleView]:
    res = await db.execute(
        select(MonitoringPolicyRule)
        .where(MonitoringPolicyRule.policy_id == policy_id)
        .order_by(MonitoringPolicyRule.id)
    )
    return [RuleView(r.category, parse_match(r.match), r.interval_s) for r in res.scalars()]


def split_texts(raw: str) -> list[str]:
    """The texts of a form field: one per line (commas and semicolons also separate)."""
    out = [
        t.strip()
        for line in str(raw or "").replace(";", "\n").splitlines()
        for t in line.split(",")
    ]
    return [t for t in out if t]


def alias_passes(m: Match, alias: str) -> bool:
    """Does an interface with this description pass the rule's description criteria?"""
    text = alias.strip().lower()
    if not text:
        if m.alias_empty == "exclude":
            return False
        return bool(m.alias_empty == "include" or not m.alias_include)
    if any(t.lower() in text for t in m.alias_exclude):
        return False
    if m.alias_include:
        hits = [t.lower() in text for t in m.alias_include]
        return all(hits) if m.alias_mode == "all" else any(hits)
    return True


def _item_matches(
    rule: RuleView, item: CatalogItem, comp: NodeComponent | None, mon: MonitoredItem | None
) -> bool:
    m = rule.match
    if m.only is not None:
        cap = expected.capability_of(rule.category, item.metric_key)
        if (cap is None and m.select != "all") or (cap is not None and cap not in m.only):
            return False
    elif m.select == "recommended" and not item.recommended:
        return False
    a = (comp.attrs or {}) if comp is not None else {}
    if rule.category == Category.INTERFACES.value:
        if m.only_up and not a.get("up"):
            return False
        if m.only_traffic and not a.get("traffic"):
            return False
        if m.only_physical and not a.get("physical"):
            return False
        if not alias_passes(m, str(a.get("alias") or "")):
            return False
    if rule.category == Category.OPTICS.value and m.only_values:
        has = item.attrs.get("value_at_discovery") is not None or (
            mon is not None and mon.last_value is not None
        )
        if not has:
            return False
    return True


async def nodes_for_scope(db: AsyncSession, scope_type: str, scope_value: str) -> list[int]:
    """Ids of the (non-internal) nodes a scope covers today."""
    if scope_type not in SCOPE_TYPES:
        raise MonPolicyError(f"Alcance desconocido: {scope_type!r}.")
    stmt = select(Node.id).where(Node.origin != "internal").order_by(Node.id)
    if scope_type == "vendor":
        stmt = stmt.where(func.lower(Node.vendor) == scope_value.lower())
    elif scope_type == "pop":
        if not scope_value.isdigit():
            raise MonPolicyError("POP inválido.")
        stmt = stmt.where(Node.site_id == int(scope_value))
    elif scope_type == "role":
        stmt = stmt.where(Node.role == scope_value)
    elif scope_type == "lote":
        if not scope_value.strip():
            raise MonPolicyError("Lote inválido.")
        stmt = stmt.where(Node.attrs["import_batch"].astext == scope_value)
    else:
        if not scope_value.isdigit():
            raise MonPolicyError("Nodo inválido.")
        stmt = stmt.where(Node.id == int(scope_value))
    return list((await db.execute(stmt)).scalars())


def item_key(item: CatalogItem) -> str:
    """Identity of a catalog item across re-discoveries: metric + instance (never the row id)."""
    return f"{item.metric_key}|{item.instance}"


def overrides_of(node_attrs: dict[str, Any] | None) -> tuple[set[str], set[str]]:
    """The operator's per-item exceptions on a node: (include, exclude) item keys. They only record
    the DIFFERENCE with what the node's rules choose; nothing here names an OID."""
    raw = (node_attrs or {}).get("monitor_overrides") or {}
    return set(raw.get("include") or []), set(raw.get("exclude") or [])


def item_default(
    rule: RuleView | None, item: CatalogItem, comp: NodeComponent | None, mon: MonitoredItem | None
) -> bool:
    """Would the node's saved rule for this category activate the item (before exceptions)?"""
    return rule is not None and _item_matches(rule, item, comp, mon)


async def _plan(
    db: AsyncSession,
    rules: list[RuleView],
    node_ids: list[int],
    only_items: set[int] | None = None,
    existing: list[tuple[CatalogItem, RuleView]] | None = None,
) -> tuple[list[tuple[CatalogItem, RuleView]], Preview]:
    """Items to create (with the rule that chose them) and the counters. ``existing`` collects the
    matched items that already have a monitored item (to say which ones were already active)."""
    prev = Preview(nodes=len(node_ids))
    todo: list[tuple[CatalogItem, RuleView]] = []
    if not node_ids:
        return todo, prev
    by_cat = {r.category: r for r in rules}
    excluded: dict[int, set[str]] = {}
    verified: set[tuple[int, str]] = set()
    available: set[tuple[int, str]] = set()
    for nid, nattrs, last_discovery in (
        await db.execute(
            select(Node.id, Node.attrs, Node.last_discovery_at).where(Node.id.in_(node_ids))
        )
    ).all():
        discovery = (nattrs or {}).get("discovery") or {}
        if last_discovery and not discovery.get("incomplete"):
            parts = discovery.get("parts", by_cat)
            verified.update((nid, category) for category in by_cat if category in parts)
        ex = overrides_of(nattrs)[1]
        if ex:
            excluded[nid] = ex
    res = await db.execute(
        select(CatalogItem, MonitoredItem, NodeComponent)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(
            CatalogItem.node_id.in_(node_ids),
            CatalogItem.gone_at.is_(None),
            CatalogItem.category.in_(list(by_cat)),
        )
    )
    for item, mon, comp in res:
        if only_items is not None and item.id not in only_items:
            continue
        rule = by_cat[item.category]
        available.add((item.node_id, item.category))
        if item_key(item) in excluded.get(item.node_id, ()):
            prev.excluded += 1
            continue  # the operator turned this one off on this node
        if not _item_matches(rule, item, comp, mon):
            continue
        if mon is not None:
            prev.already += 1
            if not mon.enabled:
                prev.excluded += 1
            elif mon.last_at is None:
                prev.awaiting_sample += 1
            else:
                prev.measured += 1
            if existing is not None:
                existing.append((item, rule))
            continue
        todo.append((item, rule))
        prev.to_activate += 1
        prev.by_category[item.category] = prev.by_category.get(item.category, 0) + 1
    prev.available = len(available)
    prev.missing = len(verified - available)
    prev.pending = len(node_ids) * len(by_cat) - prev.available - prev.missing
    return todo, prev


async def preview(
    db: AsyncSession, rules: list[RuleView], node_ids: list[int], only_items: set[int] | None = None
) -> Preview:
    return (await _plan(db, rules, node_ids, only_items))[1]


async def plan_detail(
    db: AsyncSession, rules: list[RuleView], node_ids: list[int]
) -> tuple[list[tuple[CatalogItem, RuleView]], list[tuple[CatalogItem, RuleView]]]:
    """(items that would be activated, items that were already active) for the rules."""
    existing: list[tuple[CatalogItem, RuleView]] = []
    todo, _prev = await _plan(db, rules, node_ids, None, existing)
    return todo, existing


async def preview_nodes(
    db: AsyncSession, rules: list[RuleView], node_ids: list[int]
) -> tuple[Preview, int]:
    """What applying the rules would do, and on how many nodes an item would be turned on."""
    todo, prev = await _plan(db, rules, node_ids)
    return prev, len({item.node_id for item, _rule in todo})


async def apply_rules(
    db: AsyncSession,
    rules: list[RuleView],
    node_ids: list[int],
    *,
    user_id: int | None,
    only_items: set[int] | None = None,
) -> Preview:
    """Activate what the rules choose on those nodes. Idempotent: existing rows are untouched."""
    todo, prev = await _plan(db, rules, node_ids, only_items)
    if todo:
        stmt = (
            insert(MonitoredItem)
            .on_conflict_do_nothing(index_elements=[MonitoredItem.catalog_item_id])
            .returning(MonitoredItem.catalog_item_id)
        )
        values = [
            {
                "catalog_item_id": item.id,
                "interval_s": rule.interval_s or item.suggested_interval_s,
                "enabled": True,
                "origin": ORIGIN,
                "created_by": user_id,
            }
            for item, rule in todo
        ]
        created = set(await db.scalars(stmt, values))
        prev.by_category.clear()
        for item, _rule in todo:
            if item.id in created:
                prev.by_category[item.category] = prev.by_category.get(item.category, 0) + 1
        prev.already += prev.to_activate - len(created)
        prev.to_activate = len(created)
    return prev


# when several bindings reach a node, the most specific one is the one reported
_SPECIFIC = ("node", "lote", "role", "pop", "vendor")
_CHUNK = 100  # the audit log keeps at most 100 entries of a list: longer ones take several rows


async def matching_bindings(
    db: AsyncSession, node: Node, *, chosen_only: bool = False
) -> list[MonitoringPolicyBinding]:
    """Bindings that reach this node by vendor, POP, role, batch or the node itself, most specific
    first. ``chosen_only`` keeps those bound to the node or to its import batch."""
    pairs = [("pop", str(node.site_id)), ("role", node.role), ("node", str(node.id))]
    batch = (node.attrs or {}).get("import_batch")
    if batch:
        pairs.append(("lote", str(batch)))  # the nodes of an import carry its batch id
    if chosen_only:
        pairs = [p for p in pairs if p[0] in ("node", "lote")]
    elif node.vendor:
        pairs.append(("vendor", node.vendor.lower()))
    stmt = select(MonitoringPolicyBinding).where(
        or_(
            *[
                and_(
                    MonitoringPolicyBinding.scope_type == t,
                    MonitoringPolicyBinding.scope_value == v,
                )
                for t, v in pairs
            ]
        )
    )
    rows = list(await db.scalars(stmt))
    return sorted(rows, key=lambda r: (_SPECIFIC.index(r.scope_type), r.id))


async def bindings_for_node(
    db: AsyncSession, node: Node, *, chosen_only: bool = False
) -> list[int]:
    """Policy ids bound to this node (see :func:`matching_bindings`)."""
    rows = await matching_bindings(db, node, chosen_only=chosen_only)
    return sorted({r.policy_id for r in rows})


async def record_authorization(
    db: AsyncSession,
    actor: audit.Actor,
    *,
    via: str,
    policy: MonitoringPolicy | None,
    scope_type: str,
    scope_value: str,
    node_ids: list[int],
    extra: dict[str, Any] | None = None,
) -> None:
    """A person decided that monitoring applies: who, through which screen, which policy and over
    what (ADR-107). Same transaction as the change; every node id is kept (one row per hundred)."""
    ids = sorted(node_ids)
    parts = [ids[i : i + _CHUNK] for i in range(0, len(ids), _CHUNK)] or [[]]
    name = policy.name if policy else None
    for n, part in enumerate(parts, start=1):
        await audit.record(
            db,
            actor,
            "monpolicy.authorize",
            object_type="monitoring_policy" if policy else "candidate_batch",
            object_id=policy.id if policy else scope_value,
            summary=(
                f"Autorizó {'la política «' + name + '»' if name else 'las reglas de la carga'}"
                f" ({via}) sobre {scope_type} {scope_value or ''}: {len(ids)} nodo(s)"
            ),
            after={
                "via": via,
                "policy_id": policy.id if policy else None,
                "policy": name,
                "scope_type": scope_type,
                "scope_value": scope_value,
                "nodes": len(ids),
                "node_ids": part,
                "part": f"{n}/{len(parts)}",
                **(extra or {}),
            },
        )


async def _record_activation(
    db: AsyncSession, node: Node, items: int, rules: list[RuleView], what: dict[str, Any]
) -> None:
    """The system activated items later, on somebody's earlier decision: say whose."""
    await audit.record(
        db,
        audit.SYSTEM,
        "monpolicy.activated",
        object_type="node",
        object_id=node.id,
        summary=(
            f"{node.mgmt_ip}: {items} ítems activados por "
            f"{what.get('policy') or 'las reglas de la carga'}; autorizó "
            f"{what.get('authorized_name') or 'desconocido (anterior al registro)'}"
        ),
        after={
            **what,
            "batch": (node.attrs or {}).get("import_batch"),
            "items": items,
            "rules": [{"category": r.category, "match": r.match.model_dump()} for r in rules],
        },
    )


async def apply_bindings(
    db: AsyncSession,
    node: Node,
    *,
    only_items: set[int] | None = None,
    user_id: int | None = None,
    chosen_only: bool = False,
) -> int:
    """Apply every policy bound to the node (used after discovery/re-discovery); with
    ``chosen_only``, just those chosen for the node or its batch. Items carry whoever authorized
    the binding and each activation is audited. Returns how many items were activated."""
    by_policy: dict[int, MonitoringPolicyBinding] = {}
    for binding in await matching_bindings(db, node, chosen_only=chosen_only):
        by_policy.setdefault(binding.policy_id, binding)
    total = 0
    for pid, binding in sorted(by_policy.items()):
        rules = await rules_of(db, pid)
        done = (
            await apply_rules(
                db,
                rules,
                [node.id],
                user_id=user_id if user_id is not None else binding.authorized_by,
                only_items=only_items,
            )
        ).to_activate
        total += done
        if done:
            policy = await db.get(MonitoringPolicy, pid)
            await _record_activation(
                db,
                node,
                done,
                rules,
                {
                    "policy_id": pid,
                    "policy": policy.name if policy else None,
                    "scope_type": binding.scope_type,
                    "scope_value": binding.scope_value,
                    "binding_id": binding.id,
                    "authorized_by": binding.authorized_by,
                    "authorized_name": binding.authorized_name,
                    "authorized_at": binding.authorized_at.isoformat()
                    if binding.authorized_at
                    else None,
                },
            )
    return total


FLAGS = ("only_up", "only_traffic", "only_physical", "only_values")
FORM_PREFIXES = (
    "use_", "select_", "pick_", "picks_", "interval_", "alias_", *(f"{f}_" for f in FLAGS)
)  # fmt: skip


def rules_from_form(form: Any) -> list[dict[str, Any]]:
    """One rule per category ticked in a form (the fields of the monitoring-policy table:
    ``use_<cat>``, ``select_<cat>``, ``only_*_<cat>``, ``interval_<cat>``). Used by the policy page
    and by the import, so both offer exactly the same selectors."""
    rules: list[dict[str, Any]] = []
    for c in Category:
        if not form.get(f"use_{c.value}"):
            continue
        match: dict[str, Any] = {"select": str(form.get(f"select_{c.value}") or "recommended")}
        if form.get(f"picks_{c.value}"):  # the options table was on the page: [] means «none»
            match["only"] = [
                cap.key for cap in expected.of(c.value) if form.get(f"pick_{c.value}_{cap.key}")
            ]
        for f in FLAGS:
            if form.get(f"{f}_{c.value}"):
                match[f] = True
        if c.value == Category.INTERFACES.value:
            match.update(alias_match(form, f"_{c.value}"))
        rules.append(
            {
                "category": c.value,
                "match": match,
                "interval_s": str(form.get(f"interval_{c.value}") or "").strip() or None,
            }
        )
    return rules


def alias_match(form: Any, suffix: str) -> dict[str, Any]:
    """The description criteria of a form (fields ``alias_include<suffix>``…), as Match values.
    Empty criteria add nothing, so an older rule keeps its meaning."""
    out: dict[str, Any] = {}
    include = split_texts(str(form.get(f"alias_include{suffix}") or ""))
    exclude = split_texts(str(form.get(f"alias_exclude{suffix}") or ""))
    if include:
        out["alias_include"] = include
        out["alias_mode"] = "all" if str(form.get(f"alias_mode{suffix}")) == "all" else "any"
    if exclude:
        out["alias_exclude"] = exclude
    empty = str(form.get(f"alias_empty{suffix}") or "auto")
    if empty in ("include", "exclude") and (include or exclude or empty == "exclude"):
        out["alias_empty"] = empty
    return out


def views_from_dicts(raw: list[dict[str, Any]]) -> list[RuleView]:
    """Rules stored as plain dicts (a node's ``monitor_rules``) as validated rule views."""
    views: list[RuleView] = []
    for r in raw:
        interval = r.get("interval_s")
        views.append(
            RuleView(
                category=str(r["category"]),
                match=parse_match(r.get("match")),
                interval_s=int(interval) if interval else None,
            )
        )
    return views


def rules_from_categories(categories: list[str]) -> list[dict[str, Any]]:
    """The rules a plain list of categories means: every item of each (a file column)."""
    return [{"category": c, "match": {"select": "all"}, "interval_s": None} for c in categories]


# What an operator may call a category in a file (the catalog's own names, and the usual words).
# «procesos» and «eigrp» are not covered by any profile today: they are reported, not guessed.
CATEGORY_ALIASES: dict[str, str] = {
    **{c.value: c.value for c in Category},
    "cpu": "base", "ram": "base", "memoria": "base", "temperatura": "base", "sensores": "base",
    "interfaz": "interfaces", "errores": "interfaces", "descartes": "interfaces",
    "trafico": "interfaces", "tráfico": "interfaces",
    "optica": "optics", "ópticas": "optics", "opticas": "optics", "óptica": "optics",
    "ospf": "protocols", "bgp": "protocols", "protocolos": "protocols",
    "ambiente": "environment", "alarmas": "alarms", "radio": "transport_radio",
}  # fmt: skip
UNCOVERED_CATEGORIES = ("procesos", "eigrp")


def parse_categories(text: str) -> tuple[list[str], list[str]]:
    """(catalog categories, notes) from ``cpu;interfaces;bgp`` (also ``,`` or ``|``)."""
    import re

    found: list[str] = []
    notes: list[str] = []
    for raw in re.split(r"[;,|]", text or ""):
        word = raw.strip().lower()
        if not word:
            continue
        if word in UNCOVERED_CATEGORIES:
            notes.append(f"«{word}» no está en ningún perfil: defínalo como ítem manual")
        elif word in CATEGORY_ALIASES:
            cat = CATEGORY_ALIASES[word]
            if cat not in found:
                found.append(cat)
        else:
            notes.append(f"categoría «{word}» desconocida: se ignora")
    return found, notes


async def forget_unchosen(db: AsyncSession, nodes: list[Node]) -> None:
    """Before a «elegir después» node starts following a policy somebody chose: drop what its load
    carried but nobody chose (rules on the node, and the batch binding saved without a person)."""
    batches = set()
    for node in nodes:
        attrs = dict(node.attrs or {})
        if not monitor_choice.is_manual(attrs):
            continue
        if attrs.get("import_batch"):
            batches.add(str(attrs["import_batch"]))
        if not attrs.get("monitor_authorized"):
            attrs.pop("monitor_rules", None)
            attrs.pop("monitor_categories", None)
            node.attrs = attrs
    if batches:
        await db.execute(
            delete(MonitoringPolicyBinding).where(
                MonitoringPolicyBinding.scope_type == "lote",
                MonitoringPolicyBinding.scope_value.in_(batches),
                MonitoringPolicyBinding.authorized_name.is_(None),
            )
        )


async def apply_node_categories(
    db: AsyncSession, node: Node, *, only_items: set[int] | None = None, user_id: int | None = None
) -> int:
    """Activate what the node was imported to monitor: its ``monitor_rules`` (the selectors of the
    monitoring-policy table: recommended or all, only up, with traffic...) or, for older nodes,
    every item of its ``monitor_categories``; plus the items the operator ticked one by one
    (``monitor_overrides.include``). Items the operator turned off are skipped by the plan. The
    discovery itself is not reduced: this only chooses what is monitored. Returns how many items
    were activated."""
    attrs = node.attrs or {}
    raw = attrs.get("monitor_rules") or rules_from_categories(attrs.get("monitor_categories") or [])
    # the system never applies rules a «elegir después» node merely carries from its load
    if user_id is None and monitor_choice.is_manual(attrs) and not attrs.get("monitor_authorized"):
        raw = []
    rules = views_from_dicts(raw)
    activated = 0
    if rules:
        decided = attrs.get("monitor_authorized") or {}
        owner = user_id
        if owner is None and decided.get("user_id") is not None:
            owner = await db.scalar(select(AppUser.id).where(AppUser.id == decided["user_id"]))
        activated = (
            await apply_rules(db, rules, [node.id], user_id=owner, only_items=only_items)
        ).to_activate
        if activated and user_id is None:
            await _record_activation(
                db,
                node,
                activated,
                rules,
                {
                    "policy": None,
                    "authorized_by": decided.get("user_id"),
                    "authorized_name": decided.get("name"),
                    "authorized_at": decided.get("at"),
                },
            )
    include = overrides_of(attrs)[0]
    if include:
        res = await db.execute(
            select(CatalogItem, MonitoredItem)
            .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.node_id == node.id, CatalogItem.gone_at.is_(None))
        )
        for item, mon in res:
            if (
                mon is None
                and item_key(item) in include
                and (only_items is None or item.id in only_items)
            ):
                db.add(
                    MonitoredItem(
                        catalog_item_id=item.id,
                        interval_s=item.suggested_interval_s,
                        enabled=True,
                        origin="manual",
                        created_by=user_id,
                    )
                )
                activated += 1
        await db.flush()
    return activated


async def set_item_choice(
    db: AsyncSession, node: Node, item: CatalogItem, want: bool, *, user_id: int | None
) -> bool:
    """The operator ticks or unticks ONE item of this node's catalog. Stored as the difference with
    the node's saved rules (``monitor_overrides``) and applied now: an unticked item that was being
    monitored stops (its ``monitored_item`` is deleted; the history stays). Returns ``want``."""
    attrs = dict(node.attrs or {})
    rules = {v.category: v for v in views_from_dicts(attrs.get("monitor_rules") or [])}
    comp = await db.get(NodeComponent, item.component_id) if item.component_id else None
    mon = (
        await db.execute(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id))
    ).scalar_one_or_none()
    default = item_default(rules.get(item.category), item, comp, mon)
    include, exclude = overrides_of(attrs)
    key = item_key(item)
    include.discard(key)
    exclude.discard(key)
    if want and not default:
        include.add(key)
    elif not want and default:
        exclude.add(key)
    attrs["monitor_overrides"] = {"include": sorted(include), "exclude": sorted(exclude)}
    node.attrs = attrs
    if want and mon is None:
        db.add(MonitoredItem(catalog_item_id=item.id, interval_s=item.suggested_interval_s,
                             enabled=True, origin="manual", created_by=user_id))  # fmt: skip
    elif not want and mon is not None:
        await db.delete(mon)
    await db.flush()
    return want


async def add_binding(
    db: AsyncSession,
    policy_id: int,
    scope_type: str,
    scope_value: str,
    *,
    by: audit.Actor | None = None,
) -> bool:
    """Save a binding with who authorized it; returns False when it already existed (then only an
    unknown authorizer is filled in: the first known one stays)."""
    if scope_type not in SCOPE_TYPES:
        raise MonPolicyError(f"Alcance desconocido: {scope_type!r}.")
    if scope_type == "lote" and not scope_value.strip():
        raise MonPolicyError("Lote inválido.")
    value = scope_value.lower() if scope_type == "vendor" else scope_value
    who: dict[str, Any] = (
        {"authorized_by": by.user_id, "authorized_name": by.username, "authorized_at": func.now()}
        if by is not None and by.user_id is not None
        else {}
    )
    result = await db.execute(
        insert(MonitoringPolicyBinding)
        .values(policy_id=policy_id, scope_type=scope_type, scope_value=value, **who)
        .on_conflict_do_nothing(constraint="uq_mp_binding_scope")
        .returning(MonitoringPolicyBinding.id)
    )
    saved = result.scalar_one_or_none() is not None
    if who and not saved:
        await db.execute(
            update(MonitoringPolicyBinding)
            .where(
                MonitoringPolicyBinding.policy_id == policy_id,
                MonitoringPolicyBinding.scope_type == scope_type,
                MonitoringPolicyBinding.scope_value == value,
                MonitoringPolicyBinding.authorized_name.is_(None),
            )
            .values(**who)
        )
    return saved


def validate_collection(raw: dict[str, str]) -> dict[str, str]:
    if raw.keys() - weekly.FIELDS:
        raise MonPolicyError("Una política guardada solo admite ventanas de recolección.")
    collection = {name: value.strip() for name, value in raw.items() if value.strip()}
    for value in collection.values():
        try:
            weekly.parse(value)
        except ValueError as exc:
            raise MonPolicyError(str(exc)) from None
    return collection


async def bound_nodes(db: AsyncSession, policy_id: int) -> list[Node]:
    rows = await db.scalars(
        select(MonitoringPolicyBinding).where(MonitoringPolicyBinding.policy_id == policy_id)
    )
    ids: set[int] = set()
    for row in rows:
        try:
            ids.update(await nodes_for_scope(db, row.scope_type, row.scope_value))
        except MonPolicyError:  # a binding saved before today's validation covers no node;
            continue  # it must not block editing the policy (it can still be removed there)
    if not ids:
        return []
    return list(await db.scalars(select(Node).where(Node.id.in_(ids)).order_by(Node.id)))


async def collection_layers(
    db: AsyncSession,
) -> dict[tuple[str, str], dict[str, str]]:
    rows = await db.execute(
        select(MonitoringPolicyBinding, MonitoringPolicy.collection)
        .join(MonitoringPolicy, MonitoringPolicy.id == MonitoringPolicyBinding.policy_id)
        .where(MonitoringPolicy.collection != {})
        .order_by(MonitoringPolicy.id)
    )
    layers: dict[tuple[str, str], dict[str, str]] = {}
    for binding, values in rows:
        layers.setdefault((binding.scope_type, binding.scope_value), {}).update(values)
    return layers


def linked_windows(
    layers: dict[tuple[str, str], dict[str, str]],
    node_id: int,
    site_id: int,
    role: str,
    vendor: str | None,
    batch: str | None,
) -> dict[str, str]:
    keys = [
        ("vendor", (vendor or "").lower()),
        ("pop", str(site_id)),
        ("role", role),
        ("node", str(node_id)),
    ]
    if batch:  # a node outside any import must never match a binding saved with an empty batch
        keys.insert(3, ("lote", batch))
    return {name: value for key in keys for name, value in layers.get(key, {}).items()}


async def create_policy(
    db: AsyncSession,
    name: str,
    description: str,
    rules: list[dict[str, Any]],
    *,
    user_id: int | None,
    collection: dict[str, str] | None = None,
) -> MonitoringPolicy:
    name = name.strip()
    if not 1 <= len(name) <= 80:
        raise MonPolicyError("El nombre es obligatorio (hasta 80 caracteres).")
    views = validate_rules(rules)
    if (await db.execute(select(MonitoringPolicy.id).where(MonitoringPolicy.name == name))).first():
        raise MonPolicyError("Ya existe una política con ese nombre.")
    pol = MonitoringPolicy(
        name=name,
        description=description.strip(),
        created_by=user_id,
        collection=validate_collection(collection or {}),
    )
    db.add(pol)
    await db.flush()
    _set_rules(db, pol.id, views)
    await db.flush()
    return pol


def _set_rules(db: AsyncSession, policy_id: int, views: list[RuleView]) -> None:
    for v in views:
        db.add(
            MonitoringPolicyRule(
                policy_id=policy_id,
                category=v.category,
                match=v.match.model_dump(exclude_defaults=False),
                interval_s=v.interval_s,
            )
        )


async def update_policy(
    db: AsyncSession,
    policy: MonitoringPolicy,
    name: str,
    description: str,
    rules: list[dict[str, Any]],
    *,
    collection: dict[str, str] | None = None,
) -> None:
    name = name.strip()
    if not 1 <= len(name) <= 80:
        raise MonPolicyError("El nombre es obligatorio (hasta 80 caracteres).")
    views = validate_rules(rules)
    clash = await db.execute(
        select(MonitoringPolicy.id).where(
            MonitoringPolicy.name == name, MonitoringPolicy.id != policy.id
        )
    )
    if clash.first():
        raise MonPolicyError("Ya existe una política con ese nombre.")
    policy.name = name
    policy.description = description.strip()
    if collection is not None:
        policy.collection = validate_collection(collection)
    old = await db.execute(
        select(MonitoringPolicyRule).where(MonitoringPolicyRule.policy_id == policy.id)
    )
    for r in old.scalars():
        await db.delete(r)
    await db.flush()
    _set_rules(db, policy.id, views)
    await db.flush()


__all__ = [
    "SCOPE_TYPES",
    "Match",
    "MonPolicyError",
    "Preview",
    "RuleView",
    "add_binding",
    "apply_bindings",
    "apply_node_categories",
    "apply_rules",
    "bindings_for_node",
    "create_policy",
    "item_default",
    "item_key",
    "nodes_for_scope",
    "overrides_of",
    "parse_categories",
    "parse_match",
    "preview",
    "rules_from_categories",
    "rules_from_form",
    "rules_of",
    "set_item_choice",
    "update_policy",
    "validate_rules",
    "views_from_dicts",
]
