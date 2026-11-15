"""Deleting nodes and POPs for real, with the data that hangs from them (piece A).

``impact`` says what a deletion would remove (the confirmation page shows it); ``delete_nodes``
does it. Everything goes in the caller's transaction. What the database cascades by itself
(catalog, monitored items, components, interfaces, LLDP rows, links) is counted but left to it;
what has no foreign key (samples, alert events, operator rules and CLI links pointing at a node,
policy bindings) is cleaned here so nothing is left orphaned. Alerts and events of the node go
with it (decision of the operator: a deleted node leaves no alert pointing nowhere).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import (
    Alert,
    AlertRule,
    CatalogItem,
    CliCredentialLink,
    Event,
    MonitoringPolicyBinding,
    Node,
    NodeComponent,
    Site,
)

CONFIRM_THRESHOLD = 20  # from this many nodes the operator must type the count to confirm


class DeletionError(Exception):
    """A deletion that cannot go ahead (shown to the operator as is)."""


@dataclass(slots=True)
class Impact:
    nodes: int = 0
    items: int = 0
    components: int = 0
    alerts: int = 0
    rules: int = 0
    sample_nodes: list[str] = field(default_factory=list)

    @property
    def needs_typing(self) -> bool:
        return self.nodes >= CONFIRM_THRESHOLD


async def _scalar(db: AsyncSession, stmt) -> int:  # type: ignore[no-untyped-def]
    return int((await db.execute(stmt)).scalar_one())


async def impact(db: AsyncSession, node_ids: Sequence[int]) -> Impact:
    ids = sorted(set(node_ids))
    if not ids:
        return Impact()
    item_ids = select(CatalogItem.id).where(CatalogItem.node_id.in_(ids))
    nodes = list(
        (
            await db.execute(select(Node).where(Node.id.in_(ids)).order_by(Node.mgmt_ip).limit(8))
        ).scalars()
    )
    return Impact(
        nodes=await _scalar(db, select(func.count()).where(Node.id.in_(ids))),
        items=await _scalar(db, select(func.count()).where(CatalogItem.node_id.in_(ids))),
        components=await _scalar(db, select(func.count()).where(NodeComponent.node_id.in_(ids))),
        alerts=await _scalar(db, select(func.count()).where(Alert.node_id.in_(ids))),
        rules=await _scalar(
            db,
            select(func.count()).where(
                ((AlertRule.scope_kind == "node") & AlertRule.scope_id.in_(ids))
                | ((AlertRule.scope_kind == "item") & AlertRule.scope_id.in_(item_ids))
            ),
        ),
        sample_nodes=[
            f"{n.mgmt_ip} ({n.sys_name})" if n.sys_name else str(n.mgmt_ip) for n in nodes
        ],
    )


async def delete_nodes(db: AsyncSession, node_ids: Sequence[int]) -> int:
    """Delete the nodes and everything that points at them. Returns how many nodes went."""
    ids = sorted(set(node_ids))
    if not ids:
        return 0
    internal = await _scalar(
        db, select(func.count()).where(Node.id.in_(ids), Node.origin == "internal")
    )
    if internal:
        raise DeletionError("El nodo interno del sistema no se puede borrar.")
    item_ids = list(
        (await db.execute(select(CatalogItem.id).where(CatalogItem.node_id.in_(ids)))).scalars()
    )
    if item_ids:  # hypertables without foreign key, keyed by the catalog item
        for table in ("sample", "sample_status"):
            await db.execute(
                text(f"DELETE FROM {table} WHERE item_id = ANY(CAST(:ids AS int[]))"),  # noqa: S608
                {"ids": item_ids},
            )
        await db.execute(
            delete(AlertRule).where(
                AlertRule.scope_kind == "item", AlertRule.scope_id.in_(item_ids)
            )
        )
    await db.execute(
        delete(AlertRule).where(AlertRule.scope_kind == "node", AlertRule.scope_id.in_(ids))
    )
    await db.execute(
        text("DELETE FROM alert_event WHERE node_id = ANY(CAST(:ids AS int[]))"), {"ids": ids}
    )
    await db.execute(delete(Alert).where(Alert.node_id.in_(ids)))  # labels cascade
    await db.execute(delete(Event).where(Event.node_id.in_(ids)))
    await db.execute(
        delete(CliCredentialLink).where(
            CliCredentialLink.scope == "node", CliCredentialLink.scope_id.in_(ids)
        )
    )
    await db.execute(
        delete(MonitoringPolicyBinding).where(
            MonitoringPolicyBinding.scope_type == "node",
            MonitoringPolicyBinding.scope_value.in_([str(i) for i in ids]),
        )
    )
    result = await db.execute(delete(Node).where(Node.id.in_(ids)))
    await db.flush()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def pop_node_ids(db: AsyncSession, site_id: int) -> list[int]:
    return list(
        (
            await db.execute(
                select(Node.id).where(Node.site_id == site_id, Node.origin != "internal")
            )
        ).scalars()
    )


async def delete_pop(
    db: AsyncSession, site: Site, *, move_to: int | None = None, with_nodes: bool = False
) -> tuple[int, int]:
    """Delete a POP. Its nodes are moved to ``move_to`` or deleted (``with_nodes``); with neither
    and nodes present it refuses. Returns (nodes moved, nodes deleted)."""
    ids = await pop_node_ids(db, site.id)
    moved = deleted = 0
    if ids:
        if with_nodes:
            deleted = await delete_nodes(db, ids)
        elif move_to and move_to != site.id and await db.get(Site, move_to) is not None:
            await db.execute(
                text("UPDATE node SET site_id = :to WHERE id = ANY(CAST(:ids AS int[]))"),
                {"to": move_to, "ids": ids},
            )
            moved = len(ids)
        else:
            raise DeletionError(
                f"El POP tiene {len(ids)} nodos: elija otro POP o «borrar también los nodos»."
            )
    await db.execute(
        delete(CliCredentialLink).where(
            CliCredentialLink.scope == "site", CliCredentialLink.scope_id == site.id
        )
    )
    await db.execute(
        delete(MonitoringPolicyBinding).where(
            MonitoringPolicyBinding.scope_type == "pop",
            MonitoringPolicyBinding.scope_value == str(site.id),
        )
    )
    await db.delete(site)
    await db.flush()
    return moved, deleted
