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

PURGE_FUNCTION = """
CREATE OR REPLACE FUNCTION public.ztnms_audit_purge(cutoff timestamptz) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE deleted bigint;
BEGIN
  IF cutoff IS NULL OR cutoff > now() - interval '29 days' THEN
    RAISE EXCEPTION 'audit entries of the last 30 days are kept';
  END IF;
  PERFORM set_config('ztnms.audit_purge', 'on', true);
  DELETE FROM public.audit_log WHERE at < cutoff;
  GET DIAGNOSTICS deleted = ROW_COUNT;
  PERFORM set_config('ztnms.audit_purge', 'off', true);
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
        exists = (
            await conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name})
        ).first()
        if not exists:
            await _statement(conn, "CREATE ROLE %I", name)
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
            "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO %I",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE "
            "ON TABLES TO %I",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE "
            "ON SEQUENCES TO %I",
            "REVOKE UPDATE, DELETE, TRUNCATE ON public.audit_log FROM %I",
            "REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM %I",
        ):
            await _statement(conn, template, name)
        await conn.exec_driver_sql(PURGE_FUNCTION)
        await conn.exec_driver_sql(
            "REVOKE ALL ON FUNCTION public.ztnms_audit_purge(timestamptz) FROM PUBLIC"
        )
        await _statement(
            conn, "GRANT EXECUTE ON FUNCTION public.ztnms_audit_purge(timestamptz) TO %I", name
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
