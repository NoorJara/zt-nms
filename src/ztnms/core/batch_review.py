# ruff: noqa: E501
"""The batch screen of an import: «Elegir qué monitorear» and «Verificar el resultado».

Everything here works on the catalog the discovery SAVED (``catalog_item``): choosing and applying
never query a device again, and applying the same selection twice creates nothing twice (a catalog
item has at most one monitored item; the operator's per-node exceptions are respected by
``monpolicy``). The capabilities are the closed vocabulary of ``expected``, the same words as
«Qué monitorear» everywhere else: nothing here names an OID or a device model.

For each capability and each node of the (filtered) batch, exactly one of:

* **found**    - the node's catalog has an item of it;
* **absent**   - not found, and the node's discovery COMPLETED: it was looked for and is not there;
* **pending**  - not found, and the discovery was partial, failed or has not run: not verified yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import expected, monpolicy
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.models import Node, NodeStage, Site
from ztnms.core.policy import Category
from ztnms.i18n import translate_text as _t

OTHER = "*"  # the items of a category that no capability of the vocabulary names
# The screen's sections, in order, and the catalog categories each one gathers.
SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("salud", "Salud", ("base", "environment")),
    ("interfaces", "Interfaces", ("interfaces",)),
    ("opticas", "Ópticas", ("optics",)),
    ("routing", "Routing", ("protocols",)),
    ("mpls", "MPLS", ("mpls",)),
    ("topologia", "Topología", ("lldp",)),
    ("alarmas", "Alarmas", ("alarms",)),
    ("transporte", "Transporte", ("transport_radio",)),
)
SECTION_OF = {cat: key for key, _label, cats in SECTIONS for cat in cats}
SECTION_LABEL = {key: label for key, label, _cats in SECTIONS}
STATE_LABELS = {
    "complete": _t("completo"),
    "partial": _t("parcial"),
    "failed": _t("falló"),
    "pending": _t("sin terminar"),
}


@dataclass(slots=True)
class BatchNode:
    id: int
    label: str
    ip: str
    site: str
    site_id: int
    role: str
    family: str
    state: str  # complete | partial | failed | pending
    detail: str = ""
    ssh: str | None = None  # verified | pending | unregistered | changed | None (not SSH)
    lldp_waits_identity: bool = False


@dataclass(slots=True)
class Filters:
    site: str = ""
    role: str = ""
    family: str = ""
    state: str = ""

    @classmethod
    def of(cls, params: Any) -> Filters:
        return cls(*(str(params.get(k, "")) for k in ("site", "role", "family", "state")))

    def query(self) -> dict[str, str]:
        return {k: v for k, v in (("site", self.site), ("role", self.role),
                                  ("family", self.family), ("state", self.state)) if v}  # fmt: skip


@dataclass(slots=True)
class OtherStat:
    """A discovered metric no capability of the vocabulary names («Otras capacidades descubiertas»)."""

    category: str
    metric: str
    found: set[int] = field(default_factory=set)
    items: int = 0
    active: int = 0

    @property
    def field(self) -> str:
        return f"metric_{self.category}__{self.metric}"

    @property
    def section(self) -> str:
        return SECTION_OF.get(self.category, "otras")


@dataclass(slots=True)
class GroupStat:
    category: str
    key: str  # capability key, or OTHER
    label: str
    help: str = ""
    star: bool = False
    found: set[int] = field(default_factory=set)
    items: int = 0
    active: int = 0
    absent: list[int] = field(default_factory=list)
    pending: list[int] = field(default_factory=list)

    @property
    def field(self) -> str:
        return f"cap_{self.category}__{self.key}" if self.key != OTHER else f"other_{self.category}"

    @property
    def section(self) -> str:
        return SECTION_OF.get(self.category, "otras")


def _state(
    node: Node, stage: NodeStage | None, identify: NodeStage | None = None
) -> tuple[str, str]:
    if identify is not None and identify.status == "failed":
        return "failed", f"no se pudo identificar: {identify.reason or ''}"[:200]
    if stage is None or stage.status in ("pending", "running", "blocked"):
        return "pending", "el discovery no ha terminado"
    if stage.status == "failed":
        return "failed", (stage.reason or "")[:200]
    if stage.status == "skipped":
        return "pending", (stage.reason or "omitido")[:200]
    disc = (node.attrs or {}).get("discovery") or {}
    if disc.get("incomplete"):
        return "partial", f"incompleto: {disc['incomplete']}"[:200]
    return "complete", ""


async def nodes(
    db: AsyncSession, batch: str, flt: Filters | None = None, *, node_id: int | None = None
) -> list[BatchNode]:
    """The nodes of an import batch (or one node) with how their discovery went (filtered)."""
    rows = list(
        (
            await db.execute(
                select(Node, Site)
                .join(Site, Site.id == Node.site_id)
                .where(
                    Node.id == node_id
                    if node_id is not None
                    else Node.attrs["import_batch"].astext == batch,
                    Node.origin != "internal",
                )
                .order_by(Node.id)
            )
        ).all()
    )
    ids = [n.id for n, _s in rows]
    stages: dict[tuple[int, str], NodeStage] = {}
    if ids:
        for st in (
            await db.execute(
                select(NodeStage).where(
                    NodeStage.node_id.in_(ids),
                    NodeStage.stage.in_(("identify", "discover", "lldp")),
                )
            )
        ).scalars():
            stages[(st.node_id, st.stage)] = st
    ssh = await hk.states(db, ids)
    out: list[BatchNode] = []
    for node, site in rows:
        state, detail = _state(
            node, stages.get((node.id, "discover")), stages.get((node.id, "identify"))
        )
        fp = (node.attrs or {}).get("fingerprint") or {}
        lldp = stages.get((node.id, "lldp"))
        out.append(
            BatchNode(
                node.id,
                node.label,
                str(node.mgmt_ip),
                site.nemonico or site.name,
                site.id,
                node.role,
                str(fp.get("family_label") or fp.get("family") or "—"),
                state,
                detail,
                ssh.get(node.id),
                bool(
                    lldp
                    and lldp.status == "skipped"
                    and (lldp.reason or "").startswith(hk.IDENTITY_PENDING)
                ),
            )
        )
    f = flt or Filters()
    return [
        n for n in out
        if (not f.site or str(n.site_id) == f.site) and (not f.role or n.role == f.role)
        and (not f.family or n.family == f.family) and (not f.state or n.state == f.state)
    ]  # fmt: skip


def facets(all_nodes: list[BatchNode]) -> dict[str, list[tuple[str, str]]]:
    """The values to filter by (POP, role, family, discovery result) of the whole batch."""
    sites = sorted({(str(n.site_id), n.site) for n in all_nodes}, key=lambda x: x[1])
    return {
        "site": sites,
        "role": sorted({(n.role, n.role) for n in all_nodes}),
        "family": sorted({(n.family, n.family) for n in all_nodes}),
        "state": [(k, v) for k, v in STATE_LABELS.items() if any(n.state == k for n in all_nodes)],
    }


def counts(all_nodes: list[BatchNode]) -> dict[str, int]:
    out = dict.fromkeys(STATE_LABELS, 0)
    for n in all_nodes:
        out[n.state] += 1
    return out


async def groups(
    db: AsyncSession, batch_nodes: list[BatchNode]
) -> tuple[list[GroupStat], list[OtherStat]]:
    """The capabilities of the vocabulary (with where each one was found, was not observed after a
    complete discovery, or cannot be told yet) and, apart, the discovered metrics outside it."""
    stats: dict[tuple[str, str], GroupStat] = {}
    for cat in Category:
        for cap in expected.of(cat.value):
            stats[(cat.value, cap.key)] = GroupStat(
                cat.value, cap.key, cap.label, cap.help, cap.star
            )
    others: dict[tuple[str, str], OtherStat] = {}
    ids = [n.id for n in batch_nodes]
    if ids:
        rows = await db.execute(
            text(
                "SELECT c.node_id, c.category, c.metric_key, count(*) AS n, count(m.id) AS active "
                "FROM catalog_item c LEFT JOIN monitored_item m ON m.catalog_item_id = c.id "
                "WHERE c.node_id = ANY(:ids) AND c.gone_at IS NULL "
                "GROUP BY c.node_id, c.category, c.metric_key"
            ),
            {"ids": ids},
        )
        for node_id, category, metric, n, active in rows.all():
            key = expected.capability_of(category, metric)
            if key is None:  # outside the vocabulary: «Otras capacidades descubiertas»
                other = others.setdefault((category, metric), OtherStat(category, metric))
                other.found.add(int(node_id))
                other.items += int(n)
                other.active += int(active)
                continue
            st = stats[(category, key)]
            st.found.add(int(node_id))
            st.items += int(n)
            st.active += int(active)
    by_id = {n.id: n for n in batch_nodes}
    out: list[GroupStat] = []
    for st in stats.values():
        for nid, node in by_id.items():
            if nid in st.found:
                continue
            (st.absent if node.state == "complete" else st.pending).append(nid)
        out.append(st)
    order = {c.value: i for i, c in enumerate(Category)}
    out.sort(key=lambda g: (order.get(g.category, 99),))
    return out, sorted(others.values(), key=lambda o: (order.get(o.category, 99), o.metric))


# --- choosing and applying ----------------------------------------------------------------


@dataclass(slots=True)
class Selection:
    """What the operator ticked: capabilities of the vocabulary (as ``monpolicy`` rules) and
    discovered metrics outside it (category -> metric keys)."""

    rules: list[monpolicy.RuleView] = field(default_factory=list)
    metrics: dict[str, set[str]] = field(default_factory=dict)
    iface: dict[str, str] = field(default_factory=dict)  # the interface criteria as typed (if_*)

    def __bool__(self) -> bool:
        return bool(self.rules or self.metrics)

    def fields(self) -> list[str]:
        out = [f"cap_{r.category}__{k}" for r in self.rules for k in (r.match.only or [])]
        out += [f"metric_{c}__{m}" for c, ms in self.metrics.items() for m in sorted(ms)]
        return out

    def query(self) -> dict[str, str]:
        """Everything the review form carries (ticked capabilities and interface criteria), as the
        query parameters that bring the same screen back."""
        return {**dict.fromkeys(self.fields(), "1"), **self.iface}


IFACE_FIELDS = (
    "if_scope", "if_up", "if_physical", "if_traffic", "if_include", "if_exclude", "if_mode",
    "if_noalias",
)  # fmt: skip


def _iface_match(form: Any) -> dict[str, Any]:
    """The interface criteria of the review form as Match values. «Todas las descubiertas» (the
    default) adds nothing; «Filtrar» adds the state, the selectors and the description texts."""
    if str(form.get("if_scope") or "all") != "filter":
        return {}
    match: dict[str, Any] = {}
    if form.get("if_up"):
        match["only_up"] = True
    if form.get("if_physical"):
        match["only_physical"] = True
    if form.get("if_traffic"):
        match["only_traffic"] = True
    match.update(
        monpolicy.alias_match(
            {
                "alias_include_interfaces": form.get("if_include", ""),
                "alias_exclude_interfaces": form.get("if_exclude", ""),
                "alias_mode_interfaces": form.get("if_mode", "any"),
                "alias_empty_interfaces": form.get("if_noalias", "auto"),
            },
            "_interfaces",
        )
    )
    return match


def selection_from_form(form: Any) -> Selection:
    """The ticked capabilities (``cap_<category>__<key>``), the ticked «otras» metrics
    (``metric_<category>__<metric>``) and, for older clients, ``other_<category>``."""
    sel = Selection()
    for cat in Category:
        keys = [
            cap.key for cap in expected.of(cat.value) if form.get(f"cap_{cat.value}__{cap.key}")
        ]
        other = bool(form.get(f"other_{cat.value}"))
        if keys or other:
            extra = _iface_match(form) if cat.value == Category.INTERFACES.value else {}
            sel.rules.append(
                monpolicy.RuleView(
                    cat.value,
                    monpolicy.Match(select="all" if other else "recommended", only=keys, **extra),
                    None,
                )
            )
        prefix = f"metric_{cat.value}__"
        chosen = {k[len(prefix) :] for k, v in form.items() if k.startswith(prefix) and v}
        if chosen:
            sel.metrics[cat.value] = chosen
    sel.iface = {k: str(form.get(k)) for k in IFACE_FIELDS if form.get(k)}
    return sel


def rules_from_selection(form: Any) -> list[monpolicy.RuleView]:
    return selection_from_form(form).rules


def selection_from_policy(rules: list[monpolicy.RuleView]) -> dict[str, str]:
    """The checkboxes a saved policy would tick (to start from a selection already proven)."""
    ticked: dict[str, str] = {}
    for r in rules:
        caps = expected.of(r.category)
        if r.match.only is not None:
            keys = list(r.match.only)
        elif r.match.select == "all":
            keys = [c.key for c in caps]
        else:
            keys = [c.key for c in caps if c.star]
        for k in keys:
            ticked[f"cap_{r.category}__{k}"] = "1"
    return ticked


@dataclass(slots=True)
class PlanRow:
    """One line of the confirmation: what turning on a capability would do, on the filtered nodes."""

    section: str
    label: str
    nodes: int = 0  # nodes where at least one item would be turned on
    items: int = 0
    already: int = 0  # items already active, left as they are
    intervals: dict[int, int] = field(default_factory=dict)  # seconds -> items


@dataclass(slots=True)
class Plan:
    rows: list[PlanRow] = field(default_factory=list)
    items: int = 0
    nodes: int = 0
    already: int = 0
    intervals: dict[int, int] = field(default_factory=dict)
    todo_by_node: dict[int, int] = field(default_factory=dict)
    # the interface items behind the selection: (catalog item, was already active)
    iface_items: list[tuple[Any, bool]] = field(default_factory=list)

    @property
    def ifaces(self) -> int:
        return len({i.component_id for i, _a in self.iface_items if i.component_id})

    @property
    def ifaces_already(self) -> int:
        return len({i.component_id for i, a in self.iface_items if a and i.component_id})

    @property
    def iface_nodes(self) -> int:
        return len({i.node_id for i, _a in self.iface_items})


def _label_of(category: str, metric: str) -> tuple[str, str]:
    key = expected.capability_of(category, metric)
    section = SECTION_LABEL.get(SECTION_OF.get(category, ""), "Otras capacidades")
    if key is None:
        return section, f"{metric} ({category})"
    cap = next(c for c in expected.of(category) if c.key == key)
    return section, cap.label


async def _metric_items(
    db: AsyncSession, metrics: dict[str, set[str]], node_ids: list[int]
) -> list[tuple[Any, Any]]:
    """Catalog items (with their monitored item, if any) of the chosen outside-the-vocabulary metrics."""
    from sqlalchemy import or_

    from ztnms.core.models import CatalogItem, MonitoredItem

    if not metrics or not node_ids:
        return []
    cond = or_(
        *[
            (CatalogItem.category == c) & CatalogItem.metric_key.in_(sorted(ms))
            for c, ms in metrics.items()
        ]
    )
    res = await db.execute(
        select(CatalogItem, MonitoredItem)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(CatalogItem.node_id.in_(node_ids), CatalogItem.gone_at.is_(None), cond)
    )
    excluded = {
        nid: monpolicy.overrides_of(attrs)[1]
        for nid, attrs in (
            await db.execute(select(Node.id, Node.attrs).where(Node.id.in_(node_ids)))
        ).all()
    }
    return [
        (item, mon)
        for item, mon in res.all()
        if monpolicy.item_key(item) not in excluded.get(item.node_id, ())
    ]


async def plan(db: AsyncSession, sel: Selection, node_ids: list[int]) -> Plan:
    """What applying the selection would do, per capability: nodes, items, interval and which
    items were already active (they are left as they are; the operator's exceptions are kept)."""
    rows: dict[tuple[str, str], PlanRow] = {}
    nodes_by_row: dict[tuple[str, str], set[int]] = {}
    out = Plan()

    def add(
        category: str, metric: str, node_id: int, interval: int | None, was_active: bool
    ) -> None:
        section, label = _label_of(category, metric)
        row = rows.setdefault((section, label), PlanRow(section, label))
        if was_active:
            row.already += 1
            out.already += 1
            return
        row.items += 1
        out.items += 1
        sec = int(interval or 0)
        row.intervals[sec] = row.intervals.get(sec, 0) + 1
        out.intervals[sec] = out.intervals.get(sec, 0) + 1
        nodes_by_row.setdefault((section, label), set()).add(node_id)
        out.todo_by_node[node_id] = out.todo_by_node.get(node_id, 0) + 1

    if sel.rules:
        todo, existing = await monpolicy.plan_detail(db, sel.rules, node_ids)
        for item, rule in todo:
            add(item.category, item.metric_key, item.node_id,
                rule.interval_s or item.suggested_interval_s, False)  # fmt: skip
            if item.category == Category.INTERFACES.value:
                out.iface_items.append((item, False))
        for item, _rule in existing:
            add(item.category, item.metric_key, item.node_id, None, True)
            if item.category == Category.INTERFACES.value:
                out.iface_items.append((item, True))
    for item, mon in await _metric_items(db, sel.metrics, node_ids):
        add(
            item.category, item.metric_key, item.node_id, item.suggested_interval_s, mon is not None
        )
    for key, row in rows.items():
        row.nodes = len(nodes_by_row.get(key, ()))
    order = {label: i for i, (_k, label, _c) in enumerate(SECTIONS)}
    out.rows = sorted(rows.values(), key=lambda r: (order.get(r.section, 99), r.label))
    out.nodes = len(out.todo_by_node)
    return out


async def apply(
    db: AsyncSession,
    sel: Selection,
    node_ids: list[int],
    *,
    user_id: int | None,
    chunk: int = 100,
) -> monpolicy.Preview:
    """Turn the selection on over the SAVED catalog, ``chunk`` nodes per transaction (a crash keeps
    what was done; repeating it continues and creates nothing twice). No device is contacted."""
    from ztnms.core.models import MonitoredItem

    total = monpolicy.Preview(nodes=len(node_ids))
    for i in range(0, len(node_ids), chunk):
        part_ids = node_ids[i : i + chunk]
        if sel.rules:
            part = await monpolicy.apply_rules(db, sel.rules, part_ids, user_id=user_id)
            total.to_activate += part.to_activate
            total.already += part.already
            for k, v in part.by_category.items():
                total.by_category[k] = total.by_category.get(k, 0) + v
        for item, mon in await _metric_items(db, sel.metrics, part_ids):
            if mon is not None:
                total.already += 1
                continue
            db.add(
                MonitoredItem(
                    catalog_item_id=item.id, interval_s=item.suggested_interval_s, enabled=True,
                    origin=monpolicy.ORIGIN, created_by=user_id,
                )
            )  # fmt: skip
            total.to_activate += 1
            total.by_category[item.category] = total.by_category.get(item.category, 0) + 1
        await db.flush()
        await db.commit()
    return total


async def close_review(db: AsyncSession, batch: str) -> int:
    """End the hold of «descubrir y revisar»: from now on the automatic paths work for the batch's
    nodes as for any other node (what the next discoveries find follows the policies)."""
    res = await db.execute(
        text(
            "UPDATE node SET attrs = attrs - 'import_review' "
            "WHERE attrs->>'import_batch' = :b AND attrs ? 'import_review'"
        ),
        {"b": batch},
    )
    return int(res.rowcount or 0)  # type: ignore[attr-defined]


# --- why a capability is missing, and what can be done -------------------------------------------


def gap_reason(
    node: BatchNode, category: str, *, cli_installed: bool
) -> tuple[str, list[dict[str, Any]]]:
    """The KNOWN reason a capability is not in a node's catalog and the actions that fit it: retry
    the discovery, verify the SSH identity, or cover it with a probed OID, an imported MIB or an
    authorized command (the closed list of the profile). With no evidence it says so."""
    retry = {"kind": "retry", "label": "Reintentar el discovery", "post": True}
    ssh = {
        "kind": "ssh", "label": "Verificar la clave SSH", "url": f"/m/cli/nodes/{node.id}#identidad",
        "post": False,
    }  # fmt: skip
    cover = [
        {"kind": "oid", "label": "Probar un OID", "url": f"/inventory/nodes/{node.id}#monitor-section"},
        {"kind": "mib", "label": "Importar una MIB", "url": "/m/mibdb/"},
        {"kind": "script", "label": "Incorporar un comando autorizado",
         "url": f"/inventory/nodes/{node.id}#monitor-section"},
    ]  # fmt: skip
    cli_blocked = node.ssh in ("pending", "unregistered", "changed") or node.lldp_waits_identity
    if category == "lldp" and cli_blocked:
        return (
            "Topología se descubre por CLI y la identidad SSH del equipo no está verificada: "
            "no se le han enviado credenciales.",
            [ssh] if cli_installed else [],
        )
    if node.state == "failed":
        return f"El discovery falló: {node.detail or 'sin detalle'}.", [retry]
    if node.state == "partial":
        return (
            f"El discovery quedó incompleto ({node.detail or 'sin detalle'}): todavía no se puede "
            "afirmar que el equipo no la tenga.",
            [retry],
        )
    if node.state == "pending":
        return "El discovery de este equipo todavía no terminó: no se pudo verificar.", [retry]
    return (
        f"El discovery se completó y el equipo (familia {node.family}) no la expone en lo que "
        "consulta su perfil, ni por las tablas estándar.",
        cover,
    )


async def found_rows(
    db: AsyncSession, node_ids: list[int], category: str, metrics: list[str]
) -> dict[int, tuple[int, int]]:
    """node -> (items, already active) of the given metrics of a category, from the saved catalog."""
    if not node_ids or not metrics:
        return {}
    rows = await db.execute(
        text(
            "SELECT c.node_id, count(*) AS n, count(m.id) AS active "
            "FROM catalog_item c LEFT JOIN monitored_item m ON m.catalog_item_id = c.id "
            "WHERE c.node_id = ANY(:ids) AND c.gone_at IS NULL AND c.category = :cat "
            "AND c.metric_key = ANY(:metrics) GROUP BY c.node_id"
        ),
        {"ids": node_ids, "cat": category, "metrics": metrics},
    )
    return {int(n): (int(i), int(a)) for n, i, a in rows.all()}


async def interface_rows(
    db: AsyncSession, plan: Plan, limit: int = 400
) -> tuple[list[dict[str, Any]], int]:
    """The reviewable list behind an interface selection, one line per interface: node, name,
    description (or «sin descripción»), state and how many of its items are new / already active.
    Returns (rows, total interfaces) with the rows cut at ``limit``."""
    from ztnms.core.models import NodeComponent

    by_comp: dict[int, dict[str, int]] = {}
    node_of: dict[int, int] = {}
    for item, active in plan.iface_items:
        if not item.component_id:
            continue
        c = by_comp.setdefault(item.component_id, {"new": 0, "active": 0})
        c["active" if active else "new"] += 1
        node_of[item.component_id] = item.node_id
    if not by_comp:
        return [], 0
    comps = {
        c.id: c
        for c in (
            await db.execute(select(NodeComponent).where(NodeComponent.id.in_(list(by_comp))))
        ).scalars()
    }
    nodes = {
        n.id: n
        for n in (
            await db.execute(select(Node).where(Node.id.in_(set(node_of.values()))))
        ).scalars()
    }
    rows = []
    for cid, counts in by_comp.items():
        comp = comps.get(cid)
        if comp is None:
            continue
        a = comp.attrs or {}
        alias = str(a.get("alias") or "").strip()
        admin_down = a.get("admin") == 2
        rows.append(
            {
                "node": nodes[node_of[cid]].label,
                "ip": str(nodes[node_of[cid]].mgmt_ip),
                "name": comp.name or comp.key,
                "alias": alias,
                "state": "admin down" if admin_down else ("UP" if a.get("up") else "DOWN"),
                "new": counts["new"],
                "active": counts["active"],
            }
        )
    rows.sort(key=lambda r: (r["ip"], r["name"]))
    return rows[:limit], len(rows)
