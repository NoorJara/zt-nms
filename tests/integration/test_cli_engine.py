"""M5/E2a: the CLI engine against zt-lab-cli (SSH and Telnet): allowed keys run, everything else is
refused BEFORE the network, and the simulator never logs a forbidden command."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from ztnms.core import cli_credentials as pool
from ztnms.core.audit import Actor
from ztnms.core.cli_spec import CliRefusedError
from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import AuditLog, Node
from ztnms.modules.cli import service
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


@pytest.mark.parametrize("method", ["ssh", "telnet"])
async def test_allowed_keys_run_and_are_audited(
    method: str, fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method=method)
    spec = CATALOG.get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        results = await service.run_commands(
            db,
            settings,
            node,
            spec,
            ["version", "lldp_neighbors"],
            use="console",
            actor=Actor(None, "tester"),
        )
        await db.commit()
    assert [r.ok for r in results] == [True, True], [r.error for r in results]
    assert "zt-xr-sim" in results[1].output
    assert "GigabitEthernet0/0/3 has 1 neighbor(s)" in results[1].output
    assert cli_lab.forbidden_log().strip() == ""
    async with fac() as db:
        entry = (
            await db.execute(AuditLog.__table__.select().where(AuditLog.action == "cli.run"))
        ).first()
        assert entry is not None


async def test_keys_and_parameters_outside_the_list_never_reach_the_device(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings)
    spec = CATALOG.get("huawei-vrp").cli  # type: ignore[union-attr]
    assert spec is not None
    async with fac() as db:
        node = await db.get(Node, ids["zt-atn-sim"])
        assert node is not None
        for bad in ("system-view", "reboot", "display version | include x", "version; save"):
            with pytest.raises(CliRefusedError):
                await service.run_commands(db, settings, node, spec, [bad], use="console")
        # a typed parameter must be an interface of THIS node (none are in the inventory here)
        with pytest.raises(CliRefusedError):
            await service.run_commands(
                db, settings, node, spec, ["transceiver_interface"], use="console",
                params={"transceiver_interface": {"ifname": "GigabitEthernet0/0/1"}},
            )  # fmt: skip
        with pytest.raises(CliRefusedError):
            await service.run_commands(
                db, settings, node, spec, ["transceiver_interface"], use="console",
                params={"transceiver_interface": {"ifname": "x; reload"}},
            )  # fmt: skip
    assert cli_lab.forbidden_log().strip() == ""


async def test_wrong_password_is_a_clean_error_without_secrets(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method="telnet")
    async with fac() as db:
        node = await db.get(Node, ids["zt-xr-sim"])
        assert node is not None
        from ztnms.core.crypto import SecretBox
        from ztnms.core.models import CliCredential
        from ztnms.modules.cli.access import encrypt_secret

        cred = await db.get(CliCredential, (await pool.chain(db, "node", node.id))[0])
        assert cred is not None
        cred.secret_enc = encrypt_secret(SecretBox(settings.secret_key), "wrong-pass", None)
        await db.commit()
        spec = CATALOG.get("cisco-iosxr").cli  # type: ignore[union-attr]
        assert spec is not None
        res = await service.run_commands(
            db, settings, node, spec, ["version"], use="console", audit=False
        )
    assert not res[0].ok
    assert "wrong-pass" not in res[0].error
