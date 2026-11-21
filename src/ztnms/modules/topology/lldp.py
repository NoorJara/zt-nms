"""LLDP neighbourhoods, learned ONLY from the CLI (ADR-033).

``collect_node`` runs the profile's ``lldp_neighbors`` command (closed list, ADR-029), parses it and
stores the neighbours. A neighbour that stops appearing becomes ``stale`` after two collections; it
is never deleted. The far end is linked to a known node by learned chassis id, management IP or
sysName (only when exactly one node matches).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.cli_spec import CliRefusedError
from ztnms.core.config import Settings
from ztnms.core.events import emit, node_ref
from ztnms.core.models import LldpNeighbor, Node, TopologyLink
from ztnms.core.ssh_hostkeys import IDENTITY_PENDING
from ztnms.modules.cli import service as cli_service
from ztnms.modules.cli.access import CliNotConfiguredError
from ztnms.modules.cli.parsers import ParseError, get_parser
from ztnms.modules.cli.parsers.lldp import LldpRecord
from ztnms.modules.discovery.service import catalog

KEY = "lldp_neighbors"
STALE_AFTER_MISSES = 2


class LldpSkipError(Exception):
    """Nothing to collect on this node (no CLI, or the profile has no LLDP command)."""


@dataclass(slots=True)
class CollectSummary:
    seen: int = 0
    new: int = 0
    gone: int = 0
    linked: int = 0
    observed_at: datetime | None = None
    observations: list[tuple[LldpRecord, int | None]] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "summary": f"{self.seen} vecinos · {self.new} nuevos · {self.gone} perdidos · "
            f"{len(self.unknown)} sin nodo",
            "seen": self.seen,
            "new": self.new,
            "gone": self.gone,
            "linked": self.linked,
            "unknown": self.unknown[:50],
        }


def short_name(name: str | None) -> str:
    """sysName without domain, lowercase: ``PE1.net.example`` -> ``pe1``."""
    return re.split(r"[.]", (name or "").strip().lower(), maxsplit=1)[0]


async def match_remote(db: AsyncSession, node: Node, rec: LldpRecord) -> int | None:
    """Known node at the far end, or None. Order: learned chassis id, management IP, sysName."""
    others = (
        (await db.execute(select(Node).where(Node.id != node.id, Node.origin != "internal")))
        .scalars()
        .all()
    )
    by_chassis = [n for n in others if rec.chassis_id in (n.attrs or {}).get("lldp_chassis", [])]
    if len(by_chassis) == 1:
        return by_chassis[0].id
    if rec.mgmt_ip:
        by_ip = [n for n in others if str(n.mgmt_ip) == rec.mgmt_ip]
        if len(by_ip) == 1:
            return by_ip[0].id
    if rec.sys_name:
        key = short_name(rec.sys_name)
        by_name = [n for n in others if key and short_name(n.sys_name) == key]
        if len(by_name) == 1:
            return by_name[0].id
    return None


def _learn_chassis(remote: Node, chassis_id: str) -> None:
    attrs = dict(remote.attrs or {})
    known = list(attrs.get("lldp_chassis", []))
    if chassis_id not in known:
        attrs["lldp_chassis"] = [*known, chassis_id][-8:]
        remote.attrs = attrs


async def store(
    db: AsyncSession, node: Node, records: list[LldpRecord], now: datetime | None = None
) -> CollectSummary:
    now = now or datetime.now(UTC)
    summary = CollectSummary(seen=len(records), observed_at=now)
    existing = {
        (r.local_if, r.remote_chassis_id, r.remote_port_id): r
        for r in (
            await db.execute(select(LldpNeighbor).where(LldpNeighbor.node_id == node.id))
        ).scalars()
    }
    present: set[tuple[str, str, str]] = set()
    for rec in records:
        key = (rec.local_if, rec.chassis_id, rec.port_id)
        present.add(key)
        remote_id = await match_remote(db, node, rec)
        summary.observations.append((rec, remote_id))
        row = existing.get(key)
        if row is None:
            row = LldpNeighbor(
                node_id=node.id,
                local_if=rec.local_if,
                remote_chassis_id=rec.chassis_id,
                remote_port_id=rec.port_id,
                first_seen_at=now,
            )
            db.add(row)
            summary.new += 1
        row.remote_port_desc = rec.port_desc
        row.remote_if = rec.remote_if
        row.remote_sys_name = rec.sys_name
        row.remote_mgmt_ip = rec.mgmt_ip
        row.remote_node_id = remote_id
        row.state = "active"
        row.misses = 0
        row.last_seen_at = now
        row.raw = {"ttl": rec.ttl}
        if remote_id is not None:
            summary.linked += 1
            remote = await db.get(Node, remote_id)
            if remote is not None:
                _learn_chassis(remote, rec.chassis_id)
        else:
            summary.unknown.append(rec.sys_name or rec.chassis_id)
    for key, row in existing.items():
        if key in present:
            continue
        row.misses += 1
        if row.misses >= STALE_AFTER_MISSES and row.state != "stale":
            row.state = "stale"
            summary.gone += 1
    await db.flush()
    return summary


async def rematch_unlinked(db: AsyncSession) -> int:
    """Link neighbours whose far end was unknown when seen (a node added since)."""
    rows = (
        (
            await db.execute(
                select(LldpNeighbor).where(
                    LldpNeighbor.remote_node_id.is_(None), LldpNeighbor.state == "active"
                )
            )
        )
        .scalars()
        .all()
    )
    linked = 0
    for row in rows:
        node = await db.get(Node, row.node_id)
        if node is None:
            continue
        rec = LldpRecord(
            row.local_if,
            row.remote_chassis_id,
            row.remote_port_id,
            row.remote_port_desc,
            row.remote_sys_name,
            str(row.remote_mgmt_ip) if row.remote_mgmt_ip else None,
            None,
        )
        remote_id = await match_remote(db, node, rec)
        if remote_id is not None:
            row.remote_node_id = remote_id
            remote = await db.get(Node, remote_id)
            if remote is not None:
                _learn_chassis(remote, row.remote_chassis_id)
            linked += 1
    return linked


async def collect_node(
    factory: async_sessionmaker[AsyncSession], settings: Settings, node_id: int
) -> CollectSummary:
    """Run, parse and store. Raises LldpSkipError, CliRefusedError-free errors as RuntimeError."""
    async with factory() as db:
        node = await db.get(Node, node_id)
        if node is None:
            raise RuntimeError("el nodo ya no existe")
        profile = catalog().get(node.profile_id or "")
        spec = profile.cli if profile else None
        item = spec.allowed.get(KEY) if spec else None
        if spec is None or item is None or not item.parser:
            raise LldpSkipError("el perfil del nodo no define LLDP por CLI")
        try:
            results = await cli_service.run_commands(
                db, settings, node, spec, [KEY], use="discovery", audit=False
            )
        except CliNotConfiguredError as exc:
            raise LldpSkipError(str(exc)) from None
        except CliRefusedError as exc:
            raise RuntimeError(str(exc)) from None
        result = results[0]
        if result.kind.startswith("hostkey_"):
            # SNMP discovery goes on; only the CLI part waits for the SSH identity to be verified
            raise LldpSkipError(f"{IDENTITY_PENDING}: {result.error}")
        if not result.ok:
            raise RuntimeError(f"CLI: {result.error}")
        try:
            records = get_parser(item.parser)(result.output)
        except ParseError as exc:
            raise RuntimeError(f"no se entendió la salida LLDP: {exc}") from None
        # A scheduled collector and an operator may finish reading at the same time. LLDP
        # writes can also learn chassis IDs on peers, so serialize only the short write phase.
        await db.execute(text("SELECT pg_advisory_xact_lock(233, 5)"))
        summary = await store(db, node, records)
        await rematch_unlinked(db)
        if summary.seen:
            # LLDP always wins (ADR-041): a node that now has neighbours keeps no link inferred from
            # its interface descriptions (they would show a second, weaker line for the same wire)
            await db.execute(delete(TopologyLink).where(TopologyLink.node_id == node.id))
        if summary.new or summary.gone:
            await emit(
                db,
                "lldp",
                f"{node.label}: {summary.new} vecinos nuevos, {summary.gone} perdidos",
                node_id=node.id,
                data={
                    "new": summary.new,
                    "gone": summary.gone,
                    "node": await node_ref(db, node),
                },
            )
        await db.commit()
        return summary
