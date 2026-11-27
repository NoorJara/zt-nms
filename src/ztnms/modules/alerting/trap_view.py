"""What a stored trap says, in the words of the loaded MIBs. Computed when it is shown.

The receiver stores what arrived (OIDs, types, values); names and meanings come from whatever MIBs
are loaded NOW, so importing one also explains the traps already saved, without rewriting them. A
name is only given to an exact definition: a notification for the trap, a scalar or a table column
for a variable. Anything else is shown as received, saying which prefix is all that is known.
Nothing here knows an equipment, a vendor or an enterprise OID.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.logging import get_logger
from ztnms.modules.alerting import trap_rules as logic
from ztnms.modules.alerting.traps import SNMP_TRAP_OID_0, SYS_UPTIME_0

log = get_logger("ztnms.trapview")

PLUMBING = (SYS_UPTIME_0, SNMP_TRAP_OID_0)
HEADLINE_VALUES = 4
MAX_DESCRIPTION = 600


@dataclass(frozen=True, slots=True)
class Variable:
    oid: str
    type: str
    raw: str
    hex: str
    data_kind: str
    name: str  # object name (with its instance), or the OID when nothing defines it exactly
    symbol: str  # MODULE::name, "" without an exact definition
    value: str  # as the definition says to read it; the raw value otherwise
    description: str
    href: str
    limit: str  # why it has no meaning here ("" when it has one)

    @property
    def plumbing(self) -> bool:
        return self.oid in PLUMBING


@dataclass(frozen=True, slots=True)
class Meaning:
    oid: str
    symbol: str
    name: str
    description: str
    href: str
    limit: str
    variables: tuple[Variable, ...]

    @property
    def pairs(self) -> str:
        """The variables it carried, interpreted: «name=value · …»."""
        said = [f"{v.name}={v.value}" for v in self.variables if not v.plumbing]
        more = len(said) - HEADLINE_VALUES
        return " · ".join(said[:HEADLINE_VALUES]) + (f" · y {more} más" if more > 0 else "")

    @property
    def what(self) -> str:
        """What happened, in one line (without the equipment)."""
        if not self.symbol:
            return f"Notificación sin definición en las MIB: {self.oid or 'sin identificador'}"
        said = first_sentence(self.description)
        return f"{self.name}: {said}" if said else self.name

    def line(self, equipment: str) -> str:
        tail = f" ({self.pairs})" if self.pairs else ""
        return f"{self.what.rstrip('.')} — en {equipment}{tail}"

    def short(self, equipment: str) -> str:
        """For lists of evidence: the symbol, the values and the equipment."""
        head = self.name if self.symbol else f"notificación {self.oid} sin definición"
        tail = f" ({self.pairs})" if self.pairs else ""
        return f"{head} en {equipment}{tail}"


def first_sentence(text: str) -> str:
    found = re.match(r"(.{1,220}?[.:;])(\s|$)", text)
    if found:
        return found.group(1).rstrip(":;")
    return text if len(text) <= 220 else text[:219] + "…"


def _tidy(text: str | None) -> str:
    return " ".join((text or "").split())[:MAX_DESCRIPTION]


def _duration(raw: str) -> str:
    ticks = int(raw)
    seconds = ticks // 100
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    return (f"{days} d " if days else "") + f"{hours:02d}:{minutes:02d}:{secs:02d} ({raw})"


def interpret_value(node: Any, varbind: Mapping[str, Any], index: Any) -> str:
    """The value read as its exact definition says (``node``); the raw one when it says nothing."""
    raw = str(varbind.get("value", ""))
    stored = str(varbind.get("type") or "")
    if stored == "TimeTicks" and raw.isdigit():
        return _duration(raw)
    if node is None:
        return raw
    if node.enum and re.fullmatch(r"-?\d+", raw):
        label = next((k for k, v in node.enum.items() if v == int(raw)), None)
        return f"{label} ({raw})" if label else f"{raw} (valor no enumerado por la MIB)"
    if node.display_hint == "1x:" and varbind.get("hex"):
        digits = str(varbind["hex"])
        return ":".join(digits[i : i + 2] for i in range(0, len(digits), 2))
    if stored == "ObjectIdentifier" and index is not None:
        try:
            found = index.resolve(raw)
        except ValueError:
            return raw
        return found.node.qualified if found.exact else raw
    return f"{raw} {node.units}" if node.units else raw


def _object(index: Any, oid: str) -> tuple[Any, str, str]:
    """(exact object definition or None, name with instance, why there is none)."""
    if index is None:
        return None, oid, "No hay base de MIB disponible."
    try:
        found = index.resolve(oid)
    except ValueError:
        return None, oid, "OID no válido."
    node = found.node
    suffix = found.instance
    exact = node.id is not None and (
        node.nodetype == "column" or (node.nodetype == "scalar" and suffix in ((), (0,)))
    )
    if exact:
        shown = node.name
        if suffix and suffix != (0,):
            shown += "." + ".".join(map(str, suffix))
        return node, shown, ""
    if not node.module:
        return None, oid, "Sin definición en las MIB cargadas."
    return (
        None,
        oid,
        f"Sin definición exacta en las MIB: solo se reconoce el prefijo {node.qualified}.",
    )


async def _index(db: AsyncSession) -> Any:
    try:
        from ztnms.modules.mibdb.resolver import get_index

        async with db.begin_nested():
            return await get_index(db)
    except Exception as exc:  # the module or its tables may be absent: names are optional
        log.warning("trap_names_unavailable", error=type(exc).__name__)
        return None


async def _descriptions(
    db: AsyncSession, objects: set[int], notifications: set[int]
) -> tuple[dict[int, str], dict[int, str]]:
    if not objects and not notifications:
        return {}, {}
    from ztnms.modules.mibdb.models import MibNotification, MibObject

    out: list[dict[int, str]] = []
    for model, ids in ((MibObject, objects), (MibNotification, notifications)):
        rows = await db.execute(select(model.id, model.description).where(model.id.in_(ids)))
        out.append({int(i): _tidy(d) for i, d in rows.all()})
    return out[0], out[1]


async def interpret(db: AsyncSession, payloads: Sequence[Mapping[str, Any]]) -> list[Meaning]:
    """One meaning per stored trap payload, in the same order."""
    index = await _index(db) if payloads else None
    parsed: list[tuple[str, Any, list[tuple[Mapping[str, Any], Any, str, str]]]] = []
    object_ids: set[int] = set()
    notification_ids: set[int] = set()
    for payload in payloads:
        oid = str(payload.get("trap_oid") or "")
        trap = None
        if index is not None and oid:
            try:
                found = index.resolve(oid)
            except ValueError:
                found = None
            if found is not None and found.exact and found.node.notification_id:
                trap = found.node
                notification_ids.add(trap.notification_id)
        variables = []
        for varbind in payload.get("varbinds") or []:
            node, name, limit = _object(index, str(varbind.get("oid", "")))
            if node is not None:
                object_ids.add(node.id)
            variables.append((varbind, node, name, limit))
        parsed.append((oid, trap, variables))
    objects, notifications = await _descriptions(db, object_ids, notification_ids)
    out = []
    for oid, trap, variables in parsed:
        shown = tuple(
            Variable(
                oid=str(v.get("oid", "")),
                type=str(v.get("type") or ""),
                raw=str(v.get("value", "")),
                hex=str(v.get("hex") or ""),
                data_kind=logic.kind_of(dict(v)),
                name=name,
                symbol=node.qualified if node is not None else "",
                value=interpret_value(node, v, index),
                description=objects.get(node.id, "") if node is not None else "",
                href=f"/m/mibdb/objects/{node.id}" if node is not None else "",
                limit=limit,
            )
            for v, node, name, limit in variables
        )
        out.append(
            Meaning(
                oid=oid,
                symbol=trap.qualified if trap is not None else "",
                name=trap.name if trap is not None else "",
                description=notifications.get(trap.notification_id, "") if trap else "",
                href=f"/m/mibdb/notifications/{trap.notification_id}" if trap else "",
                limit="" if trap is not None else (
                    "Ninguna MIB cargada define esta notificación: se muestra lo recibido."
                ),
                variables=shown,
            )
        )  # fmt: skip
    return out
