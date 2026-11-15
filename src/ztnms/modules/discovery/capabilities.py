# ruff: noqa: E501  (the request table reads better on one line per row)
"""What the catalog can monitor for a vendor, read from the profiles (no network): the coverage
table of the import preview.

It says what the PROFILES describe for a vendor (the generic tables plus the tables of that vendor's
profiles). It is the expectation before the discovery; the discovery itself says what each node
really has. Categories no profile covers (processes, EIGRP) are always reported as gaps.
"""

from __future__ import annotations

from dataclasses import dataclass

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


def _readings(tables: list[TableSpec]) -> list[tuple[str, str, bool]]:
    """(category, metric key, recommended) of every reading the tables describe."""
    out: list[tuple[str, str, bool]] = []
    for t in tables:
        for r in t.readings:
            star = r.recommended or bool(r.recommended_when)
            if r.metric and r.category is not None:
                out.append((str(getattr(r.category, "value", r.category)), r.metric, star))
            elif r.metric_from is not None:
                for m in r.metric_from.map.values():
                    cat = str(getattr(m.category, "value", m.category))
                    out.append((cat, m.metric, m.recommended or star))
    return out


def typical_items(catalog: Catalog, base: list[TableSpec]) -> dict[str, dict[str, object]]:
    """What the profiles say a device typically brings, per catalog category: the standard MIBs
    (every SNMP device) and, per vendor, what its profiles add. Informative only (the import has no
    catalog yet: each node's real one appears after its discovery). Each entry is (metric, star)."""

    def fold(rows: list[tuple[str, str, bool]]) -> dict[str, dict[str, bool]]:
        by_cat: dict[str, dict[str, bool]] = {}
        for cat, metric, star in rows:
            cur = by_cat.setdefault(cat, {})
            cur[metric] = cur.get(metric, False) or star
        return by_cat

    generic = fold(_readings(base))
    vendors: dict[str, dict[str, dict[str, bool]]] = {}
    for profile in catalog.profiles:
        if not profile.vendor:
            continue
        vendors.setdefault(profile.vendor, {})
        for cat, items in fold(_readings(list(profile.discover))).items():
            cur = vendors[profile.vendor].setdefault(cat, {})
            for metric, star in items.items():
                if metric not in generic.get(cat, {}):
                    cur[metric] = cur.get(metric, False) or star
    out: dict[str, dict[str, object]] = {}
    for cat in {*generic, *(c for v in vendors.values() for c in v)}:
        extra = {v: sorted(by[cat].items()) for v, by in sorted(vendors.items()) if by.get(cat)}
        out[cat] = {"generic": sorted(generic.get(cat, {}).items()), "vendors": extra}
    return out
