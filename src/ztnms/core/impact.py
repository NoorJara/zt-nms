"""Impact of a node going down, from the links zt-nms knows (D3, ADR-048).

Read-only and derived: it uses the ACTIVE LLDP links between nodes of zt-nms (the ones the CLI
discovered, ADR-033) and nothing else; inferred (description) and transport links are left out,
and so is the external graph. A link LLDP did not discover does not exist for this calculation, so
the result can overstate the impact: the page says so and counts the nodes it cannot judge.

"Isolated" needs an anchor: a node is isolated when it had a path to some anchor and, without the
failed node, has none. Anchors are the PE nodes; with no PE (or only the failed one) the biggest
connected group of the network stands in, and the result says so.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import LldpNeighbor, Node, Site

Adjacency = dict[int, set[int]]


@dataclass(slots=True)
class Result:
    node_id: int
    anchors: list[int] = field(default_factory=list)
    anchor_kind: str = "pe"  # pe | largest | none
    failed_is_anchor: bool = False
    isolated: list[int] = field(default_factory=list)  # had a path to an anchor, now has none
    degraded: list[int] = field(default_factory=list)  # lose a neighbour, keep a path (a backup)
    no_path_before: int = 0  # nodes that already had no path to an anchor (not caused by this one)
    unlinked: int = 0  # nodes with no known link at all: they cannot be judged
    node_has_links: bool = True


def _reach(adj: Adjacency, start: set[int], skip: int | None = None) -> set[int]:
    seen = {s for s in start if s != skip}
    queue = deque(seen)
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt != skip and nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def _largest_group(adj: Adjacency) -> set[int]:
    best: set[int] = set()
    seen: set[int] = set()
    for n in sorted(adj):
        if n in seen:
            continue
        group = _reach(adj, {n})
        seen |= group
        if len(group) > len(best):
            best = group
    return best


def analyze(adj: Adjacency, node_id: int, pe: set[int], *, all_nodes: set[int]) -> Result:
    """Impact of ``node_id`` going down. ``adj`` is the undirected adjacency of the known links,
    ``pe`` the PE nodes, ``all_nodes`` every node of zt-nms (to count those without links)."""
    res = Result(node_id=node_id)
    res.node_has_links = bool(adj.get(node_id))
    res.unlinked = len([n for n in all_nodes if n != node_id and not adj.get(n)])
    anchors = {n for n in pe if n != node_id and adj.get(n)}
    res.failed_is_anchor = node_id in pe
    if anchors:
        res.anchor_kind = "pe"
    else:
        # no usable PE: the biggest group of the network without the failed node stands in
        pruned = {k: v - {node_id} for k, v in adj.items() if k != node_id}
        pruned = {k: v for k, v in pruned.items() if v}  # only nodes that still have a link
        anchors = _largest_group(pruned) if pruned else set()
        res.anchor_kind = "largest" if anchors else "none"
        # one anchor group is one anchor: any member reaches the rest of it
        if anchors:
            anchors = {min(anchors)}
    res.anchors = sorted(anchors)
    if not anchors:
        return res
    before = _reach(adj, anchors | ({node_id} if node_id in pe else set()))
    after = _reach(adj, anchors, skip=node_id)
    linked = {n for n in all_nodes if adj.get(n)}
    res.no_path_before = len(linked - before)
    res.isolated = sorted(before - after - {node_id})
    neighbours = adj.get(node_id, set())
    res.degraded = sorted(n for n in neighbours if n in after and n != node_id)
    return res


async def load(db: AsyncSession) -> tuple[Adjacency, set[int], set[int], dict[int, Node]]:
    """The adjacency of the active LLDP links between nodes of zt-nms, the PE ids, every node id
    and the nodes themselves (internal node left out)."""
    nodes = {
        n.id: n for n in (await db.execute(select(Node).where(Node.origin != "internal"))).scalars()
    }
    adj: Adjacency = {}
    rows = await db.execute(
        select(LldpNeighbor.node_id, LldpNeighbor.remote_node_id).where(
            LldpNeighbor.state == "active", LldpNeighbor.remote_node_id.is_not(None)
        )
    )
    for a, b in rows.all():
        if b is None or a == b or a not in nodes or b not in nodes:
            continue
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    pe = {i for i, n in nodes.items() if n.role == "PE" or n.tipo == "PE"}
    return adj, pe, set(nodes), nodes


@dataclass(slots=True)
class PopImpact:
    site_id: int | None
    name: str
    nodes: list[Node]
    own: bool = False  # the failed node's own POP


async def pops_of(db: AsyncSession, nodes: list[Node], failed: Node) -> list[PopImpact]:
    """Group affected nodes by POP (the failed node's own POP first)."""
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    groups: dict[int | None, PopImpact] = {}
    for n in nodes:
        s = sites.get(n.site_id)
        name = (s.nemonico or s.name) if s else "(sin POP)"
        g = groups.setdefault(
            n.site_id, PopImpact(n.site_id, name, [], n.site_id == failed.site_id)
        )
        g.nodes.append(n)
    return sorted(groups.values(), key=lambda g: (not g.own, g.name))
