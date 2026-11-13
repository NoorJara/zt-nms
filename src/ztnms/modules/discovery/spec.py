"""Discovery specs: the ``discover`` part of a profile (ARCHITECTURE 4.3, ADR-031 D2/D3).

A spec says how to READ what a device has, never what to monitor: which table (numeric OID; the MIB
name is only a label), which columns, how to name each row, which rows are real (filters), and what
each row offers to the catalog (``readings``) with its category, type, unit and whether the profile
recommends it. The catalog of a node is whatever these specs find on THAT node.

``profiles/base/*.yaml`` hold the generic part (standard MIBs, every device); each vendor profile
adds its proprietary tables in ``discover:``. One engine walks both (``engine.py``).

Table spec::

    - id: if_table                       # unique within its file
      part: interfaces                   # base|interfaces|optics|protocols|mpls|lldp (policy)
      label: IF-MIB ifTable + ifXTable
      entry: 1.3.6.1.2.1.2.2.1           # the table's entry OID; columns are entry.<n>.<index>
      scalar: false                      # true: columns are scalars entry.<n>.0 (one GET)
      columns: {descr: 2, oper: 8}       # only these columns are walked
      also: [{entry: 1.3.6.1.2.1.31.1.1.1, columns: {name: 1}}]   # same-index tables merged in
      key: "{name|descr}"                # stable identity of a row (template)
      instance: "{name|descr}"           # instance shown in the catalog (default: key)
      component: {kind: interface, attrs: [descr, oper]}   # optional: store as node_component
      publish: ifname                    # optional: index -> instance, for later tables (@ifname)
      filter: [{column: type, op: not_in, value: [1]}]
      readings:
        - {metric: if.in_octets, column: hc_in, fallback: in_octets, type: counter64,
           fallback_type: counter32, unit: octets, category: interfaces,
           recommended_when: [{column: oper, op: eq, value: 1}]}

Templates: ``{a|b|c}`` = first non-empty of columns ``a``, ``b``, ``c``; ``_index`` (whole row
index), ``_index.N`` (N-th dotted part), ``@name`` / ``@name:N`` (a published lookup by the whole
index or by part N). Conditions: ``op`` in eq, ne, gt, ge, lt, le, in, not_in, present, absent,
regex, not_regex. A reading with ``metric_from`` takes metric/unit/category from a type column
(e.g. ENTITY-SENSOR-MIB) and drops rows whose type is not mapped.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ztnms.core.policy import Category

_OID = re.compile(r"^\d+(\.\d+)+$")
_TPL = re.compile(r"\{([^{}]+)\}")
VALUE_TYPES = ("gauge", "counter32", "counter64", "enum", "text")
OPS = (
    "eq",
    "ne",
    "gt",
    "ge",
    "lt",
    "le",
    "in",
    "not_in",
    "present",
    "absent",
    "regex",
    "not_regex",
)


class SpecError(Exception):
    pass


def _oid(value: str) -> str:
    value = value.strip().lstrip(".")
    if not _OID.match(value):
        raise ValueError(f"not a numeric OID: {value!r}")
    return value


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    column: str
    op: Literal[
        "eq",
        "ne",
        "gt",
        "ge",
        "lt",
        "le",
        "in",
        "not_in",
        "present",
        "absent",
        "regex",
        "not_regex",
    ]
    value: Any = None

    @model_validator(mode="after")
    def _check(self) -> Condition:
        if self.op in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"op {self.op} needs a list value")
        if self.op in ("regex", "not_regex"):
            re.compile(str(self.value))
        return self


class Also(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    entry: str
    columns: dict[str, int]

    @field_validator("entry")
    @classmethod
    def _entry(cls, value: str) -> str:
        return _oid(value)


class TypeMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    metric: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    unit: str | None = None
    category: Category
    recommended: bool = False  # this type alone is recommended (e.g. temperature among sensors)


class MetricFrom(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    column: str
    map: dict[int, TypeMapping]


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    metric: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    metric_from: MetricFrom | None = None
    column: str
    fallback: str | None = None  # column used when ``column`` is missing for the row
    type: Literal["gauge", "counter32", "counter64", "enum", "text"]
    fallback_type: Literal["gauge", "counter32", "counter64", "enum", "text"] | None = None
    unit: str | None = None
    category: Category | None = None
    recommended: bool = False
    recommended_when: list[Condition] = Field(default_factory=list)
    when: list[Condition] = Field(default_factory=list)  # row-level: reading exists only if true
    scale: float | None = None  # multiply raw values (e.g. 0.01 for dBm*100)
    scale_from: tuple[str, str] | None = None  # ENTITY-SENSOR style: (scale_col, precision_col)
    invalid: list[int] = Field(default_factory=list)  # raw values meaning "no data"
    thresholds: dict[str, str] = Field(default_factory=dict)  # name -> column (reported by device)
    interval_s: int | None = Field(default=None, ge=30, le=86400)

    @model_validator(mode="after")
    def _check(self) -> Reading:
        if (self.metric is None) == (self.metric_from is None):
            raise ValueError("set exactly one of 'metric' or 'metric_from'")
        if self.metric is not None and self.category is None:
            raise ValueError("'category' is required with 'metric'")
        if self.fallback and not self.fallback_type:
            raise ValueError("'fallback' needs 'fallback_type'")
        return self

    def columns(self) -> set[str]:
        cols = {self.column, *self.thresholds.values()}
        if self.fallback:
            cols.add(self.fallback)
        if self.metric_from:
            cols.add(self.metric_from.column)
        if self.scale_from:
            cols.update(self.scale_from)
        cols.update(c.column for c in (*self.when, *self.recommended_when))
        return cols


class ComponentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: str = Field(pattern=r"^[a-z][a-z0-9_]{1,23}$")
    name: str | None = None  # template; default = instance
    attrs: list[str] = Field(default_factory=list)  # columns copied into node_component.attrs
    extra: dict[str, str] = Field(default_factory=dict)  # attr -> template (e.g. local port)


class TableSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,47}$")
    part: Category
    label: str
    entry: str
    scalar: bool = False
    columns: dict[str, int]
    also: list[Also] = Field(default_factory=list)
    key: str = "{_index}"
    instance: str | None = None
    component: ComponentSpec | None = None
    publish: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,31}$")
    filter: list[Condition] = Field(default_factory=list)
    readings: list[Reading] = Field(default_factory=list)

    @field_validator("entry")
    @classmethod
    def _entry(cls, value: str) -> str:
        return _oid(value)

    @model_validator(mode="after")
    def _check(self) -> TableSpec:
        known = set(self.columns) | {c for a in self.also for c in a.columns}
        used: set[str] = {c.column for c in self.filter}
        for r in self.readings:
            used |= r.columns()
        if self.component:
            used |= set(self.component.attrs)
        templates = [self.key, self.instance or ""]
        if self.component:
            templates += [self.component.name or "", *self.component.extra.values()]
        for tpl in templates:
            for group in _TPL.findall(tpl):
                for alt in group.split("|"):
                    if not alt.startswith(("_index", "@")):
                        used.add(alt)
        unknown = {c for c in used - known if not c.startswith("_index")}
        if unknown:
            raise ValueError(f"table {self.id}: unknown column(s) {sorted(unknown)}")
        if not self.readings and not self.component and not self.publish:
            raise ValueError(f"table {self.id}: needs readings, a component or publish")
        return self

    def walk_columns(self) -> list[tuple[str, str]]:
        """(name, column OID) of every column to read, main table first."""
        cols = [(n, f"{self.entry}.{c}") for n, c in self.columns.items()]
        for a in self.also:
            cols += [(n, f"{a.entry}.{c}") for n, c in a.columns.items()]
        return cols


def parse_tables(data: Any, source: str) -> list[TableSpec]:
    if data is None:
        return []
    if not isinstance(data, list):
        raise SpecError(f"{source}: 'discover' must be a list of tables")
    tables: list[TableSpec] = []
    seen: set[str] = set()
    for i, raw in enumerate(data):
        try:
            table = TableSpec.model_validate(raw)
        except ValidationError as exc:
            errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            raise SpecError(f"{source}: discover[{i}]: {errors}") from None
        if table.id in seen:
            raise SpecError(f"{source}: duplicate table id {table.id!r}")
        seen.add(table.id)
        tables.append(table)
    return tables


def load_base(profiles_dir: Path) -> list[TableSpec]:
    """Generic specs (standard MIBs) from ``<profiles>/base/*.yaml``, in file-name order."""
    base = profiles_dir / "base"
    tables: list[TableSpec] = []
    ids: set[str] = set()
    for path in sorted(base.glob("*.yaml")) if base.is_dir() else []:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise SpecError(f"base/{path.name}: invalid YAML: {exc}") from None
        for t in parse_tables(data.get("discover"), f"base/{path.name}"):
            if t.id in ids:
                raise SpecError(f"base/{path.name}: duplicate table id {t.id!r}")
            ids.add(t.id)
            tables.append(t)
    return tables
