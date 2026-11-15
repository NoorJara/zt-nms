"""Node: safe IP, node type and backup SNMP credential (migration 0025)."""

import asyncio

import asyncpg
import pytest
from alembic import command
from sqlalchemy import delete, select

from tests.integration.webtools import run
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.migrations import alembic_config
from ztnms.core.models import Node, Site


async def _make(settings: Settings, **fields: object) -> Node:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = (
                await db.execute(select(Site).where(Site.name == "tnf site"))
            ).scalar_one_or_none()
            if site is None:
                site = await inv.save_site(db, site=None, name="tnf site")
            node = await inv.create_node(db, site_id=site.id, **fields)  # type: ignore[arg-type]
            await db.commit()
            await db.refresh(node)
            return node
    finally:
        await engine.dispose()


async def _wipe(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where(Site.name == "tnf site")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == "tnf site"))
            await db.commit()
    finally:
        await engine.dispose()


def test_a_node_takes_safe_ip_type_and_the_default_role_of_its_type(settings: Settings) -> None:
    run(_wipe(settings))
    try:
        node = run(_make(settings, mgmt_ip="198.18.240.1", safe_ip="198.18.241.1", tipo="atn"))
        assert str(node.safe_ip) == "198.18.241.1"
        assert node.tipo == "ATN"
        assert node.role == "acceso"  # the role comes from the type when none is given
        other = run(_make(settings, mgmt_ip="198.18.240.2", tipo="R6K", role=inv.NodeRole.PE))
        assert (other.tipo, other.role) == ("R6K", "PE")  # a row can say its own role
        bare = run(_make(settings, mgmt_ip="198.18.240.3"))
        assert (bare.tipo, bare.safe_ip, bare.role) == (None, None, "otro")
        # the safe IP is not unique (informational): two nodes may share it
        run(_make(settings, mgmt_ip="198.18.240.4", safe_ip="198.18.241.1"))
    finally:
        run(_wipe(settings))


def test_wrong_values_are_refused_with_a_message(settings: Settings) -> None:
    run(_wipe(settings))
    try:
        with pytest.raises(inv.InventoryError, match="Tipo de nodo desconocido"):
            run(_make(settings, mgmt_ip="198.18.240.11", tipo="ZZZ"))
        with pytest.raises(inv.InventoryError, match="IP"):
            run(_make(settings, mgmt_ip="198.18.240.12", safe_ip="no-es-ip"))
        with pytest.raises(inv.InventoryError, match="respaldo"):
            run(_make(settings, mgmt_ip="198.18.240.13", snmp_credential_alt_id=999_999_999))
    finally:
        run(_wipe(settings))


def test_the_node_types_are_seeded_and_the_migration_is_reversible(settings: Settings) -> None:
    scratch = "ztnms_mig0025"

    async def q(db: str, sql: str) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host, port=settings.db_port, user=settings.db_user,
            password=settings.db_password.get_secret_value(), database=db,
        )  # fmt: skip
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    def sql(db: str, text: str) -> list[asyncpg.Record]:
        return asyncio.run(q(db, text))

    sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
    sql("postgres", f'CREATE DATABASE "{scratch}"')
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0024")
        sql(scratch, "INSERT INTO site (name) VALUES ('s')")
        sql(
            scratch,
            "INSERT INTO node (site_id, mgmt_ip, role) SELECT id, '10.0.0.1', 'otro' FROM site",
        )
        command.upgrade(cfg, "0025")
        types = [r["code"] for r in sql(scratch, "SELECT code FROM node_type ORDER BY sort")]
        assert types == ["ATN", "ACSR", "R6K", "PE", "OTRO"]
        row = sql(scratch, "SELECT safe_ip, tipo, snmp_credential_alt_id FROM node")[0]
        assert tuple(row.values()) == (None, None, None)  # existing nodes are untouched
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            sql(scratch, "UPDATE node SET tipo = 'NOPE'")
        command.downgrade(cfg, "0024")
        cols = {r["column_name"] for r in sql(
            scratch, "SELECT column_name FROM information_schema.columns WHERE table_name = 'node'"
        )}  # fmt: skip
        assert not cols & {"safe_ip", "tipo", "snmp_credential_alt_id"}
        assert not sql(
            scratch, "SELECT 1 FROM information_schema.tables WHERE table_name = 'node_type'"
        )
    finally:
        sql("postgres", f'DROP DATABASE IF EXISTS "{scratch}"')
