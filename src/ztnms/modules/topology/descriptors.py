"""Links inferred from interface descriptions (ADR-041), for nodes that have no LLDP neighbours.

Many devices (or whole vendors/roles) give no LLDP, but operators name their ports after what is on
the other side ("UPLINK a ZM982"). This reads the ``alias`` / ``descr`` text of the interfaces that
discovery already stored (nothing is queried on the network), looks for tokens that match the
mnemonic of a KNOWN POP (``ZTNMS_DESCRIPTOR_PATTERN``, group 1 = candidate) and records a link of
kind ``descriptor`` with a confidence below LLDP's (kind ``transport`` when the port has radio
readings, M11 / ADR-044). LLDP always wins: the moment a node has LLDP
neighbours its inferred links are removed. Ambiguous ports (two POPs named) and the node's own POP
are never linked; unknown tokens are ignored (a regex hit is only a candidate until it is a POP).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Settings
from ztnms.core.models import CatalogItem, LldpNeighbor, Node, NodeComponent, Site, TopologyLink

CONFIDENCE = {"alias": 0.5, "descr": 0.3}  # LLDP is 1.0 by definition
LOOPBACK_IF_TYPE = 24
KINDS = ("descriptor", "transport")
RF_TABLE = "xf_radio"  # MINI-LINK RF port table indexed by IF-MIB ifIndex
MAX_TEXT = 255


@dataclass(frozen=True, slots=True)
class Finding:
    local_if: str
    field: str
    matched: str
    evidence: str


def find_pops(text: str, pattern: re.Pattern[str], known: set[str]) -> list[str]:
    """Distinct known mnemonics named in ``text`` (upper case, in order of appearance)."""
    found: list[str] = []
    for m in pattern.finditer(text[:MAX_TEXT]):
        token = (m.group(1) if m.re.groups else m.group(0)).upper()
        if token in known and token not in found:
            found.append(token)
    return found


def interface_findings(
    attrs_by_if: dict[str, dict[str, Any]],
    pattern: re.Pattern[str],
    known: set[str],
    fields: list[str],
    own_pop: str | None,
) -> tuple[list[Finding], int]:
    """(findings, ambiguous ports). One finding per port; a port naming two POPs is skipped."""
    out: list[Finding] = []
    ambiguous = 0
    for ifname, attrs in attrs_by_if.items():
        if attrs.get("type") == LOOPBACK_IF_TYPE:
            continue
        for fld in fields:  # alias first: it is the text an operator writes on purpose
            text = str(attrs.get(fld) or "").strip()
            if not text:
                continue
            pops = [p for p in find_pops(text, pattern, known) if p != own_pop]
            if len(pops) == 1:
                out.append(Finding(ifname, fld, pops[0], text[:MAX_TEXT]))
                break
            if len(pops) > 1:
                ambiguous += 1
                break
    return out, ambiguous


async def _radio_ports(db: AsyncSession, node_id: int) -> set[tuple[str, datetime]]:
    """RF port indices with readings from the same stored discovery as the component."""
    rows = await db.execute(
        select(NodeComponent.snmp_index, NodeComponent.last_seen_at)
        .join(CatalogItem, CatalogItem.component_id == NodeComponent.id)
        .where(
            NodeComponent.node_id == node_id,
            NodeComponent.kind == "radio",
            NodeComponent.valid_to.is_(None),
            NodeComponent.attrs["_table"].astext == RF_TABLE,
            CatalogItem.node_id == node_id,
            CatalogItem.origin == "discovery",
            CatalogItem.category == "transport_radio",
            CatalogItem.attrs["table"].astext == RF_TABLE,
            CatalogItem.gone_at.is_(None),
            CatalogItem.last_seen_at == NodeComponent.last_seen_at,
        )
        .distinct()
    )
    return {(index, seen_at) for index, seen_at in rows if index and seen_at is not None}


async def _lldp_nodes(db: AsyncSession) -> set[int]:
    """Nodes in an ACTIVE LLDP adjacency (as the one that saw it, or as the far end)."""
    seen = {
        n
        for (n,) in await db.execute(
            select(LldpNeighbor.node_id).where(LldpNeighbor.state == "active").distinct()
        )
    }
    far = {
        n
        for (n,) in await db.execute(
            select(LldpNeighbor.remote_node_id)
            .where(LldpNeighbor.state == "active", LldpNeighbor.remote_node_id.is_not(None))
            .distinct()
        )
        if n is not None
    }
    return seen | far


async def rebuild(
    db: AsyncSession, settings: Settings, *, node_ids: list[int] | None = None
) -> dict[str, int]:
    """Recompute the descriptor links of ``node_ids`` (all nodes when ``None``)."""
    pattern = re.compile(settings.descriptor_pattern)
    fields = settings.descriptor_fields.split(",")
    sites = {
        s.id: s
        for s in (await db.execute(select(Site).where(Site.nemonico.is_not(None)))).scalars()
    }
    by_nem = {s.nemonico: s for s in sites.values() if s.nemonico}
    known = set(by_nem)
    node_counts: dict[int, list[int]] = defaultdict(list)
    for nid, sid in await db.execute(
        select(Node.id, Node.site_id).where(Node.origin != "internal")
    ):
        node_counts[sid].append(nid)
    with_lldp = await _lldp_nodes(db)
    stmt = select(Node.id, Node.site_id, Node.attrs["discovery"]["tables"]).where(
        Node.origin != "internal"
    )
    if node_ids is not None:
        stmt = stmt.where(Node.id.in_(node_ids))
    nodes = list((await db.execute(stmt)).all())
    stats = {"nodes": 0, "links": 0, "removed": 0, "ambiguous": 0, "skipped_lldp": 0}
    now = datetime.now(UTC)
    for nid, site_id, tables in nodes:
        if nid in with_lldp or not known:
            stats["skipped_lldp"] += int(nid in with_lldp)
            res = await db.execute(delete(TopologyLink).where(TopologyLink.node_id == nid))
            stats["removed"] += res.rowcount or 0  # type: ignore[attr-defined]
            continue
        comps = (
            await db.execute(
                select(
                    NodeComponent.key,
                    NodeComponent.attrs,
                    NodeComponent.snmp_index,
                    NodeComponent.last_seen_at,
                ).where(
                    NodeComponent.node_id == nid,
                    NodeComponent.kind == "interface",
                    NodeComponent.valid_to.is_(None),
                )
            )
        ).all()
        own = sites[site_id].nemonico if site_id in sites else None
        findings, amb = interface_findings(
            {k: a or {} for k, a, _, _ in comps}, pattern, known, fields, own
        )
        stats["nodes"] += 1
        stats["ambiguous"] += amb
        rf_ports = (
            await _radio_ports(db, nid) if tables and tables.get(RF_TABLE) == "found" else set()
        )
        radio = {key for key, _, index, seen_at in comps if (index, seen_at) in rf_ports}
        keep: set[tuple[str, int]] = set()
        for f in findings:
            site = by_nem[f.matched]
            kind = "transport" if f.local_if in radio else "descriptor"
            keep.add((f.local_if, site.id))
            only = node_counts.get(site.id, [])
            remote_node = only[0] if len(only) == 1 and only[0] != nid else None
            row = (
                await db.execute(
                    select(TopologyLink).where(
                        TopologyLink.node_id == nid,
                        TopologyLink.local_if == f.local_if,
                        TopologyLink.remote_site_id == site.id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                db.add(
                    TopologyLink(
                        node_id=nid,
                        local_if=f.local_if,
                        remote_site_id=site.id,
                        kind=kind,
                        remote_node_id=remote_node,
                        source_field=f.field,
                        evidence=f.evidence,
                        matched=f.matched,
                        confidence=CONFIDENCE[f.field],
                        last_seen_at=now,
                    )
                )
                stats["links"] += 1
            else:
                row.kind = kind  # a port can become (or stop being) a radio port between runs
                row.remote_node_id = remote_node
                row.source_field = f.field
                row.evidence = f.evidence
                row.confidence = CONFIDENCE[f.field]
                row.last_seen_at = now
        old = (await db.execute(select(TopologyLink).where(TopologyLink.node_id == nid))).scalars()
        for link in old:  # ports whose text no longer names a POP
            if (link.local_if, link.remote_site_id) not in keep:
                await db.delete(link)
                stats["removed"] += 1
    await db.flush()
    return stats


async def link_counts(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(TopologyLink))).scalar_one())
