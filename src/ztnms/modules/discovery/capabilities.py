# ruff: noqa: E501  (the request table reads better on one line per row)
"""What the catalog can monitor for a vendor, read from the profiles (no network): the coverage
table of the import preview.

It says what the PROFILES describe for a vendor (the generic tables plus the tables of that vendor's
profiles). It is the expectation before the discovery; the discovery itself says what each node
really has. Categories no profile covers (processes, EIGRP) are always reported as gaps.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass

from ztnms.core import expected
from ztnms.modules.discovery.profiles import Catalog
from ztnms.modules.discovery.spec import TableSpec

# What an operator asks for: (key, label, metric keys/prefixes that cover it); None = no profile.
REQUESTED: tuple[tuple[str, str, tuple[str, ...] | None], ...] = (
    ("cpu", "CPU", ("cpu.",)),
    ("ram", "RAM", ("mem.",)),
    ("procesos", "Procesos", None),
    ("interfaces", "Interfaces", ("if.oper_status", "if.in_octets", "if.out_octets", "if.speed")),
    ("opticas", "Ópticas (DDM Tx/Rx)", ("optic.",)),
    ("errores", "Errores y descartes", ("if.in_errors", "if.out_errors", "if.in_discards", "if.out_discards")),
    ("ospf", "OSPF", ("ospf.",)),
    ("eigrp", "EIGRP", None),
    ("bgp", "BGP", ("bgp.",)),
    ("lldp", "LLDP", ()),  # by CLI (SSH/Telnet), never by SNMP (ADR-033): needs a CLI credential
)  # fmt: skip
# the catalog category an item for that request would cover (for «only where the catalog lacks it»)
GAP_CATEGORY = {
    "cpu": "base", "ram": "base", "interfaces": "interfaces", "errores": "interfaces",
    "opticas": "optics", "ospf": "protocols", "bgp": "protocols", "lldp": "lldp",
    "procesos": "procesos", "eigrp": "eigrp",
}  # fmt: skip
ANY = "(sin vendor)"


@dataclass(frozen=True, slots=True)
class Cell:
    state: str  # yes | no | cli | unknown
    note: str = ""


def _metrics(tables: list[TableSpec]) -> set[str]:
    return {r.metric for t in tables for r in t.readings if r.metric}


def vendor_metrics(catalog: Catalog, base: list[TableSpec], vendor: str) -> set[str] | None:
    """The metric keys the profiles describe for ``vendor`` (any case), or None if it is unknown."""
    want = vendor.strip().lower()
    mine = [p for p in catalog.profiles if p.vendor and want and want in p.vendor.lower()]
    if not mine:
        return None
    out = _metrics(base)
    for profile in mine:
        out |= _metrics(list(profile.discover))
    return out


def coverage(
    catalog: Catalog, base: list[TableSpec], vendors: list[str]
) -> dict[str, dict[str, Cell]]:
    """request key -> {vendor -> Cell}. A vendor no profile knows (or none given) is «unknown»:
    only the generic tables are certain, the rest is known once the discovery has run."""
    generic = _metrics(base)
    table: dict[str, dict[str, Cell]] = {}
    for key, _label, wanted in REQUESTED:
        row: dict[str, Cell] = {}
        for vendor in vendors or [ANY]:
            metrics = vendor_metrics(catalog, base, vendor) if vendor != ANY else None
            if wanted is None:
                row[vendor] = Cell("no", "ningún perfil lo cubre")
            elif wanted == ():
                row[vendor] = Cell("cli", "por CLI (requiere credencial CLI)")
            else:
                pool = metrics if metrics is not None else generic
                hit = any(m == w or m.startswith(w) for w in wanted for m in pool)
                if hit:
                    row[vendor] = Cell("yes")
                elif metrics is None:
                    row[vendor] = Cell("unknown", "se sabrá al terminar el discovery")
                else:
                    row[vendor] = Cell("no", "los perfiles de este vendor no lo describen")
        table[key] = row
    return table


NODE_COLUMN = "Este nodo"


def node_coverage(items: list[tuple[str, str]]) -> dict[str, dict[str, Cell]]:
    """The same table for ONE discovered node, from what its catalog really has (not from what the
    profiles describe): ``items`` are (metric_key, category) of its live catalog items. A request
    nothing in the catalog answers is a gap the operator can cover with an OID item."""
    metrics = {m for m, _c in items}
    categories = {c for _m, c in items}
    table: dict[str, dict[str, Cell]] = {}
    for key, _label, wanted in REQUESTED:
        if wanted is None:
            cell = Cell("no", "ningún perfil lo cubre")
        elif wanted == ():  # LLDP: by CLI, so «yes» only once the discovery has found neighbours
            cell = (
                Cell("yes")
                if "lldp" in categories
                else Cell("cli", "por CLI (requiere credencial CLI)")
            )
        elif any(m == w or m.startswith(w) for w in wanted for m in metrics):
            cell = Cell("yes")
        else:
            cell = Cell("no", "el equipo no lo expone o el discovery no lo encontró")
        table[key] = {NODE_COLUMN: cell}
    return table


def _readings(tables: list[TableSpec]) -> list[tuple[str, str]]:
    """(category, metric key) of every reading the tables describe."""
    out: list[tuple[str, str]] = []
    for t in tables:
        for r in t.readings:
            if r.metric and r.category is not None:
                out.append((str(getattr(r.category, "value", r.category)), r.metric))
            elif r.metric_from is not None:
                for m in r.metric_from.map.values():
                    out.append((str(getattr(m.category, "value", m.category)), m.metric))
    return out


@dataclass(frozen=True, slots=True)
class OptionState:
    """How one option of the vocabulary stands: ``found`` (this node has it), ``expected`` (some
    profile describes it; nothing is known of a node yet), ``missing`` (nothing found / no profile)."""

    state: str
    text: str = ""


def profile_states(catalog: Catalog, base: list[TableSpec]) -> dict[tuple[str, str], OptionState]:
    """Before any discovery (the import): which profiles describe each option."""
    covers: dict[tuple[str, str], set[str]] = {}
    for cat, metric in _readings(base):
        key = expected.capability_of(cat, metric)
        if key:
            covers.setdefault((cat, key), set()).add("equipos SNMP estándar")
    for profile in catalog.profiles:
        if not profile.vendor:
            continue
        for cat, metric in _readings(list(profile.discover)):
            key = expected.capability_of(cat, metric)
            if key:
                covers.setdefault((cat, key), set()).add(profile.vendor)
    out: dict[tuple[str, str], OptionState] = {}
    for cat, caps in expected.EXPECTED.items():
        for cap in caps:
            who = sorted(covers.get((cat, cap.key), ()))
            if cap.key == "lldp":
                out[(cat, cap.key)] = OptionState("expected", "por CLI (SSH/Telnet), no por SNMP")
            elif who:
                out[(cat, cap.key)] = OptionState("expected", "lo describen: " + ", ".join(who))
            else:
                out[(cat, cap.key)] = OptionState(
                    "missing",
                    "ningún perfil lo describe: tras el discovery, ítem por OID o por CLI",
                )
    return out


def _fmt(value: object) -> str:
    try:
        num = float(str(value))
    except (TypeError, ValueError):
        return str(value)
    return f"{num:g}" if abs(num) < 1e6 else f"{num:.3g}"


def node_states(
    rows: list[tuple[str, str, str | None, dict[str, object] | None, float | None]],
) -> dict[tuple[str, str], OptionState]:
    """For ONE node: rows are its catalog items as (category, metric, unit, attrs, last value).
    An option found shows how many items and a value read (at discovery, or the latest polled)."""
    found: dict[tuple[str, str], list[tuple[str | None, object]]] = {}
    for cat, metric, unit, attrs, last in rows:
        key = expected.capability_of(cat, metric)
        if key:
            value = last if last is not None else (attrs or {}).get("value_at_discovery")
            found.setdefault((cat, key), []).append((unit, value))
    out: dict[tuple[str, str], OptionState] = {}
    for cat, caps in expected.EXPECTED.items():
        for cap in caps:
            items = found.get((cat, cap.key))
            if not items:
                out[(cat, cap.key)] = OptionState(
                    "cli" if cap.key == "lldp" else "missing",
                    "se lee por CLI, con credencial CLI"
                    if cap.key == "lldp"
                    else "no disponible por SNMP estándar en este nodo",
                )
                continue
            values = [(u, v) for u, v in items if v is not None]
            note = f"{len(items)} ítem(s)" if len(items) > 1 else "1 ítem"
            if values:
                unit = values[0][0] or ""
                nums = []
                for _u, v in values:
                    with contextlib.suppress(ValueError):
                        nums.append(float(str(v)))
                if nums:
                    shown = (
                        _fmt(nums[0])
                        if len(nums) == 1
                        else f"{_fmt(min(nums))} a {_fmt(max(nums))}"
                    )
                    note += f", ahora {shown} {unit}".rstrip()
                else:
                    note += f", ahora {values[0][1]}"
            out[(cat, cap.key)] = OptionState("found", note)
    return out
