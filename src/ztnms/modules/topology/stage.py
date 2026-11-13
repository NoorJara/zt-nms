"""Pipeline stage ``lldp`` (ARCHITECTURE 4.9): LLDP neighbours of a node, by CLI."""

from __future__ import annotations

from ztnms.core.modules import StageContext, StageOutcome, StageStatus
from ztnms.modules.topology.lldp import LldpSkipError, collect_node


async def lldp_stage(ctx: StageContext) -> StageOutcome:
    try:
        summary = await collect_node(ctx.db, ctx.settings, ctx.node_id)
    except LldpSkipError as exc:
        return StageOutcome(StageStatus.SKIPPED, str(exc))
    except RuntimeError as exc:
        return StageOutcome(StageStatus.FAILED, str(exc))
    return StageOutcome(StageStatus.OK, None, summary.as_dict())


async def descriptors_stage(ctx: StageContext) -> StageOutcome:
    """Links inferred from interface descriptions (ADR-041): only for nodes with no LLDP."""
    from ztnms.modules.topology import descriptors

    async with ctx.db() as db:
        stats = await descriptors.rebuild(db, ctx.settings, node_ids=[ctx.node_id])
        await db.commit()
    return StageOutcome(StageStatus.OK, None, stats)
