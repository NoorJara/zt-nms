# ruff: noqa: E501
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
from ztnms.core.models import CliCredential, Node, Site, SnmpCredential, SshHostKey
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
                return node.id, await asyncssh.get_server_host_key(str(node.mgmt_ip), port)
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
    await hostkey_alerts.close_alert(db, node.id, str(node.mgmt_ip), row.port, "admin")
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
    """The review screen: new keys to accept (one or many), changed keys to review, nodes whose key
    has not been read yet. ``?batch=`` limits it to the nodes of an import."""
    q = request.query_params
    batch = q.get("batch", "")
    ids = _ids(q.get("ids", "").split(",")) or None  # the nodes just given their access
    rows = await ssh_hostkeys.review_rows(db, batch=batch, node_ids=ids)
    return render(
        request, "cli/hostkeys.html", info,
        summary=await ssh_hostkeys.summary(db),
        new=[r for r in rows if r.kind == "new"],
        changed=[r for r in rows if r.kind == "changed"],
        unread=await ssh_hostkeys.nodes_without_key(db, batch=batch, node_ids=ids),
        batch=batch,
        ids=",".join(map(str, ids or [])),
        max_days=ssh_hostkeys.MAX_TRANSITION_DAYS,
        saved=q.get("saved", ""),
        error=q.get("error", ""),
        flash={k: q.get(k, "") for k in ("accepted", "problems", "changed", "read", "failed")},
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


# --- access and credentials of many nodes, with the SSH identity step (ADR-070) -------------------

ACCESS_LIMIT = 300


async def _access_context(request: Request, db: Any, flt: dict[str, str]) -> dict[str, Any]:
    from ztnms.core.models import SnmpCredential

    stmt = (
        select(Node, Site)
        .join(Site, Site.id == Node.site_id)
        .where(Node.origin != "internal")
        .order_by(Site.nemonico.nulls_last(), Node.mgmt_ip)
        .limit(ACCESS_LIMIT + 1)
    )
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
    found = (await db.execute(stmt)).all()
    nodes = [n for n, _s in found][:ACCESS_LIMIT]
    st = await ssh_hostkeys.states(db, [n.id for n in nodes])
    rows = []
    snmp_names = {c.id: c.name for c in (await db.execute(select(SnmpCredential))).scalars()}
    cli_names = {c.id: c.name for c in (await db.execute(select(CliCredential))).scalars()}
    for n, site in found[:ACCESS_LIMIT]:
        chain = await pool.chain(db, "node", n.id)
        rows.append(
            {
                "node": n,
                "site": site,
                "snmp": snmp_names.get(n.snmp_credential_id) if n.snmp_credential_id else None,
                "method": n.cli_method,
                "port": n.cli_port,
                "cli": [cli_names[i] for i in chain if i in cli_names],
                "ssh": st.get(n.id),
            }
        )
    return {
        "rows": rows,
        "truncated": len(found) > ACCESS_LIMIT,
        "snmp_credentials": list(snmp_names.items()),
        "cli_credentials": list(cli_names.items()),
        "flt": flt,
    }


def _access_filters(q: Any) -> dict[str, str]:
    return {k: str(q.get(k, "")).strip() for k in ("batch", "site", "q", "ids")}


@pages.get("/access")
async def access_page(request: Request, db: DB, info: Admin) -> Response:
    q = request.query_params
    ctx = await _access_context(request, db, _access_filters(q))
    return render(
        request, "cli/access.html", info,
        error=q.get("error", ""), applied=q.get("applied", ""), **ctx,
    )  # fmt: skip


@pages.post("/access/apply", dependencies=[CSRF])
async def access_apply(request: Request, db: DB, info: Admin) -> Response:
    """Give many nodes their SNMP credential, CLI method and CLI credential (choosing a saved one or
    creating it right here), and, if asked, read their SSH keys so the person can accept them."""
    from urllib.parse import quote, urlencode

    from ztnms.core import inventory as inv

    state = get_state(request)
    raw = await request.form()
    form = {k: v for k, v in raw.items() if isinstance(v, str)}
    flt = _access_filters(form)
    ids = _ids(raw.getlist("node_ids"))
    back = "/m/cli/access?" + urlencode({k: v for k, v in flt.items() if v and k != "ids"})

    def fail(msg: str) -> Response:
        return RedirectResponse(
            f"{back}{'&' if '?' in back and not back.endswith('?') else ''}error={quote(msg)}",
            status_code=303,
        )

    if not ids:
        return fail("Elija al menos un nodo.")
    if not UserRole(info.user.role).at_least(state.permissions["core.inventory.edit"]):
        raise HTTPException(403, "Sin permiso para editar el inventario.")
    method = form.get("cli_method", "")
    if method not in ("", "ssh", "telnet", "none"):
        return fail("Método CLI inválido.")
    port = _int(form.get("cli_port"))
    if port is not None and not 1 <= port <= 65535:
        return fail("Puerto CLI inválido.")
    box = SecretBox(state.settings.secret_key)
    snmp_id: int | None = None
    cli_id: int | None = None
    created: list[str] = []
    try:
        async with db.begin_nested():
            choice = form.get("snmp_choice", "")
            if choice == "new":
                if not UserRole(info.user.role).at_least(
                    state.permissions["core.credentials.manage"]
                ):
                    raise ValueError(
                        "Crear credenciales SNMP requiere permiso de administración de credenciales."
                    )
                cred = await inv.save_credential(
                    db, box, credential=None, name=form.get("snmp_new_name", ""),
                    version=inv.SnmpVersion.V2C, community=form.get("snmp_new_community") or None,
                )  # fmt: skip
                snmp_id = cred.id
                created.append(f"snmp:{cred.name}")
            elif choice.isdigit():
                snmp_id = int(choice)
            choice = form.get("cli_choice", "")
            if choice == "new":
                cc = await access.save_credential(
                    db, box, credential=None, name=form.get("cli_new_name", ""),
                    username=form.get("cli_new_user", ""), password=form.get("cli_new_password", ""),
                    enable=form.get("cli_new_enable", ""),
                )  # fmt: skip
                cli_id = cc.id
                created.append(f"cli:{cc.name}")
            elif choice.isdigit():
                cli_id = int(choice)
            if snmp_id is not None and await db.get(SnmpCredential, snmp_id) is None:
                raise ValueError("La credencial SNMP elegida no existe.")
            if cli_id is not None and await db.get(CliCredential, cli_id) is None:
                raise ValueError("La credencial CLI elegida no existe.")
            changed = 0
            for node_id in ids:
                node = await db.get(Node, node_id)
                if node is None:
                    continue
                if snmp_id is not None:
                    node.snmp_credential_id = snmp_id
                if method:
                    node.cli_method = method
                    if port is not None:
                        node.cli_port = port
                if cli_id is not None:
                    rest = [i for i in await pool.chain(db, "node", node.id) if i != cli_id]
                    await pool.set_chain(db, "node", node.id, [cli_id, *rest][:3])
                changed += 1
            await db.flush()
    except (
        ValueError,
        inv.InventoryError,
        access.CliCredentialError,
        pool.CliCredentialsError,
    ) as exc:
        await db.rollback()
        return fail(str(exc)[:300])
    await audit_action(
        request, db, "node.access_bulk", object_type="settings",
        summary=f"Acceso y credenciales aplicados a {changed} nodos"
        + (f" (se crearon: {', '.join(created)})" if created else ""),
        after={"nodes": changed, "snmp_credential_id": snmp_id, "cli_credential_id": cli_id,
               "cli_method": method or None, "cli_port": port, "created": created},
    )  # fmt: skip
    await ssh_hostkeys.retry_identity_pending(
        db, state.modules.pipeline_stages, ids
    )  # LLDP waited for this access
    await db.commit()
    if form.get("action") == "review":
        nodes = await ssh_hostkeys.nodes_without_key(db, node_ids=ids)
        plan: list[tuple[Node, int]] = []
        for n in nodes:
            try:
                plan.append((n, (await _ssh_access(request, db, n)).port))
            except ValueError:
                continue
        keys = await _read_keys(plan)
        for n, p in plan:
            if keys.get(n.id) is not None:
                await _record_key(db, n, p, keys[n.id])
        await db.commit()
        return RedirectResponse(
            "/m/cli/hostkeys?"
            + urlencode(
                {
                    "ids": ",".join(map(str, ids)),
                    **({"batch": flt["batch"]} if flt["batch"] else {}),
                }
            ),
            status_code=303,
        )
    return RedirectResponse(
        f"{back}{'&' if '?' in back and not back.endswith('?') else ''}applied={changed}",
        status_code=303,
    )
