"""Command line entry point: ``ztnms <command>`` (also the container entry point).

Commands:
  run            run the process for ZTNMS_ROLE (api | migrate | poller | trapd | worker)
  migrate        apply migrations of the core and the active modules
  create-admin   create an admin user (password printed once, or read from stdin)
  check-secrets  decrypt the stored secrets with this service's key (0 ok, 1 failed, 3 no key)
  check-ready    exit 0 if the database is reachable and migrations are up to date
  preflight      before an update: which CLI access and traps it would stop honouring (read-only)
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Role, Settings, get_settings
from ztnms.core.logging import configure_logging, get_logger
from ztnms.core.modules import (
    LoadedModules,
    ModuleLoadError,
    ProcessRole,
    WorkerContext,
    WorkerSpec,
    load_modules,
)

log = get_logger("ztnms.cli")


def cmd_migrate(settings: Settings, modules: LoadedModules, _args: argparse.Namespace) -> int:
    from ztnms.core.migrations import upgrade

    branches = upgrade(settings, modules)
    log.info("migrations_applied", branches=branches)
    return asyncio.run(_after_upgrade(settings, modules))


async def _after_upgrade(settings: Settings, modules: LoadedModules) -> int:
    code = await _post_migrate(settings, modules)
    return code or await _owner_tasks(settings, modules)


async def _owner_tasks(settings: Settings, modules: LoadedModules) -> int:
    """What only the owner of the database can do: retention policies and the services' role."""
    from ztnms.core import db_roles, series
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.modules import WorkerContext

    name, password = settings.db_app_user, settings.db_app_password.get_secret_value()
    engine = create_engine(settings, pool_size=1)
    factory = create_session_factory(engine)
    try:
        async with factory() as db:
            await series.apply_policies(db, settings.retention_raw_days, settings.retention_1h_days)
            await db.commit()
        if "alerting" in modules.names:
            from ztnms.modules.alerting.worker import apply_retention

            await apply_retention(WorkerContext("alerting", settings, db=factory))
        if name or password:
            await db_roles.ensure_app_role(engine, name, password)
            log.info("app_role_ready", role=name)
        else:
            log.warning("app_role_not_configured", hint="the services use the database owner")
    except db_roles.RoleError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    return 0


async def _post_migrate(settings: Settings, modules: LoadedModules) -> int:
    """Run the modules' idempotent seed hooks (e.g. built-in MIBs) after all migrations."""
    from ztnms.core.db import create_engine, create_session_factory

    hooks = [(m.name, m.post_migrate) for m in modules.modules if m.post_migrate is not None]
    if not hooks:
        return 0
    engine = create_engine(settings, pool_size=1)
    try:
        factory = create_session_factory(engine)
        for name, hook in hooks:
            await hook(factory, settings)
            log.info("post_migrate_done", module=name)
    finally:
        await engine.dispose()
    return 0


def _run_api(settings: Settings, modules: LoadedModules) -> int:
    import uvicorn

    from ztnms.web.app import create_app

    app = create_app(settings, modules)
    uvicorn.run(
        app,
        host=settings.web_bind,
        port=settings.web_port,
        proxy_headers=True,
        forwarded_allow_ips="*" if settings.web_https else "127.0.0.1",
        log_config=None,  # keep our JSON logging
        access_log=False,
    )
    return 0


async def _run_workers(settings: Settings, modules: LoadedModules, role: ProcessRole) -> int:
    from ztnms.core.bus import PgBus
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.workers import CORE_MODULE, core_workers

    specs: list[tuple[str, WorkerSpec]] = [
        (CORE_MODULE, w) for w in core_workers(modules) if w.process_role is role
    ]
    specs += [(m.name, w) for m, w in modules.workers_for(role)]
    if not specs:
        log.info("no_workers_for_role", role=role.value, modules=list(modules.names))
        await asyncio.Event().wait()  # stay up so the container is not restarted in a loop
        return 0
    # the onboarding pipeline runs up to ZTNMS_DISCOVERY_MAX_PARALLEL nodes, one session each
    engine = create_engine(settings, pool_size=len(specs) + settings.discovery_max_parallel + 2)
    bus = PgBus(settings)
    factory = create_session_factory(engine)
    tasks: list[asyncio.Task[None]] = [
        asyncio.create_task(
            spec.factory(WorkerContext(module=name, settings=settings, db=factory, bus=bus)),
            name=f"{name}.{spec.name}",
        )
        for name, spec in specs
    ]
    log.info("workers_started", role=role.value, workers=[t.get_name() for t in tasks])
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            if task.exception():
                log.error("worker_failed", worker=task.get_name(), error=repr(task.exception()))
                return 1
        return 0
    finally:
        for task in tasks:
            task.cancel()
        await bus.close()
        await engine.dispose()


def cmd_run(settings: Settings, modules: LoadedModules, args: argparse.Namespace) -> int:
    role = Role(args.role) if args.role else settings.role
    if role is Role.API:
        return _run_api(settings, modules)
    if role is Role.MIGRATE:
        return cmd_migrate(settings, modules, args)
    return asyncio.run(_run_workers(settings, modules, ProcessRole(role.value)))


async def _create_admin(
    settings: Settings, username: str, password: str | None, if_none: bool
) -> int:
    from ztnms.core import auth
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.roles import UserRole

    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            if if_none and await auth.count_active_admins(db) > 0:
                print("Ya existe un administrador activo; no se creó otro.")
                return 0
            generated = password is None
            secret = password if password is not None else auth.generate_password()
            try:
                await auth.create_user(
                    db, username, secret, UserRole.ADMIN, must_change_password=True
                )
            except auth.AuthError as exc:
                print(f"Error: {exc}", file=sys.stderr)
                return 1
            await db.commit()
    finally:
        await engine.dispose()
    log.info("admin_created", username=username)
    # Printed (never logged) so the installer can show it once.
    print(f"Usuario administrador: {username}")
    if generated:
        print(f"Contraseña temporal:   {secret}")
    print("Deberá cambiar la contraseña en el primer ingreso.")
    return 0


async def _check_secrets(settings: Settings, expect: dict[str, str]) -> int:
    import json

    from ztnms.core import secrets_check
    from ztnms.core.crypto import CryptoError, SecretBox
    from ztnms.core.db import create_engine, create_session_factory

    try:
        box = SecretBox(settings.secret_key)
    except CryptoError as exc:
        print(json.dumps({"key": "absent", "error": str(exc)}))
        return 3  # this service was not given the key (by design for some roles)
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rep = await secrets_check.check(db, box, expect)
    finally:
        await engine.dispose()
    print(
        json.dumps({"key": "present", "ok": rep.ok, "failed": rep.failed, "expected": rep.expected})
    )
    return 0 if rep.healthy else 1


def cmd_check_secrets(settings: Settings, _modules: LoadedModules, args: argparse.Namespace) -> int:
    expect: dict[str, str] = {}
    for kind, items in (("snmp", args.expect_snmp), ("cli", args.expect_cli)):
        for item in items or []:
            name, _, value = item.partition("=")
            expect[f"{kind}:{name}"] = value
    return asyncio.run(_check_secrets(settings, expect))


async def _rotate_key(settings: Settings, new_key: str) -> int:
    from ztnms.core.crypto import CryptoError, SecretBox
    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.key_rotation import rotate
    from ztnms.modules.datasources.service import reseal

    engine = create_engine(settings, pool_size=1)
    try:
        old, new = SecretBox(settings.secret_key), SecretBox(new_key)
        async with create_session_factory(engine)() as db:
            if await _others_connected(db, settings):
                print(
                    "No se cambió nada: hay servicios conectados a la base. Deténgalos "
                    "(api, worker, poller, trapd) y repita.",
                    file=sys.stderr,
                )
                return 1
            count = await rotate(db, old, new, reseal)
            if await _others_connected(db, settings):  # one came back while we worked
                await db.rollback()
                print("No se cambió nada: un servicio se volvió a conectar.", file=sys.stderr)
                return 1
            await db.commit()
    except CryptoError as exc:
        print(f"No se cambió nada: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"{count} secreto(s) cifrados con la clave nueva. Ponga ZTNMS_SECRET_KEY nueva en .env.")
    return 0


async def _others_connected(db: AsyncSession, settings: Settings) -> bool:
    """Is an application service (or the web) still connected? A service left running would keep
    writing secrets under the old key."""
    from sqlalchemy import text

    query = text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND pid <> pg_backend_pid() AND backend_type = 'client backend' AND usename = :u"
    )
    services = settings.db_app_user or settings.db_user
    # the view is frozen for the length of a transaction: the second look must be a new one
    await db.execute(text("SELECT pg_stat_clear_snapshot()"))
    return bool((await db.execute(query, {"u": services})).scalar_one())


def cmd_rotate_key(settings: Settings, _modules: LoadedModules, _args: argparse.Namespace) -> int:
    new_key = os.environ.get("ZTNMS_NEW_SECRET_KEY", "")
    if not new_key:
        print("Falta ZTNMS_NEW_SECRET_KEY (la clave nueva).", file=sys.stderr)
        return 3
    return asyncio.run(_rotate_key(settings, new_key))


def cmd_create_admin(settings: Settings, _modules: LoadedModules, args: argparse.Namespace) -> int:
    password = sys.stdin.readline().rstrip("\n") if args.password_stdin else None
    return asyncio.run(_create_admin(settings, args.username, password, args.if_none))


async def _check_ready(settings: Settings, modules: LoadedModules) -> int:
    from alembic.script.revision import RevisionError
    from sqlalchemy import text

    from ztnms.core.db import create_engine
    from ztnms.core.migrations import migration_status

    engine = create_engine(settings, pool_size=1)
    try:
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as exc:
            print(f"not ready: database unreachable ({type(exc).__name__})", file=sys.stderr)
            return 1
        try:
            status = await migration_status(engine, settings, modules)
        except RevisionError as exc:
            # The database answers, but its schema revision is not in this image's migrations:
            # typically an older image next to a database migrated by a newer one.
            print(
                f"not ready: the database schema is newer than this image or unknown to it "
                f"({type(exc).__name__}); use the image that matches the database",
                file=sys.stderr,
            )
            return 1
        except Exception as exc:
            print(f"not ready: migration state unavailable ({type(exc).__name__})", file=sys.stderr)
            return 1
    finally:
        await engine.dispose()
    if not status.up_to_date:
        print(f"not ready: pending migrations {list(status.pending)}", file=sys.stderr)
        return 1
    print("ready")
    return 0


def cmd_check_ready(settings: Settings, modules: LoadedModules, _args: argparse.Namespace) -> int:
    return asyncio.run(_check_ready(settings, modules))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ztnms", description="zt-nms command line")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the process for ZTNMS_ROLE")
    run.add_argument("--role", choices=[r.value for r in Role], help="override ZTNMS_ROLE")
    run.set_defaults(func=cmd_run)

    sub.add_parser("migrate", help="apply core and active-module migrations").set_defaults(
        func=cmd_migrate
    )

    admin = sub.add_parser("create-admin", help="create an admin user (must change password)")
    admin.add_argument("--username", default="admin")
    admin.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    admin.add_argument(
        "--if-none", action="store_true", help="do nothing if an active admin exists"
    )
    admin.set_defaults(func=cmd_create_admin)

    chk = sub.add_parser(
        "check-secrets",
        help="decrypt the stored SNMP/CLI/data-source secrets with this service key (counts only)",
    )
    chk.add_argument("--expect-snmp", action="append", metavar="NAME=COMMUNITY")
    chk.add_argument("--expect-cli", action="append", metavar="NAME=PASSWORD")
    chk.set_defaults(func=cmd_check_secrets)

    sub.add_parser(
        "rotate-key",
        help="re-encrypt stored secrets from ZTNMS_SECRET_KEY to ZTNMS_NEW_SECRET_KEY "
        "(stop the services first)",
    ).set_defaults(func=cmd_rotate_key)

    sub.add_parser("check-ready", help="exit 0 if DB is reachable and migrated").set_defaults(
        func=cmd_check_ready
    )
    from ztnms.core.preflight_cli import add_parser as add_preflight

    add_preflight(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if (
        args.command == "preflight"
    ):  # reads the OLD database: no settings, no modules, no logging setup
        return int(args.func(None, None, args))
    settings = get_settings()
    role_label = args.command if args.command != "run" else (args.role or settings.role.value)
    configure_logging(settings.log_level, role=role_label)
    try:
        modules = load_modules(settings.module_names)
        code: int = args.func(settings, modules, args)
    except ModuleLoadError as exc:
        log.error("module_load_failed", error=str(exc))
        print(f"Error de módulos: {exc}", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
