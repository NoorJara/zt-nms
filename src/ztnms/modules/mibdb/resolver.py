"""OID <-> name resolution over the compiled MIB tables (ARCHITECTURE section 6.2).

* ``resolve("1.3.6.1.2.1.2.2.1.2.3")`` -> ``IF-MIB::ifDescr`` + instance ``3`` (longest prefix);
* ``to_oid("IF-MIB::ifDescr.3")`` or ``to_oid("ifDescr.3")`` -> ``1.3.6.1.2.1.2.2.1.2.3``.

When two modules define the same OID (e.g. RFC1213-MIB and IF-MIB), the SMIv2 module with the most
recent LAST-UPDATED wins, and an imported module wins over a shipped one with the same date.
The index is cached per process and reloaded when ``mibdb.generation`` changes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import AppSetting
from ztnms.modules.mibdb.models import MibModule, MibNotification, MibObject
from ztnms.modules.mibdb.store import GENERATION_KEY, ORIGIN_IMPORTED

OidKey = tuple[int, ...]
# ASN.1 roots that no module defines.
_ROOTS: dict[OidKey, str] = {(0,): "ccitt", (1,): "iso", (2,): "joint-iso-ccitt"}
CHECK_EVERY_S = 5.0


class ResolveError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class MibNode:
    id: int | None
    module: str
    name: str
    oid: OidKey
    kind: str
    nodetype: str | None = None
    syntax_type: str | None = None
    base_type: str | None = None
    access: str | None = None
    units: str | None = None
    display_hint: str | None = None
    enum: dict[str, int] | None = None
    index_cols: tuple[str, ...] = ()
    notification_id: int | None = None  # a NOTIFICATION-TYPE (a trap), not an object

    @property
    def qualified(self) -> str:
        return f"{self.module}::{self.name}" if self.module else self.name

    @property
    def oid_str(self) -> str:
        return ".".join(map(str, self.oid))


@dataclass(frozen=True, slots=True)
class Resolution:
    oid: str
    node: MibNode
    instance: OidKey

    @property
    def label(self) -> str:
        suffix = "".join(f".{x}" for x in self.instance)
        return f"{self.node.qualified}{suffix}"

    @property
    def exact(self) -> bool:
        return not self.instance

    def enum_label(self, value: int) -> str | None:
        if not self.node.enum:
            return None
        for label, number in self.node.enum.items():
            if number == value:
                return label
        return None

    def as_dict(self) -> dict[str, Any]:
        n = self.node
        return {
            "oid": self.oid,
            "label": self.label,
            "module": n.module or None,
            "name": n.name,
            "node_oid": n.oid_str,
            "instance": ".".join(map(str, self.instance)),
            "kind": n.kind,
            "nodetype": n.nodetype,
            "syntax": n.syntax_type,
            "base_type": n.base_type,
            "access": n.access,
            "units": n.units,
            "display_hint": n.display_hint,
            "enum": n.enum,
            "index": list(n.index_cols),
            "id": n.id,
            "notification_id": n.notification_id,
        }


def parse_oid(text: str) -> OidKey:
    raw = text.strip().lstrip(".")
    try:
        key = tuple(int(x) for x in raw.split("."))
    except ValueError:
        raise ResolveError(f"OID inválido: {text!r}") from None
    if not key or any(x < 0 for x in key) or len(key) > 128:
        raise ResolveError(f"OID inválido: {text!r}")
    return key


@dataclass
class MibIndex:
    by_oid: dict[OidKey, MibNode] = field(default_factory=dict)
    by_name: dict[str, list[MibNode]] = field(default_factory=dict)
    by_qualified: dict[str, MibNode] = field(default_factory=dict)
    generation: Any = None

    @classmethod
    def build(
        cls, nodes: list[tuple[MibNode, tuple[str, bool]]], generation: Any = None
    ) -> MibIndex:
        """``nodes``: (node, (last_updated, imported)) — higher sorts later and wins for an OID."""
        index = cls(generation=generation)
        for key, label in _ROOTS.items():
            index.by_oid[key] = MibNode(None, "", label, key, "root")
        for node, _rank in sorted(nodes, key=lambda item: item[1]):
            index.by_oid[node.oid] = node
            index.by_qualified[node.qualified] = node
            index.by_name.setdefault(node.name, []).append(node)
        for key, label in _ROOTS.items():
            index.by_name.setdefault(label, []).append(index.by_oid[key])
        return index

    def resolve(self, oid: str) -> Resolution:
        key = parse_oid(oid)
        for n in range(len(key), 0, -1):
            node = self.by_oid.get(key[:n])
            if node is not None:
                return Resolution(".".join(map(str, key)), node, key[n:])
        raise ResolveError(f"OID fuera de los árboles conocidos: {oid}")  # first arc > 2

    def lookup(self, name: str) -> MibNode:
        if "::" in name:
            node = self.by_qualified.get(name)
            if node is None:
                raise ResolveError(f"Nombre desconocido: {name}")
            return node
        candidates = self.by_name.get(name)
        if not candidates:
            raise ResolveError(f"Nombre desconocido: {name}")
        return candidates[-1]  # inserted by rank: the preferred definition is last

    def to_oid(self, label: str) -> str:
        """``MODULE::name.1.2``, ``name.1.2`` or a numeric OID."""
        text = label.strip()
        if not text:
            raise ResolveError("Nombre vacío.")
        if text.lstrip(".")[:1].isdigit():
            return ".".join(map(str, parse_oid(text)))
        head, _, rest = text.partition("::")
        module, tail = (head, rest) if rest else ("", head)
        name, _, suffix = tail.partition(".")
        node = self.lookup(f"{module}::{name}" if module else name)
        instance = parse_oid(suffix) if suffix else ()
        return ".".join(map(str, node.oid + instance))


# --- cache per process -----------------------------------------------------------------------


@dataclass
class _Cache:
    index: MibIndex | None = None
    checked_at: float = 0.0


_cache = _Cache()


async def _generation(db: AsyncSession) -> Any:
    row = await db.get(AppSetting, GENERATION_KEY)
    return row.value if row is not None else None


async def load_index(db: AsyncSession) -> MibIndex:
    rows = await db.execute(
        select(
            MibObject.id,
            MibObject.name,
            MibObject.oid,
            MibObject.kind,
            MibObject.nodetype,
            MibObject.syntax_type,
            MibObject.syntax_module,
            MibObject.base_type,
            MibObject.access,
            MibObject.units,
            MibObject.display_hint,
            MibObject.enum_values,
            MibObject.index_cols,
            MibModule.name,
            MibModule.last_updated,
            MibModule.origin,
        ).join(MibModule, MibModule.id == MibObject.module_id)
    )
    records = rows.all()
    tcs: dict[tuple[str, str], Any] = {
        (r[13], r[1]): r for r in records if r[2] is None and r[3] in ("textualconvention", "type")
    }
    nodes: list[tuple[MibNode, tuple[str, bool]]] = []
    for r in records:
        if r[2] is None:
            continue
        enum, hint, base = r[11], r[10], r[7]
        if r[5] and r[6]:  # syntax is a TC of another module: inherit its enum / hint / base type
            tc = tcs.get((r[6], r[5]))
            if tc is not None:
                enum = enum or tc[11]
                hint = hint or tc[10]
                base = base or tc[7]
        index_cols = tuple(f"{c.get('module')}::{c.get('object')}" for c in (r[12] or []))
        node = MibNode(
            id=r[0],
            module=r[13],
            name=r[1],
            oid=parse_oid(r[2]),
            kind=r[3],
            nodetype=r[4],
            syntax_type=r[5],
            base_type=base,
            access=r[8],
            units=r[9],
            display_hint=hint,
            enum=enum,
            index_cols=index_cols,
        )
        nodes.append((node, (r[14] or "", r[15] == ORIGIN_IMPORTED)))
    # notifications live in their own table: without them a trap would only get its parent's name
    found = await db.execute(
        select(
            MibNotification.id,
            MibNotification.name,
            MibNotification.oid,
            MibModule.name,
            MibModule.last_updated,
            MibModule.origin,
        ).join(MibModule, MibModule.id == MibNotification.module_id)
    )
    for n in found.all():
        node = MibNode(None, n[3], n[1], parse_oid(n[2]), "notificationtype", notification_id=n[0])
        nodes.append((node, (n[4] or "", n[5] == ORIGIN_IMPORTED)))
    return MibIndex.build(nodes, await _generation(db))


async def get_index(db: AsyncSession, *, max_age_s: float = CHECK_EVERY_S) -> MibIndex:
    """Cached index; reloaded when the MIB data changed (checked at most every ``max_age_s``)."""
    now = time.monotonic()
    if _cache.index is not None and now - _cache.checked_at < max_age_s:
        return _cache.index
    # No lock: two concurrent reloads only cost a duplicate read.
    generation = await _generation(db)
    if _cache.index is None or _cache.index.generation != generation:
        _cache.index = await load_index(db)
    _cache.checked_at = time.monotonic()
    return _cache.index


def clear_cache() -> None:
    _cache.index = None
    _cache.checked_at = 0.0
