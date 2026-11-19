# ruff: noqa: E501
"""SSH host keys of the CLI (audit #1, ADR-050): who the device is, before any credential is sent.

A key is only ``trusted`` when somebody verified its fingerprint by a trustworthy route (an
inventory, ``ssh-keyscan`` checked against a second source, the device's own console): never because
the connection itself presented it. What a connection observes is ``pending`` until then.

The rules (``cli.service`` applies them for every entry point: web console, item tests, poller and
LLDP):

* a node with a trusted key ALWAYS enforces it: a different key stops the session before the
  authentication (no credential is sent), raises an event and an alert, and waits for an admin;
* a node without one is refused (``enforce``, the default for new installs and new nodes) or, during
  an explicit, dated transition enabled by an admin for nodes that already existed, may connect
  as before while its observed key is recorded as pending (``report``);
* the password fallback (next credential set) applies only after the identity was verified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, literal_column, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core.events import emit
from ztnms.core.models import AppSetting, Node, SshHostKey

SETTING_UNTIL = "ssh.hostkey_report_until"  # ISO date: the transition ends at that day's end
SETTING_MAX_NODE = "ssh.hostkey_report_max_node"  # only nodes that existed then (id <= this)
MAX_TRANSITION_DAYS = 90
_B64 = re.compile(r"^[A-Za-z0-9+/]{43}$")


class HostKeyError(ValueError):
    """A rule about host keys was broken (the message is Spanish: it is shown to the operator)."""


def normalize_fingerprint(raw: str) -> str:
    """``SHA256:<43 base64 chars>`` from what an operator typed or a file lists. MD5 and other
    forms are refused: the fingerprint must be comparable with what OpenSSH prints."""
    value = (raw or "").strip()
    body = value[7:] if value.upper().startswith("SHA256:") else value
    body = body.strip().rstrip("=")
    if not _B64.match(body):
        raise HostKeyError("Huella inválida: use el formato SHA256:… de OpenSSH (43 caracteres).")
    return f"SHA256:{body}"


@dataclass(frozen=True, slots=True)
class HostKeyEvent:
    """What a connection saw that someone must look at."""

    kind: str  # unknown | changed | unstable
    host: str
    port: int
    key_type: str = ""
    fingerprint: str = ""
    public_key: str = ""
    connected: bool = False  # transition: the session went on although the key is not verified


@dataclass(slots=True)
class HostKeyCheck:
    """The database half of a verification, loaded in ``prepare`` so the network part holds no
    connection: the node's trusted fingerprints per port, and whether it is in the transition."""

    node_id: int
    trusted: dict[int, dict[str, str]] = field(default_factory=dict)  # port -> {fingerprint: type}
    report: bool = False
    events: list[HostKeyEvent] = field(default_factory=list)

    def decide(self, port: int, fingerprint: str) -> str:
        """``trusted`` | ``changed`` (the node has a trusted key and this is another) | ``unknown``
        (no trusted key at all for this port)."""
        known = self.trusted.get(port)
        if not known:
            return "unknown"
        return "trusted" if fingerprint in known else "changed"

    def key_types(self, port: int) -> list[str]:
        """The key types already verified for ``port``: the connection asks for those, so a device
        that offers several host keys is judged by the one that was verified."""
        return sorted({t for t in self.trusted.get(port, {}).values() if t})


# --- the transition (existing nodes only, with an end date) ------------------------------------


@dataclass(frozen=True, slots=True)
class Transition:
    until: date
    max_node_id: int

    def active(self, today: date | None = None) -> bool:
        return (today or datetime.now(UTC).date()) <= self.until


async def _setting(db: AsyncSession, key: str) -> Any:
    row = await db.get(AppSetting, key)
    return None if row is None else row.value


async def transition(db: AsyncSession) -> Transition | None:
    until, top = await _setting(db, SETTING_UNTIL), await _setting(db, SETTING_MAX_NODE)
    if not until or top is None:
        return None
    try:
        return Transition(date.fromisoformat(str(until)), int(top))
    except ValueError:
        return None


async def enable_transition(db: AsyncSession, user_id: int | None, until: date) -> Transition:
    """An admin lets the nodes that EXIST NOW connect without a verified key until ``until``."""
    today = datetime.now(UTC).date()
    if until < today:
        raise HostKeyError("La fecha de término ya pasó.")
    if until > today + timedelta(days=MAX_TRANSITION_DAYS):
        raise HostKeyError(f"La transición admite como máximo {MAX_TRANSITION_DAYS} días.")
    top = int((await db.execute(select(func.coalesce(func.max(Node.id), 0)))).scalar_one())
    for key, value in ((SETTING_UNTIL, until.isoformat()), (SETTING_MAX_NODE, top)):
        row = await db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value, updated_by=user_id))
        else:
            row.value, row.updated_by = value, user_id
    await db.flush()
    return Transition(until, top)


async def disable_transition(db: AsyncSession) -> None:
    for key in (SETTING_UNTIL, SETTING_MAX_NODE):
        row = await db.get(AppSetting, key)
        if row is not None:
            await db.delete(row)
    await db.flush()


async def load_check(db: AsyncSession, node: Node) -> HostKeyCheck:
    rows = (
        await db.execute(
            select(SshHostKey.port, SshHostKey.fingerprint, SshHostKey.key_type).where(
                SshHostKey.node_id == node.id, SshHostKey.state == "trusted"
            )
        )
    ).all()
    trusted: dict[int, dict[str, str]] = {}
    for port, fp, key_type in rows:
        trusted.setdefault(int(port), {})[fp] = key_type
    trans = await transition(db)
    report = bool(trans and trans.active() and node.id <= trans.max_node_id)
    return HostKeyCheck(node.id, trusted, report)


# --- what a connection found -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AlertRequest:
    """An internal alert to open (the caller, a module, owns the alerting service)."""

    node_id: int
    target: str
    title: str
    fingerprint: str


async def persist(
    factory: async_sessionmaker[AsyncSession], node_id: int, events: list[HostKeyEvent]
) -> list[AlertRequest]:
    """Record the observed keys (``pending``), raise the events and, for a key that CHANGED after
    being verified, the internal alert (one per node and SSH target). Own transaction."""
    if not events:
        return []
    wanted: list[AlertRequest] = []
    async with factory() as db:
        node = await db.get(Node, node_id)
        label = node.label if node else f"nodo {node_id}"
        for ev in events:
            new_row = False
            if ev.fingerprint:
                stmt: Any = (
                    insert(SshHostKey)
                    .values(
                        node_id=node_id,
                        port=ev.port,
                        key_type=ev.key_type,
                        fingerprint=ev.fingerprint,
                        public_key=ev.public_key or None,
                        state="pending",
                        source="observed",
                    )
                    .on_conflict_do_update(
                        constraint="uq_ssh_host_key",
                        set_={"last_seen_at": func.now()},
                    )
                    .returning(SshHostKey.id, literal_column("(xmax = 0)").label("inserted"))
                )
                row = (await db.execute(stmt)).one()
                new_row = bool(row.inserted)
                # a key that was revoked and shows up again is a key to look at again
                await db.execute(
                    update(SshHostKey)
                    .where(SshHostKey.id == row.id, SshHostKey.state == "revoked")
                    .values(state="pending", source="observed")
                )
            target = f"{ev.host}:{ev.port}"
            if ev.kind in ("changed", "unstable"):
                what = (
                    f"{label}: la clave SSH de {target} cambió respecto de la verificada; "
                    "la sesión se detuvo antes de autenticar"
                )
                await emit(
                    db, "ssh_key_changed", what, node_id=node_id, severity="error",
                    data={"target": target, "fingerprint": ev.fingerprint, "kind": ev.kind},
                )  # fmt: skip
                wanted.append(AlertRequest(node_id, target, what, ev.fingerprint))
            elif new_row:
                note = " (la sesión continuó: transición)" if ev.connected else ""
                await emit(
                    db, "ssh_key_pending",
                    f"{label}: clave SSH de {target} pendiente de verificar{note}",
                    node_id=node_id, data={"target": target, "fingerprint": ev.fingerprint},
                )  # fmt: skip
        await db.commit()
    return wanted


def dedup_key(node_id: int, target: str) -> str:
    return f"ssh-hostkey:{node_id}:{target}"[:160]


# --- verifying and trusting --------------------------------------------------------------------


async def approve(db: AsyncSession, key_id: int, shown: str, user_id: int | None) -> SshHostKey:
    """Trust on first use (ADR-070): a person accepts the key a device PRESENTED, looking at the
    fingerprint on the screen. ``shown`` is that fingerprint as the screen carried it: it must still
    be the one stored (the device may have shown another key since the page was drawn). From then on
    the authentication is bound to that key. The key it replaces (same node and port) becomes
    ``revoked``; who accepted and when is kept."""
    row = await db.get(SshHostKey, key_id)
    if row is None or row.state != "pending":
        raise HostKeyError("Esa clave ya no está pendiente: actualice la pantalla.")
    if normalize_fingerprint(shown) != row.fingerprint:
        raise HostKeyError(
            "El equipo presentó otra clave desde que se abrió la pantalla: revísela y vuelva a decidir."
        )
    had_trusted = (
        await db.execute(
            select(SshHostKey.id).where(
                SshHostKey.node_id == row.node_id,
                SshHostKey.port == row.port,
                SshHostKey.state == "trusted",
            )
        )
    ).first() is not None
    await _trust_row(
        db, row, user_id, "accepted",
        "cambio de clave aceptado tras revisarlo" if had_trusted else "aceptada en la primera conexión",
    )  # fmt: skip
    return row


async def _trust_row(
    db: AsyncSession, row: SshHostKey, user_id: int | None, source: str, note: str
) -> None:
    await db.execute(
        update(SshHostKey)
        .where(
            SshHostKey.node_id == row.node_id, SshHostKey.port == row.port,
            SshHostKey.state == "trusted", SshHostKey.id != row.id,
        )
        .values(state="revoked")
    )  # fmt: skip
    row.state, row.source, row.note = "trusted", source, note[:200]
    row.verified_by, row.verified_at = user_id, datetime.now(UTC)
    await db.flush()


async def trust(
    db: AsyncSession, node: Node, port: int, fingerprint: str, *, user_id: int | None,
    source: str, key_type: str = "", note: str = "",
) -> SshHostKey:  # fmt: skip
    """A fingerprint a person vouches for (a bulk import of a verified inventory, the lab setup)."""
    fp = normalize_fingerprint(fingerprint)
    row = (
        await db.execute(
            select(SshHostKey).where(
                SshHostKey.node_id == node.id, SshHostKey.port == port, SshHostKey.fingerprint == fp
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = SshHostKey(node_id=node.id, port=port, key_type=key_type, fingerprint=fp,
                         state="pending", source=source)  # fmt: skip
        db.add(row)
        await db.flush()
    await _trust_row(db, row, user_id, source, note or "huella declarada como verificada")
    return row


# --- what the screens show ---------------------------------------------------------------------

_EFFECTIVE_SSH = """
SELECT n.id FROM node n LEFT JOIN site s ON s.id = n.site_id
WHERE n.origin <> 'internal'
  AND COALESCE(n.cli_method, s.cli_method,
               (SELECT value #>> '{}' FROM app_setting WHERE key = 'cli.default_method')) = 'ssh'
"""


async def states(db: AsyncSession, node_ids: list[int]) -> dict[int, str]:
    """``verified`` | ``changed`` (a trusted key and another one waiting) | ``pending`` (observed,
    never verified) | ``unregistered`` (uses SSH, nothing observed yet); nodes that do not use SSH
    are left out."""
    if not node_ids:
        return {}
    ssh = {
        int(r)
        for (r,) in (
            await db.execute(text(_EFFECTIVE_SSH + " AND n.id = ANY(:ids)"), {"ids": node_ids})
        ).all()
    }
    rows = (
        await db.execute(
            select(SshHostKey.node_id, SshHostKey.state).where(
                SshHostKey.node_id.in_(node_ids), SshHostKey.state.in_(("trusted", "pending"))
            )
        )
    ).all()
    have: dict[int, set[str]] = {}
    for nid, st in rows:
        have.setdefault(int(nid), set()).add(st)
    out: dict[int, str] = {}
    for nid in node_ids:
        kinds = have.get(nid, set())
        if "trusted" in kinds and "pending" in kinds:
            out[nid] = "changed"
        elif "trusted" in kinds:
            out[nid] = "verified"
        elif "pending" in kinds:
            out[nid] = "pending"
        elif nid in ssh:
            out[nid] = "unregistered"
    return out


async def summary(db: AsyncSession) -> dict[str, Any]:
    """The numbers of the banner: SSH nodes, how many have no verified key, the transition."""
    ssh_ids = [int(r) for (r,) in (await db.execute(text(_EFFECTIVE_SSH))).all()]
    trusted = {
        int(r)
        for (r,) in (
            await db.execute(
                select(SshHostKey.node_id).where(SshHostKey.state == "trusted").distinct()
            )
        ).all()
    }
    changed = {
        int(r)
        for (r,) in (
            await db.execute(
                select(SshHostKey.node_id)
                .where(SshHostKey.state == "pending", SshHostKey.node_id.in_(trusted or {0}))
                .distinct()
            )
        ).all()
    }
    unverified = [i for i in ssh_ids if i not in trusted]
    trans = await transition(db)
    return {
        "ssh_nodes": len(ssh_ids),
        "unverified": len(unverified),
        "changed": len(changed),
        "transition": trans if trans and trans.active() else None,
    }


IDENTITY_PENDING = "identidad SSH pendiente de verificar"  # the reason the LLDP stage is left with


# what the LLDP stage is left with while a node still has no CLI access or its SSH identity is not accepted
WAITING_FOR_ACCESS = (
    IDENTITY_PENDING,
    "El nodo no tiene método CLI",
    "El nodo no tiene credenciales CLI",
)


async def retry_identity_pending(db: AsyncSession, stages: Any, node_ids: list[int]) -> int:
    """After a key was accepted or a node got its CLI access: queue the LLDP stage again, ONLY for the
    nodes whose LLDP was left waiting for that (no CLI method or credential yet, or the SSH identity).
    The SNMP discovery of those nodes is not repeated."""
    if not node_ids:
        return 0
    from sqlalchemy import or_

    from ztnms.core import pipeline
    from ztnms.core.models import NodeStage

    rows = (
        await db.execute(
            select(NodeStage.node_id).where(
                NodeStage.node_id.in_(node_ids),
                NodeStage.stage == "lldp",
                NodeStage.status == "skipped",
                or_(*[NodeStage.reason.like(f"{r}%") for r in WAITING_FOR_ACCESS]),
            )
        )
    ).all()
    for (nid,) in rows:
        await pipeline.enqueue(db, int(nid), stages, only=["lldp"])
    return len(rows)


async def node_keys(db: AsyncSession, node_id: int) -> list[SshHostKey]:
    return list(
        (
            await db.execute(
                select(SshHostKey)
                .where(SshHostKey.node_id == node_id, SshHostKey.state != "revoked")
                .order_by(SshHostKey.state, SshHostKey.id)
            )
        ).scalars()
    )


async def pending_list(db: AsyncSession, limit: int = 200) -> list[tuple[SshHostKey, Node]]:
    """Observed keys waiting for someone to verify them (newest first)."""
    rows = await db.execute(
        select(SshHostKey, Node)
        .join(Node, Node.id == SshHostKey.node_id)
        .where(SshHostKey.state == "pending")
        .order_by(SshHostKey.last_seen_at.desc())
        .limit(limit)
    )
    return [(k, n) for k, n in rows.all()]


@dataclass(slots=True)
class ReviewRow:
    """One observed key a person has to decide on: a NEW key (the node never had a trusted one) or a
    CHANGED one (it had, and the device now presents another)."""

    key: SshHostKey
    node: Node
    kind: str  # new | changed
    previous: SshHostKey | None = None  # the trusted key a changed one would replace
    previous_by: str = ""  # who accepted that key


async def review_rows(
    db: AsyncSession,
    *,
    batch: str = "",
    node_ids: list[int] | None = None,
    limit: int = 1000,
) -> list[ReviewRow]:
    """The observed (``pending``) keys to review, optionally only those of an import batch or of some
    nodes. A key is ``changed`` when the same node and port already have a trusted one."""
    stmt = (
        select(SshHostKey, Node)
        .join(Node, Node.id == SshHostKey.node_id)
        .where(SshHostKey.state == "pending")
        .order_by(Node.mgmt_ip, SshHostKey.port, SshHostKey.id)
        .limit(limit)
    )
    if batch:
        stmt = stmt.where(Node.attrs["import_batch"].astext == batch)
    if node_ids is not None:
        stmt = stmt.where(Node.id.in_(node_ids or [0]))
    found = (await db.execute(stmt)).all()
    nodes = {n.id for _k, n in found}
    trusted: dict[tuple[int, int], SshHostKey] = {}
    if nodes:
        for t in (
            await db.execute(
                select(SshHostKey).where(
                    SshHostKey.node_id.in_(nodes), SshHostKey.state == "trusted"
                )
            )
        ).scalars():
            trusted[(t.node_id, t.port)] = t
    return [
        ReviewRow(
            k, n, "changed" if (n.id, k.port) in trusted else "new", trusted.get((n.id, k.port))
        )
        for k, n in found
    ]


async def nodes_without_key(
    db: AsyncSession, *, batch: str = "", node_ids: list[int] | None = None
) -> list[Node]:
    """SSH nodes that have no key at all yet (nothing observed): their key has to be READ first."""
    stmt = select(Node).where(Node.origin != "internal")
    if batch:
        stmt = stmt.where(Node.attrs["import_batch"].astext == batch)
    if node_ids is not None:
        stmt = stmt.where(Node.id.in_(node_ids or [0]))
    nodes = list((await db.execute(stmt.order_by(Node.mgmt_ip))).scalars())
    st = await states(db, [n.id for n in nodes])
    return [n for n in nodes if st.get(n.id) == "unregistered"]
