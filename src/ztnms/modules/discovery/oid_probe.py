"""«Probar un OID en los seleccionados» from «Ver brechas» (ADR-065).

A probe is saved (``OidProbe`` + one ``OidProbeResult`` per node) so the operator can review what
each node answered BEFORE anything is activated, and the activation applies to those saved results:

1. ``create``   records the proposal (OID, metric name, type, unit, interval) and the nodes;
2. ``run``      (the worker) asks every node in bounded waves, with the node's saved credential
   (inheritance and backup as everywhere else): a scalar OID answers to a GET, a table column is
   walked and its instances (index → OID → value, optionally named by another column) are listed;
3. ``plan``     says what the activation would do for the picked instances (new, already active,
   an existing operator exception) and gives a token of exactly that selection;
4. ``apply``    re-validates the selection against the saved results and the token, creates the
   catalog and monitored items idempotently and respects what the operator switched off;
5. ``verify_rows`` follows the new (and the already active) items until their first valid sample.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.custom_items import CATEGORY, ItemSpec, metric_key
from ztnms.core.logging import get_logger
from ztnms.core.models import (
    CatalogItem,
    MonitoredItem,
    Node,
    OidProbe,
    OidProbeResult,
    SnmpCredential,
)
from ztnms.modules.discovery.service import AUTH_KINDS
from ztnms.modules.snmp.client import ERROR_MESSAGES, ErrorKind, SnmpClient, SnmpError

log = get_logger("ztnms.oidprobe")
MAX_NODES = 500
MAX_INSTANCES = 200
CONCURRENCY = 8  # nodes asked at once
WAVE = 24  # nodes per wave: one commit each, so the progress shows
POLL_S = 2.0
STALE_AFTER = timedelta(minutes=2)
APPLY_CHUNK = 100
_OID = re.compile(r"^\.?[0-9]+(\.[0-9]+)+$")
STATUS_LABELS = {
    "pending": "en espera",
    "valid": "lectura válida",
    "absent": "OID ausente",
    "timeout": "timeout",
    "auth": "credencial rechazada",
    "no_credential": "sin credencial SNMP",
    "needs_info": "falta información",
    "error": "error",
}


class ProbeError(Exception):
    """User-facing (Spanish) problem with a probe."""


class StaleSelectionError(ProbeError):
    """The saved results or the selection no longer match what the operator confirmed."""


# --- creating --------------------------------------------------------------------------------


async def create(
    db: AsyncSession,
    *,
    batch: str | None,
    user_id: int | None,
    spec: ItemSpec,
    name_oid: str,
    node_ids: list[int],
) -> OidProbe:
    ids = sorted(set(node_ids))
    if not ids:
        raise ProbeError("Seleccione al menos un nodo.")
    if len(ids) > MAX_NODES:
        raise ProbeError(f"Se pueden probar hasta {MAX_NODES} nodos a la vez.")
    name_oid = name_oid.strip().lstrip(".")
    if name_oid and not _OID.match(name_oid):
        raise ProbeError("El OID de la columna de nombre debe ser numérico.")
    stmt = select(Node.id).where(Node.id.in_(ids), Node.origin != "internal")
    if batch is not None:  # a probe of an import asks only that import's devices
        stmt = stmt.where(Node.attrs["import_batch"].astext == batch)
    found = set((await db.execute(stmt)).scalars().all())
    if found != set(ids):
        raise ProbeError("Algún nodo seleccionado ya no existe o no es de este lote.")
    probe = OidProbe(
        batch=batch,
        user_id=user_id,
        name=spec.name,
        oid=spec.oid,
        name_oid=name_oid or None,
        value_type=spec.value_type,
        unit=spec.unit,
        interval_s=spec.interval_s,
        total=len(ids),
    )
    db.add(probe)
    await db.flush()
    db.add_all(OidProbeResult(probe_id=probe.id, node_id=i) for i in ids)
    await db.flush()
    return probe


# --- asking one node ---------------------------------------------------------------------------


@dataclass(slots=True)
class NodeAnswer:
    status: str
    message: str = ""
    is_table: bool = False
    instances: list[dict[str, Any]] = field(default_factory=list)
    detected_type: str | None = None


def _kind_of(value: object) -> str:
    return "numérico" if isinstance(value, int) else "texto"


def _suffix(root: str, name: str) -> str | None:
    root = root.lstrip(".")
    name = name.lstrip(".")
    return name[len(root) + 1 :] if name.startswith(root + ".") else None


async def _ask(client: SnmpClient, probe: OidProbe) -> NodeAnswer:
    oid = probe.oid.lstrip(".")
    got = await client.get([oid])
    if got.get(oid) is not None:  # a scalar (or an instance already named)
        value = got[oid]
        return NodeAnswer(
            "valid",
            instances=[{"index": "", "oid": oid, "value": str(value)[:120], "name": ""}],
            detected_type=_kind_of(value),
        )
    walked = await client.walk(oid, max_pdus=8, max_seconds=10.0)
    rows = [(n.lstrip("."), v) for n, v in walked.rows if _suffix(oid, n) and v is not None]
    if not rows:
        return NodeAnswer(
            "absent",
            "El nodo respondió, pero no tiene ese OID ni instancias debajo de él.",
        )
    suffixes = [str(_suffix(oid, n)) for n, _v in rows]
    columns = {s.split(".")[0] for s in suffixes}
    if len(columns) > 1 and all("." in s for s in suffixes):
        return NodeAnswer(
            "needs_info",
            "El OID devolvió varias columnas (una tabla o una fila completa). Indique el OID de "
            "la columna que quiere monitorear (el de la tabla más el número de la columna).",
            is_table=True,
        )
    names: dict[str, str] = {}
    if probe.name_oid:
        label_root = probe.name_oid.lstrip(".")
        for n, v in (await client.walk(label_root, max_pdus=8, max_seconds=10.0)).rows:
            idx = _suffix(label_root, n)
            if idx is not None and v is not None:
                names[idx] = str(v)[:80]
    instances = [
        {
            "index": s,
            "oid": n,
            "value": str(v)[:120],
            "name": names.get(s, ""),
        }
        for (n, v), s in zip(rows[:MAX_INSTANCES], suffixes, strict=False)
    ]
    note = ""
    if len(rows) > MAX_INSTANCES:
        note = f"Se muestran las primeras {MAX_INSTANCES} instancias."
    elif not probe.name_oid:
        note = (
            "Para ver el nombre de cada instancia indique el OID de la columna de nombre "
            "(por ejemplo 1.3.6.1.2.1.2.2.1.2 para interfaces); sin él se identifican por índice."
        )
    return NodeAnswer(
        "valid",
        note,
        is_table=True,
        instances=instances,
        detected_type=_kind_of(rows[0][1]),
    )


async def probe_node(db: AsyncSession, box: SecretBox, node: Node, probe: OidProbe) -> NodeAnswer:
    """Ask one node with its effective credential (inheritance) and, if that one does not answer,
    its backup one: the same order as the identification."""
    try:
        eff = await inv.effective_profile(
            db, box, node_cred_id=node.snmp_credential_id, site_id=node.site_id, role=node.role
        )
    except CryptoError:
        return NodeAnswer("error", "No se pudo descifrar la credencial SNMP del nodo.")
    if eff is None:
        return NodeAnswer(
            "no_credential",
            "El nodo no tiene credencial SNMP aplicable (nodo, sitio o la de por defecto).",
        )
    candidates = [(eff.profile, eff.source)]
    if node.snmp_credential_alt_id is not None and node.snmp_credential_alt_id != eff.profile.id:
        alt = await db.get(SnmpCredential, node.snmp_credential_alt_id)
        if alt is not None:
            candidates.append((inv.decrypt_profile(box, alt), "respaldo"))
    first: SnmpError | None = None
    for profile, _source in candidates:
        try:
            async with SnmpClient(str(node.mgmt_ip), profile, timeout=3.0, retries=1) as client:
                return await _ask(client, probe)
        except SnmpError as exc:
            first = first or exc
            if exc.kind not in AUTH_KINDS and exc.kind is not ErrorKind.TIMEOUT:
                break  # another kind of error: the backup credential would not help
        except (TimeoutError, OSError):
            first = first or SnmpError(ErrorKind.TIMEOUT, "timeout")
    assert first is not None  # noqa: S101 - the loop either returned or recorded an error
    text = ERROR_MESSAGES.get(first.kind, str(first))
    if first.kind is ErrorKind.TIMEOUT:
        return NodeAnswer("timeout", text)
    if first.kind in AUTH_KINDS:
        return NodeAnswer("auth", text)
    return NodeAnswer("error", f"{text} ({first.kind.value})")


# --- running (the worker) ----------------------------------------------------------------------


async def claim(factory: async_sessionmaker[AsyncSession]) -> int | None:
    async with factory() as db:
        stale = datetime.now(UTC) - STALE_AFTER
        row = (
            await db.execute(
                select(OidProbe)
                .where(
                    (OidProbe.status == "queued")
                    | ((OidProbe.status == "running") & (OidProbe.heartbeat_at < stale))
                )
                .order_by(OidProbe.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        now = datetime.now(UTC)
        row.status, row.heartbeat_at, row.started_at = "running", now, row.started_at or now
        await db.commit()
        return int(row.id)


async def run(
    factory: async_sessionmaker[AsyncSession],
    probe_id: int,
    box: SecretBox,
    *,
    concurrency: int = CONCURRENCY,
    wave: int = WAVE,
) -> None:
    """Ask the pending nodes in bounded waves; each wave is committed (visible progress, and a
    restart resumes with what is still ``pending``)."""
    gate = asyncio.Semaphore(concurrency)

    async def one(node_id: int) -> tuple[int, NodeAnswer]:
        async with gate, factory() as db:
            node = await db.get(Node, node_id)
            probe = await db.get(OidProbe, probe_id)
            if node is None or probe is None:
                return node_id, NodeAnswer("error", "El nodo ya no existe.")
            try:
                return node_id, await probe_node(db, box, node, probe)
            except Exception as exc:  # one bad node never stops the probe
                log.warning("oid_probe_node_failed", node_id=node_id, error=type(exc).__name__)
                return node_id, NodeAnswer("error", f"Error interno: {type(exc).__name__}")

    while True:
        async with factory() as db:
            pending = list(
                (
                    await db.execute(
                        select(OidProbeResult.node_id)
                        .where(
                            OidProbeResult.probe_id == probe_id, OidProbeResult.status == "pending"
                        )
                        .order_by(OidProbeResult.node_id)
                        .limit(wave)
                    )
                ).scalars()
            )
        if not pending:
            break
        answers = await asyncio.gather(*(one(i) for i in pending))
        async with factory() as db:
            now = datetime.now(UTC)
            for node_id, ans in answers:
                res = await db.get(OidProbeResult, (probe_id, node_id))
                if res is None:
                    continue
                res.status, res.message = ans.status, ans.message[:400] or None
                res.is_table, res.instances = ans.is_table, ans.instances
                res.detected_type, res.at = ans.detected_type, now
            probe = await db.get(OidProbe, probe_id)
            if probe is not None:
                probe.done = int(
                    (
                        await db.execute(
                            select(func.count()).where(
                                OidProbeResult.probe_id == probe_id,
                                OidProbeResult.status != "pending",
                            )
                        )
                    ).scalar_one()
                )
                probe.heartbeat_at = now
            await db.commit()
    async with factory() as db:
        probe = await db.get(OidProbe, probe_id)
        if probe is not None:
            probe.status, probe.finished_at = "done", datetime.now(UTC)
            await db.commit()


async def worker(ctx: Any) -> None:
    """Role ``worker``: run queued probes one at a time."""
    if ctx.db is None:
        raise RuntimeError("the OID probe worker needs a database session factory")
    box = SecretBox(ctx.settings.secret_key)
    log.info("oid_probe_worker_ready")
    while True:
        try:
            probe_id = await claim(ctx.db)
        except Exception as exc:  # keep the worker alive
            log.warning("oid_probe_claim_failed", error=type(exc).__name__)
            probe_id = None
        if probe_id is None:
            await asyncio.sleep(POLL_S)
            continue
        try:
            await run(ctx.db, probe_id, box)
        except Exception as exc:
            log.warning("oid_probe_failed", probe_id=probe_id, error=type(exc).__name__)
            async with ctx.db() as db:
                probe = await db.get(OidProbe, probe_id)
                if probe is not None:
                    probe.status, probe.message = "failed", f"error interno: {type(exc).__name__}"
                    probe.finished_at = datetime.now(UTC)
                    await db.commit()


# --- the selection: plan and activation --------------------------------------------------------

Selection = dict[int, list[str]]  # node id -> instance OIDs


@dataclass(slots=True)
class PlanRow:
    node_id: int
    node: str
    site: str
    oid: str
    index: str
    name: str
    state: str  # new | already | excepted
    why: str = ""


@dataclass(slots=True)
class Plan:
    rows: list[PlanRow]
    token: str

    @property
    def new(self) -> int:
        return sum(1 for r in self.rows if r.state == "new")

    @property
    def already(self) -> int:
        return sum(1 for r in self.rows if r.state == "already")

    @property
    def excepted(self) -> int:
        return sum(1 for r in self.rows if r.state == "excepted")

    @property
    def nodes(self) -> int:
        return len({r.node_id for r in self.rows})


def parse_selection(values: list[str]) -> Selection:
    """The checkboxes of the results page: ``<node_id>|<instance oid>``."""
    out: Selection = {}
    for raw in values:
        node, _, oid = raw.partition("|")
        if node.isdigit() and _OID.match(oid):
            out.setdefault(int(node), []).append(oid.lstrip("."))
    return {k: sorted(set(v)) for k, v in out.items()}


def token_of(probe: OidProbe, selection: Selection) -> str:
    blob = json.dumps(
        {
            "p": probe.id,
            "f": probe.finished_at.isoformat() if probe.finished_at else None,
            "m": [probe.name, probe.oid, probe.value_type, probe.unit, probe.interval_s],
            "s": {str(k): v for k, v in sorted(selection.items())},
        },
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


async def _validated(
    db: AsyncSession, probe: OidProbe, selection: Selection
) -> dict[int, OidProbeResult]:
    """The saved results behind a selection; raises when it does not correspond to them."""
    if probe.status != "done":
        raise StaleSelectionError("La prueba todavía no terminó.")
    if not selection:
        raise ProbeError("Elija al menos una instancia para activar.")
    results = {
        r.node_id: r
        for r in (
            await db.execute(
                select(OidProbeResult).where(
                    OidProbeResult.probe_id == probe.id, OidProbeResult.node_id.in_(list(selection))
                )
            )
        ).scalars()
    }
    stmt = select(Node.id).where(Node.id.in_(list(selection)))
    if probe.batch is not None:  # also for probes saved before the check at creation
        stmt = stmt.where(Node.attrs["import_batch"].astext == probe.batch)
    live = set((await db.execute(stmt)).scalars().all())
    for node_id, oids in selection.items():
        res = results.get(node_id)
        if res is None or node_id not in live:
            raise StaleSelectionError(
                "Algún nodo elegido ya no está en esta prueba o fue eliminado."
            )
        if res.status != "valid":
            raise StaleSelectionError("Algún nodo elegido no tuvo una lectura válida en la prueba.")
        known = {str(i.get("oid")) for i in res.instances}
        if not set(oids) <= known:
            raise StaleSelectionError(
                "Alguna instancia elegida no está en los resultados guardados."
            )
    return results


async def _monitored(db: AsyncSession, item: CatalogItem) -> MonitoredItem | None:
    return (
        await db.execute(select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id))
    ).scalar_one_or_none()


async def _existing(
    db: AsyncSession, node_id: int, probe: OidProbe, oid: str, index: str
) -> tuple[str, str]:
    """(state, why) of one instance against what the node already has: this probe's own item first
    (same metric name and instance), then any other item of the node that reads the same OID."""
    own = (
        await db.execute(
            select(CatalogItem).where(
                CatalogItem.node_id == node_id,
                CatalogItem.metric_key == metric_key(probe.name),
                CatalogItem.instance == index,
            )
        )
    ).scalar_one_or_none()
    if own is not None:
        if own.oid != oid:
            return "excepted", "ya existe un ítem con ese nombre e instancia (con otro OID)"
        mon = await _monitored(db, own)
        if mon is not None and mon.enabled:
            return "already", "ya está activo"
        if mon is not None:
            return "excepted", "el operador lo desactivó: se respeta"
        return ("excepted", "el equipo ya no lo expone") if own.gone_at is not None else ("new", "")
    for other in (
        await db.execute(
            select(CatalogItem).where(CatalogItem.node_id == node_id, CatalogItem.oid == oid)
        )
    ).scalars():  # the same OID read by another item (e.g. a discovered one)
        mon = await _monitored(db, other)
        if mon is not None and mon.enabled:
            return "already", f"ya se monitorea como {other.metric_key}"
        if mon is not None:
            return "excepted", "el operador lo desactivó: se respeta"
    return "new", ""


async def plan(db: AsyncSession, probe: OidProbe, selection: Selection) -> Plan:
    results = await _validated(db, probe, selection)
    rows: list[PlanRow] = []
    from ztnms.core.models import Site

    for node_id in sorted(selection):
        node = await db.get(Node, node_id)
        assert node is not None  # noqa: S101 - _validated checked it
        site = await db.get(Site, node.site_id)
        by_oid = {str(i["oid"]): i for i in results[node_id].instances}
        for oid in selection[node_id]:
            inst = by_oid[oid]
            state, why = await _existing(db, node_id, probe, oid, str(inst.get("index", "")))
            rows.append(
                PlanRow(
                    node_id,
                    node.label,
                    (site.nemonico or site.name) if site else "",
                    oid,
                    str(inst.get("index", "")),
                    str(inst.get("name", "")),
                    state,
                    why,
                )
            )
    return Plan(rows, token_of(probe, selection))


async def apply(
    factory: async_sessionmaker[AsyncSession],
    probe_id: int,
    selection: Selection,
    token: str,
    *,
    user_id: int | None,
) -> dict[str, int]:
    """Activate the picked instances. Idempotent (a retry creates nothing twice and continues where
    it stopped), chunked, and it never switches back on what the operator switched off."""
    created = already = excepted = 0
    async with factory() as db:
        probe = await db.get(OidProbe, probe_id)
        if probe is None:
            raise ProbeError("La prueba no existe.")
        await _validated(db, probe, selection)
        if token_of(probe, selection) != token:
            raise StaleSelectionError(
                "La selección cambió desde que la revisó: vuelva a revisarla."
            )
        spec = (probe.name, probe.value_type, probe.unit, probe.interval_s)
    pairs = [(n, o) for n in sorted(selection) for o in selection[n]]
    new_ids: list[int] = []
    for start in range(0, len(pairs), APPLY_CHUNK):
        async with factory() as db:
            probe = await db.get(OidProbe, probe_id)
            assert probe is not None  # noqa: S101
            results = {
                r.node_id: r
                for r in (
                    await db.execute(
                        select(OidProbeResult).where(
                            OidProbeResult.probe_id == probe_id,
                            OidProbeResult.node_id.in_(
                                {n for n, _ in pairs[start : start + APPLY_CHUNK]}
                            ),
                        )
                    )
                ).scalars()
            }
            chunk_ids: list[int] = []
            for node_id, oid in pairs[start : start + APPLY_CHUNK]:
                inst = next(i for i in results[node_id].instances if str(i["oid"]) == oid)
                index = str(inst.get("index", ""))
                state, _why = await _existing(db, node_id, probe, oid, index)
                if state == "already":
                    already += 1
                    continue
                if state == "excepted":
                    excepted += 1
                    continue
                label = f"{spec[0]} {inst.get('name') or index}".strip()
                item = CatalogItem(
                    node_id=node_id,
                    category=CATEGORY,
                    metric_key=metric_key(spec[0]),
                    instance=index,
                    oid=oid,
                    value_type=spec[1],
                    unit=spec[2],
                    recommended=False,
                    suggested_interval_s=spec[3],
                    origin="custom",
                    attrs={
                        "label": label,
                        "probe": probe_id,
                        "instance_name": str(inst.get("name", "")),
                    },
                )
                db.add(item)
                await db.flush()
                existing = (
                    await db.execute(
                        select(MonitoredItem).where(MonitoredItem.catalog_item_id == item.id)
                    )
                ).scalar_one_or_none()
                if existing is None:
                    db.add(
                        MonitoredItem(
                            catalog_item_id=item.id,
                            interval_s=spec[3],
                            enabled=True,
                            origin="manual",
                            created_by=user_id,
                        )
                    )
                await db.flush()
                new_ids.append(item.id)
                chunk_ids.append(item.id)
                created += 1
            # the record of what this chunk created commits WITH the chunk: an interruption never
            # leaves monitoring active that the probe does not list (A2-06)
            prior = list((probe.applied or {}).get("new_ids", []))
            probe.selection = {str(k): v for k, v in selection.items()}
            probe.applied = {"new_ids": sorted(set(prior + chunk_ids))}
            probe.activated_at = probe.activated_at or datetime.now(UTC)
            await db.commit()
    return {"created": created, "already": already, "excepted": excepted}


# --- following the items up to their first sample ----------------------------------------------


async def verify_rows(db: AsyncSession, probe: OidProbe) -> list[dict[str, Any]]:
    """The items of the confirmed selection: the ones this probe created and the ones that were
    already active, each as waiting for the first sample, measuring or with a read error. A NEW item
    is «midiendo» only with a valid sample taken after its own activation."""
    selection = {int(k): v for k, v in (probe.selection or {}).items()}
    if not selection:
        return []
    new_ids = set((probe.applied or {}).get("new_ids", []))
    rows = (
        await db.execute(
            select(CatalogItem, MonitoredItem, Node)
            .join(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .join(Node, Node.id == CatalogItem.node_id)
            .where(CatalogItem.node_id.in_(list(selection)))
        )
    ).all()
    wanted = {(n, o) for n, oids in selection.items() for o in oids}
    out: list[dict[str, Any]] = []
    for item, mon, node in rows:
        if (item.node_id, item.oid) not in wanted:
            continue
        fresh = item.id in new_ids
        if mon.last_error:
            state = "error"
        elif mon.last_at is not None and (not fresh or mon.last_at > mon.created_at):
            state = "measuring"
        else:
            state = "waiting"
        out.append(
            {
                "item": item,
                "mon": mon,
                "node": node,
                "state": state,
                "was_active": not fresh and mon.enabled,
                "new": fresh,
            }
        )
    out.sort(key=lambda r: (r["node"].mgmt_ip, r["item"].instance))
    return out
