"""POP (point of presence = physical site identified by a unique mnemonic), ADR-037.

A POP is a ``site`` row: the table keeps its name, the UI and the API say POP. The mnemonic is
normalized (upper case, ``[A-Z0-9_-]``, at most 20 characters) and unique; a site may lack one
(not every device has a mnemonic). Types come from the editable ``pop_type`` list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.models import Node, PopType, Site

NEMONICO_MAX = 20
_VALID = re.compile(r"^[A-Z0-9_-]{1,20}$")
_CLEAN = re.compile(r"[^A-Z0-9_-]")
UNSET: Any = object()  # "leave this field as it is" (None means "clear it")


class PopError(ValueError):
    """A POP rule was broken (message in Spanish: it is shown to the operator)."""


def normalize_nemonico(value: str | None) -> str | None:
    """Upper case and strip characters outside ``[A-Z0-9_-]``; ``None`` when nothing is left."""
    if value is None:
        return None
    cleaned = _CLEAN.sub("", value.strip().upper().replace(" ", "-"))
    return cleaned or None


def validate_nemonico(value: str | None) -> str | None:
    """Return the normalized mnemonic or raise ``PopError``; empty means 'no mnemonic'."""
    if value is None or not value.strip():
        return None
    code = normalize_nemonico(value)
    if code is None or not _VALID.match(code):
        raise PopError(
            f"Nemónico inválido: {value!r}. Use hasta {NEMONICO_MAX} caracteres "
            "A-Z, 0-9, «-» o «_»."
        )
    if code != value.strip().upper():
        # the user typed something that had to be altered (spaces, accents, symbols): refuse
        # silently changing a key that joins other systems; they confirm the normalized form
        raise PopError(f"Nemónico inválido: {value!r}. ¿Quiso decir {code!r}?")
    return code


# A POP whose coordinates came from an external source (not typed by an operator) carries
# attrs["coords_source"] = "datasource:<name>". Coordinates without it are the operator's own.
COORDS_SOURCE_KEY = "coords_source"
COORDS_SOURCE_PREFIX = "datasource:"


def coords_are_inherited(site: Site) -> bool:
    return str((site.attrs or {}).get(COORDS_SOURCE_KEY, "")).startswith(COORDS_SOURCE_PREFIX)


def inherit_coords(site: Site, lat: float | None, lon: float | None, source: str) -> str:
    """Fallback coordinates from an external source. Never overwrites an operator's own: returns
    ``"set"`` (they were empty), ``"updated"`` (they were inherited and changed), ``"same"``,
    ``"manual"`` (kept: the operator's) or ``"none"`` (the source has no usable coordinates)."""
    if lat is None or lon is None:
        return "none"
    try:
        validate_coords(lat, lon)
    except PopError:
        return "none"
    mark = {**(site.attrs or {}), COORDS_SOURCE_KEY: f"{COORDS_SOURCE_PREFIX}{source}"}
    if site.lat is None and site.lon is None:
        site.lat, site.lon, site.attrs = lat, lon, mark
        return "set"
    if not coords_are_inherited(site):
        return "manual"
    if (site.lat, site.lon) == (lat, lon) and site.attrs.get(COORDS_SOURCE_KEY) == mark[
        COORDS_SOURCE_KEY
    ]:
        return "same"
    site.lat, site.lon, site.attrs = lat, lon, mark
    return "updated"


# A rough box around Chile (continental, Juan Fernandez, Easter Island): not a border, only a check
# for the usual slip of swapping latitude and longitude or dropping a minus sign.
CHILE_LAT = (-56.0, -17.0)
CHILE_LON = (-110.0, -66.0)


def outside_chile(lat: float, lon: float) -> str | None:
    if CHILE_LAT[0] <= lat <= CHILE_LAT[1] and CHILE_LON[0] <= lon <= CHILE_LON[1]:
        return None
    swapped = CHILE_LAT[0] <= lon <= CHILE_LAT[1] and CHILE_LON[0] <= lat <= CHILE_LON[1]
    hint = ": ¿latitud y longitud invertidas?" if swapped else ": ¿falta el signo menos?"
    return f"coordenadas fuera de Chile ({lat:.4f}, {lon:.4f}){hint}"


def validate_coords(lat: float | None, lon: float | None) -> None:
    if lat is not None and not -90 <= lat <= 90:
        raise PopError("La latitud debe estar entre -90 y 90.")
    if lon is not None and not -180 <= lon <= 180:
        raise PopError("La longitud debe estar entre -180 y 180.")
    if (lat is None) != (lon is None):
        raise PopError("Indique latitud y longitud juntas (o ninguna).")


def without_pop_clause() -> Any:
    """SQL condition for sites that are not a real POP yet: no mnemonic, or a provisional one.

    ``node.site_id`` stays mandatory (ADR-037: additive), so "a node without POP" is a node whose
    site has no confirmed mnemonic. Joins are outer so such nodes are never hidden.
    """
    return or_(Site.nemonico.is_(None), Site.attrs["nemonico_provisional"].astext == "true")


async def type_codes(db: AsyncSession) -> list[PopType]:
    return list((await db.execute(select(PopType).order_by(PopType.sort, PopType.code))).scalars())


async def add_type(db: AsyncSession, code: str, label: str = "") -> PopType:
    code = code.strip().upper()
    if not re.match(r"^[A-Z0-9_-]{1,50}$", code):
        raise PopError("El tipo debe tener 1 a 50 caracteres A-Z, 0-9, «-» o «_».")
    if await db.get(PopType, code) is not None:
        raise PopError(f"El tipo {code} ya existe.")
    last = (await db.execute(select(func.coalesce(func.max(PopType.sort), 0)))).scalar_one()
    row = PopType(code=code, label=(label.strip() or code)[:80], sort=int(last) + 10)
    db.add(row)
    await db.flush()
    return row


async def delete_type(db: AsyncSession, code: str) -> None:
    row = await db.get(PopType, code)
    if row is None:
        raise PopError("Tipo no encontrado.")
    used = (await db.execute(select(func.count()).where(Site.tipo == code))).scalar_one()
    if used:
        raise PopError(f"El tipo {code} lo usan {used} POPs; reasígnelos primero.")
    await db.delete(row)
    await db.flush()


async def by_nemonico(db: AsyncSession, nemonico: str) -> Site | None:
    code = normalize_nemonico(nemonico)
    if code is None:
        return None
    return (await db.execute(select(Site).where(Site.nemonico == code))).scalar_one_or_none()


async def apply_fields(
    db: AsyncSession,
    site: Site,
    *,
    nemonico: str | None = UNSET,
    tipo: str | None = UNSET,
    direccion: str | None = UNSET,
    comuna: str | None = UNSET,
    lat: float | None = UNSET,
    lon: float | None = UNSET,
    require_nemonico: bool = False,
) -> Site:
    """Set the POP fields of ``site`` (validated). Fields left as ``UNSET`` do not change."""
    if nemonico is not UNSET:
        code = validate_nemonico(nemonico)
        if code is not None:
            dup = (
                await db.execute(select(Site.id).where(Site.nemonico == code, Site.id != site.id))
            ).scalar_one_or_none()
            if dup is not None:
                raise PopError(f"Ya existe un POP con el nemónico {code}.")
        site.nemonico = code
        if code is not None and site.attrs.get("nemonico_provisional"):
            site.attrs = {k: v for k, v in site.attrs.items() if k != "nemonico_provisional"}
    if require_nemonico and not site.nemonico:
        raise PopError("El nemónico es obligatorio.")
    if tipo is not UNSET:
        value = (tipo or "").strip().upper() or None
        if value is not None and await db.get(PopType, value) is None:
            raise PopError(f"Tipo de POP desconocido: {value}.")
        site.tipo = value
    for attr, raw, limit in (("direccion", direccion, 300), ("comuna", comuna, 100)):
        if raw is not UNSET:
            text = (raw or "").strip()
            if len(text) > limit:
                raise PopError(f"{attr.capitalize()}: máximo {limit} caracteres.")
            setattr(site, attr, text or None)
    new_lat = site.lat if lat is UNSET else lat
    new_lon = site.lon if lon is UNSET else lon
    validate_coords(new_lat, new_lon)
    if (new_lat, new_lon) != (site.lat, site.lon) and coords_are_inherited(site):
        # the operator typed other coordinates: from now on they are theirs
        site.attrs = {k: v for k, v in site.attrs.items() if k != COORDS_SOURCE_KEY}
    site.lat, site.lon = new_lat, new_lon
    await db.flush()
    return site


@dataclass(frozen=True, slots=True)
class PopPage:
    rows: list[tuple[Site, int]]  # (site, number of nodes)
    total: int
    page: int
    per_page: int


async def list_pops(
    db: AsyncSession,
    *,
    q: str = "",
    tipo: str = "",
    region: str = "",
    empty: bool = False,
    page: int = 1,
    per_page: int = 50,
) -> PopPage:
    """POPs with their node count, filtered and paginated (there can be 10,000)."""
    per_page = max(1, min(per_page, 500))
    page = max(1, page)
    counts = (
        select(Node.site_id.label("sid"), func.count().label("n")).group_by(Node.site_id).subquery()
    )
    stmt = (
        select(Site, func.coalesce(counts.c.n, 0))
        .outerjoin(counts, counts.c.sid == Site.id)
        .where(Site.attrs["internal"].astext.is_(None))  # the internal site is not a POP
    )
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Site.nemonico.ilike(like),
                Site.name.ilike(like),
                Site.comuna.ilike(like),
                Site.direccion.ilike(like),
            )
        )
    if tipo:
        stmt = stmt.where(Site.tipo == tipo)
    if region:
        stmt = stmt.where(Site.region == region)
    if empty:  # POPs with no node at all (e.g. what is left after deleting an import's nodes)
        stmt = stmt.where(func.coalesce(counts.c.n, 0) == 0)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    stmt = stmt.order_by(Site.nemonico.nulls_last(), Site.name).limit(per_page)
    stmt = stmt.offset((page - 1) * per_page)
    rows = [(s, int(n)) for s, n in (await db.execute(stmt)).all()]
    return PopPage(rows=rows, total=int(total), page=page, per_page=per_page)


async def delete_pop(db: AsyncSession, site: Site) -> None:
    n = (await db.execute(select(func.count()).where(Node.site_id == site.id))).scalar_one()
    if n:
        raise PopError(f"El POP tiene {n} nodos: reasígnelos a otro POP antes de borrarlo.")
    await db.delete(site)
    await db.flush()


def pop_dict(site: Site, nodes: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": site.id,
        "nemonico": site.nemonico,
        "name": site.name,
        "tipo": site.tipo,
        "region": site.region,
        "direccion": site.direccion,
        "comuna": site.comuna,
        "lat": site.lat,
        "lon": site.lon,
        "provisional": bool((site.attrs or {}).get("nemonico_provisional")),
    }
    if nodes is not None:
        out["nodes"] = nodes
    return out
