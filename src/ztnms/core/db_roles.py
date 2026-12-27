"""The database role of the running services (audit 2026-12-18, M4).

``ztnms migrate`` runs as the owner of the database and (re)creates a role WITHOUT superuser for
the services: it reads and writes rows, owns nothing, cannot change the schema nor disable the
audit trigger, and can only purge old audit entries through a function that keeps the last 30 days.
No Alembic revision: going back to an older image keeps working.
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")

# what marks a role as made by us FOR THIS DATABASE: an existing role without it is never taken
# over, so two installations in one server cannot change each other's password
MARKER = "zt-nms services of database {}"

# The services may only ASK for a backup: the rows of backup_run decide which files are pruned.
BACKUP_GUARD = """
CREATE OR REPLACE FUNCTION public.ztnms_backup_request_only() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF NOT pg_has_role(current_user,
                     (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'USAGE')
     AND (NEW.status <> 'requested' OR NEW.kind <> 'manual' OR NEW.filename IS NOT NULL
          OR NEW.scheduled_for IS NOT NULL OR NEW.finished_at IS NOT NULL) THEN
    RAISE EXCEPTION 'the services can only request a backup';
  END IF;
  RETURN NEW;
END $$
"""

PURGE_FUNCTION = """
CREATE OR REPLACE FUNCTION public.ztnms_audit_purge(keep_days integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE deleted bigint; cutoff timestamptz;
BEGIN
  IF keep_days IS NULL OR keep_days < 30 THEN
    RAISE EXCEPTION 'audit entries of the last 30 days are kept';
  END IF;
  cutoff := now() - make_interval(days => keep_days);  -- the server's clock, not the caller's
  PERFORM set_config('ztnms.audit_purge', 'on', true);
  DELETE FROM public.audit_log WHERE at < cutoff;
  GET DIAGNOSTICS deleted = ROW_COUNT;
  PERFORM set_config('ztnms.audit_purge', 'off', true);
  IF deleted > 0 THEN  -- recorded here: a direct call cannot purge without leaving a trace
    INSERT INTO public.audit_log (username, action, summary)
    VALUES ('sistema', 'audit.purge', deleted || ' entradas anteriores al '
            || to_char(cutoff, 'YYYY-MM-DD') || ' eliminadas por retención');
  END IF;
  RETURN deleted;
END $$
"""


class RoleError(Exception):
    """The role asked for cannot be set up."""


async def _statement(conn: AsyncConnection, template: str, *values: str) -> None:
    """Run DDL whose identifiers and literals are quoted by the server itself (``format``)."""
    params = {f"v{i}": value for i, value in enumerate(values)}
    args = ", ".join(f"CAST(:v{i} AS text)" for i in range(len(values)))
    built = (
        await conn.execute(text(f"SELECT format(:t, {args})"), {"t": template, **params})
    ).scalar_one()
    await conn.exec_driver_sql(built)


async def _create_or_check(conn: AsyncConnection, name: str, database: str) -> None:
    """Create the role, or make sure the existing one is ours and has nothing else: NOSUPERUSER
    does not take away memberships or ownership."""
    found = (
        await conn.execute(
            text(
                "SELECT shobj_description(oid, 'pg_authid'), "
                "EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid), "
                "EXISTS (SELECT 1 FROM pg_class c WHERE c.relowner = r.oid) "
                "FROM pg_roles r WHERE rolname = :n"
            ),
            {"n": name},
        )
    ).first()
    ours = MARKER.format(database)
    if found is None:
        await _statement(conn, "CREATE ROLE %I", name)
        await _statement(conn, "COMMENT ON ROLE %I IS %L", name, ours)
        return
    marker, member, owns_something = found
    if marker != ours or member or owns_something:
        raise RoleError(
            f"el rol «{name}» ya existe y no es el de los servicios de zt-nms (o tiene otros "
            "permisos): use otro nombre en ZTNMS_DB_APP_USER"
        )


async def ensure_app_role(engine: AsyncEngine, name: str, password: str) -> None:
    """Idempotent; also sets the password, so changing it in ``.env`` is enough."""
    if not _NAME.fullmatch(name) or not password:
        raise RoleError("el usuario de la base para los servicios o su contraseña no son válidos")
    async with engine.begin() as conn:
        owner, database = (
            await conn.execute(text("SELECT current_user, current_database()"))
        ).one()
        if name == owner:
            raise RoleError("ZTNMS_DB_APP_USER debe ser distinto de ZTNMS_DB_USER")
        await _create_or_check(conn, name, database)
        await _statement(
            conn,
            "ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS PASSWORD %L",
            name,
            password,
        )
        await _statement(conn, "GRANT CONNECT ON DATABASE %I TO %I", database, name)
        for template in (
            "GRANT USAGE ON SCHEMA public TO %I",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE "
            "ON TABLES TO %I",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I",
            "REVOKE UPDATE ON ALL SEQUENCES IN SCHEMA public FROM %I",  # no setval (A5-02)
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE UPDATE ON SEQUENCES FROM %I",
            "REVOKE UPDATE, DELETE, TRUNCATE ON public.audit_log FROM %I",
            "REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM %I",
            "REVOKE UPDATE, DELETE, TRUNCATE ON public.backup_run FROM %I",
        ):
            await _statement(conn, template, name)
        await conn.exec_driver_sql(BACKUP_GUARD)
        await conn.exec_driver_sql(
            "DROP TRIGGER IF EXISTS ztnms_backup_request_only ON public.backup_run"
        )
        await conn.exec_driver_sql(
            "CREATE TRIGGER ztnms_backup_request_only BEFORE INSERT ON public.backup_run "
            "FOR EACH ROW EXECUTE FUNCTION public.ztnms_backup_request_only()"
        )
        await conn.exec_driver_sql(PURGE_FUNCTION)
        await conn.exec_driver_sql(
            "REVOKE ALL ON FUNCTION public.ztnms_audit_purge(integer) FROM PUBLIC"
        )
        await _statement(
            conn, "GRANT EXECUTE ON FUNCTION public.ztnms_audit_purge(integer) TO %I", name
        )


async def owns(db: AsyncSession, relation: str) -> bool:
    """True when this session may change the policies of the relation (it is its owner)."""
    return bool(
        (
            await db.execute(
                text(
                    "SELECT pg_has_role(c.relowner, 'USAGE') FROM pg_class c "
                    "WHERE c.oid = to_regclass(:r)"
                ),
                {"r": relation},
            )
        ).scalar_one_or_none()
    )
