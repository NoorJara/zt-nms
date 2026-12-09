"""Audit #1 (ADR-050): the SSH identity of a device is verified BEFORE any credential is sent.

An in-process SSH server counts the authentication attempts it sees, so «zero attempts» is shown,
not assumed. Synthetic node on 127.0.0.1 (the loopback is allowed for the lab and the tests)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import asyncssh
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from ztnms.core import cli_credentials as pool
from ztnms.core import inventory as inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import Alert, Event, Node, Site, SshHostKey
from ztnms.modules.cli import access, hostkey_alerts, service
from ztnms.modules.cli import transport as cli_transport
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog

SPEC = load_catalog(default_profiles_dir()).get("huawei-vrp").cli  # type: ignore[union-attr]
SITE = f"{cli_lab.SITE}-hk"


class Device:
    """An SSH server that rejects every password and records each attempt it is asked to judge."""

    def __init__(self) -> None:
        self.key = asyncssh.generate_private_key("ssh-ed25519")
        self.attempts: list[tuple[str, str]] = []
        self.server: asyncssh.SSHAcceptor | None = None
        self.port = 0

    @property
    def fingerprint(self) -> str:
        return str(self.key.convert_to_public().get_fingerprint("sha256"))

    async def start(self) -> None:
        attempts = self.attempts

        class Srv(asyncssh.SSHServer):
            def begin_auth(self, username: str) -> bool:
                return True

            def password_auth_supported(self) -> bool:
                return True

            def validate_password(self, username: str, password: str) -> bool:
                attempts.append((username, password))
                return False

        self.server = await asyncssh.create_server(
            Srv,
            "0.0.0.0",  # noqa: S104 - tests only (127.0.0.2 must reach it too)
            0,
            server_host_keys=[self.key],
        )
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()


@pytest.fixture
async def device() -> AsyncIterator[Device]:
    d = Device()
    await d.start()
    yield d
    await d.stop()


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await cli_lab.clean(db)
            await db.execute(delete(Alert).where(Alert.dedup_key.like("ssh-hostkey:%")))
            await db.execute(delete(Event).where(Event.kind.like("ssh_key_%")))
            await hk.disable_transition(db)
            await db.commit()

    await clean()
    service.reset_limits()
    yield f
    await clean()


async def _node(
    db: AsyncSession, settings: Settings, port: int, *, name: str = "n1", creds: int = 2
) -> Node:
    site = (await db.execute(select(Site).where(Site.name == SITE))).scalar_one_or_none()
    if site is None:
        site = await inv.save_site(db, site=None, name=SITE)
    node = await inv.create_node(
        db, mgmt_ip="127.0.0.1" if name == "n1" else "127.0.0.2", site_id=site.id,
        role=inv.NodeRole.PE, cli_method=inv.CliMethod.SSH, cli_port=port,
    )  # fmt: skip
    node.profile_id = "huawei-vrp"
    ids = []
    for i in range(creds):
        c = await access.save_credential(
            db, SecretBox(settings.secret_key), credential=None,
            name=f"{cli_lab.SITE}-hk-{name}-{i}", username="u", password=f"pw{i}",
        )  # fmt: skip
        ids.append(c.id)
    await pool.set_chain(db, "node", node.id, ids)
    await db.flush()
    return node


async def _run(
    fac: async_sessionmaker[AsyncSession], settings: Settings, node_id: int
) -> list[service.CommandResult]:
    async with fac() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        assert SPEC is not None
        return await service.run_commands(
            db, settings, node, SPEC, ["version"], use="console", audit=False
        )


async def _rows(fac: async_sessionmaker[AsyncSession], node_id: int) -> dict[str, str]:
    async with fac() as db:
        rows = (await db.execute(select(SshHostKey).where(SshHostKey.node_id == node_id))).scalars()
        return {r.fingerprint: r.state for r in rows}


async def _events(fac: async_sessionmaker[AsyncSession], node_id: int, kind: str) -> int:
    async with fac() as db:
        return len(
            list(
                (
                    await db.execute(
                        select(Event).where(Event.node_id == node_id, Event.kind == kind)
                    )
                ).scalars()
            )
        )


async def _other_fingerprint() -> str:
    return str(
        asyncssh.generate_private_key("ssh-ed25519").convert_to_public().get_fingerprint("sha256")
    )


async def test_an_unverified_key_is_refused_before_authenticating(
    fac: async_sessionmaker[AsyncSession], settings: Settings, device: Device
) -> None:
    async with fac() as db:
        node = await _node(db, settings, device.port)
        await db.commit()
    res = await _run(fac, settings, node.id)
    assert res[0].kind == "hostkey_unknown"
    assert "no se enviaron credenciales" in res[0].error
    assert device.attempts == []  # ZERO authentication attempts: nothing was sent
    # what the connection saw is only PENDING, never trusted by itself
    assert await _rows(fac, node.id) == {device.fingerprint: "pending"}
    assert await _events(fac, node.id, "ssh_key_pending") == 1
    await _run(fac, settings, node.id)
    assert await _events(fac, node.id, "ssh_key_pending") == 1  # said once, not on every try
    async with fac() as db:
        assert (await hk.states(db, [node.id]))[node.id] == "pending"


async def test_a_changed_key_blocks_alerts_and_never_tries_another_credential(
    fac: async_sessionmaker[AsyncSession], settings: Settings, device: Device
) -> None:
    async with fac() as db:
        node = await _node(db, settings, device.port)  # TWO credential sets
        await hk.trust(db, node, device.port, await _other_fingerprint(), user_id=None,
                       source="import", key_type="ssh-ed25519")  # fmt: skip
        await db.commit()
    res = await _run(fac, settings, node.id)
    assert res[0].kind == "hostkey_changed"
    assert device.attempts == []  # no fallback, no authentication at all
    assert await _events(fac, node.id, "ssh_key_changed") == 1
    async with fac() as db:
        alerts = (
            await db.execute(select(Alert).where(Alert.dedup_key.like(f"ssh-hostkey:{node.id}:%")))
        ).scalars()
        (alert,) = list(alerts)
        assert (alert.severity, alert.state) == ("critical", "active")
        assert (await hk.states(db, [node.id]))[node.id] == "changed"
    await _run(fac, settings, node.id)  # the alert is deduplicated per node and SSH target
    async with fac() as db:
        n = (
            await db.execute(
                text("SELECT count(*) FROM alert WHERE dedup_key LIKE :k AND state <> 'resolved'"),
                {"k": f"ssh-hostkey:{node.id}:%"},
            )
        ).scalar_one()
        assert n == 1


async def test_accepting_binds_the_key_and_then_the_fallback_applies(
    fac: async_sessionmaker[AsyncSession], settings: Settings, device: Device
) -> None:
    async with fac() as db:
        node = await _node(db, settings, device.port)
        old = await hk.trust(db, node, device.port, await _other_fingerprint(), user_id=None,
                             source="import", key_type="ssh-ed25519")  # fmt: skip
        await db.commit()
    await _run(fac, settings, node.id)  # observed: pending
    async with fac() as db:
        pending = (
            await db.execute(select(SshHostKey).where(SshHostKey.state == "pending"))
        ).scalar_one()
        with pytest.raises(hk.HostKeyError, match="otra clave"):  # the screen showed another one
            await hk.approve(db, pending.id, await _other_fingerprint(), user_id=None)
        with pytest.raises(hk.HostKeyError, match="Huella inválida"):
            await hk.approve(db, pending.id, "aa:bb:cc", user_id=None)
        await hk.approve(db, pending.id, device.fingerprint, user_id=None)
        await hostkey_alerts.close_alert(db, node.id, "127.0.0.1", device.port, "admin")
        await db.commit()
    rows = await _rows(fac, node.id)
    assert rows[device.fingerprint] == "trusted"
    assert rows[old.fingerprint] == "revoked"  # the key it replaces
    async with fac() as db:
        assert (
            await db.execute(select(Alert).where(Alert.dedup_key.like(f"ssh-hostkey:{node.id}:%")))
        ).scalar_one().state == "resolved"
    res = await _run(fac, settings, node.id)
    # identity verified: the server rejects the passwords, and ONLY NOW the next set is tried
    assert [p for _u, p in device.attempts] == ["pw0", "pw1"]
    assert "autenticación rechazada" in res[0].error
    assert res[0].kind == "auth"


async def test_a_key_that_changes_between_the_observation_and_the_login_stops_it(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    device: Device,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trusted = asyncssh.generate_private_key("ssh-ed25519").convert_to_public()
    async with fac() as db:
        node = await _node(db, settings, device.port)
        await hk.trust(db, node, device.port, str(trusted.get_fingerprint("sha256")), user_id=None,
                       source="import", key_type="ssh-ed25519")  # fmt: skip
        await db.commit()

    async def observed_as_trusted(*_a: Any, **_k: Any) -> Any:
        return (
            trusted  # the first handshake saw the verified key; the login's handshake sees another
        )

    monkeypatch.setattr(cli_transport.asyncssh, "get_server_host_key", observed_as_trusted)
    res = await _run(fac, settings, node.id)
    assert res[0].kind == "hostkey_unstable"
    assert device.attempts == []  # the login connection is pinned to the key that was verified
    assert await _events(fac, node.id, "ssh_key_changed") == 1


async def test_the_dated_transition_covers_only_nodes_that_already_existed(
    fac: async_sessionmaker[AsyncSession], settings: Settings, device: Device
) -> None:
    from datetime import UTC, datetime, timedelta

    async with fac() as db:
        old = await _node(db, settings, device.port, name="n1")
        await hk.enable_transition(db, None, (datetime.now(UTC) + timedelta(days=30)).date())
        new = await _node(db, settings, device.port, name="n2")  # created AFTER: always enforced
        await db.commit()
        with pytest.raises(hk.HostKeyError, match="máximo"):
            await hk.enable_transition(db, None, (datetime.now(UTC) + timedelta(days=400)).date())
    res = await _run(fac, settings, old.id)
    assert res[0].kind == "auth"  # connected as before (transition)...
    assert len(device.attempts) == 2  # ...and tried both sets
    assert await _rows(fac, old.id) == {device.fingerprint: "pending"}  # ...but it stays pending
    device.attempts.clear()
    res = await _run(fac, settings, new.id)
    assert res[0].kind == "hostkey_unknown"
    assert device.attempts == []
    # a verified key is enforced even during the transition
    async with fac() as db:
        node = await db.get(Node, old.id)
        assert node is not None
        await hk.trust(db, node, device.port, await _other_fingerprint(), user_id=None,
                       source="import", key_type="ssh-ed25519")  # fmt: skip
        await db.commit()
    res = await _run(fac, settings, old.id)
    assert res[0].kind == "hostkey_changed"
    assert device.attempts == []


async def test_a_verified_key_lets_the_lab_device_be_read(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    ids = await cli_lab.lab_nodes(fac, settings, method="ssh")  # trusts the simulator's key
    res = await _run(fac, settings, ids["zt-atn-sim"])
    assert res[0].ok, res[0].error
    # the simulator makes a NEW key when it restarts: forget the verified one and it is refused
    async with fac() as db:
        await db.execute(
            text("UPDATE ssh_host_key SET fingerprint = :f WHERE node_id = :n"),
            {"f": await _other_fingerprint(), "n": ids["zt-atn-sim"]},
        )
        await db.commit()
    res = await _run(fac, settings, ids["zt-atn-sim"])
    assert res[0].kind == "hostkey_changed"
    assert not res[0].ok
    await asyncio.sleep(0)


def test_fingerprints_are_normalized_or_refused() -> None:
    fp = "SHA256:" + "A" * 43
    assert hk.normalize_fingerprint(fp) == fp
    assert hk.normalize_fingerprint("A" * 43 + "=") == fp  # OpenSSH prints it without padding
    assert hk.normalize_fingerprint("  sha256:" + "A" * 43 + " ") == fp
    for bad in ("", "aa:bb:cc:dd", "SHA256:short", "MD5:" + "a" * 32):
        with pytest.raises(hk.HostKeyError):
            hk.normalize_fingerprint(bad)
