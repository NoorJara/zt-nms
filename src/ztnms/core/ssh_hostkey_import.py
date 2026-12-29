"""Bulk load of SSH host-key fingerprints for the existing fleet (audit #1, ADR-050).

Two shapes, matched to the nodes by management IP:

* a CSV ``ip_gestion,huella_sha256[,puerto[,tipo]]`` (with or without header): the fingerprints an
  inventory or an independent verification gave;
* ``known_hosts`` / ``ssh-keyscan`` lines (``host[,ip] keytype base64``): the fingerprint is
  computed from the key.

What the file is decides what the keys become, and the admin DECLARES it: an inventory or an
independent verification creates ``trusted`` keys; a direct ``ssh-keyscan`` capture only creates
``pending`` ones (the connection itself never vouches for the device). Nothing is applied before
the preview, which lists node, management IP, port and fingerprint of every row.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import ipaddress
import json
from dataclasses import dataclass
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core import ssh_hostkeys as hk
from ztnms.core.models import Node, Site, SshHostKey

MAX_LINES: Final = 20_000
MAX_BYTES: Final = 2_000_000
SOURCES: Final = {
    "inventory": "inventario o verificación independiente (huellas de confianza)",
    "keyscan": "captura directa de ssh-keyscan (pendiente de verificación)",
}
_KEY_TYPES = ("ssh-", "ecdsa-", "sk-")
_COLS = {
    "ip": ("ip_gestion", "ip", "mgmt_ip", "host"),
    "fp": ("huella_sha256", "huella", "fingerprint", "sha256"),
    "port": ("puerto", "port"),
    "type": ("tipo", "key_type", "tipo_clave"),
}


class StaleImport(Exception):  # noqa: N818 - a state of the data, not a failure of the code
    """The verified keys of a node are not what the preview showed: nothing is applied."""


@dataclass(frozen=True, slots=True)
class Entry:
    line: int
    ip: str
    port: int | None
    fingerprint: str
    key_type: str = ""


@dataclass(slots=True)
class Row:
    entry: Entry
    node_id: int | None = None
    node_label: str = ""
    port: int = 22
    status: str = "ok"  # ok | already | replaces | no_node | conflict
    note: str = ""
    replaced: tuple[str, ...] = ()  # the verified fingerprints a "replaces" row would revoke
    known: bool = False  # the node already has this fingerprint in any state (a capture adds none)

    @property
    def applicable(self) -> bool:
        return self.status in ("ok", "replaces")


def fingerprint_of_blob(b64: str) -> str:
    blob = base64.b64decode(b64.encode("ascii"), validate=True)
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def _ip(value: str) -> str:
    return str(ipaddress.ip_address(value.strip().strip("[]")))


def _parse_known_hosts(line: str, no: int) -> Entry:
    parts = line.split()
    if len(parts) < 3 or not parts[1].startswith(_KEY_TYPES):
        raise hk.HostKeyError(f"línea {no}: no tiene el formato «host tipo clave»")
    hostspec = parts[0]
    if hostspec.startswith("|1|"):
        raise hk.HostKeyError(f"línea {no}: known_hosts con nombres cifrados (hash) no se admite")
    port: int | None = None
    ip = ""
    for token in hostspec.split(","):
        token = token.strip()
        if token.startswith("[") and "]:" in token:
            host, _, p = token[1:].partition("]:")
            token, port_text = host, p
        else:
            port_text = ""
        try:
            ip = _ip(token)
        except ValueError:
            continue
        if port_text.isdigit():
            port = int(port_text)
        break
    if not ip:
        raise hk.HostKeyError(f"línea {no}: no hay una IP en «{hostspec[:40]}» (se cruza por IP)")
    try:
        fp = fingerprint_of_blob(parts[2])
    except ValueError:
        raise hk.HostKeyError(f"línea {no}: la clave no es base64 válido") from None
    return Entry(no, ip, port, fp, parts[1])


def _parse_csv(lines: list[tuple[int, str]]) -> tuple[list[Entry], list[str]]:
    sample = lines[0][1]
    delim = max(",;\t", key=sample.count)
    entries: list[Entry] = []
    errors: list[str] = []
    header = [c.strip().lower() for c in sample.split(delim)]
    has_header = any(c in sum(_COLS.values(), ()) for c in header)
    idx = {
        k: next((header.index(n) for n in names if n in header), -1) for k, names in _COLS.items()
    }
    if not has_header:
        idx = {"ip": 0, "fp": 1, "port": 2, "type": 3}
    body = lines[1:] if has_header else lines
    for no, text in body:
        cells = next(csv.reader(io.StringIO(text), delimiter=delim))

        def cell(key: str, cells: list[str] = cells, idx: dict[str, int] = idx) -> str:
            i = idx[key]
            return cells[i].strip() if 0 <= i < len(cells) else ""

        try:
            ip = _ip(cell("ip"))
            fp = hk.normalize_fingerprint(cell("fp"))
            port_text = cell("port")
            if port_text and not (port_text.isdigit() and 1 <= int(port_text) <= 65535):
                raise hk.HostKeyError("puerto inválido")
        except (ValueError, hk.HostKeyError) as exc:
            errors.append(f"línea {no}: {exc}")
            continue
        entries.append(Entry(no, ip, int(port_text) if port_text else None, fp, cell("type")))
    return entries, errors


def parse(text: str) -> tuple[list[Entry], list[str]]:
    """The entries of a file and the lines that could not be read (reported, never guessed)."""
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        raise hk.HostKeyError("El archivo es demasiado grande.")
    lines = [
        (n, t.strip()) for n, t in enumerate(text.splitlines(), start=1) if t.strip()
        and not t.strip().startswith("#")
    ]  # fmt: skip
    if len(lines) > MAX_LINES:
        raise hk.HostKeyError(f"El archivo supera {MAX_LINES} líneas.")
    if not lines:
        raise hk.HostKeyError("El archivo no tiene líneas.")
    if any(len(t.split()) >= 3 and t.split()[1].startswith(_KEY_TYPES) for _n, t in lines[:5]):
        entries, errors = [], []
        for no, t in lines:
            try:
                entries.append(_parse_known_hosts(t, no))
            except hk.HostKeyError as exc:
                errors.append(str(exc))
        return entries, errors
    return _parse_csv(lines)


async def match(db: AsyncSession, entries: list[Entry]) -> list[Row]:
    """Cross each entry with the node of that management IP and say what applying it would do."""
    ips = sorted({e.ip for e in entries})
    nodes: dict[str, Node] = {}
    for i in range(0, len(ips), 1000):
        found = await db.execute(select(Node).where(func.host(Node.mgmt_ip).in_(ips[i : i + 1000])))
        for n in found.scalars():
            nodes[str(n.mgmt_ip)] = n
    sites = {s.id: s for s in (await db.execute(select(Site))).scalars()}
    existing: dict[tuple[int, int], dict[str, str]] = {}
    anystate: set[tuple[int, int, str]] = set()
    ids = [n.id for n in nodes.values()]
    if ids:
        rows = await db.execute(
            select(SshHostKey).where(
                SshHostKey.node_id.in_(ids),
                SshHostKey.scope == "mgmt",
                SshHostKey.state == "trusted",
            )
        )
        for k in rows.scalars():
            existing.setdefault((k.node_id, k.port), {})[k.fingerprint] = k.state
        every = await db.execute(
            select(SshHostKey.node_id, SshHostKey.port, SshHostKey.fingerprint).where(
                SshHostKey.node_id.in_(ids), SshHostKey.scope == "mgmt"
            )
        )
        anystate = {(int(n), int(p), f) for n, p, f in every.all()}
    seen: dict[tuple[str, int], str] = {}
    out: list[Row] = []
    for e in entries:
        node = nodes.get(e.ip)
        if node is None:
            out.append(Row(e, status="no_node", note="ningún nodo tiene esa IP de gestión"))
            continue
        site = sites.get(node.site_id)
        port = e.port or node.cli_port or (site.cli_port if site else None) or 22
        row = Row(e, node.id, node.label, int(port),
                  known=(node.id, int(port), e.fingerprint) in anystate)  # fmt: skip
        if (e.ip, port) in seen and seen[(e.ip, port)] != e.fingerprint:
            row.status, row.note = "conflict", "la misma IP y puerto con otra huella en el archivo"
        else:
            trusted = existing.get((node.id, port), {})
            if e.fingerprint in trusted:
                row.status, row.note = "already", "esa huella ya está verificada"
            elif trusted:
                row.status = "replaces"
                row.replaced = tuple(sorted(trusted))
                row.note = "reemplaza la huella verificada actual (queda revocada)"
        seen.setdefault((e.ip, port), e.fingerprint)
        out.append(row)
    return out


def plan_digest(rows: list[Row], source: str) -> str:
    """What applying these rows would do, as one value. The preview hands it to the confirmation
    form and the confirmation recomputes it: if the nodes or the verified keys changed in between,
    the two differ and nothing is applied (audit A3-03)."""
    plan = [
        [r.entry.line, r.entry.ip, r.entry.fingerprint, r.entry.key_type, r.node_id, r.port,
         r.status, list(r.replaced), r.known]
        for r in rows
    ]  # fmt: skip
    blob = json.dumps([source, plan], separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode()).hexdigest()


async def apply(
    db: AsyncSession, rows: list[Row], *, source: str, user_id: int | None
) -> tuple[dict[str, int], list[int]]:
    """Create the keys: ``trusted`` (source ``import``) for an inventory / independent
    verification, ``pending`` for a direct capture. Returns the counts and the nodes that got a
    trusted key."""
    if source not in SOURCES:
        raise hk.HostKeyError("Indique de dónde vienen las huellas.")
    done = {"trusted": 0, "pending": 0, "skipped": 0}
    touched: set[int] = set()
    # always lock in the same order, so two imports never wait for each other
    for r in sorted(rows, key=lambda x: (x.node_id or 0, x.port, x.entry.line)):
        if not r.applicable or r.node_id is None:
            done["skipped"] += 1
            continue
        node = await db.get(Node, r.node_id)
        if node is None:
            done["skipped"] += 1
            continue
        # the decision the preview showed must still be true once nobody else can change it: the
        # verified keys of this node and port are exactly the ones the row would revoke (A3-03)
        await hk.lock_identity(db, node.id, "mgmt", r.port)
        now = {
            str(f)
            for (f,) in (
                await db.execute(
                    select(SshHostKey.fingerprint).where(
                        SshHostKey.node_id == node.id, SshHostKey.scope == "mgmt",
                        SshHostKey.port == r.port, SshHostKey.state == "trusted",
                    )
                )
            ).all()
        }  # fmt: skip
        if now != set(r.replaced):
            raise StaleImport(f"{r.entry.ip}:{r.port}")
        if source == "inventory":
            await hk.trust(
                db, node, r.port, r.entry.fingerprint, user_id=user_id, source="import",
                key_type=r.entry.key_type, note="declarada verificada en una importación",
            )  # fmt: skip
            done["trusted"] += 1
            touched.add(node.id)
        else:
            exists = (
                await db.execute(
                    select(SshHostKey.id).where(
                        SshHostKey.node_id == node.id, SshHostKey.scope == "mgmt",
                        SshHostKey.port == r.port,
                        SshHostKey.fingerprint == r.entry.fingerprint,
                    )
                )
            ).first()  # fmt: skip
            if exists is None:
                db.add(
                    SshHostKey(
                        node_id=node.id,
                        port=r.port,
                        key_type=r.entry.key_type,
                        fingerprint=r.entry.fingerprint,
                        state="pending",
                        source="observed",
                        note="captura directa de ssh-keyscan",
                    )
                )
                done["pending"] += 1
    await db.flush()
    done["nodes"] = len(touched)
    return done, sorted(touched)
