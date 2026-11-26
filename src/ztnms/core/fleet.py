"""«Recomendado por la flota» (M10): what the nodes like this one already monitor.

A profile recommends what its authors expected; the fleet recommends what this installation's
operators actually chose. For a node, the peers are the other nodes identified with the same
profile. A metric is fleet-recommended when enough peers monitor it. Nothing here is a list of
metrics per equipment type: the answer is computed from the installation's own selections.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import CatalogItem, MonitoredItem, Node

MIN_PEERS = 3  # fewer similar nodes is an anecdote, not a fleet
MIN_SHARE = 0.7  # share of the peers that must monitor a metric to recommend it


async def fleet_keys(
    db: AsyncSession, node: Node, *, min_peers: int = MIN_PEERS, min_share: float = MIN_SHARE
) -> set[str]:
    """Metric keys that at least ``min_share`` of the peers with a monitored selection monitor."""
    if not node.profile_id:
        return set()
    peer = select(Node.id).where(
        Node.profile_id == node.profile_id, Node.id != node.id, Node.origin != "internal"
    )
    monitored = (
        select(CatalogItem.node_id.label("node_id"), CatalogItem.metric_key.label("metric"))
        .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .where(
            MonitoredItem.enabled,
            CatalogItem.gone_at.is_(None),
            CatalogItem.node_id.in_(peer),
        )
        .distinct()
        .subquery()
    )
    peers_with_selection = (
        await db.execute(select(func.count(func.distinct(monitored.c.node_id))))
    ).scalar_one()
    if peers_with_selection < min_peers:
        return set()
    rows = (
        await db.execute(select(monitored.c.metric, func.count()).group_by(monitored.c.metric))
    ).all()
    return {m for m, n in rows if n / peers_with_selection >= min_share}
