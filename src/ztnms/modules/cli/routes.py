"""Pages of the ``cli`` module: CLI credentials and defaults (admin), per-node access and the
read-only web console (E5)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select

from ztnms.core import auth, ssh_hostkey_import, ssh_hostkeys
from ztnms.core import cli_credentials as pool
from ztnms.core.cli_spec import CliRefusedError, CliSpec
from ztnms.core.crypto import SecretBox
from ztnms.core.models import CliCredential, Node, Site, SshHostKey
from ztnms.core.roles import UserRole
from ztnms.modules.cli import access, hostkey_alerts, service
from ztnms.web.app import render
from ztnms.web.audit import actor, audit_action
from ztnms.web.deps import CSRF, DB, get_state, require_permission

Admin = Annotated[auth.SessionInfo, Depends(require_permission("cli.manage"))]
Operator = Annotated[auth.SessionInfo, Depends(require_permission("cli.run"))]

pages = APIRouter()


def _int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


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
    return render(request, "cli/index.html", info, rows=rows, q=q, can_manage=can_manage)


@pages.get("/credentials")
async def credentials(request: Request, db: DB, info: Admin) -> Response:
    return await _credentials_page(request, db, info)


@pages.get("/credentials/{cred_id}")
async def credential_edit(request: Request, db: DB, info: Admin, cred_id: int) -> Response:
    cred = await db.get(CliCredential, cred_id)
    if cred is None:
        raise HTTPException(404, "Credencial no encontrada.")
    return await _credentials_page(request, db, info, editing=cred)


@pages.post("/credentials", dependencies=[CSRF])
async def credential_save(request: Request, db: DB, info: Admin) -> Response:
    form = await _form(request)
    cred_id = _int(form.get("id"))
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
        item = spec.allowed.get(key)
        try:
            if item is None or not item.web:
                raise CliRefusedError(f"command key {key!r} is not in the allowed list")
            results = await service.run_commands(
                db,
                get_state(request).settings,
                node,
                spec,
                [key],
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
                status = 502
        except access.CliNotConfiguredError as exc:
            result["error"] = str(exc)
            status = 400
        except CliRefusedError as exc:
            result["error"] = f"Rechazado: {exc}"
            status = 400
    result["node"] = node.label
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
    if spec is not None:
        interfaces = sorted(await service.interface_names(db, node.id))
        menu = [
            {"key": k, "command": i.command, "why": i.why, "params": i.params}
            for k, i in spec.allowed.items()
            if i.web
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
        effective=effective,
        problem=problem,
        can_edit=can_edit,
        menu=menu,
        has_spec=spec is not None,
        hostkeys=await ssh_hostkeys.node_keys(db, node.id),
        hk_state=(await ssh_hostkeys.states(db, [node.id])).get(node.id),
        is_admin=UserRole(info.user.role).at_least(state.permissions["cli.manage"]),
        status_code=status_code,
        **ctx,
    )


# --- SSH identity (audit #1, ADR-050) ----------------------------------------------------------


def _hk_back(node_id: int, **query: str) -> str:
    from urllib.parse import urlencode

    return (
        f"/m/cli/nodes/{node_id}?{urlencode(query)}#identidad"
        if query
        else f"/m/cli/nodes/{node_id}"
    )


@pages.post("/nodes/{node_id}/hostkeys/observe", dependencies=[CSRF])
async def hostkey_observe(request: Request, db: DB, info: Admin, node_id: int) -> Response:
    """Read the device's SSH key WITHOUT authenticating (what ``ssh-keyscan`` does) and record it as
    PENDING: a capture straight from the connection is never trusted by itself."""
    import asyncssh

    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    state = get_state(request)
    try:
        acc = (await access.resolve_accesses(db, SecretBox(state.settings.secret_key), node))[0]
    except access.CliNotConfiguredError as exc:
        return RedirectResponse(_hk_back(node_id, hk_error=str(exc)[:200]), status_code=303)
    if acc.method != "ssh":
        return RedirectResponse(
            _hk_back(node_id, hk_error="Este nodo no usa SSH."), status_code=303
        )
    try:
        key = await asyncssh.get_server_host_key(str(node.mgmt_ip), acc.port)
    except (asyncssh.Error, OSError, TimeoutError):
        key = None
    if key is None:
        return RedirectResponse(
            _hk_back(node_id, hk_error="No se pudo leer la clave del equipo."), status_code=303
        )
    check = await ssh_hostkeys.load_check(db, node)
    fp = key.get_fingerprint("sha256")
    verdict = check.decide(acc.port, fp)
    if verdict != "trusted":
        ev = ssh_hostkeys.HostKeyEvent(
            verdict, str(node.mgmt_ip), acc.port, key.algorithm.decode(), fp,
            key.export_public_key("openssh").decode().strip(),
        )  # fmt: skip
        from sqlalchemy.ext.asyncio import async_sessionmaker

        assert db.bind is not None  # noqa: S101
        await ssh_hostkeys.persist(
            async_sessionmaker(db.bind, expire_on_commit=False), node.id, [ev]
        )
    await audit_action(
        request, db, "node.ssh_key_observe", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: clave SSH observada ({verdict}), pendiente de verificar",
        after={"fingerprint": fp, "port": acc.port, "verdict": verdict},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_hk_back(node_id, hk_observed="1"), status_code=303)


@pages.post("/nodes/{node_id}/hostkeys/{key_id}/approve", dependencies=[CSRF])
async def hostkey_approve(
    request: Request, db: DB, info: Admin, node_id: int, key_id: int
) -> Response:
    """Approve a pending key: the admin types the fingerprint they verified by another route."""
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
    await hostkey_alerts.close_alert(db, node.id, str(node.mgmt_ip), row.port, "admin")
    retried = await ssh_hostkeys.retry_identity_pending(
        db, get_state(request).modules.pipeline_stages, [node_id]
    )
    await audit_action(
        request, db, "node.ssh_key_approve", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: clave SSH verificada y aprobada",
        before={"trusted": before},
        after={"fingerprint": row.fingerprint, "port": row.port, "source": "approved",
               "lldp_retried": retried},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_hk_back(node_id, hk_approved="1"), status_code=303)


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
    )  # fmt: skip


@pages.post("/hostkeys/import/confirm", dependencies=[CSRF])
async def hostkeys_import_confirm(request: Request, db: DB, info: Admin) -> Response:
    import hashlib

    text, form = await _import_text(request)
    source = form.get("source", "")
    if source == "inventory" and not form.get("declare"):
        return render(
            request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
            preview=None, text=text, source=source, status_code=400,
            error="Marque la declaración: sin ella no se crean huellas verificadas.",
        )  # fmt: skip
    try:
        entries, _errors = ssh_hostkey_import.parse(text)
        rows = await ssh_hostkey_import.match(db, entries)
        done, nodes = await ssh_hostkey_import.apply(db, rows, source=source, user_id=info.user.id)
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
               "lldp_retried": retried, "sha256": hashlib.sha256(text.encode()).hexdigest()},
    )  # fmt: skip
    await db.commit()
    return render(request, "cli/hostkeys_import.html", info, sources=ssh_hostkey_import.SOURCES,
                  preview=None, text="", source="", done=done, retried=retried)  # fmt: skip


@pages.get("/hostkeys")
async def hostkeys_page(request: Request, db: DB, info: Admin) -> Response:
    summary = await ssh_hostkeys.summary(db)
    return render(
        request, "cli/hostkeys.html", info, summary=summary,
        pending=await ssh_hostkeys.pending_list(db),
        max_days=ssh_hostkeys.MAX_TRANSITION_DAYS,
        saved=request.query_params.get("saved", ""),
        error=request.query_params.get("error", ""),
    )  # fmt: skip


@pages.post("/hostkeys/transition", dependencies=[CSRF])
async def hostkeys_transition(request: Request, db: DB, info: Admin) -> Response:
    """Enable (until a date) or end the transition for the nodes that already exist."""
    from datetime import date
    from urllib.parse import quote

    form = await _form(request)
    if form.get("action") == "end":
        await ssh_hostkeys.disable_transition(db)
        await audit_action(
            request, db, "ssh_hostkey.transition", object_type="settings",
            summary="Transición de claves SSH terminada: se exige verificar todas",
        )  # fmt: skip
        await db.commit()
        return RedirectResponse("/m/cli/hostkeys?saved=ended", status_code=303)
    try:
        until = date.fromisoformat(form.get("until", ""))
        trans = await ssh_hostkeys.enable_transition(db, info.user.id, until)
    except ValueError as exc:  # also HostKeyError
        return RedirectResponse(f"/m/cli/hostkeys?error={quote(str(exc)[:200])}", status_code=303)
    await audit_action(
        request, db, "ssh_hostkey.transition", object_type="settings",
        summary=f"Transición de claves SSH hasta {trans.until} para los nodos existentes",
        after={"until": trans.until.isoformat(), "max_node_id": trans.max_node_id},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse("/m/cli/hostkeys?saved=enabled", status_code=303)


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
    node = await db.get(Node, node_id)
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
