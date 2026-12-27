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

from ztnms.core import bulk_lock
from ztnms.core.models import (
    Alert,
    AlertRule,
    CatalogItem,
    CliCredentialLink,
    Event,
    MonitoringPolicyBinding,
    Node,
    NodeComponent,
    Policy,
    Site,
    TopologyLink,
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
    await bulk_lock.serialize(db)
    internal = await _scalar(
        db, select(func.count()).where(Node.id.in_(ids), Node.origin == "internal")
    )
    if internal:
        raise DeletionError("El nodo interno del sistema no se puede borrar.")
    # The nodes before anything that points at them, in the order an edit takes them: an edit of
    # one of them waits here holding nothing. NO KEY: the collectors' inserts do not wait.
    await db.execute(
        select(Node.id).where(Node.id.in_(ids)).order_by(Node.id).with_for_update(key_share=True)
    )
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
    db: AsyncSession,
    site: Site,
    *,
    move_to: int | None = None,
    with_nodes: bool = False,
    confirmed: Sequence[int] | None = None,
) -> tuple[int, int]:
    """Delete a POP. Its nodes are moved to ``move_to`` or deleted (``with_nodes``); with neither
    and nodes present it refuses. Returns (nodes moved, nodes deleted).

    ``confirmed`` are the nodes the operator saw (and the audit recorded): if the POP holds others
    once the lock is taken, nothing is deleted (A8-03)."""
    await bulk_lock.serialize(db)
    ids = await pop_node_ids(db, site.id)
    if with_nodes and confirmed is not None and set(ids) != set(confirmed):
        raise DeletionError(
            "Los nodos del POP cambiaron desde la confirmación: "
            "revise el impacto y confirme otra vez."
        )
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


# --- several POPs at once (the POP list's bulk deletion, and POPs a node deletion leaves empty) ---


@dataclass(slots=True)
class PopReview:
    """What deleting one POP would involve, as the confirmation page shows it and as it is checked
    again when the operator confirms."""

    site_id: int
    label: str
    name: str
    nodes: int = 0  # nodes that would still be in it (not counting those being deleted with it)
    sample_nodes: list[str] = field(default_factory=list)
    links_in: int = 0  # links of OTHER nodes that point at this POP: they go with it
    policies: int = 0  # its polling policy, monitoring-policy bindings and CLI credential links
    transport_hosts: int = 0  # equipment the external graph (cached snapshot) lists for it
    blockers: list[str] = field(default_factory=list)

    @property
    def deletable(self) -> bool:
        return not self.blockers


@dataclass(slots=True)
class PopsResult:
    deleted: list[PopReview] = field(default_factory=list)
    skipped: list[PopReview] = field(default_factory=list)  # need a review, each with its reasons


async def _cached_transport_hosts(db: AsyncSession, nemonico: str | None) -> int:
    """Equipment the last snapshot of the external graph lists for this POP. Reads only the cache
    table (no network): a POP whose nemonico the graph knows is not deleted without a review."""
    if not nemonico:
        return 0
    rows = (
        await db.execute(
            text(
                "SELECT COALESCE(max(jsonb_array_length(payload->'hosts')), 0) "
                "FROM data_source_cache WHERE key = :k AND payload->>'found' = 'true' "
                "AND jsonb_typeof(payload->'hosts') = 'array'"
            ),
            {"k": f"pop:{nemonico}"},
        )
    ).scalar_one()
    return int(rows or 0)


async def review_pops(
    db: AsyncSession,
    site_ids: Sequence[int],
    *,
    leaving: Sequence[int] = (),
    protect_config: bool = False,
) -> list[PopReview]:
    """Review POPs for deletion. ``leaving`` are node ids that are being deleted in the same
    operation: they do not count as nodes the POP still has. The internal site is never a POP.
    With ``protect_config`` (the automatic cleanup of sites a node operation leaves empty) a site
    that carries its own configuration (credential, CLI access or policies) is kept, not removed."""
    ids = sorted(set(site_ids))
    if not ids:
        return []
    gone = set(leaving)
    sites = {
        s.id: s
        for s in (await db.execute(select(Site).where(Site.id.in_(ids)))).scalars()
        if not (s.attrs or {}).get("internal")
    }
    nodes_by_site: dict[int, list[Node]] = {i: [] for i in sites}
    for node in (
        await db.execute(
            select(Node)
            .where(Node.site_id.in_(list(sites)), Node.origin != "internal")
            .order_by(Node.mgmt_ip)
        )
    ).scalars():
        if node.id not in gone:
            nodes_by_site[node.site_id].append(node)
    out: list[PopReview] = []
    for sid in ids:
        site = sites.get(sid)
        if site is None:
            continue
        label = site.nemonico or site.name
        rest = nodes_by_site[sid]
        rv = PopReview(
            site_id=sid,
            label=label,
            name=site.name,
            nodes=len(rest),
            sample_nodes=[
                f"{n.mgmt_ip} ({n.sys_name})" if n.sys_name else str(n.mgmt_ip) for n in rest[:6]
            ],
        )
        rv.links_in = await _scalar(
            db,
            select(func.count())
            .select_from(TopologyLink)
            .where(TopologyLink.remote_site_id == sid, TopologyLink.node_id.not_in(gone or [0])),
        )
        rv.policies = (
            await _scalar(db, select(func.count()).select_from(Policy).where(Policy.site_id == sid))
            + await _scalar(
                db,
                select(func.count())
                .select_from(MonitoringPolicyBinding)
                .where(
                    MonitoringPolicyBinding.scope_type == "pop",
                    MonitoringPolicyBinding.scope_value == str(sid),
                ),
            )
            + await _scalar(
                db,
                select(func.count())
                .select_from(CliCredentialLink)
                .where(CliCredentialLink.scope == "site", CliCredentialLink.scope_id == sid),
            )
        )
        rv.transport_hosts = await _cached_transport_hosts(db, site.nemonico)
        if protect_config and (
            site.snmp_credential_id or site.cli_method or site.cli_port or rv.policies
        ):
            rv.blockers.append(
                "tiene credenciales, acceso o políticas propias del sitio: se conserva"
            )
        if rv.nodes:
            rv.blockers.append(
                f"tiene {rv.nodes} nodo(s): muévalos o bórrelos con el borrado individual del POP"
            )
        if rv.transport_hosts:
            rv.blockers.append(
                f"el grafo externo lista {rv.transport_hosts} equipo(s) de transporte para este POP"
            )
        out.append(rv)
    return out


async def pops_left_empty(db: AsyncSession, node_ids: Sequence[int]) -> list[int]:
    """POPs that would have no node left once ``node_ids`` are deleted (the internal site never)."""
    ids = sorted(set(node_ids))
    if not ids:
        return []
    touched = {
        int(r) for r in (await db.execute(select(Node.site_id).where(Node.id.in_(ids)))).scalars()
    }
    still = {
        int(r)
        for r in (
            await db.execute(
                select(Node.site_id).where(
                    Node.site_id.in_(touched), Node.origin != "internal", Node.id.not_in(ids)
                )
            )
        ).scalars()
    }
    internal = {
        s.id
        for s in (await db.execute(select(Site).where(Site.id.in_(touched)))).scalars()
        if (s.attrs or {}).get("internal")
    }
    return sorted(touched - still - internal)


async def delete_pops(
    db: AsyncSession,
    site_ids: Sequence[int],
    *,
    leaving: Sequence[int] = (),
    protect_config: bool = False,
) -> PopsResult:
    """Check each POP again and delete the ones with nothing left that blocks them, with the same
    ``delete_pop`` the individual deletion uses. The others are returned with their reasons."""
    result = PopsResult()
    for rv in await review_pops(db, site_ids, leaving=leaving, protect_config=protect_config):
        if not rv.deletable:
            result.skipped.append(rv)
            continue
        site = await db.get(Site, rv.site_id)
        if site is None:
            continue
        try:
            async with db.begin_nested():
                await delete_pop(db, site)
        except DeletionError as exc:
            rv.blockers.append(str(exc))
            result.skipped.append(rv)
            continue
        result.deleted.append(rv)
    return result
