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

OTHER = "*"  # the items of a category that no capability of the vocabulary names
STATE_LABELS = {
    "complete": "completo",
    "partial": "parcial",
    "failed": "falló",
    "pending": "sin terminar",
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


async def nodes(db: AsyncSession, batch: str, flt: Filters | None = None) -> list[BatchNode]:
    """The nodes of an import batch with how their discovery went (filtered)."""
    rows = list(
        (
            await db.execute(
                select(Node, Site)
                .join(Site, Site.id == Node.site_id)
                .where(Node.attrs["import_batch"].astext == batch, Node.origin != "internal")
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


async def groups(db: AsyncSession, batch_nodes: list[BatchNode]) -> list[GroupStat]:
    """The capabilities (grouped by category) with where each one was found, was not observed after
    a complete discovery, or cannot be told yet."""
    stats: dict[tuple[str, str], GroupStat] = {}
    for cat in Category:
        for cap in expected.of(cat.value):
            stats[(cat.value, cap.key)] = GroupStat(
                cat.value, cap.key, cap.label, cap.help, cap.star
            )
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
            key = expected.capability_of(category, metric) or OTHER
            st = stats.get((category, key))
            if st is None:  # items outside the vocabulary of that category
                st = stats[(category, key)] = GroupStat(category, OTHER, "Otros de esta categoría")
            st.found.add(int(node_id))
            st.items += int(n)
            st.active += int(active)
    by_id = {n.id: n for n in batch_nodes}
    out: list[GroupStat] = []
    for (_category, key), st in stats.items():
        if key == OTHER and not st.found:
            continue  # nothing outside the vocabulary: no «otros» row
        for nid, node in by_id.items():
            if nid in st.found:
                continue
            (st.absent if node.state == "complete" else st.pending).append(nid)
        out.append(st)
    order = {c.value: i for i, c in enumerate(Category)}
    out.sort(key=lambda s: (order.get(s.category, 99), s.key == OTHER))
    return out


# --- choosing and applying ----------------------------------------------------------------


def rules_from_selection(form: Any) -> list[monpolicy.RuleView]:
    """The saved-selection rules of the ticked capabilities (the same ``Match.only`` the policies
    use): per category the ticked keys, and every other item of it when «otros» is ticked."""
    rules: list[monpolicy.RuleView] = []
    for cat in Category:
        keys = [
            cap.key for cap in expected.of(cat.value) if form.get(f"cap_{cat.value}__{cap.key}")
        ]
        other = bool(form.get(f"other_{cat.value}"))
        if not keys and not other:
            continue
        rules.append(
            monpolicy.RuleView(
                cat.value,
                monpolicy.Match(select="all" if other else "recommended", only=keys),
                None,
            )
        )
    return rules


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
        if r.match.select == "all":
            ticked[f"other_{r.category}"] = "1"
    return ticked


async def preview(
    db: AsyncSession, rules: list[monpolicy.RuleView], node_ids: list[int]
) -> tuple[monpolicy.Preview, int]:
    return await monpolicy.preview_nodes(db, rules, node_ids)


async def apply(
    db: AsyncSession,
    rules: list[monpolicy.RuleView],
    node_ids: list[int],
    *,
    user_id: int | None,
    chunk: int = 100,
) -> monpolicy.Preview:
    """Turn the selection on over the SAVED catalog, ``chunk`` nodes per transaction (a crash keeps
    what was done; repeating it continues and creates nothing twice). No device is contacted."""
    total = monpolicy.Preview(nodes=len(node_ids))
    for i in range(0, len(node_ids), chunk):
        part = await monpolicy.apply_rules(db, rules, node_ids[i : i + chunk], user_id=user_id)
        total.to_activate += part.to_activate
        total.already += part.already
        for k, v in part.by_category.items():
            total.by_category[k] = total.by_category.get(k, 0) + v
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
