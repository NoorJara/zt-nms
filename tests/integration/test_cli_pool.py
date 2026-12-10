"""M5b/ADR-034: the CLI credential pool: ordered fallback, one password change updates every node
that uses the set, and migration 0011 keeps the data of 0.5.0 (single credential per node)."""

import asyncio
from collections.abc import AsyncIterator

import asyncpg
import pytest
from alembic import command
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.migrations import alembic_config
from ztnms.core.models import AuditLog, CliCredential, Node
from ztnms.modules.cli import access, service
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog

CATALOG = load_catalog(default_profiles_dir())


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)
    async with f() as db:
        await cli_lab.clean(db)
    service.reset_limits()
    yield f
    async with f() as db:
        await cli_lab.clean(db)


async def _set(db: AsyncSession, settings: Settings, name: str, user: str, password: str) -> int:
    cred = await access.save_credential(
        db,
        SecretBox(settings.secret_key),
        credential=None,
        name=f"{cli_lab.SITE}-{name}",
        username=user,
        password=password,
    )
    return cred.id


@pytest.mark.parametrize("method", ["ssh", "telnet"])
async def test_fallback_uses_the_next_set_only_when_authentication_fails(
    method: str, fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method=method)
    node_id = ids["zt-atn-sim"]
    dev = next(d for d in cli_lab.lab_devices() if d.hostname == "zt-atn-sim")
    spec = CATALOG.get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        wrong = await _set(db, settings, "wrong", dev.user, "not-the-password")
        right = await _set(db, settings, "right", dev.user, dev.password)
        await pool.set_chain(db, "node", node_id, [wrong, right])
        if method == "telnet":  # other credentials: authorized again (ADR-111)
            target = await db.get(Node, node_id)
            assert target is not None
            await cli_lab.authorize(db, target)
        await db.commit()
        node = await db.get(Node, node_id)
        assert node is not None
        res = await service.run_commands(
            db, settings, node, spec, ["version"], use="console", audit=True
        )
        await db.commit()
        assert res[0].ok, res[0].error
        entry = (
            await db.execute(
                AuditLog.__table__.select()
                .where(AuditLog.action == "cli.run")
                .order_by(AuditLog.id.desc())
                .limit(1)
            )
        ).first()
        assert entry is not None
        assert "right" in str(entry.after)  # the audit says WHICH set worked, never a secret
        assert "not-the-password" not in str(entry.after)
        # every set wrong: a clean error that names the sets, not the passwords
        await pool.set_chain(db, "node", node_id, [wrong])
        if method == "telnet":
            await cli_lab.authorize(db, node)
        await db.commit()  # an uncommitted change of the list would hold the send back (ADR-111)
        res = await service.run_commands(
            db, settings, node, spec, ["version"], use="console", audit=False
        )
        assert not res[0].ok
        assert "autenticación rechazada" in res[0].error
        assert "not-the-password" not in res[0].error


async def test_one_password_change_updates_every_node_of_the_set(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method="ssh")
    dev = next(d for d in cli_lab.lab_devices() if d.hostname == "zt-atn-sim")
    xr = next(d for d in cli_lab.lab_devices() if d.hostname == "zt-xr-sim")
    assert dev.password == xr.password  # the lab uses one login on every simulated device
    async with fac() as db:
        shared = await _set(db, settings, "shared", dev.user, "stale-password")
        for name in ("zt-atn-sim", "zt-xr-sim"):
            await pool.set_chain(db, "node", ids[name], [shared])
        await db.commit()
    targets = (("zt-atn-sim", "huawei-vrp"), ("zt-xr-sim", "cisco-iosxr"))
    async with fac() as db:
        for name, profile in targets:
            node = await db.get(Node, ids[name])
            spec = CATALOG.get(profile).cli  # type: ignore[union-attr]
            assert node is not None
            assert spec is not None
            res = await service.run_commands(
                db, settings, node, spec, ["version"], use="console", audit=False
            )
            assert not res[0].ok  # stale password everywhere
    async with fac() as db:  # ONE edit of the set
        cred = await db.get(CliCredential, shared)
        await access.save_credential(
            db,
            SecretBox(settings.secret_key),
            credential=cred,
            name=cred.name if cred else "",
            username=dev.user,
            password=dev.password,
        )
        await db.commit()
    async with fac() as db:
        use = await pool.usage(db, shared)
        assert use["node"] == 2
        for name, profile in targets:
            node = await db.get(Node, ids[name])
            spec = CATALOG.get(profile).cli  # type: ignore[union-attr]
            assert node is not None
            assert spec is not None
            res = await service.run_commands(
                db, settings, node, spec, ["version"], use="console", audit=False
            )
            assert res[0].ok, (name, res[0].error)


async def test_effective_chain_inherits_node_then_site_then_default(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings)
    async with fac() as db:
        a = await _set(db, settings, "a", "u", "p")
        b = await _set(db, settings, "b", "u", "p")
        c = await _set(db, settings, "c", "u", "p")
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        await pool.set_chain(db, "node", node.id, [])  # the lab helper gave it one: clear it
        await pool.set_chain(db, "default", 0, [c])
        creds, source = await pool.effective_chain(db, node.id, node.site_id)
        assert (source, [x.id for x in creds]) == ("default", [c])
        await pool.set_chain(db, "site", node.site_id, [b, a])
        creds, source = await pool.effective_chain(db, node.id, node.site_id)
        assert (source, [x.id for x in creds]) == ("site", [b, a])
        await pool.set_chain(db, "node", node.id, [a, a, None, c])  # repeats and blanks dropped
        creds, source = await pool.effective_chain(db, node.id, node.site_id)
        assert (source, [x.id for x in creds]) == ("node", [a, c])
        with pytest.raises(pool.CliCredentialsError):
            await pool.set_chain(db, "node", node.id, [999999])
        with pytest.raises(pool.CliCredentialsError):
            await pool.set_chain(db, "node", node.id, [a, b, c, a + 1000, b + 1000, c + 1000])
        await pool.set_chain(db, "default", 0, [])
        await db.rollback()


def test_migration_0011_keeps_0_5_0_data_and_is_reversible(settings: Settings) -> None:
    scratch = "ztnms_mig0011"

    async def admin(sql: str) -> None:
        conn = await asyncpg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database="postgres",
        )
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    async def query(sql: str) -> list[asyncpg.Record]:
        conn = await asyncpg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database=scratch,
        )
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    asyncio.run(admin(f'DROP DATABASE IF EXISTS "{scratch}"'))
    asyncio.run(admin(f'CREATE DATABASE "{scratch}"'))
    try:
        cfg = alembic_config(Settings(db_name=scratch))
        command.upgrade(cfg, "0010")
        asyncio.run(
            query(
                "INSERT INTO cli_credential (id, name, username, secret_enc) "
                "VALUES (1, 'old-global', 'u', 'x'), (2, 'old-site', 'u', 'x'), "
                "(3, 'old-node', 'u', 'x')"
            )
        )
        asyncio.run(query("INSERT INTO site (id, name, cli_credential_id) VALUES (1, 's', 2)"))
        asyncio.run(
            query(
                "INSERT INTO node (id, site_id, mgmt_ip, role, cli_credential_id) "
                "VALUES (1, 1, '10.0.0.1', 'PE', 3), (2, 1, '10.0.0.2', 'PE', NULL)"
            )
        )
        asyncio.run(
            query(
                "INSERT INTO app_setting (key, value, description) "
                "VALUES ('cli.default_credential_id', '1'::jsonb, 'x')"
            )
        )
        command.upgrade(cfg, "0011")
        rows = asyncio.run(
            query("SELECT scope, scope_id, credential_id, position FROM cli_credential_link")
        )
        got = {(r["scope"], r["scope_id"], r["credential_id"], r["position"]) for r in rows}
        assert got == {("node", 1, 3, 0), ("site", 1, 2, 0), ("default", 0, 1, 0)}
        cols = {
            r["column_name"]
            for r in asyncio.run(
                query(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name IN ('node', 'site')"
                )
            )
        }
        assert "cli_credential_id" not in cols
        command.downgrade(cfg, "0010")
        back = asyncio.run(query("SELECT id, cli_credential_id FROM node ORDER BY id"))
        assert [(r["id"], r["cli_credential_id"]) for r in back] == [(1, 3), (2, None)]
        site = asyncio.run(query("SELECT cli_credential_id FROM site"))
        assert site[0]["cli_credential_id"] == 2
    finally:
        asyncio.run(admin(f'DROP DATABASE IF EXISTS "{scratch}"'))
