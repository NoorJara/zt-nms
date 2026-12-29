# ruff: noqa: E501
"""Pages of the ``cli`` module: CLI credentials and defaults (admin), per-node access and the
read-only web console (E5)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from time import time
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError

from ztnms.core import auth, bulk_lock, ssh_hostkey_import, ssh_hostkeys
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core.cli_spec import CliRefusedError, CliSpec
from ztnms.core.crypto import CryptoError, SecretBox
from ztnms.core.models import (
    CliCredential,
    CliCredentialLink,
    ConsoleServer,
    Node,
    Site,
    SnmpCredential,
    SshHostKey,
)
from ztnms.core.roles import UserRole
from ztnms.modules.cli import access, consent, hostkey_alerts, reach, service
from ztnms.web.app import render
from ztnms.web.audit import actor, audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Admin = Annotated[auth.SessionInfo, Depends(require_permission("cli.manage"))]
Operator = Annotated[auth.SessionInfo, Depends(require_permission("cli.run"))]

pages = APIRouter()


def _int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise HTTPException(400, "Se esperaba un número en el formulario.") from None


SLOTS = (1, 2, 3)


def _chain_ids(form: dict[str, str]) -> list[int | None]:
    """cred_1..cred_3: the ordered credential sets chosen in a form (first = preferred)."""
    return [_int(form.get(f"cred_{i}")) for i in SLOTS]


async def _form(request: Request) -> dict[str, str]:
    return {k: v for k, v in (await request.form()).items() if isinstance(v, str)}


async def _credentials_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    creds = list((await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars())
    usage = {c.id: await access.credential_usage(db, c.id) for c in creds}
    return render(
        request,
        "cli/credentials.html",
        info,
        credentials=creds,
        usage=usage,
        defaults=await access.read_defaults(db),
        status_code=status_code,
        **ctx,
    )


@pages.get("/")
async def picker(request: Request, db: DB, info: Operator, q: str = "") -> Response:
    """The CLI tab: pick a node to open its read-only console."""
    stmt = (
        select(Node, Site.name)
        .join(Site, Site.id == Node.site_id)
        .where(Node.origin != "internal")
        .order_by(Site.name, Node.sys_name)
    )
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Node.sys_name.ilike(like), func.text(Node.mgmt_ip).like(like), Site.name.ilike(like)
            )
        )
    rows = (await db.execute(stmt.limit(200))).all()
    can_manage = UserRole(info.user.role).at_least(get_state(request).permissions["cli.manage"])
    states = await reach.states(db, [n for n, _site in rows])
    return render(
        request, "cli/index.html", info, rows=rows, q=q, can_manage=can_manage, states=states
    )


@pages.get("/credentials")
async def credentials(request: Request, db: DB, info: Admin) -> Response:
    return await _credentials_page(request, db, info)


async def _consoles_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    servers = list((await db.execute(select(ConsoleServer).order_by(ConsoleServer.name))).scalars())
    creds = list((await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars())
    lines = {s.id: await console_inv.lines_of(db, s.id) for s in servers}
    return render(
        request, "cli/consoles.html", info, servers=servers, credentials=creds, lines=lines,
        conflicts=await console_inv.conflicts(db), reviews=await _line_reviews(db),
        status_code=status_code, **ctx,
    )  # fmt: skip


def _review_mark(node: Node, host: str) -> dict[str, Any]:
    """What an administrator approves: this name, on this line, with this sysName."""
    return {
        "expected": node.console_reference[0],
        "sys_name": node.discovered_name,
        "line": f"{host.lower()}:{node.console_port}",
    }


async def _line_reviews(db: Any) -> list[dict[str, Any]]:
    """Every assigned line with where its expected name comes from and whether it was reviewed."""
    hosts = {s.id: s.host for s in (await db.execute(select(ConsoleServer))).scalars()}
    stmt = select(Node).where(Node.console_server_id.is_not(None)).order_by(Node.id)
    out = []
    for node in (await db.execute(stmt)).scalars():
        name, source, usable = node.console_reference
        mark = (node.attrs or {}).get("console_review") or {}
        wanted = _review_mark(node, hosts[node.console_server_id])
        if name is None or not usable:
            state = "pending"  # cannot be verified at all
        elif node.console_expected_name:
            state = "exact"
        elif {k: mark.get(k) for k in wanted} == wanted:
            state = "reviewed"
        elif node.discovered_name == name:
            state = "same"
        else:
            state = "review"
        out.append(
            {"node": node, "name": name, "source": source, "usable": usable, "state": state,
             "mark": mark, "line": wanted["line"]}
        )  # fmt: skip
    order = {"review": 0, "pending": 1, "reviewed": 2, "exact": 3, "same": 4}
    return sorted(out, key=lambda r: order[r["state"]])


@pages.post("/consoles/reviewed", dependencies=[CSRF])
async def console_reviewed(request: Request, db: DB, info: Admin) -> Response:
    """An administrator looked at a discrepancy and accepts the expected name. It only records the
    review: no name and no assignment changes."""
    form = await _form(request)
    try:
        node_id = console_inv.parse_id(form.get("node_id"))
    except console_inv.ConsoleError as exc:
        return await _consoles_page(request, db, info, error=str(exc), status_code=400)
    node = await db.get(Node, node_id, with_for_update=True) if node_id else None
    server = (
        await db.get(ConsoleServer, node.console_server_id)
        if node is not None and node.console_server_id
        else None
    )
    if node is None or server is None:
        raise HTTPException(404, "Línea no encontrada.")
    name, _source, usable = node.console_reference
    shown = (form.get("expected", ""), form.get("line", ""))
    if not usable or shown != (name, f"{server.host.lower()}:{node.console_port}"):
        return await _consoles_page(
            request, db, info, status_code=409,
            error="La línea o el nombre esperado cambiaron: revise la lista de nuevo.",
        )  # fmt: skip
    mark = {
        **_review_mark(node, server.host),
        "by": info.user.username,
        "at": datetime.now(UTC).isoformat(),
    }
    node.attrs = {**(node.attrs or {}), "console_review": mark}
    await audit_action(
        request, db, "node.console_review", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: equipo esperado revisado", after=mark,
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/cli/consoles?saved=1#console-names", status_code=303)


@pages.get("/consoles")
async def consoles(request: Request, db: DB, info: Admin) -> Response:
    return await _consoles_page(request, db, info)


@pages.post("/consoles", dependencies=[CSRF])
async def console_save(request: Request, db: DB, info: Admin) -> Response:
    form = await _form(request)
    try:
        server_id = console_inv.parse_id(form.get("id"))
        server = await db.get(ConsoleServer, server_id) if server_id else None
        async with db.begin_nested():
            saved = await console_inv.save_server(
                db, server=server, name=form.get("name", ""), host=form.get("host", ""),
                method=form.get("method", ""),
                credential_id=console_inv.parse_id(form.get("credential_id")),
                note=form.get("note", ""),
            )  # fmt: skip
    except console_inv.ConsoleError as exc:
        return await _consoles_page(request, db, info, error=str(exc), form=form, status_code=400)
    await audit_action(
        request, db, "console_server.save", object_type="console_server", object_id=saved.id,
        summary=f"Servidor de consolas {saved.name} ({saved.method}) guardado",
        after={"host": saved.host, "method": saved.method},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/cli/consoles?saved=1", status_code=303)


@pages.post("/consoles/{server_id}/delete", dependencies=[CSRF])
async def console_delete(request: Request, db: DB, info: Admin, server_id: int) -> Response:
    server = await db.get(ConsoleServer, server_id)
    if server is None:
        raise HTTPException(404, "Servidor de consolas no encontrado.")
    name = server.name
    try:
        async with db.begin_nested():
            await console_inv.delete_server(db, server)
    except console_inv.ConsoleError as exc:
        return await _consoles_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request, db, "console_server.delete", object_type="console_server", object_id=server_id,
        summary=f"Servidor de consolas {name} borrado",
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/cli/consoles?saved=1", status_code=303)


@pages.get("/credentials/new")
async def credential_new(request: Request, info: Admin) -> Response:
    return render(request, "cli/_credential_form.html", info, dialog=True)


@pages.get("/credentials/{cred_id}")
async def credential_edit(request: Request, db: DB, info: Admin, cred_id: int) -> Response:
    cred = await db.get(CliCredential, cred_id)
    if cred is None:
        raise HTTPException(404, "Credencial no encontrada.")
    return await _credentials_page(request, db, info, editing=cred)


@pages.post("/credentials", dependencies=[CSRF])
async def credential_save(request: Request, db: DB, info: Admin) -> Response:
    form = await _form(request)
    dialog = request.query_params.get("dialog") == "1"
    cred_id = _int(form.get("id"))
    if dialog and cred_id is not None:
        raise HTTPException(400, "El diálogo solo permite crear credenciales.")
    existing = await db.get(CliCredential, cred_id) if cred_id else None
    if cred_id and existing is None:
        raise HTTPException(404, "Credencial no encontrada.")
    try:
        async with db.begin_nested():
            cred = await access.save_credential(
                db,
                SecretBox(get_state(request).settings.secret_key),
                credential=existing,
                name=form.get("name", ""),
                username=form.get("username", ""),
                password=form.get("password", ""),
                enable=form.get("enable", ""),
            )
    except access.CliCredentialError as exc:
        if dialog:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return await _credentials_page(
            request, db, info, error=str(exc), editing=existing, status_code=400
        )
    await audit_action(
        request,
        db,
        "cli_credential.create" if existing is None else "cli_credential.update",
        object_type="cli_credential",
        object_id=cred.id,
        summary=f"Credencial CLI {cred.name} guardada",
        after={
            "name": cred.name,
            "username": cred.username,
            "secret_changed": bool(form.get("password") or form.get("enable")),
        },
    )
    await db.commit()
    if dialog:
        return JSONResponse({"id": cred.id, "label": cred.name}, status_code=201)
    return RedirectResponse("/m/cli/credentials?saved=1", status_code=303)


@pages.post("/credentials/{cred_id}/delete", dependencies=[CSRF])
async def credential_delete(request: Request, db: DB, info: Admin, cred_id: int) -> Response:
    cred = await db.get(CliCredential, cred_id)
    if cred is None:
        raise HTTPException(404, "Credencial no encontrada.")
    name = cred.name
    try:
        async with db.begin_nested():
            await access.delete_credential(db, cred)
    except access.CliCredentialError as exc:
        return await _credentials_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "cli_credential.delete",
        object_type="cli_credential",
        object_id=cred_id,
        summary=f"Credencial CLI {name} borrada",
    )
    await db.commit()
    return RedirectResponse("/m/cli/credentials?saved=1", status_code=303)


@pages.post("/defaults", dependencies=[CSRF])
async def defaults_save(request: Request, db: DB, info: Admin) -> Response:
    form = await _form(request)
    try:
        async with db.begin_nested():
            await access.set_defaults(
                db,
                user_id=info.user.id,
                method=form.get("method") or None,
                credential_ids=_chain_ids(form),
                port_ssh=_int(form.get("port_ssh")),
                port_telnet=_int(form.get("port_telnet")),
            )
    except (access.CliCredentialError, ValueError) as exc:
        return await _credentials_page(request, db, info, error=str(exc), status_code=400)
    await audit_action(
        request,
        db,
        "cli_defaults.update",
        summary="Valores CLI por defecto actualizados",
        after={
            k: form.get(k)
            for k in ("method", "cred_1", "cred_2", "cred_3", "port_ssh", "port_telnet")
        },
    )
    await db.commit()
    return RedirectResponse("/m/cli/credentials?saved=1", status_code=303)


def _spec(node: Node) -> CliSpec | None:
    from ztnms.modules.discovery.service import catalog

    profile = catalog().get(node.profile_id or "")
    return profile.cli if profile else None


MAX_SHOWN = 200_000


@pages.post("/nodes/{node_id}/run", dependencies=[CSRF])
async def node_run(request: Request, db: DB, info: Operator, node_id: int) -> Response:
    """Run ONE allowed command key (never free text; ADR-029) and show its output as a terminal."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    key = form.get("key", "")
    spec = _spec(node)
    declared = spec.allowed[key].params if spec is not None and key in spec.allowed else {}
    # only the parameters the chosen command declares; an empty value counts as missing
    params = {k[2:]: v for k, v in form.items() if k.startswith("p_") and k[2:] in declared and v}
    result: dict[str, Any] = {"key": key}
    status = 200
    if spec is None:
        result["error"] = "El perfil de este equipo no define comandos CLI."
        status = 400
    else:
        try:
            # the service checks the key against the list AND «console» before any connection
            results = await service.run_commands(
                db,
                get_state(request).settings,
                node,
                spec,
                [key],
                use="console",
                params={key: params},
                actor=actor(request),
            )
            await db.commit()
            r = results[0]
            result.update(command=r.command, ok=r.ok, seconds=round(r.seconds, 1))
            if r.ok:
                text = r.output
                result["output"] = text[:MAX_SHOWN]
                result["truncated"] = len(text) > MAX_SHOWN
            else:
                result["error"] = r.error
                result["kind"] = r.kind
                status = 502
        except access.CliNotConfiguredError as exc:
            result["error"] = str(exc)
            status = 400
        except CliRefusedError as exc:
            result["error"] = f"Rechazado: {exc}"
            status = 400
    result["node"] = node.label
    result["node_id"] = node.id
    return render(request, "cli/_result.html", info, result=result, status_code=status)


# --- per-node access ----------------------------------------------------------------------------


async def node_page(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    node: Node,
    *,
    status_code: int = 200,
    **ctx: Any,
) -> Response:
    site = await db.get(Site, node.site_id)
    creds = list((await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars())
    state = get_state(request)
    try:
        accs = await access.resolve_accesses(db, SecretBox(state.settings.secret_key), node)
        effective: dict[str, Any] | None = {
            "method": accs[0].method,
            "port": accs[0].port,
            "source": accs[0].source,
            "sets": [{"name": a.credential_name, "username": a.username} for a in accs],
        }
        problem = None
    except access.CliNotConfiguredError as exc:
        effective, problem = None, str(exc)
    can_edit = UserRole(info.user.role).at_least(state.permissions["core.inventory.edit"])
    spec = _spec(node)
    menu = []
    # an SSH connection is judged by the keys of its own port, not of the whole node
    by_port = await reach.key_states(db, [node.id])
    shown_keys = await ssh_hostkeys.node_keys(db, node.id)
    # a key waiting next to a trusted one of the SAME destination (management or console line)
    changed_ports = sorted(
        {
            f"{k.scope}:{k.port}"
            for k in shown_keys
            if k.state == "pending"
            and any(
                t.state == "trusted" and (t.scope, t.port) == (k.scope, k.port) for t in shown_keys
            )
        }
    )
    hk_state = (await ssh_hostkeys.states(db, [node.id])).get(node.id)
    if effective is not None and effective["method"] == "ssh":
        hk_state = reach.port_state(by_port.get((node.id, effective["port"]), set()))
    if spec is not None:
        interfaces = sorted(await service.interface_names(db, node.id))
        menu = [
            {"key": k, "command": i.command, "why": i.why, "params": i.params}
            for k, i in spec.allowed.items()
            if "console" in i.resolved_uses
        ]
        ctx.setdefault("interfaces", interfaces)
    return render(
        request,
        "cli/node.html",
        info,
        node=node,
        site=site,
        credentials=creds,
        chain_ids=await pool.chain(db, "node", node.id),
        reach=(await reach.states(db, [node]))[node.id],
        effective=effective,
        problem=problem,
        can_edit=can_edit,
        menu=menu,
        has_spec=spec is not None,
        console_servers=list(
            (await db.execute(select(ConsoleServer).order_by(ConsoleServer.name))).scalars()
        ),
        hostkeys=shown_keys,
        hk_state=hk_state,
        changed_ports=changed_ports,
        consents=await consent.of_node(db, node),
        is_admin=UserRole(info.user.role).at_least(state.permissions["cli.manage"]),
        status_code=status_code,
        **ctx,
    )


# --- SSH identity: trust on first use (ADR-070, replaces the typed fingerprint of ADR-050) ------


def _hk_back(node_id: int, **query: str) -> str:
    from urllib.parse import urlencode

    return (
        f"/m/cli/nodes/{node_id}?{urlencode(query)}#identidad"
        if query
        else f"/m/cli/nodes/{node_id}"
    )


async def _ssh_access(request: Request, db: Any, node: Node) -> Any:
    """The SSH access of a node (method and port), or a message why it has none."""
    try:
        acc = (
            await access.resolve_accesses(
                db, SecretBox(get_state(request).settings.secret_key), node
            )
        )[0]
    except access.CliNotConfiguredError as exc:
        raise ValueError(str(exc)[:200]) from None
    if acc.method != "ssh":
        raise ValueError("Este nodo no usa SSH.")
    return acc


async def _read_keys(targets: list[tuple[Node, int]]) -> dict[int, Any]:
    """Read the SSH key each device presents WITHOUT authenticating (what ``ssh-keyscan`` does),
    a few at a time. ``None`` where the device did not answer."""
    import asyncio

    import asyncssh

    gate = asyncio.Semaphore(8)

    async def one(node: Node, port: int) -> tuple[int, Any]:
        async with gate:
            try:
                return node.id, await asyncssh.get_server_host_key(
                    str(node.mgmt_ip), port, config=None
                )
            except (asyncssh.Error, OSError, TimeoutError):
                return node.id, None

    return dict(await asyncio.gather(*(one(n, p) for n, p in targets)))


async def _record_key(db: Any, node: Node, port: int, key: Any) -> tuple[str, str]:
    """Store what a device presented as PENDING (the person decides) and tell what it is:
    (verdict ``trusted`` | ``unknown`` | ``changed``, fingerprint)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    check = await ssh_hostkeys.load_check(db, node)
    fp = key.get_fingerprint("sha256")
    verdict = check.decide(port, fp)
    if verdict != "trusted":
        ev = ssh_hostkeys.HostKeyEvent(
            verdict, str(node.mgmt_ip), port, key.algorithm.decode(), fp,
            key.export_public_key("openssh").decode().strip(),
        )  # fmt: skip
        assert db.bind is not None  # noqa: S101
        await ssh_hostkeys.persist(
            async_sessionmaker(db.bind, expire_on_commit=False), node.id, [ev]
        )
    return verdict, fp


@pages.post("/nodes/{node_id}/hostkeys/observe", dependencies=[CSRF])
async def hostkey_observe(request: Request, db: DB, info: Admin, node_id: int) -> Response:
    """Read the device's SSH key without authenticating and show it for the person to decide."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    try:
        acc = await _ssh_access(request, db, node)
    except ValueError as exc:
        return RedirectResponse(_hk_back(node_id, hk_error=str(exc)), status_code=303)
    key = (await _read_keys([(node, acc.port)]))[node.id]
    if key is None:
        return RedirectResponse(
            _hk_back(node_id, hk_error="No se pudo leer la clave del equipo."), status_code=303
        )
    verdict, fp = await _record_key(db, node, acc.port, key)
    await audit_action(
        request, db, "node.ssh_key_observe", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: clave SSH leída ({verdict}), a la espera de que se decida",
        after={"fingerprint": fp, "port": acc.port, "verdict": verdict},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_hk_back(node_id, hk_observed="1"), status_code=303)


async def _accepted(request: Request, db: Any, node: Node, row: SshHostKey) -> int:
    """After a key was trusted: its alert closes and the LLDP that waited for the identity retries."""
    host = str(node.mgmt_ip)
    server = await db.get(ConsoleServer, node.console_server_id) if node.console_server_id else None
    if server is not None and row.scope == "console":
        host = server.host  # the key of a SAFE line is the console server's, seen on that port
    await hostkey_alerts.close_alert(db, node.id, host, row.port, "admin")
    return await ssh_hostkeys.retry_identity_pending(
        db, get_state(request).modules.pipeline_stages, [node.id]
    )


@pages.post("/nodes/{node_id}/hostkeys/{key_id}/approve", dependencies=[CSRF])
async def hostkey_approve(
    request: Request, db: DB, info: Admin, node_id: int, key_id: int
) -> Response:
    """«Confiar y continuar» for ONE key: the person accepts the fingerprint the screen showed, and the
    authentication is bound to it from then on (who and when are kept). A CHANGED key is accepted
    here too, after reviewing it; never in bulk."""
    node = await db.get(Node, node_id)
    row = await db.get(SshHostKey, key_id)
    if node is None or row is None or row.node_id != node_id:
        raise HTTPException(404, "Clave no encontrada.")
    form = await _form(request)
    before = [
        k.fingerprint for k in await ssh_hostkeys.node_keys(db, node_id) if k.state == "trusted"
    ]
    try:
        await ssh_hostkeys.approve(db, key_id, form.get("fingerprint", ""), info.user.id)
    except ssh_hostkeys.HostKeyError as exc:
        return RedirectResponse(_hk_back(node_id, hk_error=str(exc)[:300]), status_code=303)
    retried = await _accepted(request, db, node, row)
    await audit_action(
        request, db, "node.ssh_key_approve", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: clave SSH aceptada ({row.note})",
        before={"trusted": before},
        after={"fingerprint": row.fingerprint, "port": row.port, "source": "accepted",
               "accepted_by": info.user.username, "lldp_retried": retried},
    )  # fmt: skip
    await db.commit()
    if form.get("back") == "review":
        return RedirectResponse("/m/cli/hostkeys?accepted=1", status_code=303)
    return RedirectResponse(_hk_back(node_id, hk_approved="1"), status_code=303)


def _ids(raw: list[Any]) -> list[int]:
    return [int(x) for x in raw if str(x).isdigit()]


@pages.post("/hostkeys/observe", dependencies=[CSRF])
async def hostkeys_observe_many(request: Request, db: DB, info: Admin) -> Response:
    """Read the keys of the SSH nodes that have none yet (all of a batch, or the chosen ones): they
    appear in the review screen, where a person accepts or cancels them."""
    from urllib.parse import quote

    raw = await request.form()
    batch = str(raw.get("batch", ""))
    chosen = _ids(raw.getlist("node_ids"))
    nodes = await ssh_hostkeys.nodes_without_key(db, batch=batch, node_ids=chosen or None)
    plan: list[tuple[Node, int]] = []
    skipped = 0
    for n in nodes:
        try:
            plan.append((n, (await _ssh_access(request, db, n)).port))
        except ValueError:
            skipped += 1
    keys = await _read_keys(plan)
    read = failed = 0
    for n, port in plan:
        key = keys.get(n.id)
        if key is None:
            failed += 1
            continue
        await _record_key(db, n, port, key)
        read += 1
    await audit_action(
        request, db, "ssh_hostkey.observe", object_type="settings",
        summary=f"Claves SSH leídas: {read} nodos, {failed} sin respuesta, {skipped} sin acceso SSH",
        after={"read": read, "failed": failed, "skipped": skipped, "batch": batch},
    )  # fmt: skip
    await db.commit()
    back = f"/m/cli/hostkeys?batch={quote(batch)}&" if batch else "/m/cli/hostkeys?"
    return RedirectResponse(f"{back}read={read}&failed={failed}", status_code=303)


@pages.post("/hostkeys/accept", dependencies=[CSRF])
async def hostkeys_accept_many(request: Request, db: DB, info: Admin) -> Response:
    """«Confiar y continuar» for several devices at once. Each selected key is accepted with the
    fingerprint that was on the screen; a key that CHANGED is never accepted in bulk."""
    from urllib.parse import quote

    raw = await request.form()
    batch = str(raw.get("batch", ""))
    picks = {int(k[4:]): str(v) for k, v in raw.items() if k.startswith("key_") and k[4:].isdigit()}
    accepted: list[int] = []
    problems = changed = retried = 0
    for key_id, shown in picks.items():
        row = await db.get(SshHostKey, key_id)
        node = await db.get(Node, row.node_id) if row is not None else None
        if row is None or node is None:
            problems += 1
            continue
        prior = (
            await db.execute(
                select(SshHostKey.id).where(
                    SshHostKey.node_id == row.node_id, SshHostKey.port == row.port,
                    SshHostKey.state == "trusted",
                )
            )
        ).first()  # fmt: skip
        if prior is not None:
            changed += 1  # a changed key is reviewed one by one
            continue
        try:
            await ssh_hostkeys.approve(db, key_id, shown, info.user.id)
        except ssh_hostkeys.HostKeyError:
            problems += 1
            continue
        retried += await _accepted(request, db, node, row)
        accepted.append(node.id)
    await audit_action(
        request, db, "ssh_hostkey.accept", object_type="settings",
        summary=f"Claves SSH aceptadas en lote: {len(accepted)} nodos, {changed} con clave cambiada sin aceptar, {problems} con problemas",
        after={"accepted_nodes": accepted[:200], "accepted": len(accepted), "changed_skipped": changed,
               "problems": problems, "lldp_retried": retried, "accepted_by": info.user.username,
               "batch": batch},
    )  # fmt: skip
    await db.commit()
    back = f"/m/cli/hostkeys?batch={quote(batch)}&" if batch else "/m/cli/hostkeys?"
    return RedirectResponse(
        f"{back}accepted={len(accepted)}&problems={problems}&changed={changed}", status_code=303
    )


async def _import_text(request: Request) -> tuple[str, dict[str, str]]:
    """The pasted text or the uploaded file of the import form, and the other fields."""
    raw = await request.form()
    form = {k: v for k, v in raw.items() if isinstance(v, str)}
    upload = raw.get("file")
    text = form.get("text", "")
    if upload is not None and not isinstance(upload, str) and upload.filename:
        text = (await upload.read(ssh_hostkey_import.MAX_BYTES + 1)).decode("utf-8", "replace")
    return text, form


@pages.get("/hostkeys/import")
async def hostkeys_import_form(request: Request, db: DB, info: Admin) -> Response:
    return render(request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
                  preview=None, text="", source="")  # fmt: skip


@pages.post("/hostkeys/import/preview", dependencies=[CSRF])
async def hostkeys_import_preview(request: Request, db: DB, info: Admin) -> Response:
    text, form = await _import_text(request)
    source = form.get("source", "")
    try:
        entries, errors = ssh_hostkey_import.parse(text)
        rows = await ssh_hostkey_import.match(db, entries)
    except ssh_hostkeys.HostKeyError as exc:
        return render(request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
                      preview=None, text=text[:20000], source=source, error=str(exc),
                      status_code=400)  # fmt: skip
    return render(
        request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
        preview=rows, errors=errors, text=text, source=source,
        applicable=sum(1 for r in rows if r.applicable),
        digest=ssh_hostkey_import.plan_digest(rows, source),
    )  # fmt: skip


async def _stale_import(
    request: Request, db: DB, info: Admin, text: str, source: str, errors: list[str]
) -> Response:
    """What the preview showed is not what would be applied now: show the new plan, apply nothing."""
    entries, errors = ssh_hostkey_import.parse(text)
    rows = await ssh_hostkey_import.match(db, entries)
    return render(
        request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
        preview=rows, errors=errors, text=text, source=source,
        applicable=sum(1 for r in rows if r.applicable),
        digest=ssh_hostkey_import.plan_digest(rows, source), status_code=409,
        error="Las claves o los equipos cambiaron desde la vista previa: revise de nuevo "
              "lo que se va a aplicar y confirme.",
    )  # fmt: skip


@pages.post("/hostkeys/import/confirm", dependencies=[CSRF])
async def hostkeys_import_confirm(request: Request, db: DB, info: Admin) -> Response:
    import hashlib
    import hmac

    text, form = await _import_text(request)
    source = form.get("source", "")
    if source == "inventory" and not form.get("declare"):
        return render(
            request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
            preview=None, text=text, source=source, status_code=400,
            error="Marque la declaración: sin ella no se crean huellas verificadas.",
        )  # fmt: skip
    try:
        entries, errors = ssh_hostkey_import.parse(text)
        rows = await ssh_hostkey_import.match(db, entries)
        digest = ssh_hostkey_import.plan_digest(rows, source)
        if not hmac.compare_digest(form.get("digest", "").encode(), digest.encode()):
            return await _stale_import(request, db, info, text, source, errors)
        try:
            done, nodes = await ssh_hostkey_import.apply(
                db, rows, source=source, user_id=info.user.id
            )
        except ssh_hostkey_import.StaleImport:  # changed after the check: nothing stays applied
            await db.rollback()
            return await _stale_import(request, db, info, text, source, errors)
    except ssh_hostkeys.HostKeyError as exc:
        return render(request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
                      preview=None, text=text[:20000], source=source, error=str(exc),
                      status_code=400)  # fmt: skip
    for nid in nodes:
        n = await db.get(Node, nid)
        if n is not None:
            for port in {r.port for r in rows if r.node_id == nid}:
                await hostkey_alerts.close_alert(db, nid, str(n.mgmt_ip), port, "admin")
    retried = await ssh_hostkeys.retry_identity_pending(
        db, get_state(request).modules.pipeline_stages, nodes
    )
    await audit_action(
        request, db, "ssh_hostkey.import", object_type="settings",
        summary=f"Importación de huellas SSH ({source}): {done['trusted']} verificadas, "
                f"{done['pending']} pendientes",
        after={"source": source, "declared_verified": source == "inventory", **done,
               "plan_digest": digest,
               "replaced": sorted({f for r in rows if r.applicable for f in r.replaced}),
               "lldp_retried": retried, "sha256": hashlib.sha256(text.encode()).hexdigest()},
    )  # fmt: skip
    await db.commit()
    return render(request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
                  preview=None, text="", source="", done=done, retried=retried)  # fmt: skip


@pages.get("/hostkeys")
async def hostkeys_page(request: Request, db: DB, info: Admin) -> Response:
    """The review screen: new keys to accept (one or many), changed keys to review, nodes whose key
    has not been read yet. ``?batch=`` limits it to the nodes of an import."""
    q = request.query_params
    batch = q.get("batch", "")
    ids = _ids(q.get("ids", "").split(",")) or None  # the nodes just given their access
    rows = await ssh_hostkeys.review_rows(db, batch=batch, node_ids=ids)
    to_consent = await consent.pending(db, await _scope_nodes(db, batch, ids))
    return render(
        request, "cli/hostkeys.html", info,
        summary=await ssh_hostkeys.summary(db),
        new=[r for r in rows if r.kind == "new"],
        changed=[r for r in rows if r.kind == "changed"],
        unread=await ssh_hostkeys.nodes_without_key(db, batch=batch, node_ids=ids),
        batch=batch,
        ids=",".join(map(str, ids or [])),
        to_consent=to_consent[:CONSENT_PAGE],
        to_consent_total=len(to_consent),
        saved=q.get("saved", ""),
        error=q.get("error", ""),
        flash={k: q.get(k, "") for k in ("accepted", "problems", "changed", "read", "failed")},
        authorized=q.get("authorized", ""),
        stale=q.get("stale", ""),
    )  # fmt: skip


async def _apply_consent(
    request: Request, db: Any, info: auth.SessionInfo, node: Node, kind: str, token: str
) -> bool:
    """Grant what the admin saw (``token``); False when anything it covers changed since."""
    seen = await consent.revision(db, node.id, kind)  # before reading the configuration
    binding = await consent.current_binding(db, node, kind)
    if binding is None or token != consent.token(binding, seen):
        return False
    if not await consent.grant(
        db, node.id, kind, binding, info.user.id, info.user.username, seen=seen
    ):
        return False
    await audit_action(
        request, db, "cli.consent_grant", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: autorizado enviar la credencial ({kind})",
        after={"kind": kind, **binding},
    )  # fmt: skip
    return True


@pages.post("/nodes/{node_id}/consent", dependencies=[CSRF])
async def node_consent(request: Request, db: DB, info: Admin, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    kind = form.get("kind", "")
    if kind not in (consent.TELNET, consent.SAFE):
        raise HTTPException(400, "Autorización desconocida.")
    if form.get("action") == "revoke":
        if await consent.revoke(db, node.id, kind):
            await audit_action(
                request, db, "cli.consent_revoke", object_type="node", object_id=node.id,
                summary=f"Nodo {node.mgmt_ip}: autorización retirada ({kind})",
                after={"kind": kind},
            )  # fmt: skip
    elif not await _apply_consent(request, db, info, node, kind, form.get("token", "")):
        error = "La configuración cambió desde que abrió la pantalla: revísela y confirme otra vez."
        return await node_page(request, db, info, node, error=error, status_code=409)
    else:
        await db.commit()  # the authorization stands before anything else is touched
        await ssh_hostkeys.retry_identity_pending(
            db, get_state(request).modules.pipeline_stages, [node.id]
        )
    await db.commit()
    anchor = "consola" if kind == consent.SAFE else "autorizacion"
    shown = "?consola=1" if kind == consent.SAFE else "?autorizado=1"
    return RedirectResponse(f"/m/cli/nodes/{node.id}{shown}#{anchor}", status_code=303)


CONSENT_PAGE = 500  # rows shown (and accepted) at once; the page says how many there are in all


async def _scope_nodes(db: Any, batch: str, ids: list[int] | None) -> list[int] | None:
    """The nodes the review screen is limited to (None: all of them)."""
    if not batch and ids is None:
        return None
    stmt = select(Node.id)
    if batch:
        stmt = stmt.where(Node.attrs["import_batch"].astext == batch)
    if ids is not None:
        stmt = stmt.where(Node.id.in_(ids or [0]))
    return [int(i) for i in (await db.execute(stmt)).scalars()]


@pages.post("/consents", dependencies=[CSRF])
async def consents_apply(request: Request, db: DB, info: Admin) -> Response:
    """Authorize the chosen rows of the list; each one only if it is still as it was shown, and
    only nodes of the import or selection the list was limited to."""
    data = await request.form()
    chosen = [v for v in data.getlist("item") if isinstance(v, str)]
    if len(chosen) > CONSENT_PAGE:
        raise HTTPException(400, f"Máximo {CONSENT_PAGE} autorizaciones por envío.")
    batch = str(data.get("batch") or "")
    ids = _ids(str(data.get("ids") or "").split(",")) or None
    scope = await _scope_nodes(db, batch, ids)
    parsed = [value.split(":") for value in chosen]
    for parts in parsed:
        if (
            len(parts) != 3
            or not parts[0].isdecimal()
            or parts[1] not in (consent.TELNET, consent.SAFE)
            or (scope is not None and int(parts[0]) not in scope)
        ):
            raise HTTPException(400, "Selección inválida.")
    done: list[int] = []
    stale = 0
    for node_text, kind, token in sorted(parsed, key=lambda p: (int(p[0]), p[1])):
        # one transaction per row: never holding one node's authorization while waiting for
        # another's, which a change of the defaults could be holding the other way round
        node = await db.get(Node, int(node_text), populate_existing=True)
        if node is None or not await _apply_consent(request, db, info, node, kind, token):
            stale += 1
        else:
            done.append(node.id)
        await db.commit()
    await ssh_hostkeys.retry_identity_pending(db, get_state(request).modules.pipeline_stages, done)
    await db.commit()
    query = urlencode(
        {
            "authorized": len(done),
            "stale": stale,
            "batch": batch,
            "ids": ",".join(map(str, ids or [])),
        }
    )
    return RedirectResponse(f"/m/cli/hostkeys?{query}#autorizaciones", status_code=303)


@pages.get("/nodes/{node_id}")
async def node_access(request: Request, db: DB, info: Operator, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return await node_page(request, db, info, node)


@pages.post("/nodes/{node_id}/access", dependencies=[CSRF])
async def node_access_save(request: Request, db: DB, info: Operator, node_id: int) -> Response:
    state = get_state(request)
    if not UserRole(info.user.role).at_least(state.permissions["core.inventory.edit"]):
        raise HTTPException(403, "Sin permiso para editar el inventario.")
    node = await db.get(Node, node_id, with_for_update={"key_share": True})
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    method = form.get("cli_method") or None
    port = _int(form.get("cli_port"))
    if method not in (None, "ssh", "telnet", "none"):
        return await node_page(request, db, info, node, error="Método inválido.", status_code=400)
    if port is not None and not 1 <= port <= 65535:
        return await node_page(request, db, info, node, error="Puerto inválido.", status_code=400)
    before = {
        "cli_method": node.cli_method,
        "cli_port": node.cli_port,
        "credential_sets": await pool.chain(db, "node", node.id),
    }
    try:
        sets = await pool.set_chain(db, "node", node.id, _chain_ids(form))
    except pool.CliCredentialsError as exc:
        return await node_page(request, db, info, node, error=str(exc), status_code=400)
    node.cli_method, node.cli_port = method, port
    after = {"cli_method": method, "cli_port": port, "credential_sets": sets}
    await audit_action(
        request,
        db,
        "node.cli_access",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: acceso CLI actualizado",
        before=before,
        after=after,
    )
    await db.commit()
    return RedirectResponse(f"/m/cli/nodes/{node.id}?saved=1", status_code=303)


@pages.post("/nodes/{node_id}/console", dependencies=[CSRF])
async def node_console_save(request: Request, db: DB, info: Operator, node_id: int) -> Response:
    """The SAFE console line of a node: server and TCP port (both or none)."""
    state = get_state(request)
    if not UserRole(info.user.role).at_least(state.permissions["core.inventory.edit"]):
        raise HTTPException(403, "Sin permiso para editar el inventario.")
    form = await _form(request)
    await console_inv.lock_lines(db)  # before the node row, like every writer of lines
    node = await db.get(Node, node_id, with_for_update=True)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    before = {
        "console_server_id": node.console_server_id,
        "console_port": node.console_port,
        "console_credential_id": node.console_credential_id,
    }
    try:
        async with db.begin_nested():
            await console_inv.assign(
                db,
                node,
                console_inv.parse_id(form.get("console_server_id")),
                form.get("console_port"),
                console_inv.parse_id(form.get("console_credential_id")),
            )
    except console_inv.ConsoleError as exc:
        if form.get("next") == "inventory":
            return RedirectResponse(
                f"/inventory/nodes/{node.id}?{urlencode({'console_error': str(exc)})}#consola",
                status_code=303,
            )
        return await node_page(request, db, info, node, console_error=str(exc), status_code=400)
    await audit_action(
        request, db, "node.console_line", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: línea de consola SAFE actualizada",
        before=before,
        after={
            "console_server_id": node.console_server_id,
            "console_port": node.console_port,
            "console_credential_id": node.console_credential_id,
        },
    )  # fmt: skip
    await db.commit()
    if form.get("next") == "inventory":
        return RedirectResponse(
            f"/inventory/nodes/{node.id}?console_saved=1#consola", status_code=303
        )
    return RedirectResponse(f"/m/cli/nodes/{node.id}?console_saved=1#consola", status_code=303)


@pages.post("/nodes/{node_id}/console-name", dependencies=[CSRF])
async def node_console_name_save(request: Request, db: DB, info: Admin, node_id: int) -> Response:
    """The exact name the console prompt must show, when it is not the sysName (administrator)."""
    node = await db.get(Node, node_id, with_for_update=True)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = await _form(request)
    inventory = form.get("next") == "inventory"
    before = {"console_expected_name": node.console_expected_name}
    try:
        await console_inv.set_expected_name(db, node, form.get("console_expected_name"))
    except console_inv.ConsoleError as exc:
        if inventory:
            return RedirectResponse(
                f"/inventory/nodes/{node.id}?{urlencode({'console_error': str(exc)})}#consola",
                status_code=303,
            )
        return await node_page(request, db, info, node, console_error=str(exc), status_code=400)
    await audit_action(
        request, db, "node.console_expected_name", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: nombre esperado en la consola SAFE actualizado",
        before=before, after={"console_expected_name": node.console_expected_name},
    )  # fmt: skip
    await db.commit()
    page = f"/inventory/nodes/{node.id}" if inventory else f"/m/cli/nodes/{node.id}"
    return RedirectResponse(f"{page}?console_saved=1#consola", status_code=303)


# --- bulk credentials and access (ADR-070) ------------------------------------------------------

ACCESS_PAGE_SIZE = 50
ACCESS_TOKEN_LIFETIME = 1800
ACCESS_LABELS = {
    "snmp": "Credencial SNMP primaria",
    "cli": "Credenciales SSH/Telnet (orden de prueba)",
    "method": "Método configurado",
    "port": "Puerto configurado",
    "effective_method": "Método en uso",
    "effective_port": "Puerto en uso",
}


def _access_filters(q: Any) -> dict[str, str]:
    return {k: str(q.get(k, "")).strip() for k in ("batch", "site", "q", "ids")}


def _access_query(flt: dict[str, str]) -> Select[Node, Site]:
    stmt = select(Node, Site).join(Site, Site.id == Node.site_id).where(Node.origin != "internal")
    if flt["batch"]:
        stmt = stmt.where(Node.attrs["import_batch"].astext == flt["batch"])
    if flt["site"]:
        stmt = stmt.where(Site.nemonico == flt["site"].upper())
    if flt["ids"]:
        stmt = stmt.where(Node.id.in_(_ids(flt["ids"].split(",")) or [0]))
    if flt["q"]:
        like = f"%{flt['q']}%"
        stmt = stmt.where(
            or_(
                func.text(Node.mgmt_ip).like(like),
                Node.display_name.ilike(like),
                Node.sys_name.ilike(like),
            )
        )
    return stmt


def _access_url(flt: dict[str, str], page: int = 1) -> str:
    query = {k: v for k, v in flt.items() if v}
    if page > 1:
        query["page"] = str(page)
    return "/m/cli/access" + ("?" + urlencode(query) if query else "")


def _access_page_number(value: str) -> int:
    return max(1, int(value)) if value.isascii() and value.isdigit() and len(value) <= 8 else 1


async def _access_chains(db: DB, ids: list[int]) -> dict[int, list[int]]:
    links = await db.execute(
        select(CliCredentialLink.scope_id, CliCredentialLink.credential_id)
        .where(CliCredentialLink.scope == "node", CliCredentialLink.scope_id.in_(ids))
        .order_by(CliCredentialLink.position, CliCredentialLink.id)
    )
    chains: dict[int, list[int]] = {}
    for node_id, credential_id in links:
        chains.setdefault(node_id, []).append(credential_id)
    return chains


async def _access_names(db: DB) -> tuple[dict[int, str], dict[int, str]]:
    snmp = {
        cid: f"{name} ({version})"
        for cid, name, version in await db.execute(
            select(SnmpCredential.id, SnmpCredential.name, SnmpCredential.version).order_by(
                SnmpCredential.name
            )
        )
    }
    cli: dict[int, str] = {}
    for cid, name in await db.execute(
        select(CliCredential.id, CliCredential.name).order_by(CliCredential.name)
    ):
        cli[cid] = name
    return snmp, cli


async def _access_page(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    flt: dict[str, str],
    page: int,
    *,
    form: dict[str, Any] | None = None,
    selected: list[int] | None = None,
    error: str = "",
) -> Response:
    stmt = _access_query(flt)
    total = int(
        await db.scalar(
            select(func.count()).select_from(stmt.with_only_columns(Node.id).subquery())
        )
        or 0
    )
    pages_count = max(1, (total + ACCESS_PAGE_SIZE - 1) // ACCESS_PAGE_SIZE)
    page = min(page, pages_count)
    found = (
        await db.execute(
            stmt.order_by(Site.nemonico.nulls_last(), Node.mgmt_ip, Node.id)
            .offset((page - 1) * ACCESS_PAGE_SIZE)
            .limit(ACCESS_PAGE_SIZE)
        )
    ).all()
    ids = [node.id for node, _site in found]
    states = await ssh_hostkeys.states(db, ids)
    chains = await _access_chains(db, ids)
    snmp, cli = await _access_names(db)
    return render(
        request, "cli/access.html", info, flt=flt, error=error, form=form or {},
        page=page, pages_count=pages_count, total=total, selected=set(selected or []),
        prev_url=_access_url(flt, page - 1), next_url=_access_url(flt, page + 1),
        snmp_credentials=snmp.items(), cli_credentials=cli.items(), rows=[
            {"node": n, "site": s, "snmp": snmp.get(n.snmp_credential_id or 0),
             "method": n.cli_method, "port": n.cli_port, "ssh": states.get(n.id),
             "cli": [cli[cid] for cid in chains.get(n.id, []) if cid in cli]}
            for n, s in found
        ],
    )  # fmt: skip


@pages.get("/access")
async def access_page(request: Request, db: DB, info: Admin) -> Response:
    q = request.query_params
    return await _access_page(
        request, db, info, _access_filters(q), _access_page_number(q.get("page", ""))
    )


def _access_token(
    request: Request, info: auth.SessionInfo, purpose: str, data: dict[str, Any]
) -> str:
    payload = {
        "purpose": purpose,
        "user": info.user.id,
        "until": int(time()) + ACCESS_TOKEN_LIFETIME,
        "data": data,
    }
    return SecretBox(get_state(request).settings.secret_key).encrypt(json.dumps(payload)).decode()


def _read_access_token(
    request: Request, info: auth.SessionInfo, purpose: str, token: str
) -> dict[str, Any]:
    try:
        payload = json.loads(
            SecretBox(get_state(request).settings.secret_key).decrypt(token.encode())
        )
        if (
            payload["purpose"] == purpose
            and payload["user"] == info.user.id
            and payload["until"] >= time()
        ):
            data: dict[str, Any] = payload["data"]
            return data
    except (CryptoError, ValueError, KeyError, TypeError):
        pass
    raise HTTPException(
        400, "La vista previa es inválida o venció. Vuelva a preparar la asignación."
    )


def _access_changes(form: dict[str, Any]) -> dict[str, Any]:
    try:
        values = {
            "snmp": _int(form.get("snmp_choice")),
            "cli": _int(form.get("cli_choice")),
            "method": form.get("cli_method") or None,
            "port": _int(form.get("cli_port")),
        }
    except ValueError:
        raise ValueError("Credencial o puerto inválido.") from None
    if values["method"] not in (None, "ssh", "telnet", "none"):
        raise ValueError("Método CLI inválido.")
    port = values["port"]
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("El puerto CLI debe estar entre 1 y 65535.")
    return {k: v for k, v in values.items() if v is not None}


def _access_snapshot(
    node: Node,
    site: Site,
    chain: list[int],
    defaults: dict[str, object],
    changes: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    current: dict[str, Any] = {
        "snmp": node.snmp_credential_id,
        "cli": chain,
        "method": node.cli_method,
        "port": node.cli_port,
    }
    before = {key: current[key] for key in changes}
    after = dict(changes)
    if "cli" in after:
        cid = after["cli"]
        after["cli"] = [cid, *(i for i in chain if i != cid)]
    if "method" in changes or "port" in changes:
        for target, configured in ((before, current), (after, current | after)):
            method = configured["method"] or site.cli_method or defaults["method"]
            target["effective_method"] = method
            port = configured["port"] or site.cli_port or defaults.get(f"port_{method}")
            target["effective_port"] = (
                (int(str(port)) if port else access.DEFAULT_PORTS[method])
                if method in access.DEFAULT_PORTS
                else None
            )
    return before, after


def _access_view_changes(
    before: dict[str, Any],
    after: dict[str, Any],
    snmp: dict[int, str],
    cli: dict[int, str],
) -> list[tuple[str, str, str]]:
    def label(field: str, value: Any) -> str:
        if field == "cli" and value:
            return " → ".join(cli.get(cid, f"#{cid}") for cid in value)
        if field == "snmp" and value is not None:
            return snmp.get(value, f"#{value}")
        if not value:
            return "—" if field.startswith("effective_") else "(hereda)"
        return {"ssh": "SSH", "telnet": "Telnet", "none": "Sin acceso"}.get(str(value), str(value))

    return [
        (ACCESS_LABELS[k], label(k, v), label(k, after[k]))
        for k, v in before.items()
        if v != after[k]
        and not (
            k.startswith("effective_")
            and before.get(k.removeprefix("effective_")) == v
            and after.get(k.removeprefix("effective_")) == after[k]
        )
    ]


async def _access_preview(
    request: Request,
    db: DB,
    info: auth.SessionInfo,
    flt: dict[str, str],
    page: int,
    form: dict[str, Any],
    scope: str,
    ids: list[int],
) -> Response:
    try:
        changes = _access_changes(form)
        if not changes:
            raise ValueError("Elija al menos un campo que modificar.")
        snmp, cli = await _access_names(db)
        if any(
            key in changes and changes[key] not in options
            for key, options in (("snmp", snmp), ("cli", cli))
        ):
            raise ValueError("Una de las credenciales elegidas ya no existe.")
        stmt = _access_query(flt)
        if scope != "all":
            stmt = stmt.where(Node.id.in_(ids))
        found = (
            await db.execute(stmt.order_by(Site.nemonico.nulls_last(), Node.mgmt_ip, Node.id))
        ).all()
        if not found:
            raise ValueError("No hay nodos para revisar en este alcance.")
    except ValueError as exc:
        return await _access_page(
            request, db, info, flt, page, form=form, selected=ids, error=str(exc)
        )

    chains = await _access_chains(db, [n.id for n, _s in found])
    defaults = await access.read_defaults(db)
    rows = []
    for node, site in found:
        before, after = _access_snapshot(node, site, chains.get(node.id, []), defaults, changes)
        rows.append(
            {
                "id": node.id,
                "name": node.shown_name,
                "ip": str(node.mgmt_ip),
                "before": before,
                "after": after,
                "changes": _access_view_changes(before, after, snmp, cli),
            }
        )
    data = {
        "filters": flt,
        "page": page,
        "form": form,
        "scope": scope,
        "selected": ids,
        "rows": [{k: row[k] for k in ("id", "name", "ip", "before", "after")} for row in rows],
    }
    return render(
        request,
        "cli/access_review.html",
        info,
        scope=scope,
        rows=rows,
        token=_access_token(request, info, "preview", data),
        retry_url=_access_url(flt, page),
        flt=flt,
        unavailable=len(set(ids) - {row["id"] for row in rows}) if scope == "retry" else 0,
    )


InventoryEditor = Annotated[auth.SessionInfo, Depends(require_permission("core.inventory.edit"))]


@pages.post("/access/preview", dependencies=[CSRF])
async def access_preview(
    request: Request, db: DB, info: Admin, _editor: InventoryEditor
) -> Response:
    raw = await request.form()
    form = {
        k: str(raw.get(k, ""))
        for k in ("snmp_choice", "cli_choice", "cli_method", "cli_port", "scope")
    }
    scope = "all" if form["scope"] == "all" else "selected"
    return await _access_preview(
        request,
        db,
        info,
        _access_filters(raw),
        _access_page_number(str(raw.get("page", ""))),
        form,
        scope,
        _ids(raw.getlist("node_ids")),
    )


def _apply_access_values(node: Node, after: dict[str, Any], before: dict[str, Any]) -> None:
    for key, attr in (
        ("snmp", "snmp_credential_id"),
        ("method", "cli_method"),
        ("port", "cli_port"),
    ):
        if key in after and after[key] != before[key]:
            setattr(node, attr, after[key])


@pages.post("/access/apply", dependencies=[CSRF])
async def access_apply(request: Request, db: DB, info: Admin, _editor: InventoryEditor) -> Response:
    raw = await request.form()
    data = _read_access_token(request, info, "preview", str(raw.get("token", "")))
    flt, page, form = data["filters"], data["page"], data["form"]
    if raw.get("intent") == "cancel":
        return await _access_page(
            request,
            db,
            info,
            flt,
            page,
            form=form | {"scope": data["scope"]},
            selected=data["selected"],
        )
    if raw.get("intent") != "confirm":
        raise HTTPException(400, "Confirme los cambios de la vista previa.")

    changes = _access_changes(form)
    ids = [r["id"] for r in data["rows"]]
    await bulk_lock.serialize(db)  # before any row: one change over many nodes at a time
    found = (
        await db.execute(
            _access_query(flt)
            .where(Node.id.in_(ids))
            .order_by(Node.id)
            .with_for_update(of=Node, key_share=True)
        )
    ).all()
    nodes = {n.id: (n, s) for n, s in found}
    chains = await _access_chains(db, list(nodes))
    defaults = await access.read_defaults(db)
    snmp, cli = await _access_names(db)
    stages = get_state(request).modules.pipeline_stages
    successful: list[int] = []
    failed: list[int] = []
    applied = 0
    # in node order, like every statement that voids authorizations; shown as previewed
    for row in sorted(data["rows"], key=lambda item: item["id"]):
        nid = row["id"]
        row["changes"] = _access_view_changes(row["before"], row["after"], snmp, cli)
        try:
            if nid not in nodes:
                raise ValueError("El nodo ya no existe o quedó fuera del filtro.")
            node, site = nodes[nid]
            if str(node.mgmt_ip) != row["ip"]:
                raise ValueError("La IP del nodo cambió desde la vista previa.")
            before, after = _access_snapshot(node, site, chains.get(nid, []), defaults, changes)
            if before == after:
                row["status"] = "Sin cambios"
            else:
                if before != row["before"] or after != row["after"]:
                    raise ValueError("El acceso cambió desde la vista previa.")
                if len(after.get("cli", [])) > pool.MAX_CHAIN:
                    raise ValueError(
                        f"La lista admite hasta {pool.MAX_CHAIN} credenciales. Retire una antes de reintentar."
                    )
                if "snmp" in after and after["snmp"] not in snmp:
                    raise ValueError("La credencial SNMP elegida ya no existe.")
                async with db.begin_nested():
                    _apply_access_values(node, after, before)
                    if "cli" in after and after["cli"] != before["cli"]:
                        await pool.set_chain(db, "node", nid, after["cli"])
                    await db.flush()
                    await ssh_hostkeys.retry_identity_pending(db, stages, [nid])
                row["status"] = "Aplicado"
                applied += 1
            successful.append(nid)
        except (ValueError, pool.CliCredentialsError, DBAPIError) as exc:
            # a deadlock or a busy row undoes only this node (its savepoint): it can be retried
            if isinstance(exc, DBAPIError) and not (
                isinstance(exc, IntegrityError)
                or getattr(exc.orig, "sqlstate", None) in ("40P01", "55P03")
            ):
                raise
            failed.append(nid)
            row["status"] = "Fallido"
            row["error"] = (
                "Los datos cambiaron durante la asignación."
                if isinstance(exc, DBAPIError)
                else str(exc)
            )

    if applied:
        await audit_action(
            request,
            db,
            "node.access_bulk",
            object_type="settings",
            summary=f"Acceso y credenciales aplicados a {applied} nodos",
            after={
                "nodes": applied,
                "failed": len(failed),
                "snmp_credential_id": changes.get("snmp"),
                "cli_credential_id": changes.get("cli"),
                "cli_method": changes.get("method"),
                "cli_port": changes.get("port"),
            },
        )
    await db.commit()
    retry = (
        _access_token(
            request,
            info,
            "retry",
            {
                "filters": flt,
                "page": page,
                "form": form,
                "ids": failed,
            },
        )
        if failed
        else ""
    )
    return render(
        request,
        "cli/access_review.html",
        info,
        scope=data["scope"],
        rows=data["rows"],
        flt=flt,
        applied=applied,
        failed=failed,
        successful=successful,
        retry=retry,
        retry_url=_access_url(flt, page),
    )


@pages.post("/access/retry", dependencies=[CSRF])
async def access_retry(request: Request, db: DB, info: Admin, _editor: InventoryEditor) -> Response:
    raw = await request.form()
    data = _read_access_token(request, info, "retry", str(raw.get("token", "")))
    return await _access_preview(
        request,
        db,
        info,
        data["filters"],
        data["page"],
        data["form"],
        "retry",
        data["ids"],
    )
