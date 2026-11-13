"""Discovery engine (ARCHITECTURE 4.3): walks the tables of the generic base + the node's profile,
within a budget, and turns what it finds into components and catalog drafts.

- Existence probe first: a 1-PDU GETBULK (max-repetitions 1) at the table entry; absent -> skipped.
- Only the declared columns are walked (GETBULK, bounded), never the whole tree.
- Budget: max PDUs, max seconds and max-repetitions from the node's effective policy. When it runs
  out, the result is marked incomplete (with the table where it stopped) and what was read is kept.
- One query at a time per node (sequential).

No vendor knowledge lives here: it is all in the specs (``spec.py``).
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from ztnms.core.policy import Category
from ztnms.modules.discovery.spec import Condition, Reading, TableSpec
from ztnms.modules.snmp.client import ErrorKind, SnmpError

_TPL = re.compile(r"\{([^{}]+)\}")
MAX_TABLE_ERRORS = 3
Value = str | int | None


class WalkLike(Protocol):
    @property
    def rows(self) -> list[tuple[str, Value]]: ...

    @property
    def pdus(self) -> int: ...

    @property
    def complete(self) -> bool: ...


class Walker(Protocol):
    """The live ``SnmpClient`` or an offline ``RecordingAgent``."""

    async def get(self, oids: Sequence[str]) -> Mapping[str, Value]: ...

    async def walk(
        self, root: str, *, max_pdus: int, max_seconds: float, max_repetitions: int
    ) -> WalkLike: ...


@dataclass
class Budget:
    max_pdus: int
    max_seconds: float
    max_repetitions: int
    pdus: int = 0
    started: float = field(default_factory=time.monotonic)
    exhausted_at: str | None = None  # table id where the budget ran out

    @property
    def pdus_left(self) -> int:
        return max(0, self.max_pdus - self.pdus)

    @property
    def seconds_left(self) -> float:
        return max(0.0, self.max_seconds - (time.monotonic() - self.started))

    def spend(self, pdus: int) -> None:
        self.pdus += pdus

    @property
    def out(self) -> bool:
        return self.pdus_left <= 0 or self.seconds_left <= 0


@dataclass(frozen=True, slots=True)
class ComponentDraft:
    table: str
    kind: str
    key: str
    name: str
    snmp_index: str
    attrs: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ItemDraft:
    category: str
    metric_key: str
    instance: str
    oid: str
    value_type: str
    unit: str | None
    recommended: bool
    interval_s: int | None
    component: tuple[str, str] | None  # (kind, key)
    attrs: dict[str, Any]


@dataclass
class DiscoveryResult:
    components: list[ComponentDraft] = field(default_factory=list)
    items: list[ItemDraft] = field(default_factory=list)
    tables: dict[str, str] = field(default_factory=dict)  # table id -> found|absent|skipped|partial
    pdus: int = 0
    seconds: float = 0.0
    incomplete: str | None = None  # why it stopped early
    errors: int = 0

    def counts(self) -> dict[str, int]:
        out = {c.value: 0 for c in Category}
        for item in self.items:
            out[item.category] = out.get(item.category, 0) + 1
        return out


# --- templates and conditions ---------------------------------------------------------------------


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def check(cond: Condition, row: Mapping[str, Value]) -> bool:
    value = row.get(cond.column)
    op = cond.op
    if op == "present":
        return value is not None and value != ""
    if op == "absent":
        return value is None or value == ""
    if value is None:
        return False
    if op in ("regex", "not_regex"):
        found = re.search(str(cond.value), str(value), re.IGNORECASE) is not None
        return found if op == "regex" else not found
    if op in ("in", "not_in"):
        inside = value in cond.value or str(value) in [str(v) for v in cond.value]
        return inside if op == "in" else not inside
    if op in ("eq", "ne"):
        a, b = _num(value), _num(cond.value)
        same = a == b if a is not None and b is not None else str(value) == str(cond.value)
        return same if op == "eq" else not same
    a, b = _num(value), _num(cond.value)
    if a is None or b is None:
        return False
    return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op]


def index_text(index: str) -> str:
    """Decode a length-prefixed OCTET STRING index ("4.118.114.102.49" -> "vrf1")."""
    parts = [int(p) for p in index.split(".") if p.isdigit()]
    if len(parts) > 1 and parts[0] == len(parts) - 1:
        parts = parts[1:]
    try:
        return bytes(parts).decode("utf-8") if all(32 <= b < 127 for b in parts) else index
    except ValueError:
        return index


def with_index(row: Mapping[str, Value], index: str) -> dict[str, Value]:
    """The row plus pseudo-columns ``_index`` and ``_index.N`` for filters and conditions."""
    out: dict[str, Value] = dict(row)
    out["_index"] = index
    for n, part in enumerate(index.split(".")):
        out[f"_index.{n}"] = int(part) if part.isdigit() else part
    return out


def render(
    template: str, row: Mapping[str, Value], index: str, lookups: Mapping[str, Mapping[str, str]]
) -> str:
    parts = index.split(".")

    def one(alt: str) -> str:
        if alt == "_index":
            return index
        if alt == "_index_str":
            return index_text(index)
        if alt.startswith("_index."):
            n = int(alt.split(".", 1)[1])
            return parts[n] if n < len(parts) else ""
        if alt.startswith("@"):
            name, _, pos = alt[1:].partition(":")
            key = parts[int(pos)] if pos and int(pos) < len(parts) else index
            return lookups.get(name, {}).get(key, "")
        value = row.get(alt)
        return "" if value is None else str(value).strip()

    def sub(m: re.Match[str]) -> str:
        for alt in m.group(1).split("|"):
            text = one(alt.strip())
            if text:
                return text
        return ""

    return _TPL.sub(sub, template).strip()


# --- walking ------------------------------------------------------------------------------------


async def _read_table(
    walker: Walker, table: TableSpec, budget: Budget
) -> dict[str, dict[str, Value]] | None:
    """Rows by index, or None if the table is absent. Raises nothing for absence."""
    if table.scalar:
        oids = {name: f"{oid}.0" for name, oid in table.walk_columns()}
        budget.spend(1)
        values = await walker.get(list(oids.values()))
        row = {name: values.get(oid) for name, oid in oids.items()}
        return {"0": row} if any(v is not None for v in row.values()) else None
    probe = await walker.walk(
        table.entry, max_pdus=1, max_seconds=budget.seconds_left, max_repetitions=1
    )
    budget.spend(probe.pdus)
    if not probe.rows:
        return None
    rows: dict[str, dict[str, Value]] = {}
    for name, col_oid in table.walk_columns():
        if budget.out:
            budget.exhausted_at = table.id
            break
        res = await walker.walk(
            col_oid,
            max_pdus=budget.pdus_left,
            max_seconds=budget.seconds_left,
            max_repetitions=budget.max_repetitions,
        )
        budget.spend(res.pdus)
        prefix = col_oid + "."
        for oid, value in res.rows:
            oid = oid.lstrip(".")
            if oid.startswith(prefix):
                rows.setdefault(oid[len(prefix) :], {})[name] = value
        if not res.complete:
            budget.exhausted_at = table.id
            break
    return rows


def _scaled(raw: Value, reading: Reading, row: Mapping[str, Value]) -> float | None:
    num = _num(raw)
    if num is None or int(num) in reading.invalid:
        return None
    if reading.scale is not None:
        num *= reading.scale
    if reading.scale_from:
        scale = _num(row.get(reading.scale_from[0]))
        precision = _num(row.get(reading.scale_from[1])) or 0
        # ENTITY-SENSOR-MIB SI scale: units(9) = 10^0; milli(8) = 10^-3; kilo(10) = 10^3 ...
        exponent = (int(scale) - 9) * 3 if scale is not None else 0
        num = num * (10**exponent) / (10 ** int(precision))
    return round(num, 4)


def _items_for_row(
    table: TableSpec,
    index: str,
    row: Mapping[str, Value],
    instance: str,
    comp: tuple[str, str] | None,
) -> list[ItemDraft]:
    items: list[ItemDraft] = []
    col_oids = dict(table.walk_columns())
    for reading in table.readings:
        if not all(check(c, row) for c in reading.when):
            continue
        column, vtype = reading.column, reading.type
        if row.get(column) is None and reading.fallback and row.get(reading.fallback) is not None:
            column, vtype = reading.fallback, reading.fallback_type or vtype
        raw = row.get(column)
        if raw is None or (_num(raw) is not None and int(_num(raw) or 0) in reading.invalid):
            continue
        metric, unit, category = reading.metric, reading.unit, reading.category
        type_recommended = False
        if reading.metric_from is not None:
            mapped = reading.metric_from.map.get(
                int(_num(row.get(reading.metric_from.column)) or -1)
            )
            if mapped is None:
                continue
            metric, unit, category = mapped.metric, mapped.unit or unit, mapped.category
            type_recommended = mapped.recommended
        if metric is None or category is None:  # pragma: no cover - the spec guarantees both
            continue
        attrs: dict[str, Any] = {"table": table.id}
        if reading.scale is not None:
            attrs["scale"] = reading.scale
        if reading.invalid:
            attrs["invalid"] = sorted(reading.invalid)
        if reading.scale_from:
            attrs["scale_from"] = {
                k: row.get(c)
                for k, c in zip(("scale", "precision"), reading.scale_from, strict=True)
            }
        if vtype in ("gauge",):
            attrs["value_at_discovery"] = _scaled(raw, reading, row)
        thresholds = {
            name: _scaled(row.get(col), reading, row) for name, col in reading.thresholds.items()
        }
        thresholds = {k: v for k, v in thresholds.items() if v is not None}
        if thresholds:
            attrs["thresholds"] = thresholds
        recommended = (
            reading.recommended
            or type_recommended
            or (
                bool(reading.recommended_when)
                and all(check(c, row) for c in reading.recommended_when)
            )
        )
        items.append(
            ItemDraft(
                category=category.value,
                metric_key=metric,
                instance=instance,
                oid=f"{col_oids[column]}.{index}",
                value_type=vtype,
                unit=unit,
                recommended=recommended,
                interval_s=reading.interval_s,
                component=comp,
                attrs=attrs,
            )
        )
    return items


async def discover(
    walker: Walker,
    tables: Sequence[TableSpec],
    *,
    enabled_parts: set[str],
    budget: Budget,
) -> DiscoveryResult:
    result = DiscoveryResult()
    lookups: dict[str, dict[str, str]] = {}
    seen_components: set[tuple[str, str]] = set()
    seen_items: set[tuple[str, str]] = set()
    for table in tables:
        if table.part.value not in enabled_parts:
            result.tables[table.id] = "skipped"
            continue
        if budget.out:
            result.tables[table.id] = "not_reached"
            budget.exhausted_at = budget.exhausted_at or table.id
            continue
        try:
            rows = await _read_table(walker, table, budget)
        except SnmpError as exc:
            result.tables[table.id] = f"error: {exc.kind.value}"
            result.errors += 1
            if exc.kind is ErrorKind.TIMEOUT and result.errors >= MAX_TABLE_ERRORS:
                result.incomplete = f"el equipo dejó de responder en «{table.id}»"
                break
            continue
        if rows is None:
            result.tables[table.id] = "absent"
            continue
        result.tables[table.id] = "partial" if budget.exhausted_at == table.id else "found"
        for index, raw_row in sorted(rows.items(), key=lambda kv: _index_key(kv[0])):
            row = with_index(raw_row, index)
            if not all(check(c, row) for c in table.filter):
                continue
            key = render(table.key, row, index, lookups) or index
            instance = render(table.instance, row, index, lookups) if table.instance else key
            instance = instance or key
            if table.publish:
                lookups.setdefault(table.publish, {})[index] = instance
            comp: tuple[str, str] | None = None
            if table.component is not None:
                comp = (table.component.kind, key)
                if comp not in seen_components:
                    seen_components.add(comp)
                    name = (
                        render(table.component.name, row, index, lookups)
                        if table.component.name
                        else instance
                    )
                    result.components.append(
                        ComponentDraft(
                            table=table.id,
                            kind=table.component.kind,
                            key=key[:255],
                            name=(name or key)[:255],
                            snmp_index=index[:128],
                            attrs={
                                **{a: row.get(a) for a in table.component.attrs},
                                **{
                                    k: render(t, row, index, lookups)
                                    for k, t in table.component.extra.items()
                                },
                            },
                        )
                    )
            for item in _items_for_row(table, index, row, instance[:255], comp):
                ident = (item.metric_key, item.instance)
                if ident in seen_items:
                    continue  # the first table that offers a metric for an instance wins
                seen_items.add(ident)
                result.items.append(item)
    result.pdus = budget.pdus
    result.seconds = round(time.monotonic() - budget.started, 2)
    if budget.exhausted_at and not result.incomplete:
        result.incomplete = (
            f"presupuesto agotado en «{budget.exhausted_at}» "
            f"({budget.pdus}/{budget.max_pdus} PDUs, {result.seconds}/{budget.max_seconds:.0f} s)"
        )
    _link_lldp(result)
    _interface_flags(result)
    return result


PHYSICAL_IFTYPES = {6, 62, 69, 117}  # ethernetCsmacd, fastEther, fastEtherFX, gigabitEthernet


def _interface_flags(result: DiscoveryResult) -> None:
    """Derived flags for the catalog's interface filters: up, physical, with traffic."""
    for i, c in enumerate(result.components):
        if c.kind != "interface":
            continue
        a = dict(c.attrs)
        a["up"] = _num(a.get("oper")) == 1
        iftype = _num(a.get("type"))
        a["physical"] = iftype is not None and int(iftype) in PHYSICAL_IFTYPES and "." not in c.key
        hc, low = _num(a.pop("hc_in", None)), _num(a.pop("in_octets", None))
        traffic = hc or low or 0
        a["traffic"] = traffic > 0
        result.components[i] = ComponentDraft(c.table, c.kind, c.key, c.name, c.snmp_index, a)


def _index_key(index: str) -> tuple[int | str, ...]:
    return tuple(int(p) if p.isdigit() else p for p in index.split("."))


def _norm_port(name: str) -> str:
    return re.sub(r"\s+", "", name or "").lower()


def _link_lldp(result: DiscoveryResult) -> None:
    """Mark interfaces that have an LLDP neighbour (catalog filter "con vecino LLDP")."""
    ports = {
        _norm_port(str(c.attrs.get("local_port") or ""))
        for c in result.components
        if c.kind == "lldp_neighbor"
    }
    ports.discard("")
    if not ports:
        return
    for i, c in enumerate(result.components):
        if c.kind != "interface":
            continue
        names = {_norm_port(c.key), _norm_port(str(c.attrs.get("descr") or ""))}
        if names & ports:
            result.components[i] = ComponentDraft(
                c.table, c.kind, c.key, c.name, c.snmp_index, {**c.attrs, "lldp_neighbor": True}
            )
