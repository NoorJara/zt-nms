"""Update the COORDINATES of existing nodes from an import list (inventory only, ADR-067).

An option of «Importar nodos»: the nodes already exist and the file only corrects where they are.
It reuses the upload, the column mapping and the preview of the import. The operator chooses how
each row finds its node (the management IP or the name); the preview says, per row, the node, its
site and the coordinates ``current -> new``, and tells apart the rows with no match, ambiguous
ones and invalid ones.

* An empty cell keeps what the site already has (a row with empty coordinates changes nothing).
* Coordinates belong to the SITE (POP) and are shared by every node in it: the preview shows the
  scope (the site, how many nodes it has and how many of them the file does not mention) and
  confirming asks to acknowledge it when other nodes are affected.
* Confirming changes the inventory and nothing else: no discovery, no monitoring change, no job.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import candidates, pops
from ztnms.core import inventory as inv
from ztnms.core.models import ImportUpload, Node, NodeCandidate, Site
from ztnms.core.names import clean_name

SOURCE = "inv_update"
IDENTIFIERS = {"ip": "IP de gestión", "nombre": "Nombre del nodo"}
# targets of the import's column mapping that this flow uses (the same names as the import)
TARGETS = {
    "ip": "IP de gestión",
    "nombre": "Nodo (nombre / hostname)",
    "lat": "Latitud",
    "lon": "Longitud",
}
# result of a row: what the preview tells apart
UPDATE, UNCHANGED, NO_MATCH, AMBIGUOUS, INVALID = (
    "update",
    "unchanged",
    "nomatch",
    "ambiguous",
    "invalid",
)
RESULT_LABELS = {
    UPDATE: "se actualizará",
    UNCHANGED: "sin cambios",
    NO_MATCH: "sin coincidencia",
    AMBIGUOUS: "ambigua",
    INVALID: "inválida",
}


class UpdateError(candidates.CandidateError):
    """User-facing error of the update flow."""


@dataclass(frozen=True, slots=True)
class UpdateOptions:
    identifier: str = "ip"  # ip | nombre
    mapping: dict[str, int] = field(default_factory=dict)  # import target -> column index


def _cell(row: list[str], mapping: dict[str, int], key: str) -> str:
    idx = mapping.get(key)
    return row[idx].strip() if idx is not None and idx < len(row) else ""


def validate_options(options: UpdateOptions) -> None:
    if options.identifier not in IDENTIFIERS:
        raise UpdateError("Elija cómo se identifica cada nodo: IP de gestión o nombre.")
    if options.identifier not in options.mapping:
        raise UpdateError(f"Asigne la columna de «{IDENTIFIERS[options.identifier]}».")
    missing = [TARGETS[c] for c in ("lat", "lon") if c not in options.mapping]
    if missing:
        raise UpdateError("Asigne la columna de: " + ", ".join(missing) + ".")


def _coords_text(coords: tuple[float | None, float | None]) -> str:
    return "—" if coords[0] is None or coords[1] is None else f"{coords[0]:.5f}, {coords[1]:.5f}"


async def preview(
    db: AsyncSession, upload_id: str, options: UpdateOptions, *, user_id: int | None
) -> tuple[str, dict[str, int]]:
    """Build the rows of the preview (``NodeCandidate`` with source ``inv_update``): nothing about
    the inventory changes here. Returns ``(batch, counts by result)``."""
    validate_options(options)
    upload = await db.get(ImportUpload, upload_id)
    if upload is None:
        raise UpdateError("La carga expiró: suba el archivo otra vez.")
    nodes = list(
        (await db.execute(select(Node).where(Node.origin != "internal"))).scalars()
    )  # the internal node is not a network node
    by_ip = {str(n.mgmt_ip): n for n in nodes}
    by_name: dict[str, list[Node]] = defaultdict(list)
    for n in nodes:
        for name in {clean_name(n.display_name), clean_name(n.sys_name)}:
            if name:
                by_name[name.lower()].append(n)
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    site_nodes: dict[int, int] = dict(
        (await db.execute(select(Node.site_id, func.count()).group_by(Node.site_id))).all()
    )
    batch = str(uuid.uuid4())
    out: list[dict[str, Any]] = []
    for line_no, row in enumerate(upload.rows, start=2):
        notes: list[str] = []
        problems: list[str] = []
        result = UPDATE
        node: Node | None = None
        ident = _cell(row, options.mapping, options.identifier)
        if not ident:
            result, problems = INVALID, ["sin identificador (celda vacía)"]
        elif options.identifier == "ip":
            try:
                ip = inv.normalize_ip(ident)
            except inv.InventoryError as exc:
                result, problems = INVALID, [str(exc)]
            else:
                node = by_ip.get(ip)
                if node is None:
                    result, problems = NO_MATCH, [f"no hay un nodo con la IP {ip}"]
        else:
            found = by_name.get(ident.lower(), [])
            if not found:
                result, problems = NO_MATCH, [f"no hay un nodo llamado «{ident}»"]
            elif len({n.id for n in found}) > 1:
                ips = ", ".join(sorted({str(n.mgmt_ip) for n in found})[:4])
                result = AMBIGUOUS
                problems = [f"el nombre «{ident}» coincide con varios nodos ({ips})"]
            else:
                node = found[0]
        changes: dict[str, Any] = {}
        site: Site | None = None
        if node is not None:
            site = sites.get(node.site_id)
        if node is not None and result == UPDATE:
            try:
                lat, lon, cnotes = candidates.parse_coords(
                    _cell(row, options.mapping, "lat"), _cell(row, options.mapping, "lon")
                )
            except (ValueError, pops.PopError) as exc:
                result = INVALID
                problems.append(
                    "coordenadas inválidas: "
                    + (
                        str(exc)
                        if isinstance(exc, pops.PopError)
                        else "use números decimales (p. ej. -33.45)"
                    )
                )
            else:
                notes += cnotes
                cur = (site.lat, site.lon) if site else (None, None)
                if lat is not None and lon is not None and (lat, lon) != cur:
                    changes["coords"] = {"old": list(cur), "new": [lat, lon]}
                else:
                    result = UNCHANGED
                    problems = ["sin cambios (celdas vacías o iguales a las del sitio)"]
        out.append(
            {
                "line_no": line_no,
                "ip": str(node.mgmt_ip) if node is not None else None,
                "result": result,
                "problems": problems,
                "data": {
                    "kind": "update",
                    "identifier": ident,
                    "node_id": node.id if node is not None else None,
                    "node_label": node.label if node is not None else None,
                    "site_id": site.id if site is not None else None,
                    "site_label": (site.nemonico or site.name) if site is not None else None,
                    "site_nodes": site_nodes.get(site.id, 0) if site is not None else 0,
                    "changes": changes,
                    "notes": notes,
                },
            }
        )
    _flag_conflicts(out)
    rows = [
        NodeCandidate(
            batch=batch,
            source=SOURCE,
            line_no=o["line_no"],
            mgmt_ip=o["ip"],
            data={**o["data"], "result": o["result"], "problems": o["problems"]},
            status=(
                candidates.Status.PENDING
                if o["result"] == UPDATE
                else candidates.Status.DUPLICATE
                if o["result"] == UNCHANGED
                else candidates.Status.INVALID
            ),
            problem="; ".join(o["problems"]) or None,
            created_by=user_id,
        )
        for o in out
    ]
    db.add_all(rows)
    await db.delete(upload)  # the cells are gone as soon as the preview exists
    await db.flush()
    counts = dict.fromkeys(RESULT_LABELS, 0)
    for o in out:
        counts[o["result"]] += 1
    return batch, {"rows": len(out), **counts}


def _flag_conflicts(out: list[dict[str, Any]]) -> None:
    """Two rows for one node with different coordinates, or two rows that give one shared site
    different coordinates, are ambiguous: nothing is applied for them (the operator fixes the
    file). A node repeated with the same coordinates is counted once."""
    seen: dict[int, dict[str, Any]] = {}
    for o in out:
        nid = o["data"]["node_id"]
        if o["result"] != UPDATE or nid is None:
            continue
        first = seen.get(nid)
        if first is None:
            seen[nid] = o
        elif first["data"]["changes"] == o["data"]["changes"]:
            o["result"] = UNCHANGED
            o["problems"] = [f"repetida (línea {first['line_no']}), igual a esa"]
        else:
            for x in (first, o):
                x["result"] = AMBIGUOUS
                x["problems"] = [
                    f"el nodo aparece en las líneas {first['line_no']} y {o['line_no']} "
                    "con coordenadas distintas"
                ]
    per_site: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for o in out:
        if o["result"] == UPDATE:
            per_site[o["data"]["site_id"]].append(o)
    for rows in per_site.values():
        if len({tuple(r["data"]["changes"]["coords"]["new"]) for r in rows}) > 1:
            lines = ", ".join(str(r["line_no"]) for r in rows[:6])
            for o in rows:
                o["result"] = AMBIGUOUS
                o["problems"] = [
                    f"el sitio «{o['data']['site_label']}» es compartido y el archivo le da "
                    f"coordenadas distintas (líneas {lines})"
                ]


async def batch_rows(db: AsyncSession, batch: str) -> list[NodeCandidate]:
    return list(
        (
            await db.execute(
                select(NodeCandidate)
                .where(NodeCandidate.batch == batch, NodeCandidate.source == SOURCE)
                .order_by(NodeCandidate.line_no)
            )
        ).scalars()
    )


@dataclass(frozen=True, slots=True)
class SiteScope:
    site_id: int
    label: str
    old: str
    new: str
    nodes_total: int
    nodes_in_file: int

    @property
    def others(self) -> int:
        return max(self.nodes_total - self.nodes_in_file, 0)


def scope_of(rows: list[NodeCandidate]) -> list[SiteScope]:
    """The shared sites whose coordinates change, with how many nodes each one has and how many
    of them the file does not mention (they change too: the coordinates are the site's)."""
    by_site: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        d = r.data or {}
        if r.status == candidates.Status.PENDING and "coords" in (d.get("changes") or {}):
            by_site[int(d["site_id"])].append(d)
    out = []
    for sid, items in by_site.items():
        c = items[0]["changes"]["coords"]
        out.append(
            SiteScope(
                sid,
                items[0]["site_label"],
                _coords_text((c["old"][0], c["old"][1])),
                _coords_text((c["new"][0], c["new"][1])),
                int(items[0]["site_nodes"]),
                len({i["node_id"] for i in items}),
            )
        )
    return sorted(out, key=lambda s: s.label)


def counts_of(rows: list[NodeCandidate]) -> dict[str, int]:
    out = dict.fromkeys(RESULT_LABELS, 0)
    for r in rows:
        key = UPDATE if r.status == candidates.Status.ADDED else (r.data or {}).get("result")
        if key in out:
            out[key] += 1
    return out


async def confirm(
    db: AsyncSession, batch: str, *, user_id: int | None, ack_shared: bool
) -> dict[str, Any]:
    """Apply the pending rows to the sites' coordinates. The shared-site scope has to be
    acknowledged when a site has nodes the file does not mention. Rows are re-checked against the
    current data (a node or site deleted since the preview is reported, not applied)."""
    rows = [r for r in await batch_rows(db, batch) if r.status == candidates.Status.PENDING]
    if not rows:
        raise UpdateError("No hay filas por aplicar en esta carga.")
    if not ack_shared and any(s.others for s in scope_of(rows)):
        raise UpdateError(
            "Confirme que entiende que las coordenadas se aplican al sitio completo, "
            "incluidos los nodos que el archivo no menciona."
        )
    now = datetime.now(UTC)
    applied = failed = 0
    sites_done: dict[int, tuple[float, float]] = {}
    changed: list[dict[str, Any]] = []
    for cand in rows:
        d = cand.data or {}
        try:
            async with db.begin_nested():
                node = await db.get(Node, int(d["node_id"]))
                if node is None:
                    raise UpdateError("el nodo ya no existe")
                site = await db.get(Site, node.site_id)
                if site is None:
                    raise UpdateError("el sitio del nodo ya no existe")
                ch = d["changes"]["coords"]
                new = (float(ch["new"][0]), float(ch["new"][1]))
                if sites_done.get(site.id) != new:
                    old = (site.lat, site.lon)
                    await pops.apply_fields(db, site, lat=new[0], lon=new[1])
                    sites_done[site.id] = new
                    changed.append(
                        {"site": site.nemonico or site.name, "old": list(old), "new": list(new)}
                    )
        except (UpdateError, inv.InventoryError, pops.PopError, ValueError) as exc:
            cand.status = candidates.Status.INVALID
            cand.problem = str(exc)
            failed += 1
            continue
        cand.status = candidates.Status.ADDED
        cand.node_id = int(d["node_id"])
        cand.decided_by = user_id
        cand.decided_at = now
        applied += 1
    await db.flush()
    return {
        "applied": applied,
        "failed": failed,
        "sites": len(sites_done),
        "changes": changed[:20],
    }
