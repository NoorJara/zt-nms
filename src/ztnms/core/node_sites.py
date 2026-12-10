"""The site of a node is a datum of the node (ADR-063): moving nodes between sites and keeping the
site list free of leftovers. A site is created on demand when a node is given its mnemonic and is
removed on its own when it is left without nodes, so the operator never does a second cleanup.
What blocks that automatic removal is the same as for a bulk deletion (``deletion.review_pops``):
equipment the external graph lists for the site; those stay, and the result says why.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import bulk_lock, deletion, pops
from ztnms.core import inventory as inv
from ztnms.core.models import Node, Site


@dataclass(slots=True)
class MoveResult:
    moved: int = 0
    site_id: int | None = None
    label: str = ""
    created: bool = False
    cleaned: deletion.PopsResult = field(default_factory=deletion.PopsResult)


async def ensure_site(db: AsyncSession, code: str) -> tuple[Site, bool]:
    """The site with this mnemonic (created when it does not exist). Raises ``PopError``."""
    valid = pops.validate_nemonico(code)
    if valid is None:
        raise pops.PopError("Indique el nemónico del sitio.")
    site = await pops.by_nemonico(db, valid)
    if site is not None:
        return site, False
    try:
        site = await inv.save_site(db, site=None, name=valid)
    except inv.InventoryError:  # the name is taken by another site: the mnemonic is the key
        site = await inv.save_site(db, site=None, name=f"{valid} (sitio)")
    await pops.apply_fields(db, site, nemonico=valid)
    return site, True


async def preview_move(db: AsyncSession, node_ids: Sequence[int], code: str) -> dict[str, object]:
    """What moving the nodes to ``code`` involves: the target and the sites it leaves empty."""
    valid = pops.validate_nemonico(code)
    if valid is None:
        raise pops.PopError("Indique el nemónico del sitio.")
    target = await pops.by_nemonico(db, valid)
    ids = sorted(set(node_ids))
    emptied = await deletion.pops_left_empty(db, ids)
    if target is not None:
        emptied = [s for s in emptied if s != target.id]
    return {
        "nemonico": valid,
        "target": target,
        "reviews": await deletion.review_pops(db, emptied, leaving=ids, protect_config=True),
    }


async def move_nodes(db: AsyncSession, node_ids: Sequence[int], code: str) -> MoveResult:
    """Give the nodes the site ``code`` and remove the sites that this leaves empty (each one is
    checked again right before; one with a blocker stays and is reported)."""
    ids = sorted(set(node_ids))
    await bulk_lock.serialize(db)  # before the node rows: the cleanup of empty sites queues too
    site, created = await ensure_site(db, code)
    before = {
        int(s) for s in (await db.execute(select(Node.site_id).where(Node.id.in_(ids)))).scalars()
    } - {site.id}
    await db.execute(
        text("UPDATE node SET site_id = :to WHERE id = ANY(CAST(:ids AS int[]))"),
        {"to": site.id, "ids": ids},
    )
    await db.flush()
    result = MoveResult(
        moved=len(ids), site_id=site.id, label=site.nemonico or site.name, created=created
    )
    result.cleaned = await deletion.delete_pops(db, sorted(before), protect_config=True)
    return result
