"""Pages of the ``discovery`` module: add a node (with 'test credentials') and re-identify it."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ztnms.core import (
    auth,
    candidates,
    cli_credentials,
    cli_items,
    custom_items,
    import_jobs,
    import_template,
    monitor_choice,
    monpolicy,
    node_update,
    pipeline,
    pops,
    xlsx_reader,
)
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core import policy as pol
from ztnms.core.crypto import SecretBox
from ztnms.core.logging import get_logger
from ztnms.core.models import (
    CliCredential,
    ConsoleServer,
    ImportUpload,
    MonitoringPolicy,
    MonitoringPolicyBinding,
    Node,
    NodeCandidate,
    Site,
    SnmpCredential,
)
from ztnms.core.roles import UserRole
from ztnms.modules.cli.access import access_endpoint
from ztnms.modules.discovery import capabilities, legacy_routes, ownership
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.discovery.spec import load_base
from ztnms.modules.snmp.client import SnmpClient, SnmpError
from ztnms.web.app import render
from ztnms.web.audit import actor, audit_action, snap_node
from ztnms.web.deps import CSRF, DB, get_state, require_permission

log = get_logger("ztnms.discovery")
_CONSOLE_KEYS = ("console_server", "console_port", "console_credential_id", "console_expected_name")
Adder = Annotated[auth.SessionInfo, Depends(require_permission("discovery.add_node"))]

pages = APIRouter()
pages.include_router(legacy_routes.pages)


def get_box(request: Request) -> SecretBox:
    return SecretBox(get_state(request).settings.secret_key)


def _opt_float(value: Any) -> float | None:
    text = str(value or "").strip().replace(",", ".")
    try:
        return float(text) if text else None
    except ValueError:
        raise pops.PopError(f"Coordenada inválida: {value!r}.") from None


def _opt_int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


async def _vendors() -> list[str]:
    from ztnms.modules.discovery.service import catalog

    return sorted({p.vendor for p in catalog().profiles if p.vendor})


async def _form_page(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    # type-to-search list of POPs (the field is a text box with suggestions, not a 10,000-line menu)
    sites = list(
        (
            await db.execute(
                select(Site).where(Site.nemonico.is_not(None)).order_by(Site.nemonico).limit(5000)
            )
        ).scalars()
    )
    creds = list((await db.execute(select(SnmpCredential).order_by(SnmpCredential.name))).scalars())
    default_id = await inv.get_default_credential_id(db)
    default = next((c for c in creds if c.id == default_id), None)
    cli_active = get_state(request).modules.get("cli") is not None
    cli_options = (
        list((await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars())
        if cli_active
        else []
    )
    can_console = cli_active and UserRole(info.user.role).at_least(
        get_state(request).permissions["core.inventory.edit"]
    )
    return render(
        request,
        "discovery/new_node.html",
        info,
        can_console=can_console,
        can_console_name=can_console and update_routes.can_set_console_name(request, info),
        console_servers=list(
            (await db.execute(select(ConsoleServer).order_by(ConsoleServer.name))).scalars()
        )
        if can_console
        else [],
        sites=sites,
        pop_types=await pops.type_codes(db),
        credentials=creds,
        default=default,
        roles=list(inv.NodeRole),
        node_types=await inv.node_type_codes(db),
        cli_active=cli_active,
        cli_options=cli_options,
        vendors=await _vendors(),
        policies=list(await db.scalars(select(MonitoringPolicy).order_by(MonitoringPolicy.name))),
        inherited=await _inherited(db),
        status_code=status_code,
        **ctx,
    )


async def _inherited(db: Any) -> dict[str, Any]:
    """What «aplicar lo heredado» would follow, for the add-node form."""
    stored = await pol.get_policy(db, pol.Scope.GLOBAL)
    saved = (stored.settings or {}).get("catalog_mode") if stored else None
    rows = await db.execute(
        select(
            MonitoringPolicy.name,
            MonitoringPolicyBinding.scope_type,
            MonitoringPolicyBinding.scope_value,
        )
        .join(MonitoringPolicyBinding, MonitoringPolicyBinding.policy_id == MonitoringPolicy.id)
        .where(MonitoringPolicyBinding.scope_type.in_(("pop", "role", "vendor")))
        .order_by(MonitoringPolicy.name)
        .limit(20)
    )
    return {
        "mode": saved or pol.BUILTIN["catalog_mode"],
        "origin": "política global" if saved else "de fábrica",
        "bindings": [tuple(r) for r in rows.all()],
    }


async def _resolve_pop(db: Any, form: dict[str, str]) -> int:
    """The POP of a new node: ``pop`` (mnemonic; created here when it does not exist, with the
    optional site data of the form)."""
    code = pops.validate_nemonico(form.get("pop", ""))
    if code is None:
        raise inv.InventoryError("Indique el sitio (nemónico) del nodo.")
    site = await pops.by_nemonico(db, code)
    if site is not None:
        return int(site.id)
    site = await inv.save_site(db, site=None, name=form.get("pop_name", "").strip() or code)
    lat, lon = _opt_float(form.get("pop_lat")), _opt_float(form.get("pop_lon"))
    await pops.apply_fields(
        db, site, nemonico=code, tipo=form.get("pop_tipo", ""), lat=lat, lon=lon
    )
    return int(site.id)


@pages.get("/nodes/new")
async def new_node(request: Request, db: DB, info: Adder) -> Response:
    return await _form_page(request, db, info, form={})


@pages.get("/nodes/new/cli-preview")
async def new_node_cli_preview(
    request: Request,
    db: DB,
    info: Adder,
    pop: str = "",
    cli_method: str = "",
    cli_port: str = "",
    cred_1: str = "",
    cred_2: str = "",
    cred_3: str = "",
) -> Response:
    if get_state(request).modules.get("cli") is None:
        raise HTTPException(404)
    try:
        code = pops.validate_nemonico(pop)
    except pops.PopError:
        code = None
    site = await pops.by_nemonico(db, code) if code else None
    method, port, method_source, port_source = await access_endpoint(
        db,
        site,
        cli_method if cli_method in ("ssh", "telnet", "none") else None,
        int(cli_port)
        if cli_port.isdecimal() and len(cli_port) <= 5 and 1 <= int(cli_port) <= 65535
        else None,
    )
    chosen = dict.fromkeys(
        int(raw)
        for raw in (cred_1, cred_2, cred_3)
        if raw.isdecimal() and len(raw) <= 10 and int(raw) <= 2147483647
    )
    if chosen:
        credentials = [cred for cid in chosen if (cred := await db.get(CliCredential, cid))]
        source = "node"
    else:
        credentials, source = await cli_credentials.effective_chain(
            db, 0, site.id if site else None
        )
    return render(
        request,
        "discovery/_new_node_cli_preview.html",
        info,
        method=method,
        port=port,
        method_source=method_source,
        port_source=port_source,
        credentials=credentials,
        credential_source=source,
    )


@pages.get("/nodes/new/console-preview")
async def new_node_console_preview(
    request: Request,
    db: DB,
    info: Adder,
    console_server: str = "",
    console_protocol: str = "",
) -> Response:
    if get_state(request).modules.get("cli") is None:
        raise HTTPException(404)
    update_routes.require_edit(request, info)
    wanted = console_server.strip()[:253]
    plan, problem = None, ""
    if wanted:
        try:
            plan = console_inv.plan_server(
                await console_inv.all_servers(db),
                wanted,
                protocol=console_protocol,
                # the preview only says what would happen: the SSH credential is checked on save
                server_credential_id=0,
                may_register=update_routes.can_set_console_name(request, info),
            )
        except console_inv.ConsoleError as exc:
            problem = str(exc)
    return render(
        request,
        "discovery/_new_node_console_preview.html",
        info,
        wanted=wanted,
        plan=plan,
        problem=problem,
    )


async def _new_console(
    request: Request, db: Any, info: auth.SessionInfo, node: Node, form: dict[str, str]
) -> list[tuple[str, str, str, int, dict[str, Any]]]:
    """The optional SAFE console of a new node, with the node page's permissions and rules.
    Returns the audit records to leave. Nothing here opens a connection."""
    server_text, port, credential, name = (form.get(k, "").strip() for k in _CONSOLE_KEYS)
    if not any((server_text, port, credential, name)):
        return []
    if get_state(request).modules.get("cli") is None:
        raise console_inv.ConsoleError("La consola SAFE necesita el módulo CLI activo.")
    update_routes.require_edit(request, info)
    admin = update_routes.can_set_console_name(request, info)
    if name and not admin:
        raise HTTPException(403, node_update.NAME_NEEDS_ADMIN)
    audits: list[tuple[str, str, str, int, dict[str, Any]]] = []
    if server_text or port or credential:
        if not server_text:
            raise console_inv.ConsoleError("Indique el servidor de consolas de la línea.")
        console_inv.parse_port(port)
        plan = console_inv.plan_server(
            await console_inv.all_servers(db),
            server_text,
            protocol=form.get("console_protocol", ""),
            server_credential_id=console_inv.parse_id(form.get("console_server_credential_id")),
            may_register=admin,
            name=form.get("console_server_name", ""),
        )
        server_id = plan.server_id
        if server_id is None:
            server = await console_inv.register(db, plan)
            server_id = server.id
            audits.append(
                ("console_server.save",
                 f"Servidor {server.name} registrado al agregar un nodo",
                 "console_server", server.id, {"host": server.host, "method": server.method})
            )  # fmt: skip
        await console_inv.assign(db, node, server_id, port, console_inv.parse_id(credential))
        audits.append(
            ("node.console_line", f"Nodo {node.mgmt_ip}: línea de consola SAFE al agregarlo",
             "node", node.id, {
                "console_server_id": node.console_server_id,
                "console_port": node.console_port,
                "console_credential_id": node.console_credential_id,
            })
        )  # fmt: skip
    if name:
        await console_inv.set_expected_name(db, node, name)
        audits.append(
            ("node.console_expected_name",
             f"Nodo {node.mgmt_ip}: nombre esperado en la consola SAFE al agregarlo",
             "node", node.id, {"console_expected_name": node.console_expected_name})
        )  # fmt: skip
    return audits


def _may_manage_credentials(request: Request, info: auth.SessionInfo) -> bool:
    needed = get_state(request).permissions.get("core.credentials.manage")
    return needed is not None and UserRole(info.user.role).at_least(needed)


@pages.post("/nodes/new", dependencies=[CSRF])
async def create_node(request: Request, db: DB, info: Adder) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        async with db.begin_nested():
            if any(form.get(k, "").strip() for k in _CONSOLE_KEYS):
                await console_inv.lock_lines(db)
            cred_id = _opt_int(form.get("snmp_credential_id"))
            if form.get("community") and cred_id is None:
                # Typing only the community creates a reusable profile: that is managing
                # credentials (core.credentials.manage), not what the node adder may do.
                if not _may_manage_credentials(request, info):
                    raise HTTPException(
                        403,
                        "Crear un perfil SNMP nuevo requiere administrar credenciales: "
                        "elija un perfil existente.",
                    )
                ip = inv.normalize_ip(form.get("mgmt_ip", ""))
                created = await inv.save_credential(
                    db,
                    get_box(request),
                    credential=None,
                    name=(form.get("community_name") or "").strip() or f"v2c-{ip}",
                    version=inv.SnmpVersion.V2C,
                    community=form["community"],
                )
                cred_id = created.id
            method = inv.CliMethod(form["cli_method"]) if form.get("cli_method") else None
            port = _opt_int(form.get("cli_port")) if method != inv.CliMethod.NONE else None
            if port is not None and not 1 <= port <= 65535:
                raise inv.InventoryError("El puerto CLI debe estar entre 1 y 65535.")
            cli_ids = (
                [_opt_int(form.get(f"cred_{slot}")) for slot in (1, 2, 3)]
                if method != inv.CliMethod.NONE
                and get_state(request).modules.get("cli") is not None
                else []
            )
            site_id = await _resolve_pop(db, form)
            node = await inv.create_node(
                db,
                mgmt_ip=form.get("mgmt_ip", ""),
                site_id=site_id,
                role=inv.NodeRole(form["role"]) if form.get("role") else None,
                snmp_credential_id=cred_id,
                snmp_credential_alt_id=_opt_int(form.get("snmp_credential_alt_id")),
                safe_ip=form.get("safe_ip"),
                tipo=form.get("tipo_nodo"),
                cli_method=method,
                cli_port=port,
                hint_vendor=form.get("hint_vendor"),
                hint_model=form.get("hint_model"),
                display_name=form.get("display_name"),
            )
            # Who decides what is monitored: the operator, after the discovery (default), or a
            # policy chosen on purpose. Older clients sent only policy_id/apply_policy.
            policy_id = _opt_int(form.get("policy_id"))
            choice = form.get("monitoring") or (
                "policy" if policy_id is not None and form.get("apply_policy") == "1" else "later"
            )
            if choice not in ("later", "inherited", "policy"):
                raise inv.InventoryError("Elija qué hacer con el monitoreo.")
            if choice == "policy" and policy_id is None:
                raise inv.InventoryError("Elija la política guardada que quiere aplicar.")
            if choice == "later":
                node.attrs = {**(node.attrs or {}), monitor_choice.KEY: monitor_choice.MANUAL}
            elif choice == "policy" and policy_id is not None:
                policy = await db.get(MonitoringPolicy, policy_id)
                if policy is None:
                    raise inv.InventoryError("La política elegida ya no existe.")
                await monpolicy.add_binding(db, policy_id, "node", str(node.id), by=actor(request))
                await monpolicy.record_authorization(
                    db, actor(request), via="alta de nodo", policy=policy,
                    scope_type="node", scope_value=str(node.id), node_ids=[node.id],
                )  # fmt: skip
                node.attrs = {
                    **(node.attrs or {}),
                    "named_policy_selection": True,
                    monitor_choice.KEY: monitor_choice.NAMED,  # that policy only, not the inherited
                }
            if any(cli_ids):
                await cli_credentials.set_chain(db, "node", node.id, cli_ids)
            console_audits = await _new_console(request, db, info, node, form)
    except (
        inv.InventoryError,
        pops.PopError,
        cli_credentials.CliCredentialsError,
        ValueError,  # console errors included
    ) as exc:
        return await _form_page(request, db, info, form=form, error=str(exc), status_code=400)
    queued = await pipeline.enqueue(db, node.id, get_state(request).modules.pipeline_stages)
    await audit_action(
        request,
        db,
        "node.create",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip} agregado (incorporación en cola: {', '.join(queued)})",
        after=snap_node(node),
    )
    for action, what, kind, object_id, after in console_audits:
        await audit_action(
            request, db, action, object_type=kind, object_id=object_id, summary=what, after=after
        )
    await db.commit()
    log.info("node_added", by=info.user.id, node_id=node.id, stages=queued)
    where = f"/inventory/nodes/{node.id}"
    return RedirectResponse(
        f"{where}/catalog?added=1" if queued else f"{where}?added=1", status_code=303
    )


@pages.post("/nodes/{node_id}/identify", dependencies=[CSRF])
async def reidentify(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    queued = await pipeline.enqueue(
        db, node.id, get_state(request).modules.pipeline_stages, only=["identify"]
    )
    await audit_action(
        request,
        db,
        "node.identify",
        object_type="node",
        object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: re-identificación en cola ({', '.join(queued)})",
    )
    await db.commit()
    log.info("node_reidentify_queued", by=info.user.id, node_id=node.id)
    return RedirectResponse(f"/inventory/nodes/{node.id}?identified=1", status_code=303)


api = APIRouter()
api.include_router(legacy_routes.api)


@api.post("/nodes/{node_id}/discover", dependencies=[CSRF])
async def discover_now(request: Request, db: DB, info: Adder, node_id: int) -> dict[str, Any]:
    """Queue a full re-discovery of the node now (identify and every stage that depends on it).
    Idempotent: if one is already pending or running nothing is queued again."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    stages = get_state(request).modules.pipeline_stages
    rows = await pipeline.node_stages(db, node.id)
    busy = any(r.status in pipeline.ACTIVE for r in rows.values())
    queued: list[str] = []
    if not busy:
        queued = await pipeline.enqueue(db, node.id, stages, only=["identify"])
        await audit_action(
            request,
            db,
            "node.identify",
            object_type="node",
            object_id=node.id,
            summary=f"Nodo {node.mgmt_ip}: re-descubrimiento en cola ({', '.join(queued)})",
        )
        await db.commit()
    return {"node_id": node.id, "queued": queued, "already_running": busy}


@api.get("/profiles")
async def profiles(_request: Request, _info: Adder) -> dict[str, Any]:
    """Loaded vendor profiles (from ZTNMS_PROFILES_DIR), with families and validation status."""
    from ztnms.modules.discovery.service import catalog

    cat = catalog()
    return {
        "directory": str(cat.source),
        "profiles": [
            {
                "id": p.id,
                "vendor": p.vendor,
                "os": p.os,
                "families": [
                    {"id": f.id, "label": f.label, "validated": f.validated} for f in p.families
                ],
                "validation_cases": len(p.validation),
            }
            for p in cat.profiles
        ],
    }


# --- bulk add (ARCHITECTURE 4.7): paste a list or upload a CSV, preview, confirm -----------------

MAX_BULK_BYTES = 2 * 1024 * 1024


async def _bulk_choices(db: Any) -> dict[str, Any]:
    """The combo boxes of the import screens: SAVED credentials and policies, never free text."""
    from ztnms.core.models import CliCredential, MonitoringPolicy
    from ztnms.core.policy import Category

    return {
        "snmp_creds": list(
            (await db.execute(select(SnmpCredential).order_by(SnmpCredential.name))).scalars()
        ),
        "cli_creds": list(
            (await db.execute(select(CliCredential).order_by(CliCredential.name))).scalars()
        ),
        "policies": list(
            (await db.execute(select(MonitoringPolicy).order_by(MonitoringPolicy.name))).scalars()
        ),
        "categories": list(Category),
        "rules": {},
        "template_columns": import_template.COLUMNS,
        "states": capabilities.profile_states(
            load_catalog(default_profiles_dir()), load_base(default_profiles_dir())
        ),
    }


def _carried_rules(form: dict[str, str]) -> dict[str, Any]:
    """The «Qué monitorear» rules of a posted/carried form as rule views, to prefill the table."""
    try:
        return {v.category: v for v in monpolicy.views_from_dicts(monpolicy.rules_from_form(form))}
    except (ValueError, monpolicy.MonPolicyError):
        return {}


async def _bulk_sites(db: Any) -> list[Site]:
    return list(
        (
            await db.execute(
                select(Site).where(Site.attrs["internal"].astext.is_(None)).order_by(Site.name)
            )
        ).scalars()
    )


async def _bulk_form(
    request: Request, db: DB, info: auth.SessionInfo, *, status_code: int = 200, **ctx: Any
) -> Response:
    sites = list(
        (
            await db.execute(
                select(Site).where(Site.attrs["internal"].astext.is_(None)).order_by(Site.name)
            )
        ).scalars()
    )
    return render(
        request,
        "discovery/bulk.html",
        info,
        sites=sites,
        roles=list(inv.NodeRole),
        columns=candidates.COLUMNS,
        mode=ctx.pop("mode", "nodes"),
        update_columns=node_update.documented_columns(),
        **await _bulk_choices(db),
        status_code=status_code,
        **ctx,
    )


async def _stage_workbook(
    request: Request, db: DB, info: auth.SessionInfo, upload: Any, form: dict[str, str]
) -> Response:
    """An uploaded Excel file: parsed in memory (never stored), then the operator maps columns."""
    if _mode_of(form) == "update":
        update_routes.require_edit(request, info)
    settings = get_state(request).settings
    limit = settings.import_max_mb * 1024 * 1024
    data = await upload.read(limit + 1)
    try:
        sheet = xlsx_reader.read_workbook(
            data, max_bytes=limit, max_rows=settings.import_max_rows, sheet=form.get("sheet", "")
        )
    except xlsx_reader.XlsxError as exc:
        return await _bulk_form(request, db, info, form=form, error=str(exc), status_code=400)
    del data  # the file is not kept: only its cells go to the staging table
    upload_id = await candidates.stage_upload(db, sheet, user_id=info.user.id)
    await audit_action(
        request,
        db,
        "candidate.upload",
        object_type="import_upload",
        object_id=upload_id,
        summary=f"Excel recibido: {len(sheet.rows)} filas, {len(sheet.columns)} columnas",
        after={"rows": len(sheet.rows), "columns": len(sheet.columns), "sha256": sheet.sha256},
    )
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/map/{upload_id}?{_carry(form)}", status_code=303)


# «Qué monitorear» is not decided before the scan: the mapping screen offers no column for it
_MAP_HIDDEN = frozenset({"categorias"})


def _map_targets() -> dict[str, str]:
    return {k: v for k, v in candidates.TARGETS.items() if k not in _MAP_HIDDEN}


def _map_guess(columns: list[str]) -> dict[str, int]:
    return {k: v for k, v in candidates.guess_mapping(columns).items() if k not in _MAP_HIDDEN}


def _update_map_page(
    request: Request, info: Any, up: ImportUpload, *, form: dict[str, str],
    error: str | None = None, status_code: int = 200, guess: dict[str, int] | None = None,
) -> Response:  # fmt: skip
    """Column mapping and field choice of «Actualizar nodos existentes»."""
    guess = guess if guess is not None else node_update.guess_mapping(up.columns)
    ticked = [k for k in node_update.FIELDS if form.get(f"field_{k}") == "1"] or (
        node_update.default_fields(guess) if "identifier" not in form or error is None else []
    )
    if form.get("posted") == "1":  # the operator's own choice (possibly none) after an error
        ticked = [k for k in node_update.FIELDS if form.get(f"field_{k}") == "1"]
    console_on = get_state(request).modules.get("cli") is not None
    # a console sheet may name some nodes only by their name
    ident_columns = {"cur_ip", "cur_name"} <= guess.keys()
    if (
        form.get("posted") != "1"
        and "console_server" in guess
        and ident_columns
        and (form.get("identifier") != "name")
    ):
        form = {**form, "identifier": "auto"}
    return render(
        request,
        "discovery/bulk_map.html",
        info,
        console_on=console_on,
        can_console_name=update_routes.can_set_console_name(request, info),
        up=up,
        sample=up.rows[:5],
        targets=node_update.TARGETS,
        ident_targets=node_update.IDENT_TARGETS,
        update_fields=node_update.FIELDS,
        ticked=set(ticked),
        guess=guess,
        mode="update",
        carried=form,
        identifiers=node_update.IDENTIFIERS,
        sites=[],
        rules={},
        roles=[],
        secret_columns=candidates.secret_columns(up.columns),
        error=error,
        status_code=status_code,
    )


def _mode_of(form: Any) -> str:
    return str(form.get("mode")) if form.get("mode") in ("pops", "update") else "nodes"


def _update_options(form: dict[str, str], up: ImportUpload) -> node_update.UpdateOptions:
    mapping = {
        t: int(form[f"map_{t}"])
        for t in node_update.TARGETS
        if form.get(f"map_{t}", "").isdigit() and int(form[f"map_{t}"]) < len(up.columns)
    }
    return node_update.UpdateOptions(
        identifier=form.get("identifier", "ip"),
        fields=tuple(k for k in node_update.FIELDS if form.get(f"field_{k}") == "1"),
        mapping=mapping,
    )


async def _update_preview(
    request: Request, db: DB, info: Adder, upload_id: str, form: dict[str, str]
) -> Response:
    """The «actualizar nodos existentes» operation of the import: the same upload and column
    mapping, and its own preview (changes of existing nodes). Raises ``CandidateError`` so the
    mapping page shows it."""
    update_routes.require_edit(request, info)
    up = await db.get(ImportUpload, upload_id)
    if up is None:
        raise HTTPException(404, "La carga expiró: suba el archivo otra vez.")
    options = _update_options(form, up)
    if set(options.fields) & set(node_update.CONSOLE_FIELDS) and (
        get_state(request).modules.get("cli") is None
    ):
        raise node_update.UpdateError("La consola SAFE necesita el módulo CLI activo.")
    async with db.begin_nested():
        batch, summary = await node_update.preview(
            db, upload_id, options, user_id=info.user.id,
            can_set_console_name=update_routes.can_set_console_name(request, info),
        )  # fmt: skip
    await audit_action(
        request, db, "candidate.preview", object_type="candidate_batch", object_id=batch,
        summary=f"Actualizar nodos existentes: vista previa de {summary['rows']} filas",
        after={**summary, "fields": list(options.fields), "identifier": options.identifier},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}?mode=update", status_code=303)


@pages.get("/bulk/map/{upload_id}")
async def bulk_map(request: Request, db: DB, info: Adder, upload_id: str) -> Response:
    up = await db.get(ImportUpload, upload_id)
    if up is None:
        raise HTTPException(404, "La carga expiró: suba el archivo otra vez.")
    _own(info, up.user_id)
    if _mode_of(request.query_params) == "update":
        update_routes.require_edit(request, info)
        return _update_map_page(request, info, up, form=dict(request.query_params))
    return render(
        request,
        "discovery/bulk_map.html",
        info,
        up=up,
        sample=up.rows[:5],
        targets=_map_targets(),
        guess=_map_guess(up.columns),
        mode="pops" if request.query_params.get("mode") == "pops" else "nodes",
        carried=dict(request.query_params),
        sites=await _bulk_sites(db),
        **await _bulk_choices(db) | {"rules": _carried_rules(dict(request.query_params))},
        roles=list(inv.NodeRole),
        secret_columns=candidates.secret_columns(up.columns),
    )


@pages.post("/bulk/map/{upload_id}", dependencies=[CSRF])
async def bulk_map_apply(request: Request, db: DB, info: Adder, upload_id: str) -> Response:
    raw_form = await request.form()
    form = {k: v for k, v in raw_form.items() if isinstance(v, str)}
    up = await db.get(ImportUpload, upload_id)
    if up is None:
        raise HTTPException(404, "La carga expiró: suba el archivo otra vez.")
    _own(info, up.user_id)
    if _mode_of(form) == "update":
        form["posted"] = "1"
        try:
            return await _update_preview(request, db, info, upload_id, form)
        except candidates.CandidateError as exc:
            # the savepoint already undid the preview; a full rollback would expire the session user
            up2 = await db.get(ImportUpload, upload_id)
            if up2 is None:
                raise HTTPException(404, "La carga expiró: suba el archivo otra vez.") from None
            return _update_map_page(
                request, info, up2, form=form, error=str(exc), status_code=400,
                guess=_update_options(form, up2).mapping,
            )  # fmt: skip
    mapping = {
        t: int(form[f"map_{t}"])
        for t in _map_targets()
        if form.get(f"map_{t}", "").isdigit() and int(form[f"map_{t}"]) < len(up.columns)
    }
    form.setdefault("extract", "0")  # a checkbox: absent means off on this page
    options = _options_from(form, mapping)
    try:
        async with db.begin_nested():
            batch, summary = await candidates.preview_mapped(
                db, upload_id, _with_console(request, info, options), user_id=info.user.id
            )
    except candidates.CandidateError as exc:
        return render(
            request,
            "discovery/bulk_map.html",
            info,
            up=up,
            sample=up.rows[:5],
            targets=_map_targets(),
            guess=mapping,
            mode=options.mode,
            carried=form,
            sites=await _bulk_sites(db),
            **await _bulk_choices(db) | {"rules": _carried_rules(form)},
            roles=list(inv.NodeRole),
            secret_columns=candidates.secret_columns(up.columns),
            error=str(exc),
            status_code=400,
        )
    await audit_action(
        request,
        db,
        "candidate.preview",
        object_type="candidate_batch",
        object_id=batch,
        summary=f"Importación Excel: vista previa de {summary['rows']} filas",
        after=dict(summary),  # counts and the file hash, never row contents
    )
    await db.commit()
    return RedirectResponse(
        f"/m/discovery/bulk/{batch}?mode={options.mode}&discover={int(options.discover)}",
        status_code=303,
    )


@pages.get("/bulk/template-update.csv")
async def bulk_update_template(request: Request, info: Adder) -> Response:
    update_routes.require_edit(request, info)
    header = ",".join(node_update.template_columns())
    return Response(
        header + "\n",
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="plantilla-actualizar-nodos.csv"'},
    )


@pages.get("/bulk/template-console.csv")
async def bulk_console_template(request: Request, info: Adder) -> Response:
    """The sheet to assign SAFE consoles to existing nodes: header only."""
    update_routes.require_edit(request, info)
    header = ",".join(node_update.console_template_columns())
    return Response(
        "\ufeff" + header + "\r\n",
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="plantilla-consolas-safe.csv"'},
    )


@pages.get("/bulk/template.csv")
async def bulk_template(_info: Adder) -> Response:
    """The import template: the exact columns the system recognises, in a fixed order."""
    return Response(
        import_template.csv_text(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="plantilla_importacion_nodos.csv"'},
    )


@pages.get("/bulk")
async def bulk(request: Request, db: DB, info: Adder) -> Response:
    form = {k: v for k, v in request.query_params.items() if k in ("mode", "identifier")}
    if _mode_of(form) == "update":
        update_routes.require_edit(request, info)
    return await _bulk_form(request, db, info, form=form, mode=_mode_of(form))


@pages.post("/bulk", dependencies=[CSRF])
async def bulk_preview(request: Request, db: DB, info: Adder) -> Response:
    raw = await request.form()
    form = {k: v for k, v in raw.items() if isinstance(v, str)}
    text = form.get("list", "")
    upload = raw.get("file")
    if upload is not None and not isinstance(upload, str) and upload.filename:
        if upload.filename.lower().endswith((".xlsx", ".xlsm")):
            return await _stage_workbook(request, db, info, upload, form)
        data = await upload.read(MAX_BULK_BYTES + 1)
        if len(data) > MAX_BULK_BYTES:
            return await _bulk_form(
                request, db, info, form=form, error="El archivo supera 2 MB.", status_code=400
            )
        text = data.decode("utf-8-sig", errors="replace")
    try:
        sheet = candidates.sheet_from_text(text)
    except candidates.CandidateError as exc:
        return await _bulk_form(request, db, info, form=form, error=str(exc), status_code=400)
    upload_id = await candidates.stage_upload(db, sheet, user_id=info.user.id)
    await audit_action(
        request, db, "candidate.upload", object_type="import_upload", object_id=upload_id,
        summary=f"Lista recibida: {len(sheet.rows)} filas, {len(sheet.columns)} columnas",
        after={"rows": len(sheet.rows), "columns": len(sheet.columns), "sha256": sheet.sha256},
    )  # fmt: skip
    if _mode_of(form) == "update":  # always through the mapping screen: the fields are chosen there
        update_routes.require_edit(request, info)
        await db.commit()
        return RedirectResponse(
            f"/m/discovery/bulk/map/{upload_id}?{_carry(form)}", status_code=303
        )
    mapping = candidates.guess_mapping(sheet.columns)
    options = _options_from(form, mapping)
    known = set(mapping.values())
    unknown = [c for i, c in enumerate(sheet.columns) if i not in known and c]
    ready = not unknown and (
        "pop" in mapping
        if options.mode == "pops"
        else ("ip" in mapping and ("pop" in mapping or options.default_pop_id))
    )
    if not ready:  # a column that is not recognised (or no POP): the operator maps it
        await db.commit()
        return RedirectResponse(
            f"/m/discovery/bulk/map/{upload_id}?{_carry(form)}", status_code=303
        )
    try:
        async with db.begin_nested():
            batch, summary = await candidates.preview_mapped(
                db, upload_id, _with_console(request, info, options), user_id=info.user.id
            )
    except candidates.CandidateError as exc:
        await db.rollback()
        return await _bulk_form(request, db, info, form=form, error=str(exc), status_code=400)
    await audit_action(
        request, db, "candidate.preview", object_type="candidate_batch", object_id=batch,
        summary=f"Importación: vista previa de {summary['rows']} filas",
        after=dict(summary),
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(
        f"/m/discovery/bulk/{batch}?mode={options.mode}&discover={int(options.discover)}",
        status_code=303,
    )


_own = ownership.own
_own_batch = ownership.own_batch


def _with_console(
    request: Request, info: auth.SessionInfo, options: candidates.ImportOptions
) -> candidates.ImportOptions:
    state = get_state(request)
    role = UserRole(info.user.role)
    return replace(
        options,
        console_active=state.modules.get("cli") is not None,
        can_assign_console=role.at_least(state.permissions["core.inventory.edit"]),
        can_register_console=update_routes.can_set_console_name(request, info),
        can_name_console=update_routes.can_set_console_name(request, info),
    )


def _options_from(form: dict[str, str], mapping: dict[str, int]) -> candidates.ImportOptions:
    """The import options of a posted form (same fields on the paste and the mapping pages)."""
    return candidates.ImportOptions(
        mode="pops" if form.get("mode") == "pops" else "nodes",
        extract=form.get("extract", "1") != "0",
        on_existing="update" if form.get("on_existing") == "update" else "skip",
        default_role=form.get("role") or inv.NodeRole.OTHER.value,
        discover=form.get("no_discovery") != "1",
        overwrite_coords=form.get("overwrite_coords") == "1",
        default_pop_id=_opt_int(form.get("site_id")),
        default_snmp_id=_opt_int(form.get("snmp1")),
        default_snmp_alt_id=_opt_int(form.get("snmp2")),
        default_cli_id=_opt_int(form.get("cli1")),
        default_cli_alt_id=_opt_int(form.get("cli2")),
        default_protocol=form.get("protocolo", ""),
        default_rules=tuple(monpolicy.rules_from_form(form)),
        policy_id=_opt_int(form.get("policy_id")),
        mapping=mapping,
    )


def _carry(form: dict[str, str]) -> str:
    """The batch's choices, kept in the query string while the operator maps the columns."""
    from urllib.parse import urlencode

    keep = (
        "mode", "site_id", "role", "overwrite_coords", "no_discovery", "on_existing", "identifier",
        "snmp1", "snmp2", "cli1", "cli2", "protocolo", "policy_id",
    )  # fmt: skip
    rules = {k: v for k, v in form.items() if k.startswith(monpolicy.FORM_PREFIXES) and v}
    return urlencode({**{k: form[k] for k in keep if form.get(k)}, **rules})


@pages.get("/bulk/{batch}")
async def bulk_batch(request: Request, db: DB, info: Adder, batch: str) -> Response:
    rows = await candidates.batch_rows(db, batch)
    if not rows:
        raise HTTPException(404, "Carga no encontrada.")
    await _own_batch(db, info, batch)  # every row counts, not just the first
    if rows[0].source == node_update.SOURCE:  # an update of existing nodes has its own preview
        update_routes.require_edit(request, info)
        return await update_routes.preview_page(request, db, info, batch, rows)
    qp = request.query_params
    shown = [r for r in rows if not qp.get("status") or r.status == qp["status"]]
    per_page = 100
    page = max(1, int(qp["page"])) if qp.get("page", "").isdigit() else 1
    mapped = any((r.data or {}).get("kind") for r in rows)
    policy_ids = {row.data["policy_id"] for row in rows if (row.data or {}).get("policy_id")}
    policy_names = (
        list(
            await db.scalars(
                select(MonitoringPolicy.name).where(MonitoringPolicy.id.in_(policy_ids))
            )
        )
        if policy_ids
        else []
    )
    return render(
        request,
        "discovery/bulk_preview.html",
        info,
        batch=batch,
        rows=shown[(page - 1) * per_page : page * per_page],
        counts=candidates.counts(rows),
        console_columns=any((r.data or {}).get("console") for r in rows),
        mapped=mapped,
        summary=candidates.import_summary(rows) if mapped else {},
        status_filter=qp.get("status", ""),
        page=page,
        pages=max(1, (len(shown) + per_page - 1) // per_page),
        total=len(shown),
        no_site=sum(
            1
            for r in rows
            if r.status == candidates.Status.INVALID and not (r.data or {}).get("nemonico")
        ),
        site_choices=list(
            (
                await db.execute(
                    select(Site)
                    .where(Site.nemonico.is_not(None))
                    .order_by(Site.nemonico)
                    .limit(2000)
                )
            ).scalars()
        ),
        discover=qp.get("discover") == "1",
        mode=qp.get("mode", "nodes"),
        **await _gap_context(db, batch, rows, qp),
        batch_label=_batch_label(rows),
        policy_names=policy_names,
        has_policy=any(
            (r.data or {}).get("policy_id") or (r.data or {}).get("rules")
            for r in rows
            if r.status == candidates.Status.PENDING
        ),
        **await _alert_context(request, db, batch, info),
    )


async def _gap_context(db: Any, batch: str, rows: list[Any], qp: Any) -> dict[str, Any]:
    """The coverage table of the preview (what the catalog can monitor, per vendor of the batch) and
    the OID items already defined for the batch."""
    from ztnms.core.models import BatchCustomItem
    from ztnms.modules.discovery import capabilities

    pending = [
        r
        for r in rows
        if r.status == candidates.Status.PENDING and (r.data or {}).get("kind") == "node"
    ]
    vendors = sorted(
        {(r.data.get("hint_vendor") or "").strip() for r in pending if r.data.get("hint_vendor")}
    )
    if any(not (r.data.get("hint_vendor") or "").strip() for r in pending):
        vendors.append(capabilities.ANY)
    cat = load_catalog(default_profiles_dir())
    table = capabilities.coverage(cat, load_base(cat.source), vendors) if pending else {}
    items = list(
        (
            await db.execute(
                select(BatchCustomItem)
                .where(BatchCustomItem.batch == batch)
                .order_by(BatchCustomItem.id)
            )
        ).scalars()
    )
    return {
        "coverage": table,
        "requested": [(k, label) for k, label, _w in capabilities.REQUESTED],
        "vendors": vendors,
        "batch_items": items,
        "sample_ips": [str(r.mgmt_ip) for r in pending[:20] if r.mgmt_ip],
        "value_types": custom_items.VALUE_TYPE_LABELS,
        "gap_of": capabilities.GAP_CATEGORY,
        "item_error": qp.get("item_error", ""),
        "item_saved": qp.get("item_saved", ""),
        "gap": qp.get("gap", ""),
    }


def _batch_label(rows: list[Any]) -> str:
    """A readable name for a batch: «Importación del 15-nov (120 filas)»."""
    if not rows:
        return ""
    when = min(r.created_at for r in rows)
    months = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
    return f"Importación del {when.day}-{months[when.month - 1]} ({len(rows)} filas)"


async def _alert_context(request: Request, db: Any, batch: str, info: Any) -> dict[str, Any]:
    """The alert thresholds of this batch (layer «lote»), only when the alerting module is on."""
    state = get_state(request)
    if "alerting" not in state.modules.names:
        return {"alert_on": False}
    from ztnms.core.models import AlertRule
    from ztnms.modules.alerting import rules as ar

    try:
        metrics = sorted({r.metric for r in ar.load_defaults()})
    except ar.RulesFileError:
        metrics = []
    found = list(
        (
            await db.execute(
                select(AlertRule)
                .where(AlertRule.scope_kind == "lote", AlertRule.scope_value == batch)
                .order_by(AlertRule.id)
            )
        ).scalars()
    )
    qp = request.query_params
    return {
        "alert_on": True,
        "alert_rules": found,
        "alert_metrics": metrics,
        "alert_can": UserRole(info.user.role).at_least(state.permissions["alerting.rules"]),
        "alert_error": qp.get("alert_error", ""),
        "alert_saved": qp.get("alert_saved", ""),
    }


def _item_form(form: dict[str, str]) -> custom_items.ItemSpec:
    return custom_items.validate(
        form.get("name", ""), form.get("oid", ""), form.get("value_type", "gauge"),
        form.get("unit", ""), form.get("interval_s", "300") or "300",
    )  # fmt: skip


@pages.post("/bulk/{batch}/items/test", dependencies=[CSRF])
async def bulk_item_test(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """A read-only SNMP GET of the OID against one node of the batch, before saving the item."""
    await _own_batch(db, info, batch)
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    message, ok, value = "", False, ""
    try:
        spec = _item_form(form)
        rows = await candidates.batch_rows(db, batch)
        row = next((r for r in rows if r.mgmt_ip and str(r.mgmt_ip) == form.get("sample")), None)
        if row is None:
            raise custom_items.CustomItemError("Elija un nodo del lote para la lectura de prueba.")
        cred_id = (row.data or {}).get("credential_id") or await inv.get_default_credential_id(db)
        cred = await db.get(SnmpCredential, int(cred_id)) if cred_id else None
        if cred is None:
            raise custom_items.CustomItemError("El lote no tiene credencial SNMP para probar.")
        profile = inv.decrypt_profile(get_box(request), cred)
        async with SnmpClient(str(row.mgmt_ip), profile, timeout=3.0, retries=0) as client:
            got = await client.get([spec.oid])
        raw = got.get(spec.oid)
        if raw is None:
            message = f"{row.mgmt_ip} respondió, pero no tiene ese OID."
        else:
            ok, value = True, str(raw)[:120]
            message = f"{row.mgmt_ip} devolvió «{value}»."
    except custom_items.CustomItemError as exc:
        message = str(exc)
    except SnmpError as exc:
        message = f"Sin respuesta: {exc.message}"
    except (TimeoutError, OSError):
        message = "Sin respuesta: tiempo de espera agotado."
    await audit_action(
        request, db, "batch_item.test", object_type="candidate_batch", object_id=batch,
        summary=f"Lectura de prueba de «{form.get('name', '')}»: {'ok' if ok else 'sin dato'}",
    )  # fmt: skip
    await db.commit()
    return render(request, "discovery/_item_test.html", info, ok=ok, message=message, value=value)


@pages.post("/bulk/{batch}/items", dependencies=[CSRF])
async def bulk_item_add(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """Save an OID item for the batch. It never blocks confirming the rest of the batch."""
    await _own_batch(db, info, batch)
    from ztnms.core.models import BatchCustomItem
    from ztnms.modules.discovery import capabilities

    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    base = f"/m/discovery/bulk/{batch}?mode=nodes&discover=1"
    try:
        spec = _item_form(form)
        if not await candidates.batch_rows(db, batch):
            raise custom_items.CustomItemError("Carga no encontrada.")
        exists = (
            await db.execute(
                select(BatchCustomItem.id).where(
                    BatchCustomItem.batch == batch, BatchCustomItem.name == spec.name
                )
            )
        ).scalar_one_or_none()
        if exists is not None:
            raise custom_items.CustomItemError("Ya hay un ítem con ese nombre en este lote.")
    except custom_items.CustomItemError as exc:
        from urllib.parse import quote

        return RedirectResponse(f"{base}&item_error={quote(str(exc))}", status_code=303)
    verified = form.get("verified_value", "")
    db.add(
        BatchCustomItem(
            batch=batch, name=spec.name, oid=spec.oid, value_type=spec.value_type, unit=spec.unit,
            interval_s=spec.interval_s,
            gap_category=capabilities.GAP_CATEGORY.get(form.get("gap", "")) or None,
            verified=bool(verified), verified_value=verified[:120] or None,
            created_by=info.user.id,
        )
    )  # fmt: skip
    await audit_action(
        request, db, "batch_item.create", object_type="candidate_batch", object_id=batch,
        summary=f"Ítem por OID «{spec.name}» definido para el lote "
        + ("(verificado)" if verified else "(no verificado)"),
        after={"name": spec.name, "oid": spec.oid, "verified": bool(verified)},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(f"{base}&item_saved=1", status_code=303)


# --- «what to monitor» of ONE node (the same blocks as the import preview) -----------------------


async def _node_monitor_page(
    request: Request, db: Any, info: Any, node: Node, **msg: Any
) -> Response:
    """The fragment of the node page: the category table (prefilled with the node's rules), what the
    node's catalog covers, and the OID item form. Reuses the import's partials."""
    from ztnms.core.models import CatalogItem, MonitoredItem
    from ztnms.core.policy import Category

    raw = (node.attrs or {}).get("monitor_rules") or []
    rules = {v.category: v for v in monpolicy.views_from_dicts(raw)}
    if not raw:
        for policy_id in await monpolicy.bindings_for_node(db, node):
            for rule in await monpolicy.rules_of(db, policy_id):
                rules.setdefault(rule.category, rule)
    rows = (
        await db.execute(
            select(CatalogItem.metric_key, CatalogItem.category, CatalogItem.origin,
                   CatalogItem.attrs, CatalogItem.oid, CatalogItem.unit, MonitoredItem.last_value)
            .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
            .where(CatalogItem.node_id == node.id, CatalogItem.gone_at.is_(None))
        )
    ).all()  # fmt: skip
    mine = [(m, c) for m, c, o, _a, _oid, _u, _v in rows if o == "discovery"]
    states = capabilities.node_states(
        [(c, m, u, a, v) for m, c, o, a, _oid, u, v in rows if o == "discovery"]
    )
    customs = [
        (a or {}, oid or f"CLI: {(a or {}).get('cli_key', '')}", m)
        for m, _c, o, a, oid, _u, _v in rows
        if o == "custom"
    ]
    return render(
        request, "discovery/node_monitor.html", info, node=node, rules=rules, states=states,
        categories=list(Category), requested=[(k, v) for k, v, _w in capabilities.REQUESTED],
        columns=[capabilities.NODE_COLUMN], coverage=capabilities.node_coverage(mine),
        gap_of=capabilities.GAP_CATEGORY, customs=customs, sample_ips=[str(node.mgmt_ip)],
        value_types=custom_items.VALUE_TYPE_LABELS, gap=request.query_params.get("gap", ""),
        cli_keys=cli_items.offered(_node_cli_spec(node)), cli_modes=cli_items.MODES,
        cli_min=cli_items.MIN_CLI_INTERVAL_S,
        **msg,
    )  # fmt: skip


@pages.get("/fragments/node/{node_id}/monitor")
async def node_monitor_fragment(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    return await _node_monitor_page(request, db, info, node)


@pages.post("/nodes/{node_id}/monitor", dependencies=[CSRF])
async def node_monitor_save(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """Save what this node monitors (the selectors of a monitoring policy); activates it now."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    rules = monpolicy.rules_from_form(await request.form())
    try:
        monpolicy.views_from_dicts(rules)  # validates the selectors
    except (monpolicy.MonPolicyError, ValueError) as exc:
        return await _node_monitor_page(request, db, info, node, error=str(exc))
    attrs = dict(node.attrs or {})
    attrs["monitor_rules"] = rules
    who = actor(request)  # these rules are this person's decision from now on
    attrs["monitor_authorized"] = {
        "user_id": who.user_id,
        "name": who.username,
        "at": datetime.now(UTC).isoformat(),
    }
    if not attrs.get("import_batch"):
        attrs.pop("import_review", None)
    node.attrs = attrs
    activated = await monpolicy.apply_node_categories(db, node, user_id=info.user.id)
    await audit_action(
        request, db, "node.monitor", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: qué monitorear guardado ({len(rules)} categorías, "
        f"{activated} ítems activados)",
        after={"categories": [r["category"] for r in rules], "activated": activated},
    )  # fmt: skip
    await db.commit()
    return await _node_monitor_page(request, db, info, node, saved=f"{activated} ítems activados.")


ITEMS_PER_PAGE = 50


async def _node_item_rows(
    db: Any, node: Node, category: str, *, q: str = "", page: int = 1, only_id: int | None = None
) -> tuple[list[dict[str, Any]], int]:
    """The items of one category of this node's catalog with their state: what the node's saved
    rule would activate, and what is monitored now. Never an OID: the operator reads names."""
    from ztnms.core.models import CatalogItem, MonitoredItem, NodeComponent

    rules = {
        v.category: v
        for v in monpolicy.views_from_dicts((node.attrs or {}).get("monitor_rules") or [])
    }
    include, exclude = monpolicy.overrides_of(node.attrs)
    stmt = (
        select(CatalogItem, MonitoredItem, NodeComponent)
        .outerjoin(MonitoredItem, MonitoredItem.catalog_item_id == CatalogItem.id)
        .outerjoin(NodeComponent, NodeComponent.id == CatalogItem.component_id)
        .where(CatalogItem.node_id == node.id, CatalogItem.gone_at.is_(None),
               CatalogItem.origin == "discovery", CatalogItem.category == category)
        .order_by(CatalogItem.metric_key, NodeComponent.name, CatalogItem.instance)
    )  # fmt: skip
    if only_id is not None:
        stmt = stmt.where(CatalogItem.id == only_id)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            CatalogItem.metric_key.ilike(like)
            | CatalogItem.instance.ilike(like)
            | NodeComponent.name.ilike(like)
        )
    total = int(
        (
            await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
        ).scalar_one()
    )
    stmt = stmt.limit(ITEMS_PER_PAGE).offset((page - 1) * ITEMS_PER_PAGE)
    rows = []
    for item, mon, comp in (await db.execute(stmt)).all():
        key = monpolicy.item_key(item)
        rows.append({
            "id": item.id, "metric": item.metric_key, "name": (comp.name if comp else None) or item.instance or "",  # noqa: E501
            "unit": item.unit or "", "star": item.recommended, "on": mon is not None,
            "default": monpolicy.item_default(rules.get(item.category), item, comp, mon),
            "changed": key in include or key in exclude,
        })  # fmt: skip
    return rows, total


@pages.get("/fragments/node/{node_id}/monitor/items")
async def node_monitor_items(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """The items of one category, to tick or untick one by one (HTMX, paginated and filterable)."""
    from ztnms.core.policy import Category

    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    category = request.query_params.get("category", "")
    if category not in {c.value for c in Category}:
        raise HTTPException(422, "Categoría inválida.")
    qp = request.query_params
    page = int(qp["page"]) if qp.get("page", "").isdigit() and int(qp["page"]) > 0 else 1
    q = qp.get("q", "")
    rows, total = await _node_item_rows(db, node, category, q=q, page=page)
    return render(
        request, "discovery/_node_items.html", info, node=node, category=category, rows=rows,
        total=total, page=page, pages=max(1, -(-total // ITEMS_PER_PAGE)), q=q,
    )  # fmt: skip


@pages.post("/nodes/{node_id}/monitor/item", dependencies=[CSRF])
async def node_monitor_item(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """Tick or untick ONE catalog item of this node; applies now and is audited."""
    from ztnms.core.models import CatalogItem

    node = await db.get(Node, node_id)
    form = await request.form()
    item_id = str(form.get("item_id") or "")
    item = await db.get(CatalogItem, int(item_id)) if item_id.isdigit() else None
    if node is None or item is None or item.node_id != node.id or item.origin != "discovery":
        raise HTTPException(404, "Ítem no encontrado en este nodo.")
    want = bool(form.get("on"))
    await monpolicy.set_item_choice(db, node, item, want, user_id=info.user.id)
    await audit_action(
        request, db, "node.monitor_item", object_type="node", object_id=node.id,
        summary=f"Nodo {node.mgmt_ip}: {item.metric_key} {item.instance or ''} "
        f"{'activado' if want else 'desactivado'} a mano",
        after={"metric": item.metric_key, "instance": item.instance, "monitored": want},
    )  # fmt: skip
    await db.commit()
    rows, _ = await _node_item_rows(db, node, item.category, only_id=item.id)
    return render(request, "discovery/_node_item_row.html", info, node=node, r=rows[0])


@pages.post("/nodes/{node_id}/items/test", dependencies=[CSRF])
async def node_item_test(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """A read-only SNMP GET of the OID against this node, before saving the item."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    message, ok, value = "", False, ""
    try:
        spec = _item_form(form)
        eff = await inv.effective_profile(
            db, get_box(request), node_cred_id=node.snmp_credential_id, site_id=node.site_id,
            role=node.role,
        )  # fmt: skip
        if eff is None:
            raise custom_items.CustomItemError("El nodo no tiene perfil SNMP para probar.")
        async with SnmpClient(str(node.mgmt_ip), eff.profile, timeout=3.0, retries=0) as client:
            got = await client.get([spec.oid])
        raw = got.get(spec.oid)
        if raw is None:
            message = f"{node.mgmt_ip} respondió, pero no tiene ese OID."
        else:
            ok, value = True, str(raw)[:120]
            message = f"{node.mgmt_ip} devolvió «{value}»."
    except custom_items.CustomItemError as exc:
        message = str(exc)
    except SnmpError as exc:
        message = f"Sin respuesta: {exc.message}"
    except (TimeoutError, OSError):
        message = "Sin respuesta: tiempo de espera agotado."
    await audit_action(
        request, db, "node_item.test", object_type="node", object_id=node.id,
        summary=f"Lectura de prueba de «{form.get('name', '')}» en {node.mgmt_ip}: "
        f"{'ok' if ok else 'sin dato'}",
    )  # fmt: skip
    await db.commit()
    return render(request, "discovery/_item_test.html", info, ok=ok, message=message, value=value)


@pages.post("/nodes/{node_id}/items", dependencies=[CSRF])
async def node_item_add(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """Define an OID item on this node: it joins its catalog (origin custom) and is monitored."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        spec = _item_form(form)
        created = await custom_items.add_to_node(db, node, spec, user_id=info.user.id)
        if created is None:
            raise custom_items.CustomItemError("Este nodo ya tiene un ítem con ese nombre.")
    except custom_items.CustomItemError as exc:
        return await _node_monitor_page(request, db, info, node, item_error=str(exc))
    verified = form.get("verified_value", "")
    await audit_action(
        request, db, "node_item.create", object_type="node", object_id=node.id,
        summary=f"Ítem por OID «{spec.name}» definido en {node.mgmt_ip} "
        + ("(verificado)" if verified else "(no verificado)"),
        after={"name": spec.name, "oid": spec.oid, "verified": bool(verified)},
    )  # fmt: skip
    await db.commit()
    return await _node_monitor_page(
        request, db, info, node, item_saved=f"Ítem «{spec.name}» agregado y en monitoreo."
    )


def _node_cli_spec(node: Node) -> Any:
    from ztnms.modules.discovery.service import catalog

    profile = catalog().get(node.profile_id or "")
    return profile.cli if profile else None


def _cli_form(node: Node, form: dict[str, str]) -> cli_items.CliItemSpec:
    return cli_items.validate(
        _node_cli_spec(node), form.get("name", ""), form.get("cli_key", ""),
        form.get("regex", ""), form.get("mode", "valor"), form.get("value_type", "gauge"),
        form.get("unit", ""), form.get("interval_s", "300") or "300",
    )  # fmt: skip


@pages.post("/nodes/{node_id}/items/cli/test", dependencies=[CSRF])
async def node_cli_item_test(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """Try the regex: on a pasted output, or by running the (allowed, read-only) command once."""
    from ztnms.modules.cli import service as cli_service
    from ztnms.modules.cli.access import CliNotConfiguredError
    from ztnms.web.audit import actor

    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    message, ok, value, live = "", False, "", not form.get("sample_output", "").strip()
    try:
        spec = _cli_form(node, form)
        output = form.get("sample_output", "")
        if live:
            cli = _node_cli_spec(node)
            result = (
                await cli_service.run_commands(
                    db,
                    get_state(request).settings,
                    node,
                    cli,
                    [spec.key],
                    use="item",
                    actor=actor(request),
                )
            )[0]
            if not result.ok:
                raise custom_items.CustomItemError(f"El comando falló: {result.error}")
            output = result.output
        got = await cli_items.extract_bounded_async(output, spec.regex, spec.mode, spec.value_type)
        if got is None:
            message = "La expresión no encontró nada en la salida."
        else:
            ok, value = True, str(got)[:120]
            message = f"Extrae «{value}»" + (
                f" de {node.mgmt_ip}." if live else " de la salida pegada."
            )
    except custom_items.CustomItemError as exc:
        message = str(exc)
    except (CliNotConfiguredError, cli_service.CliRefusedError) as exc:
        message = f"No se pudo leer por CLI: {exc}"
    await audit_action(
        request, db, "node_item.cli_test", object_type="node", object_id=node.id,
        summary=f"Prueba de «{form.get('name', '')}» ({form.get('cli_key', '')}) "
        f"en {node.mgmt_ip}: {'ok' if ok else 'sin dato'} "
        f"({'en vivo' if live else 'salida pegada'})",
    )  # fmt: skip
    await db.commit()
    return render(request, "discovery/_item_test.html", info, ok=ok, message=message, value=value)


@pages.post("/nodes/{node_id}/items/cli", dependencies=[CSRF])
async def node_cli_item_add(request: Request, db: DB, info: Adder, node_id: int) -> Response:
    """Define an item read from a command output: joins the node's catalog and is monitored."""
    node = await db.get(Node, node_id)
    if node is None:
        raise HTTPException(404, "Nodo no encontrado.")
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    try:
        spec = _cli_form(node, form)
        created = await cli_items.add_to_node(db, node, spec, user_id=info.user.id)
        if created is None:
            raise custom_items.CustomItemError("Este nodo ya tiene un ítem con ese nombre.")
    except custom_items.CustomItemError as exc:
        return await _node_monitor_page(request, db, info, node, cli_error=str(exc))
    await audit_action(
        request, db, "node_item.cli_create", object_type="node", object_id=node.id,
        summary=f"Ítem por comando «{spec.name}» ({spec.key}) definido en {node.mgmt_ip}",
        after={"name": spec.name, "command_key": spec.key, "mode": spec.mode, "regex": spec.regex},
    )  # fmt: skip
    await db.commit()
    return await _node_monitor_page(
        request, db, info, node, cli_saved=f"Ítem «{spec.name}» agregado y en monitoreo."
    )


@pages.post("/bulk/{batch}/probe", dependencies=[CSRF])
async def bulk_probe_start(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """The sample: one node per vendor/type. Each row then loads its own result (progress), so
    confirming the batch is never blocked by it."""
    await _own_batch(db, info, batch)
    from ztnms.modules.discovery import sample_probe

    rows = await candidates.batch_rows(db, batch)
    await audit_action(
        request, db, "batch_sample.probe", object_type="candidate_batch", object_id=batch,
        summary="Muestra del lote: verificación iniciada",
    )  # fmt: skip
    await db.commit()
    return render(
        request, "discovery/_probe_rows.html", info, batch=batch,
        sample=sample_probe.pick_sample(rows),
    )  # fmt: skip


@pages.post("/bulk/{batch}/probe/{row_id}", dependencies=[CSRF])
async def bulk_probe_row(
    request: Request, db: DB, info: Adder, batch: str, row_id: int
) -> Response:
    """Read-only look at ONE node of the sample with the credential the batch gives it."""
    await _own_batch(db, info, batch)
    from ztnms.modules.discovery import sample_probe

    sample = {r.id: r for r in sample_probe.pick_sample(await candidates.batch_rows(db, batch))}
    row = sample.get(row_id)
    if row is None:
        raise HTTPException(404, "Ese nodo no está en la muestra.")
    cred_id = (row.data or {}).get("credential_id") or await inv.get_default_credential_id(db)
    cred = await db.get(SnmpCredential, int(cred_id)) if cred_id else None
    if cred is None:
        result = sample_probe.ProbeResult(False, "El lote no tiene credencial SNMP.", [])
    else:
        result = await sample_probe.probe(
            str(row.mgmt_ip), inv.decrypt_profile(get_box(request), cred)
        )
    await audit_action(
        request, db, "batch_sample.probe", object_type="candidate_batch", object_id=batch,
        summary=f"Muestra del lote: {row.mgmt_ip} {'responde' if result.ok else 'sin respuesta'}",
    )  # fmt: skip
    await db.commit()
    return render(request, "discovery/_probe_row.html", info, row=row, result=result)


@pages.post("/bulk/{batch}/items/{item_id}/delete", dependencies=[CSRF])
async def bulk_item_delete(
    request: Request, db: DB, info: Adder, batch: str, item_id: int
) -> Response:
    await _own_batch(db, info, batch)
    from ztnms.core.models import BatchCustomItem

    row = await db.get(BatchCustomItem, item_id)
    if row is None or row.batch != batch:
        raise HTTPException(404, "Ítem no encontrado.")
    await audit_action(
        request, db, "batch_item.delete", object_type="candidate_batch", object_id=batch,
        summary=f"Ítem por OID «{row.name}» quitado del lote",
    )  # fmt: skip
    await db.delete(row)
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}?mode=nodes&discover=1", status_code=303)


def _preview_url(batch: str, form: dict[str, str], **extra: str) -> str:
    from urllib.parse import urlencode

    keep = {k: form[k] for k in ("status", "page", "mode", "discover") if form.get(k)}
    return f"/m/discovery/bulk/{batch}?" + urlencode({**keep, **extra})


@pages.post("/bulk/{batch}/rows/{row_id}/site", dependencies=[CSRF])
async def bulk_row_site(request: Request, db: DB, info: Adder, batch: str, row_id: int) -> Response:
    """Correct the site of one row of the preview (the result of the file's column, the nomenclature
    rules or the batch default is shown there and can be changed before confirming)."""

    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    await _own_batch(db, info, batch)
    row = await db.get(NodeCandidate, row_id)
    if (
        row is None
        or row.batch != batch
        or row.status not in (candidates.Status.PENDING, candidates.Status.INVALID)
    ):
        raise HTTPException(404, "Esa fila ya no se puede corregir.")
    before = (row.data or {}).get("nemonico")
    try:
        await candidates.set_row_site(db, row, form.get("nemonico", ""))
    except pops.PopError as exc:
        return RedirectResponse(
            _preview_url(batch, form, site_error=str(exc)[:200]), status_code=303
        )
    await audit_action(
        request, db, "candidate.site", object_type="candidate_batch", object_id=batch,
        summary=f"Importación: sitio de la línea {row.line_no} corregido",
        before={"nemonico": before}, after={"nemonico": (row.data or {}).get("nemonico")},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_preview_url(batch, form), status_code=303)


@pages.post("/bulk/{batch}/sites", dependencies=[CSRF])
async def bulk_rows_site(request: Request, db: DB, info: Adder, batch: str) -> Response:
    """Give one site to every row of the preview that has none."""
    await _own_batch(db, info, batch)
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    rows = [
        r
        for r in await candidates.batch_rows(db, batch)
        if r.status == candidates.Status.INVALID and not (r.data or {}).get("nemonico")
    ]
    try:
        for row in rows:
            await candidates.set_row_site(db, row, form.get("nemonico", ""))
    except pops.PopError as exc:
        await db.rollback()
        return RedirectResponse(
            _preview_url(batch, form, site_error=str(exc)[:200]), status_code=303
        )
    await audit_action(
        request, db, "candidate.site", object_type="candidate_batch", object_id=batch,
        summary=f"Importación: sitio {form.get('nemonico', '').upper()} para {len(rows)} filas",
        after={"rows": len(rows)},
    )  # fmt: skip
    await db.commit()
    return RedirectResponse(_preview_url(batch, form, site_set=str(len(rows))), status_code=303)


async def _authorize_load(request: Request, db: DB, batch: str, rows: list[Any]) -> None:
    """«Aplicar la política» of a load: its nodes do not exist yet, so the decision is recorded
    over the batch; each later activation names the node and this person."""
    pending = [r.data or {} for r in rows if r.status == candidates.Status.PENDING]
    chosen = Counter(int(d["policy_id"]) for d in pending if d.get("policy_id"))
    for policy_id, count in sorted(chosen.items()):
        await monpolicy.record_authorization(
            db, actor(request), via="confirmación de la carga",
            policy=await db.get(MonitoringPolicy, policy_id),
            scope_type="lote", scope_value=batch, node_ids=[], extra={"rows": count},
        )  # fmt: skip
    ruled = sum(1 for d in pending if d.get("rules"))
    if ruled:
        await monpolicy.record_authorization(
            db, actor(request), via="confirmación de la carga", policy=None,
            scope_type="lote", scope_value=batch, node_ids=[], extra={"rows": ruled},
        )  # fmt: skip


@pages.post("/bulk/{batch}/confirm", dependencies=[CSRF])
async def bulk_confirm(request: Request, db: DB, info: Adder, batch: str) -> Response:
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    rows = await candidates.batch_rows(db, batch)
    if not rows:
        raise HTTPException(404, "Carga no encontrada.")
    await _own_batch(db, info, batch)  # every row counts, not just the first
    updates = any(
        (row.data or {}).get("action") == "update"
        for row in rows
        if row.status == candidates.Status.PENDING
    )
    if updates and not UserRole(info.user.role).at_least(
        get_state(request).permissions["core.inventory.edit"]
    ):
        raise HTTPException(403, "Actualizar nodos existentes requiere editar el inventario.")
    consoles = any(
        (row.data or {}).get("console") for row in rows if row.status == candidates.Status.PENDING
    )
    if consoles and get_state(request).modules.get("cli") is None:
        raise HTTPException(400, "La consola SAFE necesita el módulo CLI activo.")
    # how the batch is incorporated (the buttons of the preview):
    #   review (default)  discover and keep the catalog; nothing new is activated until the operator
    #                     chooses what to monitor on the batch screen;
    #   policy            discover and apply the batch's saved selection by itself;
    #   create            only create the nodes. Without an action (older clients, the API) the
    #                     checkbox «discover» decides and nothing is held back, as before.
    action = form.get("action", "")
    if action in ("review", "policy", "create"):
        discover = action != "create"
        review = action == "review"
    else:
        discover, review = form.get("discover") == "1", False
    if action == "policy" and not any(
        (row.data or {}).get("policy_id")
        or (row.data or {}).get("rules")
        or (row.data or {}).get("named")
        for row in rows
        if row.status == candidates.Status.PENDING
    ):
        raise HTTPException(400, "Esta carga no tiene una política elegida para aplicar.")
    if action != "policy" and any((row.data or {}).get("policy_id") for row in rows):
        review = True
    if review:
        await candidates.mark_review(db, batch)
    if action != "policy":
        await candidates.mark_manual(db, batch)
    else:
        await candidates.clear_review_choice(db, batch)
        await _authorize_load(request, db, batch, rows)
    # an import can be thousands of rows: the worker runs it in the background
    try:
        job = await import_jobs.create_job(db, batch, user_id=info.user.id, discover=discover)
    except candidates.CandidateError as exc:
        raise HTTPException(400, str(exc)) from None
    # the thresholds written on the preview were drafts: they take effect only now
    published = await candidates.publish_batch_rules(db, batch)
    await audit_action(
        request,
        db,
        "candidate.confirm",
        object_type="candidate_batch",
        object_id=batch,
        summary=f"Importación confirmada: {job.total} filas en cola"
        + (" (con discovery escalonado)" if job.discover else " (sin lanzar discovery)")
        + (", a revisar antes de activar" if review else ""),
        after={
            "rows": job.total,
            "discovery": job.discover,
            "review": review,
            "batch_thresholds_published": published,
            **candidates.counts(rows),
        },
    )
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}/progress", status_code=303)


async def _batch_discovery(db: Any, batch: str) -> dict[str, Any]:
    """How the discovery of the batch nodes is going (complete, partial, failed, unfinished)."""
    from ztnms.core import batch_review

    found = await batch_review.nodes(db, batch)
    return {
        "disc": batch_review.counts(found),
        "disc_labels": batch_review.STATE_LABELS,
        "disc_total": len(found),
    }


async def _batch_ssh(db: Any, batch: str) -> dict[str, int]:
    """How many nodes of an import batch wait for their SSH identity to be verified (their CLI and
    LLDP wait; their SNMP discovery does not)."""
    from ztnms.core import ssh_hostkeys
    from ztnms.core.models import Node

    ids = [
        int(i)
        for (i,) in (
            await db.execute(select(Node.id).where(Node.attrs["import_batch"].astext == batch))
        ).all()
    ]
    st = await ssh_hostkeys.states(db, ids)
    return {
        "pending": sum(1 for v in st.values() if v in ("pending", "unregistered")),
        "changed": sum(1 for v in st.values() if v == "changed"),
        "verified": sum(1 for v in st.values() if v == "verified"),
    }


@pages.get("/bulk/{batch}/progress")
async def bulk_progress(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await _own_batch(db, info, batch)
    job = await import_jobs.latest_job(db, batch)
    if job is None:
        raise HTTPException(404, "No hay una importación en curso para esta carga.")
    page = (
        "discovery/_bulk_progress.html"
        if request.headers.get("HX-Request") == "true"
        else "discovery/bulk_progress.html"
    )
    return render(
        request, page, info, batch=batch, job=import_jobs.job_dict(job),
        ssh=await _batch_ssh(db, batch), **await _batch_discovery(db, batch),
    )  # fmt: skip


@pages.post("/bulk/{batch}/cancel", dependencies=[CSRF])
async def bulk_cancel(request: Request, db: DB, info: Adder, batch: str) -> Response:
    await _own_batch(db, info, batch)
    if await import_jobs.request_cancel(db, batch):
        await audit_action(
            request,
            db,
            "candidate.reject",
            object_type="candidate_batch",
            object_id=batch,
            summary="Importación: cancelación solicitada (lo ya creado se conserva)",
        )
    await db.commit()
    return RedirectResponse(f"/m/discovery/bulk/{batch}/progress", status_code=303)


@pages.post("/bulk/{batch}/discard", dependencies=[CSRF])
async def bulk_discard(request: Request, db: DB, info: Adder, batch: str) -> Response:
    from sqlalchemy import delete as sql_delete

    from ztnms.core.models import BatchCustomItem

    await _own_batch(db, info, batch)
    n = await candidates.reject(db, batch, user_id=info.user.id)
    await db.execute(sql_delete(BatchCustomItem).where(BatchCustomItem.batch == batch))
    dropped = await candidates.drop_batch_drafts(db, batch)  # its thresholds never took effect
    await audit_action(
        request,
        db,
        "candidate.reject",
        object_type="candidate_batch",
        object_id=batch,
        summary=f"Alta masiva descartada ({n} candidatos, {dropped} umbrales en borrador)",
    )
    await db.commit()
    return RedirectResponse("/m/discovery/bulk?discarded=1", status_code=303)


from ztnms.modules.discovery import update_routes  # noqa: E402
from ztnms.modules.discovery.batch_routes import batch_pages  # noqa: E402
from ztnms.modules.discovery.update_routes import update_pages  # noqa: E402

pages.include_router(batch_pages)
pages.include_router(update_pages)
